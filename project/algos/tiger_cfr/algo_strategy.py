"""CFR+ portfolio policy for Terminal's simultaneous deployment turn.

Each turn is treated as a small normal-form game.  Rows are resolved macro-actions,
columns are opponent-model threats, and every matrix cell is an exact action-phase
simulation.  CFR+ returns an average mixed row policy; a seeded inverse-CDF draw is
the only stochastic operation.  The whole turn is guarded by both a soft anytime
deadline and a hard alarm, so a partial model always degrades to a legal safe turn.
"""
from __future__ import annotations

import json
import os
import math
import random
import signal
import sys
import time
import traceback
from pathlib import Path

import gamelib

from oracle.adapter import (DF, EF, EI, FF, PI, SI, MSpec, MY_EDGE, apply_ops_live,
                            build_state, read_board, resolve_my_plan)
from oracle import lanes
from oracle.cfr import choose_policy_action, solve_cfr_plus
from oracle.enumerator import Candidate, _best_offense_lane, enumerate_candidates, fortress_plan
from oracle.flood import (confirmed_signature, cumulative_structure_investment,
                           interceptor_screen_count, lane_defense_ops,
                           least_damage_enemy_lane, scout_dominant_mobile_history,
                           screen_tiles, wave_estimate)
from oracle.opponent_model import OppSample, predict_defense, sample_opponents
from oracle.params import Params
from oracle.safety import bounded_count, finite_number, mobile_cap
from oracle.value import ValueFn

sys.path.insert(0, str(Path(__file__).resolve().parent / "simlib"))
from compiled_core import backend as sim_backend, core_available, simulate_action_phase_rs  # noqa: E402
from config_sim import SimConfig  # noqa: E402


class _TurnDeadline(RuntimeError):
    _terminal_deadline = True


def _bounded_int(value, default, low, high):
    try:
        value = int(value)
    except (TypeError, ValueError, OverflowError):
        value = default
    return max(low, min(high, value))


class AlgoStrategy(gamelib.AlgoCore):
    def __init__(self):
        super().__init__()
        self.seed = _bounded_int(os.environ.get("TERMINAL_SEED", 1337), 1337, 0, 2**31 - 1)
        self.scored_on = []
        self.waves_fired = 0
        # Observable-strategy latch for the replay-proven Edge5 response.  Once a balanced
        # four-sector scout formation has been seen, our own attacks may temporarily destroy a
        # sector turret; that must not make the candidate family oscillate on and off.
        self._edge5_expert_mode = False
        # This is a CFR row/column feature, never a hard-coded takeover.  The copied hard5
        # sawtooth state gates the expensive specialist macro to the cannon family only.
        self.jpaulson_mode = False
        self.jpaulson_armed = False
        self._opp_mp_prev = None
        self._opp_dumps = 0
        self._jp_next_cannon_mp = None
        # Independent of the dense-fortress Edge5 detector: a pure scout flooder has a
        # tiny cumulative stationary footprint and repeats all-scout dumps.
        self.scout_flood_mode = False
        self._flood_mode_until = -1
        self._opp_scout_spawns = {}
        self._opp_demo_spawns = {}
        self._opp_mobile_spawns = {}
        self._opp_mobile_spawn_ids = {}
        self._opp_scout_path_tiles = {}
        self._reserved_screen_edges = set()
        self._enemy_breach_counts = {}
        self._enemy_breach_turns = {}
        self._enemy_breach_ids = {}
        self._flood_screen_due = False
        self._flood_estimate = None
        self._flood_lane = (13, 27)
        self._flood_path = []
        self._dense_demo_threshold = None
        self._dense_demo_defense_mode = False
        self._adaptive_frontier_key = None
        self._adaptive_frontier_crosses = 0
        self._last_enemy_breach_turn = -10000
        self._ready = False
        self.turn_budget_s = 8.0
        self.hard_turn_s = 35.0
        self._alarm_after_s = 33.0
        self._turn_times = []

    def on_game_start(self, config):
        self.config = config
        try:
            self.params = Params.load()
            self.cfr = dict(self.params.raw.get("cfr", {}))
            self.seed = _bounded_int(
                os.environ.get("TERMINAL_SEED", self.cfr.get("seed", self.seed)),
                self.seed, 0, 2**31 - 1)
            self.simcfg = SimConfig(raw=config)
            self.refinement_enabled = str(os.environ.get(
                "TERMINAL_REFINEMENT", "0")).lower() in ("1", "true", "yes", "on")
            self.valuefn = ValueFn(self.simcfg, self.params,
                                   refinement_enabled=self.refinement_enabled)
            self._dense_demo_threshold = None
            self._dense_demo_defense_mode = False
            self._edge5_expert_mode = False
            self._adaptive_frontier_key = None
            self._opp_scout_spawns = {}
            self._opp_demo_spawns = {}
            self._opp_mobile_spawns = {}
            self._opp_mobile_spawn_ids = {}
            self._opp_scout_path_tiles = {}
            self._reserved_screen_edges = set()
            self._enemy_breach_counts = {}
            self._enemy_breach_turns = {}
            self._enemy_breach_ids = {}
            self._adaptive_frontier_crosses = 0
            self._last_enemy_breach_turn = -10000
            shorthands = [u.get("shorthand") for u in config.get("unitInformation", [])]
            if len(shorthands) < 6 or any(not x for x in shorthands[:6]):
                raise ValueError("config must define the six Terminal unit shorthands")
            self.sh_wall, self.sh_support, self.sh_turret = shorthands[:3]
            self.sh_scout = shorthands[PI]

            timing = config.get("timingAndReplay", {})
            soft_s = finite_number(timing.get("waitTimeBotSoft", 15000), 15000,
                                   lower=0.0) / 1000.0
            self.hard_turn_s = max(0.05, finite_number(
                timing.get("waitTimeBotMax", 35000), 35000, lower=50.0) / 1000.0)
            requested = finite_number(self.cfr.get("turn_budget_s", 8.0), 8.0,
                                      lower=0.05, upper=self.hard_turn_s)
            soft_cap = max(0.05, soft_s * finite_number(
                self.cfr.get("soft_budget_frac", 0.60), 0.60, lower=0.05, upper=1.0))
            reserve = finite_number(self.params.safety.get("submit_reserve_s", 1.0), 1.0,
                                    lower=0.05, upper=self.hard_turn_s)
            self.turn_budget_s = min(requested, soft_cap, max(0.05, self.hard_turn_s - reserve))
            env_budget = os.environ.get("TERMINAL_TURN_BUDGET_S")
            if env_budget:
                self.turn_budget_s = min(self.turn_budget_s, finite_number(
                    env_budget, self.turn_budget_s, lower=0.05, upper=self.turn_budget_s))
            alarm_reserve = finite_number(self.params.safety.get("alarm_reserve_s", 2.0), 2.0,
                                          lower=0.05, upper=self.hard_turn_s)
            self._alarm_after_s = max(0.05, self.hard_turn_s - alarm_reserve)

            # Load the Rust backend before the first deploy deadline.
            core_available()
            self._backend = sim_backend()
            self._ready = True
            gamelib.debug_write(f"[cfr] backend={self._backend} budget={self.turn_budget_s:.2f}s")
        except Exception:
            self._ready = False
            gamelib.debug_write("[cfr] startup failure:\n" + traceback.format_exc()[:1500])

    # ---- hard never-forfeit boundary -------------------------------------
    def on_turn(self, turn_state):
        t0 = time.monotonic()
        game_state = None
        note = "fallback"
        alarm_state = self._arm_turn_alarm()
        try:
            game_state = gamelib.GameState(self.config, turn_state)
            game_state.suppress_warnings(True)
            self._sanitize_live_state_numbers(game_state)
            if not self._ready:
                raise RuntimeError("CFR setup was incomplete")
            note = self.search_turn(game_state, t0)
        except _TurnDeadline:
            note = "hard-deadline-fallback"
            try:
                if game_state is not None:
                    self.safe_fallback(game_state)
            except Exception:
                pass
        except Exception:
            note = "error-fallback"
            gamelib.debug_write("[cfr] turn failure:\n" + traceback.format_exc()[:1500])
            try:
                if game_state is not None:
                    self.safe_fallback(game_state)
            except Exception:
                pass
        except BaseException as exc:
            # PyO3 PanicException derives directly from BaseException.  Preserve process-control
            # exceptions, but keep a simulator panic inside the never-forfeit boundary.
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            note = "base-error-fallback"
            gamelib.debug_write("[cfr] nonstandard turn failure:\n" + traceback.format_exc()[:1500])
            try:
                if game_state is not None:
                    self.safe_fallback(game_state)
            except Exception:
                pass
        finally:
            self._disarm_turn_alarm(alarm_state)
        self._submit_safely(game_state)
        elapsed = time.monotonic() - t0
        self._turn_times.append(elapsed)
        try:
            gamelib.debug_write(f"[cfr] t={game_state.turn_number if game_state else '?'} "
                                f"{note} dt={elapsed * 1000:.0f}ms")
        except Exception:
            pass

    def _arm_turn_alarm(self):
        if not hasattr(signal, "setitimer") or not hasattr(signal, "SIGALRM"):
            return None
        try:
            old_handler = signal.getsignal(signal.SIGALRM)
            old_timer = signal.getitimer(signal.ITIMER_REAL)

            def _fire(_signum, _frame):
                raise _TurnDeadline("hard deadline reserve")

            signal.signal(signal.SIGALRM, _fire)
            signal.setitimer(signal.ITIMER_REAL, self._alarm_after_s)
            return old_handler, old_timer
        except (ValueError, OSError):
            return None

    @staticmethod
    def _disarm_turn_alarm(alarm_state):
        if alarm_state is None:
            return
        try:
            signal.setitimer(signal.ITIMER_REAL, 0.0)
            old_handler, old_timer = alarm_state
            signal.signal(signal.SIGALRM, old_handler)
            if old_timer[0] > 0:
                signal.setitimer(signal.ITIMER_REAL, old_timer[0], old_timer[1])
        except (ValueError, OSError):
            pass

    @staticmethod
    def _submit_safely(game_state):
        try:
            build = getattr(game_state, "_build_stack", []) if game_state is not None else []
            deploy = getattr(game_state, "_deploy_stack", []) if game_state is not None else []
            payload = json.dumps(build, separators=(",", ":")) + "\n" + \
                json.dumps(deploy, separators=(",", ":")) + "\n"
        except Exception:
            payload = "[]\n[]\n"
        try:
            sys.stdout.write(payload)
            sys.stdout.flush()
        except Exception:
            pass

    @staticmethod
    def _sanitize_live_state_numbers(game_state):
        try:
            for resources in game_state._player_resources:
                resources["SP"] = finite_number(resources.get("SP", 0.0), 0.0, lower=0.0)
                resources["MP"] = finite_number(resources.get("MP", 0.0), 0.0, lower=0.0)
        except Exception:
            pass

    # ---- per-turn normal-form game --------------------------------------
    def search_turn(self, game_state, t0):
        deadline = t0 + self.turn_budget_s

        def should_stop():
            return time.monotonic() >= deadline

        board = read_board(game_state, self.simcfg)
        if should_stop():
            self.safe_fallback(game_state)
            return "deadline-before-board"
        self._update_jpaulson_detection(board)
        self._update_flood_detection(board)
        enemy_structs, enemy_sp = predict_defense(board, self.params)
        candidates = self._candidates(board, enemy_structs)
        if not candidates or should_stop():
            self.safe_fallback(game_state)
            return "deadline-before-candidates"
        preps = []
        kept = []
        for candidate in candidates:
            if should_stop():
                break
            preps.append(resolve_my_plan(board, candidate.defense_ops, candidate.offense_ops,
                                         max_mobiles=mobile_cap(self.params)))
            kept.append(candidate)
        candidates = kept
        safe_idx = next((i for i, c in enumerate(candidates)
                         if c.label == "fortress+hold"), 0)
        if not preps or should_stop():
            self.safe_fallback(game_state)
            return "deadline-before-prep"

        columns = self._columns(board)
        if not columns:
            columns = [OppSample([], board.opp_mp, "threat_bank", belief_weight=1.0)]
        preps, candidates = self._fit_matrix_budget(preps, candidates, safe_idx, len(columns))
        safe_idx = next((i for i, c in enumerate(candidates)
                         if c.label == "fortress+hold"), 0)
        matrix, complete = self._payoff_matrix(preps, columns, enemy_structs, enemy_sp, board,
                                                should_stop)
        if not complete:
            # Missing cells must never be interpreted as a zero payoff.  The already-resolved
            # fortress+hold row is exact, legal, and is the only deadline policy here.
            apply_ops_live(game_state, preps[safe_idx].ops)
            return "deadline-matrix-safe-row"

        weights = [getattr(column, "belief_weight", 1.0) for column in columns]
        iterations = _bounded_int(self.cfr.get("cfr_iterations", 700), 700, 1, 100000)
        prior_mix = finite_number(self.cfr.get("opponent_prior_mix", 0.15), 0.15,
                                  lower=0.0, upper=1.0)
        if self._jpaulson_cannon_imminent(board):
            # The specialized column is still adversarial under column regret matching.  This
            # bounded extra belief share merely makes a verified cannon visible earlier in CFR+.
            prior_mix = max(prior_mix, finite_number(
                self.params.jpaulson.get("prior_mix", prior_mix), prior_mix,
                lower=0.0, upper=1.0))
        result = solve_cfr_plus(matrix, weights, iterations, should_stop, prior_mix)
        if not result.policy:
            self.safe_fallback(game_state)
            return "empty-policy"
        rng = random.Random((self.seed * 1000003 + int(board.turn) * 9176) & 0x7FFFFFFF)
        # Keep the tuned default, while permitting reproducible promotion A/B tests without
        # editing the packaged parameters.  Only the two supported policy commitments are
        # accepted; malformed environment values safely fall back to the tuned setting.
        selection_mode = str(os.environ.get(
            "TERMINAL_POLICY_MODE", self.cfr.get("sample_vs_argmax", "sample"))).lower()
        if selection_mode not in ("sample", "argmax"):
            selection_mode = str(self.cfr.get("sample_vs_argmax", "sample"))
        chosen = choose_policy_action(result.policy, selection_mode, rng.random())
        chosen = max(0, min(chosen, len(preps) - 1))
        apply_ops_live(game_state, preps[chosen].ops)
        if "cannon" in candidates[chosen].label and preps[chosen].n_mobiles > 0:
            self.waves_fired += 1
        support = sum(1 for p in result.policy if p >= 0.05)
        return (f"{candidates[chosen].label} cells={len(preps) * len(columns)} "
                f"m={len(preps)}x{len(columns)} "
                f"it={result.iterations} mix={support} v={result.value:.1f} "
                f"{'ok' if result.complete else 'cut'}")

    def _cannon_threshold(self, turn):
        income = finite_number(self.simcfg.mp_income(turn), 0.0, lower=0.0)
        o = self.params.offense
        multiplier = finite_number(o.get("cannon_base_income_mult", 2.4), 2.4, lower=0.0)
        multiplier += self.waves_fired * finite_number(
            o.get("cannon_escalation_income_mult", 0.0), 0.0, lower=0.0)
        multiplier = min(multiplier, finite_number(o.get("cannon_max_income_mult", multiplier),
                                                    multiplier, lower=0.0))
        try:
            return min(income * multiplier, self.simcfg.cfg.mp_cap)
        except Exception:
            return income * multiplier

    def _candidates(self, board, enemy_structs):
        cap = _bounded_int(self.cfr.get("n_candidates", 20), 20, 4, 24)
        old_cap = self.params.enumeration.get("max_candidates", cap)
        old_bank_suppress = self.params.offense.get("bank_suppress_pokes", True)
        self.params.enumeration["max_candidates"] = max(1, cap - 1)
        refinement = bool(getattr(self, "refinement_enabled", False))
        profile = self._observed_mobile_history(board)
        demo_dominant = self._demo_dominant_history(profile)
        if refinement and self._edge5_expert_active(board, profile):
            return self._edge5_expert_candidates(board)[:cap]
        # Keep the specialist portfolio disjoint.  Two replay-supported regimes admit the
        # demolisher cannon: an open, support-heavy turret field, or genuinely *banked* sparse
        # demolisher waves.  Per-turn demolisher dribbles stay on the verified baseline policy.
        turrets = sum(1 for s in board.opp_structs if s.t == DF)
        supports = sum(1 for s in board.opp_structs if s.t == EF)
        walls = sum(1 for s in board.opp_structs if s.t == FF)
        open_support_fortress = supports >= 4 and turrets >= 4 and walls <= 4
        banked_demo_cannons = demo_dominant and self._banked_demo_cannon_history(board)
        dense_demo = (refinement and self._dense_demo_mode(board, demo_dominant)
                      and (open_support_fortress or banked_demo_cannons))
        cannon_threshold = self._cannon_threshold(board.turn)
        if dense_demo:
            income = finite_number(self.simcfg.mp_income(board.turn), 0.0, lower=0.0)
            # Latch the savings target when the formation is first recognized.  Recomputing a
            # high multiple from the ever-growing MP income creates a moving goalpost: decay can
            # leave the bank one or two MP short forever.  The normal threshold may still grow,
            # but only at its much lower general-purpose rate.
            if self._dense_demo_threshold is None:
                multiplier = 3.2 if demo_dominant else 3.0
                self._dense_demo_threshold = max(cannon_threshold, income * multiplier)
            cannon_threshold = max(cannon_threshold, self._dense_demo_threshold)
        if refinement:
            # Continuation value is useful only while saving.  Once the cannon is affordable it
            # must disappear, otherwise a one-ply hold retains the bonus and can dominate the
            # very attack the bank was intended to fund.
            self.valuefn.dense_mp_weight = (
                8.0 if dense_demo and board.my_mp + 1.0e-9 < cannon_threshold else 0.0)
        # Between detected Edge5 waves, preserving our own large scout bank is inferior to the
        # hard5-style demolisher counterpoke that establishes an HP lead.  This is intentionally
        # scoped to the armed archetype; the baseline CFR policy retains its verified banking
        # discipline against the wider field.
        if (self._anti_jpaulson_active()
                and self.params.jpaulson.get("allow_counterpokes", True)
                and not (refinement and demo_dominant)):
            self.params.offense["bank_suppress_pokes"] = False
        try:
            raw = enumerate_candidates(board, self.params, self.scored_on,
                                       self.simcfg.stat(1, False).shield_per_unit > 0
                                       or self.simcfg.stat(1, True).shield_per_unit > 0,
                                       enemy_structs, cannon_threshold)
        finally:
            self.params.enumeration["max_candidates"] = old_cap
            self.params.offense["bank_suppress_pokes"] = old_bank_suppress
        # The enumerator's fortress/anchor/empty/reactive atoms ARE the row action space.  Do
        # not inherit a shared fortress here: doing so would make differently labelled rows
        # resolve to the identical plan and would invalidate the matrix game.
        candidates = [Candidate(list(c.defense_ops), list(c.offense_ops), c.label)
                      for c in raw[:max(1, cap - 1)]]
        if dense_demo and int(board.turn) > 2:
            # Generic one-ply interceptor rows are systematically overvalued because surviving
            # mobiles have no MP opportunity cost in the inherited score.  Interceptors remain
            # available through the observed-wave screen and the guarded legacy cannon response;
            # remove only the unconditional every-turn patrol rows.
            no_patrol = [c for c in candidates
                         if not any(op[0] == "deploy" and op[1] == SI
                                    for op in c.offense_ops)]
            if no_patrol:
                candidates = no_patrol
        if (dense_demo and not self._scout_defense_stable(board)
                and self._adaptive_scout_reserve_due(board, profile)):
            # Once a previously observed scout wave is rebuilding, do not spend the bank on a
            # low-value counterpoke.  The actual interceptor screen is still delayed until the
            # cadence/frontier trigger below; this is reservation, not premature deployment.
            passive = [c for c in candidates if not c.offense_ops]
            if passive:
                candidates = passive
        if dense_demo and demo_dominant:
            # Against a demonstrated dense fortress, the generic scout/demo dribbles are exactly
            # the dominated actions this refinement is meant to remove.  Preserve all passive
            # defense choices while banking, then admit only the full, lane-refined cannon rows
            # below.  An adaptive scout screen may still be prefixed later when independently due.
            passive = [c for c in candidates if not c.offense_ops]
            if passive:
                candidates = passive
        if self._damaging_scout_cadence_reserve_due(board, profile):
            # After a recurring scout wave has demonstrably breached, preserve enough MP for the
            # next learned recurrence instead of trusting one-ply offensive value between waves.
            passive = [c for c in candidates if not c.offense_ops]
            if passive:
                candidates = passive
        # Behavioral evidence expands the scored policy instead of replacing it.
        # Large-scout frontier defense is useful across stationary formations.
        screen = self._adaptive_scout_screen_candidate(board, profile)

        if dense_demo:
            # Candidate refinement happens before plan resolution and simulation.  These rows are
            # therefore judged by the same exact matrix as every ordinary macro rather than being
            # applied as an unscored post-selection override.
            if dense_demo and board.my_mp + 1.0e-9 >= cannon_threshold:
                # A single best-looking lane is still a coarse macro.  Refine it into nearby
                # all-main, all-alternate, and split cannons and let the exact matrix distinguish
                # them on the realized board.
                demos = self._dense_demo_candidates(board, enemy_structs)
                candidates[0:0] = demos
        if screen is not None:
            for candidate in candidates:
                candidate.offense_ops = (list(screen.offense_ops)
                                         + list(candidate.offense_ops))
                candidate.label += "+cadence_screen"
            candidates.insert(0, screen)
        demo_screen = self._adaptive_demo_screen_candidate(board)
        if demo_screen is not None:
            for candidate in candidates:
                candidate.offense_ops = (list(demo_screen.offense_ops)
                                         + list(candidate.offense_ops))
                candidate.label += "+continuous_demo_screen"
            candidates.insert(0, demo_screen)

        # The interceptor counter remains an ordinary row rather than an irreversible
        # hard5-style takeover.  It is introduced only after the observable dense-upgrade
        # signature that makes this expensive, specialized macro relevant; otherwise the
        # one-ply evaluator values unused interceptors too highly (resource_weight is tuned
        # to zero in the inherited value function).
        if self._jpaulson_cannon_imminent(board):
            anti = self._anti_jpaulson_candidate(board)
            seen = {(tuple(c.defense_ops), tuple(c.offense_ops)) for c in candidates}
            if (tuple(anti.defense_ops), tuple(anti.offense_ops)) not in seen:
                # Retain the specialist if a future threat set expands beyond the rollout cap.
                candidates.insert(0, anti)
        # A confirmed flood only changes the current, imminent-wave turn.  A
        # latched inter-wave turn is the normal CFR candidate set.
        if self._flood_screen_due:
            self._apply_flood_counter(candidates, board)
        # Range-reducing upgrades are reversible only in theory: once purchased, the lost
        # coverage persists for the game.  Defer that commitment while mobile behavior is
        # unknown, and retain base range when observed EMPs are already one-shot by base damage.
        if self._base_turret_range_preferred(board, profile):
            for candidate in candidates:
                candidate.defense_ops = self._without_turret_upgrades(
                    candidate.defense_ops, board)
        reinforcement = self._breach_reinforcement_ops(board)
        if reinforcement:
            for candidate in candidates:
                candidate.defense_ops = list(reinforcement) + list(candidate.defense_ops)
        if self._reserved_screen_edges:
            for candidate in candidates:
                candidate.defense_ops = self._reserve_mobile_screen_tiles(
                    candidate.defense_ops, board)
        return candidates[:cap]

    @staticmethod
    def _base_turret_range_preferred(board, profile):
        base = board.cfg.stat(DF, False)
        upgraded = board.cfg.stat(DF, True)
        demo_hp = board.cfg.stat(EI, False).health
        return (upgraded.attack_range + 1.0e-9 < base.attack_range
                and base.dmg_mobile + 1.0e-9 >= demo_hp)

    @staticmethod
    def _without_turret_upgrades(ops, board):
        types = {(int(s.x), int(s.y)): int(s.t) for s in board.my_structs}
        kept = []
        for op in ops:
            if op[0] == "build":
                types[(int(op[2]), int(op[3]))] = int(op[1])
            if (op[0] == "upg"
                    and types.get((int(op[2]), int(op[3]))) == DF):
                continue
            kept.append(op)
        return kept

    def _breach_reinforcement_ops(self, board):
        """Prioritize local firepower only after the same endpoint repeatedly leaks."""
        confirmed = []
        for tile, by_type in self._enemy_breach_counts.items():
            total = sum(bounded_count(number, 4096) for number in by_type.values())
            recurrent = len(self._enemy_breach_turns.get(tile, set())) >= 2
            catastrophic = total >= 8
            # FIX2: deep edge-diagonal tiles (y<=9) only ever leak to massed floods that
            # deposit 9-23 breaches in ONE turn; requiring recurrence or 8+ means the
            # reinforcement lands a full wave late (tiger_v1 losses 38/36/32/42).
            deep_flank = int(tile[1]) <= 9 and total >= 2
            if deep_flank or (total >= 3 and int(tile[1]) >= 1 and (recurrent or catastrophic)):
                unit_type = max(by_type, key=lambda t: bounded_count(by_type[t], 4096))
                confirmed.append((total, (int(tile[0]), int(tile[1])), int(unit_type)))
        if not confirmed:
            return []

        # One endpoint at a time keeps the correction cheap and lets a changed path produce fresh
        # evidence before the stationary layout grows again.
        _total, breach, unit_type = max(confirmed, key=lambda item: (item[0], item[1]))
        bx, by = breach
        base = board.cfg.stat(DF, False)
        upgraded = board.cfg.stat(DF, True)
        planned = {(int(op[2]), int(op[3])) for op in fortress_plan() if op[0] == "build"}
        planned_turrets = {(int(op[2]), int(op[3])) for op in fortress_plan()
                           if op[0] == "build" and op[1] == DF}
        planned_walls = {(int(op[2]), int(op[3])) for op in fortress_plan()
                         if op[0] == "build" and op[1] == FF}
        reserved = {(int(x), int(y)) for x, y in self._reserved_screen_edges}

        def legal(x, y):
            return 0 <= y < 14 and 13 - y <= x <= 14 + y

        # Maintain the closest planned core turrets before adding bounded local coverage.
        core = sorted(
            (tile for tile in planned_turrets
             if (tile[0] - bx) ** 2 + (tile[1] - by) ** 2 <= base.attack_range ** 2),
            key=lambda tile: ((tile[0] - bx) ** 2 + (tile[1] - by) ** 2,
                              -tile[1], tile[0]))[:3]

        core_walls = sorted(
            (tile for tile in planned_walls
             if (tile[0] - bx) ** 2 + (tile[1] - by) ** 2 <= base.attack_range ** 2),
            key=lambda tile: ((tile[0] - bx) ** 2 + (tile[1] - by) ** 2,
                              -tile[1], tile[0]))[:4]

        # Add bounded layered depth on previously unused tiles. Its radius is derived
        # solely from the observed endpoint and live attack range, not a fixed lane macro.
        radius = max(1, int(math.ceil(base.attack_range)))
        possibilities = []
        for y in range(max(0, by - radius), min(13, by + 1) + 1):
            for x in range(max(0, bx - radius), min(27, bx + radius) + 1):
                distance2 = (x - bx) ** 2 + (y - by) ** 2
                if ((x, y) != breach and legal(x, y)
                        and distance2 <= base.attack_range ** 2
                        and (x, y) not in planned
                        and (x, y) not in reserved):
                    possibilities.append((distance2, -y, abs(x - 13.5), x, y))
        positions = [(item[3], item[4]) for item in sorted(possibilities)[:5]]
        ops = [("build", DF, x, y) for x, y in core]
        ops += [("build", FF, x, y) for x, y in core_walls]
        ops += [("upg", None, x, y) for x, y in core_walls]
        ops += [("build", DF, x, y) for x, y in positions]

        # Upgrade only when the actual breaching unit survives base damage but not upgraded
        # damage. Exact-config demolishers stay on the longer-ranged base turret.
        if unit_type in (PI, EI, SI):
            hp = board.cfg.stat(unit_type, False).health
            if base.dmg_mobile + 1.0e-9 < hp <= upgraded.dmg_mobile + 1.0e-9:
                turrets = [s for s in board.my_structs if s.t == DF and not s.up]
                turrets.sort(key=lambda s: ((int(s.x) - bx) ** 2 + (int(s.y) - by) ** 2,
                                            -int(s.y), int(s.x)))
                for struct in turrets[:3]:
                    ops.append(("upg", None, int(struct.x), int(struct.y)))
        return ops

    def _reserve_mobile_screen_tiles(self, ops, board):
        """Keep observed-path mobile edges open, removing an existing structure once."""
        reserved = {(int(x), int(y)) for x, y in self._reserved_screen_edges}
        kept = [op for op in ops
                if not (len(op) >= 4 and (int(op[2]), int(op[3])) in reserved)]
        removals = []
        for struct in board.my_structs:
            tile = (int(struct.x), int(struct.y))
            if tile in reserved and not bool(getattr(struct, "rm", False)):
                removals.append(("rm", None, tile[0], tile[1]))
        return removals + kept

    @staticmethod
    def _refined_defense_ops(ops):
        """Guarantee an upgraded flank core before the long fortress build queue.

        Keep the Edge5 build isolated to its observable expert mode. Prefixing that expensive
        specialist fortress onto every row consumes the opening 40 SP and regresses shield-heavy
        opponents before any evidence for Edge5 has been observed.
        """
        prefix = [
            ("build", FF, 0, 13), ("build", FF, 27, 13), ("build", FF, 26, 13),
            ("build", DF, 3, 10), ("upg", None, 3, 10),
            ("build", DF, 4, 10), ("upg", None, 4, 10),
            ("build", DF, 25, 11), ("upg", None, 25, 11),
            ("build", DF, 26, 12), ("upg", None, 26, 12),
        ]
        # Preserve the two legal mobile-defense edges used by the adaptive scout screen.
        screen_edges = {(4, 9), (23, 9)}
        tail = [op for op in ops
                if not (len(op) >= 4 and (op[2], op[3]) in screen_edges)]
        return prefix + tail

    @staticmethod
    def _edge5_defense_ops():
        start_walls = [(27, 13), (26, 13)]
        start_walls += [(x, x - 14) for x in range(17, 25)]
        start_walls += [(16, 3), (15, 3)]
        start_walls += [(x, 17 - x) for x in range(6, 15)]
        start_walls += [(2, 11), (1, 12), (0, 13)]
        start_turrets = [(3, 10), (4, 10), (6, 10), (4, 9), (7, 9),
                         (25, 11), (26, 12)]
        more_turrets = [(5, 8), (6, 7), (7, 6), (25, 12), (7, 9)]
        turrets = [(25, 12)] + start_turrets + [(7, 9)]
        supports = [(x, 16 - x) for x in range(8, 15)] + [(13, 2), (15, 2)]
        walls = [(2, 11), (3, 11), (4, 11), (6, 11),
                 (25, 13), (26, 13), (27, 13), (24, 12), (24, 13)]
        result = [("build", FF, x, y) for x, y in start_walls]
        result += [("build", DF, x, y) for x, y in start_turrets]
        result += [("build", DF, x, y) for x, y in more_turrets]
        for support, turret, wall in zip(supports, turrets, walls):
            result += [("build", EF, support[0], support[1]),
                       ("upg", None, support[0], support[1]),
                       ("build", DF, turret[0], turret[1]),
                       ("upg", None, turret[0], turret[1]),
                       ("build", FF, wall[0], wall[1]),
                       ("upg", None, wall[0], wall[1])]
        result += [("upg", None, x, y) for x, y in more_turrets]
        result += [("upg", None, x, y) for x, y in supports]
        result += [("upg", None, x, y) for x, y in start_walls]
        return result

    @staticmethod
    def _balanced_sector_scout_mode(board, profile):
        scouts = bounded_count(profile.get(PI, 0), 4096)
        non_scouts = (bounded_count(profile.get(EI, 0), 4096)
                      + bounded_count(profile.get(SI, 0), 4096))
        if scouts < 10 or scouts < 2 * max(1, non_scouts):
            return False
        turret_count = sum(1 for struct in board.opp_structs if struct.t == DF)
        if turret_count > 16:
            return False
        sectors = [False, False, False, False]
        for struct in board.opp_structs:
            if struct.t == DF:
                sectors[min(3, max(0, int(struct.x) // 7))] = True
        return all(sectors)

    def _edge5_expert_active(self, board, profile):
        if not self._edge5_expert_mode:
            self._edge5_expert_mode = self._balanced_sector_scout_mode(board, profile)
        return self._edge5_expert_mode

    def _edge5_expert_candidates(self, board):
        defense = self._edge5_defense_ops()
        threshold = 9 + int(self.waves_fired)
        if board.my_mp + 1.0e-9 < threshold:
            return [Candidate(defense, [], "edge5_expert_hold")]
        count = min(mobile_cap(self.params), int(board.my_mp // max(
            1.0e-9, finite_number(board.cfg.stat(PI, False).cost_mp, 1.0,
                                   lower=1.0e-9))))
        return [Candidate(defense, [("deploy", PI, 14, 0, count)],
                          "edge5_expert_cannon")]

    @staticmethod
    def _demo_dominant_history(profile):
        scouts = bounded_count(profile.get(PI, 0), 4096)
        demos = bounded_count(profile.get(EI, 0), 4096)
        return demos >= 6 and demos >= max(1, scouts)

    @staticmethod
    def _dense_demo_mode(board, demo_dominant):
        turrets = sum(1 for s in board.opp_structs if s.t == DF)
        supports = sum(1 for s in board.opp_structs if s.t == EF)
        structures = len(board.opp_structs)
        # Two generic cases benefit from committing demolishers instead of feeding scout pokes:
        # a mobile history dominated by demolisher cannons behind a large fortress, or a visibly
        # shield-heavy turret formation.  No opponent identity or fixed turn is involved.
        return ((demo_dominant and turrets >= 4 and structures >= 14)
                or (supports >= 4 and turrets >= 4))

    def _banked_demo_cannon_history(self, board):
        """Separate sparse saved demolisher cannons from continuous one/two-unit dribbles."""
        turns = []
        waves = []
        for turn in sorted(self._opp_mobile_spawns):
            if int(turn) >= int(board.turn):
                continue
            row = self._opp_mobile_spawns[turn]
            demos = bounded_count(row.get(EI, 0), 4096)
            if demos <= 0:
                continue
            turns.append(int(turn))
            if demos >= 3:
                waves.append(int(turn))
        if len(waves) < 2:
            return False
        observed_horizon = max(1, int(board.turn))
        sparse = len(turns) * 2 <= observed_horizon + 1
        saved = any(b - a >= 3 for a, b in zip(waves, waves[1:]))
        return sparse and saved

    def _dense_demo_candidates(self, board, enemy_structs):
        cost = finite_number(board.cfg.stat(EI, False).cost_mp, 0.0, lower=0.0)
        if cost <= 0.0:
            return []
        count = min(mobile_cap(self.params), int(board.my_mp // cost))
        if count < 3:
            return []
        main, alt = _best_offense_lane(board, enemy_structs)
        variants = [Candidate(
            list(fortress_plan()),
            [("deploy", EI, int(main[0]), int(main[1]), count)],
            "refine_dense_demo_cannon")]
        if tuple(alt) != tuple(main):
            variants.append(Candidate(
                list(fortress_plan()),
                [("deploy", EI, int(alt[0]), int(alt[1]), count)],
                "refine_dense_demo_cannon_alt"))
            left = count // 2
            right = count - left
            variants.append(Candidate(
                list(fortress_plan()),
                [("deploy", EI, int(main[0]), int(main[1]), left),
                 ("deploy", EI, int(alt[0]), int(alt[1]), right)],
                "refine_dense_demo_cannon_split"))
        return variants

    def _dense_demo_candidate(self, board, enemy_structs):
        """Compatibility helper for focused tests and downstream strategy experiments."""
        variants = self._dense_demo_candidates(board, enemy_structs)
        return variants[0] if variants else None

    def _adaptive_demo_screen_candidate(self, board):
        observed = []
        for turn in sorted(self._opp_mobile_spawns):
            if int(turn) >= int(board.turn):
                continue
            row = self._opp_mobile_spawns[turn]
            demos = bounded_count(row.get(EI, 0), 4096)
            others = (bounded_count(row.get(PI, 0), 4096)
                      + bounded_count(row.get(SI, 0), 4096))
            if demos >= 1 and demos >= max(1, others):
                observed.append((int(turn), demos))
        if len(observed) < 2:
            return None
        if observed[-2][0] != int(board.turn) - 2 or observed[-1][0] != int(board.turn) - 1:
            return None

        si_cost = finite_number(board.cfg.stat(SI, False).cost_mp, 0.0, lower=0.0)
        si_damage = finite_number(board.cfg.stat(SI, False).dmg_mobile, 0.0, lower=0.0)
        demo_cost = finite_number(board.cfg.stat(EI, False).cost_mp, 0.0, lower=0.0)
        demo_hp = finite_number(board.cfg.stat(EI, False).health, 0.0, lower=0.0)
        if min(si_cost, si_damage, demo_cost, demo_hp) <= 0.0:
            return None
        expected = max(observed[-1][1], int(board.opp_mp // demo_cost))
        hits_per_demo = max(1, int(math.ceil(demo_hp / si_damage)))
        wanted = expected * hits_per_demo
        affordable = min(mobile_cap(self.params), int(board.my_mp // si_cost))
        count = min(affordable, wanted)
        if count < 1:
            return None

        tiles = screen_tiles((13, 27))
        offense = []
        for index, (x, y) in enumerate(tiles):
            number = count // len(tiles) + (1 if index < count % len(tiles) else 0)
            if number > 0:
                offense.append(("deploy", SI, x, y, number))
        if not offense:
            return None
        return Candidate(list(fortress_plan()), offense,
                         "observed_continuous_demo_screen")


    def _damaging_scout_breach_count(self):
        return sum(
            bounded_count(by_type.get(PI, 0), 4096)
            for tile, by_type in self._enemy_breach_counts.items()
            if (int(tile[1]) >= 4
                and (len(self._enemy_breach_turns.get(tile, set())) >= 2
                     or sum(by_type.values()) >= 8))
        )

    def _path_coverage_scout_screen_ops(self, board, count):
        """Spread screens across route phases that overlap the last observed scout path."""
        if self._damaging_scout_breach_count() < 3:
            return None
        observed = None
        for turn in sorted(self._opp_scout_path_tiles, reverse=True):
            if int(turn) < int(board.turn) and self._opp_scout_path_tiles[turn]:
                observed = set(self._opp_scout_path_tiles[turn])
                break
        if not observed:
            return None
        defense = self._without_turret_upgrades(
            list(self._breach_reinforcement_ops(board)) + list(fortress_plan()), board)
        walls = {(int(s.x), int(s.y)) for s in board.my_structs + board.opp_structs}
        walls.update((int(op[2]), int(op[3])) for op in defense if op[0] == "build")
        range2 = board.cfg.stat(SI, False).attack_range ** 2
        ranked = []
        for spawn in sorted(MY_EDGE):
            if spawn in walls:
                continue
            path = lanes.scout_path(walls, spawn)
            near = sum(1 for point in path
                       if min((point[0] - other[0]) ** 2 + (point[1] - other[1]) ** 2
                              for other in observed) <= range2)
            exact = len(set(path) & observed)
            ranked.append((-near, -exact, len(path), int(spawn[0]), int(spawn[1])))
        if not ranked:
            return None
        n_routes = min(6, int(count), len(ranked))
        routes = sorted(ranked)[:n_routes]
        offense = []
        for index, row in enumerate(routes):
            number = count // n_routes + (1 if index < count % n_routes else 0)
            if number > 0:
                offense.append(("deploy", SI, row[3], row[4], number))
        return offense if sum(op[4] for op in offense) == count else None

    def _optimized_scout_screen_ops(self, board, count, expected):
        """Use exact live-config rollouts to place screens after demonstrated damage."""
        if self._damaging_scout_breach_count() < 3:
            return None
        by_lane = None
        for turn in sorted(self._opp_scout_spawns, reverse=True):
            row = {tile: bounded_count(number, 4096)
                   for tile, number in self._opp_scout_spawns[turn].items()
                   if bounded_count(number, 4096) > 0}
            if row:
                by_lane = row
                break
        if not by_lane:
            return None
        lane_items = sorted(by_lane.items(), key=lambda item: (-item[1], item[0]))
        observed_total = sum(number for _tile, number in lane_items)
        if observed_total <= 0:
            return None

        def allocate(total):
            left = max(0, int(total))
            result = []
            for index, (tile, number) in enumerate(lane_items):
                if index == len(lane_items) - 1:
                    share = left
                else:
                    share = min(left, int(round(total * number / float(observed_total))))
                result.append((tile, share))
                left -= share
            return result

        screen_alloc = allocate(count)
        enemy_alloc = dict(allocate(expected))
        reinforcement = self._breach_reinforcement_ops(board)
        defense = self._without_turret_upgrades(
            list(reinforcement) + list(fortress_plan()), board)
        scout_hp = board.cfg.full_hp(PI, False)
        scout_cost = finite_number(board.cfg.stat(PI, False).cost_mp, 0.0, lower=0.0)
        chosen = {}
        for enemy_tile, screen_n in screen_alloc:
            enemy_n = bounded_count(enemy_alloc.get(enemy_tile, 0), 4096)
            if screen_n <= 0 or enemy_n <= 0:
                continue
            enemy_mobiles = [
                MSpec(int(enemy_tile[0]), int(enemy_tile[1]), PI, scout_hp, 2,
                      200000 + index)
                for index in range(enemy_n)
            ]
            best = None
            for tile in sorted(MY_EDGE):
                prep = resolve_my_plan(
                    board, defense, [("deploy", SI, int(tile[0]), int(tile[1]), screen_n)])
                if prep.n_mobiles != screen_n:
                    continue
                state = build_state(
                    board.turn, prep, board.my_hp, board.opp_hp, board.opp_structs,
                    enemy_mobiles, board.opp_sp,
                    max(0.0, board.opp_mp - enemy_n * scout_cost))
                _post, summary, _meta = simulate_action_phase_rs(
                    state, board.cfg, max_frames=200, safe=True)
                score = (finite_number(summary.get("p1_hp_delta", 1.0e9), 1.0e9),
                         bounded_count(summary.get("p2_breaches", 4096), 4096),
                         -finite_number(summary.get("p2_hp_delta", 0.0), 0.0),
                         int(tile[0]), int(tile[1]))
                if best is None or score < best[0]:
                    best = (score, (int(tile[0]), int(tile[1])))
            if best is None:
                return None
            chosen[best[1]] = chosen.get(best[1], 0) + screen_n
        if sum(chosen.values()) != count:
            return None
        return [("deploy", SI, x, y, number)
                for (x, y), number in sorted(chosen.items()) if number > 0]

    def _adaptive_scout_screen_candidate(self, board, profile):
        scouts = bounded_count(profile.get(PI, 0), 4096)
        non_scouts = (bounded_count(profile.get(EI, 0), 4096)
                      + bounded_count(profile.get(SI, 0), 4096))
        income = finite_number(self.simcfg.mp_income(board.turn), 0.0, lower=0.0)
        if scouts < 8 or scouts < 2 * max(1, non_scouts):
            return None
        # Do not burn interceptors on every turn of a long bank.  Once a genuinely large scout
        # wave has been observed, its launch size is an opponent-specific *behavioral* firing
        # frontier.  Screen only when the live bank has rebuilt to that frontier.
        # Eight scouts is already a material early rush in the live economy (while five-scout
        # dribbles remain below the gate).  Scaling by income keeps the same distinction later.
        large_floor = max(8, int(round(1.5 * income)))
        waves = []
        cadence_waves = []
        for turn in sorted(self._opp_mobile_spawns):
            if turn >= int(board.turn):
                continue
            row = self._opp_mobile_spawns[turn]
            n_scout = bounded_count(row.get(PI, 0), 4096)
            n_other = bounded_count(row.get(EI, 0), 4096) + bounded_count(row.get(SI, 0), 4096)
            if n_scout >= 8 and n_scout >= 2 * max(1, n_other):
                cadence_waves.append((int(turn), n_scout))
            if n_scout >= large_floor and n_scout >= 2 * max(1, n_other):
                waves.append((int(turn), n_scout))
        if len(waves) < 2:
            return None
        _last_large_turn, last_size = waves[-1]
        # Requiring the full previous launch size avoids firing a disposable screen one turn
        # early while the enemy bank is merely approaching its frontier.
        firing_frontier = max(8.0, float(last_size))
        frontier_key = (_last_large_turn, last_size)
        if frontier_key != self._adaptive_frontier_key:
            self._adaptive_frontier_key = frontier_key
            self._adaptive_frontier_crosses = 0
        if board.opp_mp + 1.0e-9 >= firing_frontier:
            self._adaptive_frontier_crosses += 1
        else:
            self._adaptive_frontier_crosses = 0
        # With two waves, the rebuilt bank is the best available recurrence signal.
        frontier_due = len(waves) == 2 and self._adaptive_frontier_crosses == 1
        # After at least three large waves, a short, stable launch cadence is itself evidence.
        # This catches opponents that deliberately vary wave size below the previous frontier.
        fast_cadence = False
        if len(cadence_waves) >= 2:
            intervals = [cadence_waves[i][0] - cadence_waves[i - 1][0]
                         for i in range(1, len(cadence_waves))]
            expected_interval = intervals[-1]
            expected_interval = max(2, expected_interval)
            last_turn = cadence_waves[-1][0]
            fast_cadence = (
                expected_interval <= 8
                and int(board.turn) - last_turn == expected_interval
                and board.opp_mp + 1.0e-9 >= max(8.0, 0.85 * last_size))
        if not (frontier_due or fast_cadence):
            return None
        cost = finite_number(board.cfg.stat(SI, False).cost_mp, 0.0, lower=0.0)
        if cost <= 0.0:
            return None
        affordable = min(mobile_cap(self.params), int(board.my_mp // cost))
        expected = int(board.opp_mp // max(
            1.0e-9, finite_number(board.cfg.stat(PI, False).cost_mp, 1.0, lower=1.0e-9)))
        wanted = expected
        if self._scout_defense_stable(board):
            wanted = max(4, int(round(0.65 * expected)))
        count = min(affordable, max(4, wanted))
        if count < 2:
            return None
        offense = self._path_coverage_scout_screen_ops(board, count)
        if offense is None:
            offense = self._optimized_scout_screen_ops(board, count, expected)
        if offense is None:
            tiles = self._observed_scout_screen_tiles()
            offense = []
            for index, (x, y) in enumerate(tiles):
                number = count // len(tiles) + (1 if index < count % len(tiles) else 0)
                if number > 0:
                    offense.append(("deploy", SI, x, y, number))
        if not offense:
            return None
        return Candidate(list(fortress_plan()), offense, "refine_banked_scout_screen")

    def _observed_scout_screen_edge(self):
        for turn in sorted(self._opp_scout_spawns, reverse=True):
            by_lane = self._opp_scout_spawns.get(turn, {})
            total = sum(bounded_count(n, 4096) for n in by_lane.values())
            if total <= 0:
                continue
            mean_x = sum(int(tile[0]) * bounded_count(n, 4096)
                         for tile, n in by_lane.items()) / float(total)
            return (23, 9) if mean_x < 14.0 else (4, 9)
        return (23, 9)

    def _observed_scout_screen_tiles(self):
        for turn in sorted(self._opp_scout_spawns, reverse=True):
            by_lane = self._opp_scout_spawns.get(turn, {})
            total = sum(bounded_count(n, 4096) for n in by_lane.values())
            if total <= 0:
                continue
            # A 180-degree mirror of the observed enemy spawn follows the same path in our
            # coordinate frame. Use it directly when the normal fortress leaves every mirrored
            # edge open; otherwise retain the broad legal center screen for split paths.
            mirrors = []
            for tile, number in sorted(by_lane.items()):
                if bounded_count(number, 4096) > 0:
                    mirror = (27 - int(tile[0]), 27 - int(tile[1]))
                    if mirror not in mirrors:
                        mirrors.append(mirror)
            fortress_tiles = {(int(op[2]), int(op[3])) for op in fortress_plan()
                              if op[0] == "build"}
            if mirrors and not any(tile in fortress_tiles for tile in mirrors):
                return mirrors
            mean_x = sum(int(tile[0]) * bounded_count(n, 4096)
                         for tile, n in by_lane.items()) / float(total)
            return screen_tiles((mean_x, 27))
        return screen_tiles((13, 27))


    def _adaptive_scout_reserve_due(self, board, profile):
        scouts = bounded_count(profile.get(PI, 0), 4096)
        non_scouts = (bounded_count(profile.get(EI, 0), 4096)
                      + bounded_count(profile.get(SI, 0), 4096))
        if scouts < 8 or scouts < 2 * max(1, non_scouts):
            return False
        prior = []
        for turn in sorted(self._opp_mobile_spawns):
            if turn >= int(board.turn):
                continue
            row = self._opp_mobile_spawns[turn]
            n_scout = bounded_count(row.get(PI, 0), 4096)
            n_other = (bounded_count(row.get(EI, 0), 4096)
                       + bounded_count(row.get(SI, 0), 4096))
            if n_scout >= 8 and n_scout >= 2 * max(1, n_other):
                prior.append(n_scout)
        if not prior:
            return False
        return board.opp_mp + 1.0e-9 >= max(6.0, 0.7 * prior[-1])

    def _damaging_scout_cadence_reserve_due(self, board, profile):
        scouts = bounded_count(profile.get(PI, 0), 4096)
        non_scouts = (bounded_count(profile.get(EI, 0), 4096)
                      + bounded_count(profile.get(SI, 0), 4096))
        breached = sum(bounded_count(by_type.get(PI, 0), 4096)
                       for tile, by_type in self._enemy_breach_counts.items()
                       if (int(tile[1]) >= 4
                           and (len(self._enemy_breach_turns.get(tile, set())) >= 2
                                or sum(by_type.values()) >= 8)))
        if scouts < 8 or scouts < 2 * max(1, non_scouts) or breached < 3:
            return False
        waves = []
        for turn, row in sorted(self._opp_mobile_spawns.items()):
            if int(turn) >= int(board.turn):
                continue
            n_scout = bounded_count(row.get(PI, 0), 4096)
            n_other = (bounded_count(row.get(EI, 0), 4096)
                       + bounded_count(row.get(SI, 0), 4096))
            if n_scout >= 8 and n_scout >= 2 * max(1, n_other):
                waves.append(int(turn))
        if len(waves) < 2:
            return False
        interval = waves[-1] - waves[-2]
        return 2 <= interval <= 8 and waves[-1] < int(board.turn) < waves[-1] + interval

    def _scout_defense_stable(self, board):
        wave_sizes = []
        for turn, row in self._opp_mobile_spawns.items():
            if turn >= int(board.turn):
                continue
            n_scout = bounded_count(row.get(PI, 0), 4096)
            n_other = (bounded_count(row.get(EI, 0), 4096)
                       + bounded_count(row.get(SI, 0), 4096))
            if n_scout >= 8 and n_scout >= 2 * max(1, n_other):
                wave_sizes.append(n_scout)
        recent = wave_sizes[-3:]
        non_escalating = (len(recent) >= 3
                          and recent[-1] <= max(recent[:-1]))
        return (len(wave_sizes) >= 6 and non_escalating
                and int(board.turn) - int(self._last_enemy_breach_turn) >= 6)

    # ---- sparse scout-bank flood counter ---------------------------------
    def _observed_flood_waves(self, board, estimate):
        """Count recent action-frame scout waves above a live-income-sized threshold."""
        f = self.params.flood
        minimum = max(1, bounded_count(estimate.get("min_wave", 0), 4096))
        lookback = _bounded_int(f.get("mode_latch_turns", 6), 6, 1, 64)
        recent = 0
        for turn, by_lane in self._opp_scout_spawns.items():
            if (int(board.turn) - lookback <= turn < int(board.turn)
                    and sum(by_lane.values()) >= minimum):
                recent += 1
        return recent

    def _observed_mobile_history(self, board):
        """Aggregate bounded enemy mobile spawn telemetry for the pure-flood gate."""
        f = self.params.flood
        lookback = _bounded_int(f.get("detect_mobile_history_turns", 64), 64, 1, 64)
        counts = {PI: 0, EI: 0, SI: 0}
        for turn, by_type in self._opp_mobile_spawns.items():
            if int(board.turn) - lookback <= turn < int(board.turn):
                for unit in counts:
                    counts[unit] += bounded_count(by_type.get(unit, 0), 4096)
        return counts

    def _update_flood_detection(self, board):
        """Latch only the pure scout-flood signature, never a generic bank."""
        f = self.params.flood
        self._flood_screen_due = False
        self._flood_estimate = None
        if not f.get("enable", True):
            self.scout_flood_mode = False
            return
        cap = mobile_cap(self.params)
        estimate = wave_estimate(board, self.simcfg, f, cap)
        investment = cumulative_structure_investment(board, f)
        quiet_build = investment["sparse"]
        observed_waves = self._observed_flood_waves(board, estimate)
        mobile_history = scout_dominant_mobile_history(
            self._observed_mobile_history(board), estimate.get("min_wave", 0), f)
        imminent = confirmed_signature(estimate, quiet_build,
                                       mobile_history["scout_dominant"], observed_waves, f)
        if imminent:
            self._flood_lane, self._flood_path = least_damage_enemy_lane(board)
            self._flood_estimate = estimate
            self._flood_screen_due = True
            latch = _bounded_int(f.get("mode_latch_turns", 6), 6, 1, 64)
            self._flood_mode_until = max(self._flood_mode_until, int(board.turn) + latch)
            gamelib.debug_write(
                f"[cfr2] scout-flood t={board.turn} mp={estimate['opp_mp']:.1f} "
                f"wave={estimate['expected_scouts']} prior={observed_waves} "
                f"struct={investment['count']}/{investment['count_limit']} "
                f"sp={investment['spent']:.1f}/{investment['value_limit']:.1f} "
                f"mob={mobile_history['scouts']}/{mobile_history['total']} "
                f"lane={self._flood_lane}")
        self.scout_flood_mode = int(board.turn) <= self._flood_mode_until

    def _flood_mode_active(self, board):
        return bool(self.scout_flood_mode and int(board.turn) <= self._flood_mode_until)

    def _apply_flood_counter(self, candidates, board):
        """Add the mandatory screen to every normal row for an imminent wave."""
        if not candidates:
            return
        if not self._flood_screen_due or not self._flood_estimate:
            return

        f = self.params.flood
        count = interceptor_screen_count(board, self._flood_estimate["expected_scouts"], f,
                                         mobile_cap(self.params))
        # Preserve the verified two-edge legacy counter for sparse flood mode.  The concentrated
        # one-lane screen belongs to the separate Edge5 expert and must not silently alter every
        # baseline flood matchup merely because the experimental portfolio is enabled.
        tiles = screen_tiles(self._flood_lane)
        screen = []
        for index, tile in enumerate(tiles):
            number = count // len(tiles) + (1 if index < count % len(tiles) else 0)
            if number > 0:
                screen.append(("deploy", SI, int(tile[0]), int(tile[1]), number))
        reinforcement = lane_defense_ops(board, self._flood_path, f)
        for candidate in candidates:
            # Upgrade-only reinforcement has no pathing footprint.  Preserve
            # every normal offense operation; the resolver only diverts MP to
            # the prefix needed for this exact imminent wave.
            candidate.defense_ops = list(reinforcement) + list(candidate.defense_ops)
            candidate.offense_ops = list(screen) + list(candidate.offense_ops)
            candidate.label = "flood-screen+" + candidate.label

    def _anti_jpaulson_active(self):
        if self.cfr.get("anti_jpaulson_always", False):
            return True
        return self.jpaulson_mode or self.jpaulson_armed

    def _update_jpaulson_detection(self, board):
        """Port hard5's actual config-relative ``up >= 11 && dumps >= 3`` latch.

        The deployed source also requires six turrets and only detects in the opening.  Unlike
        hard5, the latch only admits/biases actions in the matrix game; it never bypasses CFR+.
        """
        j = self.params.jpaulson
        if not j.get("enable", True):
            return
        if self._opp_mp_prev is not None:
            previous_mp = self._opp_mp_prev
            projected = self.simcfg.project_mp(previous_mp, max(0, board.turn - 1), 1)
            income = max(1.0e-9, finite_number(self.simcfg.mp_income(board.turn), 0.0,
                                                lower=0.0))
            spent = max(0.0, projected - finite_number(board.opp_mp, 0.0, lower=0.0))
            dump_fraction = finite_number(j.get("detect_dump_projected_frac", 0.35), 0.35,
                                          lower=0.0, upper=1.0)
            bank_multiple = finite_number(j.get("detect_dump_min_income_mult", 2.0), 2.0,
                                          lower=0.0)
            if projected >= bank_multiple * income and spent >= dump_fraction * max(projected, income):
                self._opp_dumps += 1
                # Edge5 raises its firing gate by one MP after each full scout dump.  We retain
                # the observed pre-dump bank (rather than an absolute turn number) so the threat
                # column only appears at the next plausible firing threshold.
                growth = finite_number(j.get("threat_wave_growth", 1.0), 1.0, lower=0.0)
                self._jp_next_cannon_mp = previous_mp + growth
        self._opp_mp_prev = finite_number(board.opp_mp, 0.0, lower=0.0)

        if self.jpaulson_mode or board.turn > _bounded_int(
                j.get("detect_max_turn", 21), 21, 0, 200):
            return
        upgraded = sum(1 for s in board.opp_structs if getattr(s, "up", False))
        turrets = sum(1 for s in board.opp_structs if s.t == DF)
        dense = (upgraded >= _bounded_int(j.get("detect_min_upgraded", 11), 11, 1, 128)
                 and turrets >= _bounded_int(j.get("detect_min_turrets", 6), 6, 1, 128))
        cannon = self._opp_dumps >= _bounded_int(j.get("detect_min_dumps", 3), 3, 1, 64)
        # Edge5's critical bank occurs one turn earlier than the strict source latch: at that
        # frontier it has eight upgrades, two observed dumps, and a large live MP bank.  Keep
        # hard5's strict latch below, but pre-arm only the *matrix* response at this guarded
        # frontier.  Eight remains above SPF51's observed roughly-seven upgrades.
        prearm_dense = (upgraded >= _bounded_int(
            j.get("prearm_min_upgraded", j.get("detect_min_upgraded", 11)), 11, 1, 128)
                         and turrets >= _bounded_int(j.get("detect_min_turrets", 6), 6, 1, 128))
        prearm_cannon = self._opp_dumps >= _bounded_int(
            j.get("prearm_min_dumps", j.get("detect_min_dumps", 3)), 3, 1, 64)
        if prearm_dense and prearm_cannon and not self.jpaulson_armed:
            self.jpaulson_armed = True
            gamelib.debug_write(f"[cfr2] jpaulson pre-arm t={board.turn} up={upgraded} "
                                f"tur={turrets} dumps={self._opp_dumps}")
        if dense and cannon:
            self.jpaulson_mode = True
            gamelib.debug_write(f"[cfr2] jpaulson latch t={board.turn} up={upgraded} "
                                f"tur={turrets} dumps={self._opp_dumps}")

    def _jpaulson_cannon_imminent(self, board):
        if not self._anti_jpaulson_active():
            return False
        if (getattr(self, "refinement_enabled", False)
                and self._demo_dominant_history(self._observed_mobile_history(board))):
            # The legacy latch inferred a scout cannon from MP sawteeth alone.  Against an
            # observed demolisher cannon that synthetic scout column selects wasted interceptors;
            # the generic demo threat column already models the actual mobile mix.
            return False
        threshold = self._jp_next_cannon_mp
        if threshold is None:
            return False
        fraction = finite_number(self.params.jpaulson.get("threat_imminent_fraction", 1.0), 1.0,
                                 lower=0.1, upper=1.0)
        return finite_number(board.opp_mp, 0.0, lower=0.0) + 1.0e-9 >= threshold * fraction

    def _anti_jpaulson_candidate(self, board):
        j = self.params.jpaulson
        cap = mobile_cap(self.params)
        # Shipped hard5 params keep the demolisher branch disabled, but preserve its MP reservation
        # semantics so a changed config cannot make the interceptor count unaffordable.
        demo_tiles = [tuple(t) for t in j.get("demo_tiles", [])
                      if isinstance(t, (list, tuple)) and len(t) >= 2]
        demo_every = _bounded_int(j.get("demo_every", 3), 3, 1, 128)
        demo_due = bool(j.get("demo_enable", False)) and board.turn % demo_every == 0
        demo_cost = finite_number(board.cfg.stat(EI, False).cost_mp, 0.0, lower=0.0)
        demo_count = 0
        if demo_due and demo_tiles and demo_cost > 0.0:
            available = finite_number(board.my_mp, 0.0, lower=0.0)
            min_surplus = finite_number(j.get("demo_min_surplus_mp", 9.0), 9.0, lower=0.0)
            wanted = _bounded_int(j.get("demo_count", 4), 4, 0, cap)
            if available >= min_surplus:
                demo_count = min(wanted, int(available // demo_cost))
        # config-relative: weaker-damage interceptors (cfg) need MORE units to clear the same wave
        # than the reference damage the base/per_mp/max were tuned at (never hardcode stats).
        _si_ratio = (finite_number(j.get("intercept_dmg_ref", 20.0), 20.0, lower=1.0)
                     / max(1e-6, finite_number(board.cfg.stat(SI, False).dmg_mobile, 20.0, lower=1e-6)))
        target = (_bounded_int(j.get("intercept_base", 6), 6, 0, cap)
                  + finite_number(j.get("intercept_per_mp", 0.5), 0.5, lower=0.0)
                  * finite_number(board.opp_mp, 0.0, lower=0.0)) * _si_ratio
        count = min(int(round(target)), int(_bounded_int(j.get("intercept_max", 20), 20, 0, cap) * _si_ratio))
        interceptor_cost = finite_number(board.cfg.stat(SI, False).cost_mp, 0.0, lower=0.0)
        if interceptor_cost > 0.0:
            count = min(count, int(max(0.0, board.my_mp - demo_count * demo_cost)
                                   // interceptor_cost))
        tiles = [tuple(t) for t in j.get("intercept_tiles", [[13, 0], [14, 0]])
                 if isinstance(t, (list, tuple)) and len(t) >= 2]
        if not tiles:
            tiles = [(13, 0), (14, 0)]
        offense = []
        for index, tile in enumerate(tiles):
            n = count // len(tiles) + (1 if index < count % len(tiles) else 0)
            if n > 0:
                offense.append(("deploy", SI, int(tile[0]), int(tile[1]), n))
        for index in range(demo_count):
            tile = demo_tiles[index % len(demo_tiles)]
            offense.append(("deploy", EI, int(tile[0]), int(tile[1]), 1))
        defense = list(fortress_plan())
        for tile in j.get("channel_turrets", []):
            if isinstance(tile, (list, tuple)) and len(tile) >= 2:
                defense.append(("build", DF, int(tile[0]), int(tile[1])))
                defense.append(("upg", None, int(tile[0]), int(tile[1])))
        defense.extend(self._hard5_leftover_defense(board))
        return Candidate(defense, offense, "anti_jpaulson_interceptor")

    def _hard5_leftover_defense(self, board):
        """Encode hard5's post-fortress SP priority as a simulatable macro tail."""
        core = [(3, 10), (4, 10), (6, 10), (4, 9), (7, 9), (5, 8), (6, 7), (7, 6),
                (25, 11), (26, 12), (25, 12), (11, 4), (16, 4), (13, 6), (14, 6),
                (18, 6), (20, 7), (21, 9), (19, 8), (22, 10)]
        left_turrets = sum(1 for s in board.my_structs if s.t == DF and s.x < 14)
        right_turrets = sum(1 for s in board.my_structs if s.t == DF and s.x >= 14)
        weak_left = left_turrets <= right_turrets
        if self.scored_on:
            left_breaches = sum(1 for x, _y in self.scored_on if x < 14)
            right_breaches = len(self.scored_on) - left_breaches
            if left_breaches != right_breaches:
                weak_left = left_breaches > right_breaches
        extra = [(5, 9), (8, 7), (3, 12)] if weak_left else [(22, 9), (19, 7), (24, 11)]
        ops = []
        for x, y in core + extra:
            ops.append(("build", DF, x, y))
            ops.append(("upg", None, x, y))
        builds = [op for op in fortress_plan() if op[0] == "build"]
        # Match hard5's order: turrets, then walls, then a full upgrade sweep.  Existing supports
        # are upgraded by the final sweep but no extra support build is introduced here.
        for _kind, unit, x, y in builds:
            if unit == DF:
                ops.append(("build", DF, x, y))
        for _kind, unit, x, y in builds:
            if unit == FF:
                ops.append(("build", FF, x, y))
        for _kind, _unit, x, y in builds:
            ops.append(("upg", None, x, y))
        return ops

    def _columns(self, board):
        samples = sample_opponents(board, self.params,
                                   include_jpaulson=self._jpaulson_cannon_imminent(board))
        requested = self.cfr.get("threat_columns", [])
        if not isinstance(requested, list) or not requested or "all" in requested:
            kept = samples
        else:
            requested = [str(token).lower() for token in requested]
            kept = [sample for sample in samples
                    if any(token in sample.label.lower() for token in requested)] or samples[:1]
        n_columns = _bounded_int(self.cfr.get("n_threat_columns", len(kept)),
                                 len(kept), 1, 24)
        return kept[:n_columns]

    def _fit_matrix_budget(self, preps, candidates, safe_idx, n_cols):
        limit = _bounded_int(self.cfr.get("max_matrix_rollouts", 168), 168, 1, 512)
        if n_cols <= 0 or len(preps) * n_cols <= limit:
            return preps, candidates
        keep = max(1, limit // n_cols)
        indices = list(range(min(keep, len(preps))))
        if safe_idx not in indices:
            indices[-1] = safe_idx
            indices.sort()
        return [preps[i] for i in indices], [candidates[i] for i in indices]

    def _payoff_matrix(self, preps, columns, enemy_structs, enemy_sp, board, should_stop):
        matrix = []
        for prep in preps:
            row = []
            for column in columns:
                if should_stop():
                    return matrix, False
                state = build_state(board.turn, prep, board.my_hp, board.opp_hp, enemy_structs,
                                    column.mobiles, enemy_sp, column.mp_left)
                post, summary, _meta = simulate_action_phase_rs(
                    state, self.simcfg, max_frames=200, safe=True)
                row.append(self.valuefn.score(post, summary, prep.n_mobiles))
            matrix.append(row)
        return matrix, bool(matrix and all(len(row) == len(columns) for row in matrix))

    # ---- last-resort legal move ------------------------------------------
    def safe_fallback(self, game_state):
        try:
            game_state.attempt_spawn(self.sh_turret, [[3, 12], [24, 12], [13, 11], [14, 11]])
            game_state.attempt_spawn(self.sh_wall, [[0, 13], [27, 13], [13, 12], [14, 12]])
            game_state.attempt_upgrade([[3, 12], [24, 12]])
            game_state.attempt_spawn(self.sh_scout, [14, 0], 1)
        except Exception:
            pass

    def on_action_frame(self, turn_string):
        try:
            state = json.loads(turn_string)
            events = state.get("events", {})
            turn_info = state.get("turnInfo", [])
            turn = _bounded_int(turn_info[1] if len(turn_info) >= 2 else -1, -1, -1, 10000)
            breach_ids = self._enemy_breach_ids.setdefault(turn, set())
            for breach in events.get("breach", []):
                if len(breach) < 5:
                    continue
                try:
                    loc = (int(breach[0][0]), int(breach[0][1]))
                    unit_type = int(breach[2])
                    owner = int(breach[4])
                    uid = str(breach[3])
                except (TypeError, ValueError, IndexError):
                    continue
                if owner != 2 or unit_type not in (PI, EI, SI) or uid in breach_ids:
                    continue
                breach_ids.add(uid)
                self._last_enemy_breach_turn = max(
                    int(getattr(self, "_last_enemy_breach_turn", -10000)), turn)
                by_type = self._enemy_breach_counts.setdefault(loc, {})
                by_type[unit_type] = bounded_count(by_type.get(unit_type, 0) + 1, 4096)
                self._enemy_breach_turns.setdefault(loc, set()).add(int(turn))
                if loc not in self.scored_on:
                    self.scored_on.append(loc)
                    self.scored_on = self.scored_on[-12:]
            if turn >= 0:
                path_tiles = self._opp_scout_path_tiles.setdefault(turn, set())
                for move in events.get("move", []):
                    if len(move) < 6:
                        continue
                    try:
                        if int(move[3]) != PI or int(move[5]) != 2:
                            continue
                        start = (int(move[0][0]), int(move[0][1]))
                        finish = (int(move[1][0]), int(move[1][1]))
                    except (TypeError, ValueError, IndexError):
                        continue
                    path_tiles.add(start)
                    path_tiles.add(finish)
                scout_counts = self._opp_scout_spawns.setdefault(turn, {})
                demo_counts = self._opp_demo_spawns.setdefault(turn, {})
                mobile_counts = self._opp_mobile_spawns.setdefault(turn, {PI: 0, EI: 0, SI: 0})
                seen_ids = self._opp_mobile_spawn_ids.setdefault(turn, set())
                for spawn in events.get("spawn", []):
                    if len(spawn) < 4:
                        continue
                    loc, unit_type, _uid, owner = spawn[:4]
                    try:
                        unit_type = int(unit_type)
                        if int(owner) != 2 or unit_type not in (PI, EI, SI):
                            continue
                        tile = (int(loc[0]), int(loc[1]))
                    except (TypeError, ValueError, IndexError):
                        continue
                    uid = str(_uid)
                    if uid in seen_ids:
                        continue
                    seen_ids.add(uid)
                    mobile_counts[unit_type] = mobile_counts.get(unit_type, 0) + 1
                    if unit_type == PI:
                        scout_counts[tile] = scout_counts.get(tile, 0) + 1
                    elif unit_type == EI:
                        demo_counts[tile] = demo_counts.get(tile, 0) + 1
                # The detector only needs a small rolling window.  Bounded telemetry is part of
                # the deadline guarantee even if a malformed engine repeats action frames.
                for old_turn in sorted(self._opp_mobile_spawns)[:-64]:
                    self._opp_scout_spawns.pop(old_turn, None)
                    self._opp_demo_spawns.pop(old_turn, None)
                    self._opp_mobile_spawns.pop(old_turn, None)
                    self._opp_mobile_spawn_ids.pop(old_turn, None)
                    self._opp_scout_path_tiles.pop(old_turn, None)
                    self._enemy_breach_ids.pop(old_turn, None)
        except Exception:
            pass


if __name__ == "__main__":
    AlgoStrategy().start()
