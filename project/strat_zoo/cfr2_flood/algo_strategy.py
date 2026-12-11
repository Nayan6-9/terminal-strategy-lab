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
from itertools import combinations
from pathlib import Path

import gamelib

from oracle.adapter import (DF, EF, EI, FF, PI, SI, MSpec, MY_EDGE, in_bounds,
                            SCOUT_SEAL_CRACK_MIN, apply_ops_live,
                            attack_path_length, build_state, read_board, resolve_my_plan)
from oracle import lanes
from oracle.cfr import choose_policy_action, solve_cfr_plus
from oracle.enumerator import (Candidate, _best_offense_lane, enumerate_candidates,
                               fortress_plan, fortress_tiles, set_fortress_mode,
                               sp_overflow_plan)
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
        self._opp_demo_path_tiles = {}
        self._reserved_screen_edges = set()
        self._reserved_attack_corridor = set()
        self._enemy_breach_counts = {}
        self._enemy_breach_turns = {}
        self._reinforcement_armed_tiles = set()
        self._enemy_breach_by_turn = {}
        self._enemy_breach_ids = {}
        self._our_si_spawns = {}
        self._our_mobile_spawns = {}
        self._our_mobile_spawn_ids = {}
        self._our_demo_spawn_tiles = {}
        self._our_scout_spawn_tiles = {}
        self._our_mobile_deaths = {}
        self._our_mobile_death_ids = {}
        self._our_breach_by_turn = {}
        self._our_breach_ids = {}
        self._our_self_destructs = {}
        self._our_self_destruct_ids = {}
        self._our_si_attack_turns = set()
        self._scout_recommit_target = 0
        self._last_scout_failure_checked = -1
        self._allin_scout_failures = 0
        self._allin_failed_size = 0
        self._attrition_since = 0
        # Corner-crunch steering: None until a corner breach latches a bait
        # side ("left"/"right"); the bait corner window is then never
        # strengthened while a kill-box grows just below it.
        self._crunch_bait_side = None
        # v91 castle relayout: latched dense turret-wall archetype detection.
        # Once True the fortress layout switches to the central-concentration
        # castle plan for the rest of the game (state-based, never oscillates).
        self._castle_mode = False
        self._mobile_screen_retired = False
        self._flood_screen_due = False
        self._flood_estimate = None
        self._flood_lane = (13, 27)
        self._flood_path = []
        self._dense_demo_threshold = None
        self._dense_demo_defense_mode = False
        self._adaptive_frontier_key = None
        self._adaptive_frontier_crosses = 0
        self._last_enemy_breach_turn = -10000
        # Same-turn alpha-strike tell: enemy self-removals of healthy stationary
        # structures resolve at the start of the launch turn, one action phase
        # before the telegraphed wave arrives.
        self._alpha_removal_tiles = []
        self._opp_struct_last_hp = {}
        self._alpha_tell_turn = -1
        self._alpha_tell_tiles = []
        # Persistent corridor memory (v93f, user-directed): a hole should be
        # plugged whenever it EXISTS (or our plug was destroyed), not only on
        # the turn it opens — opponents soften the plug one turn and send
        # scouts the next, and some keep a corridor PERMANENTLY open (no
        # removal tell ever fires).  Sources: past removal-tell corridors +
        # persistent front-wall gaps.
        self._tell_corridor_memory = []
        self._front_gap_streak = {}
        self._persistent_plug_corridor = None
        self._standoff_support_losses = 0
        self._standoff_pressure = False
        self._rampart_mode = False
        self._prev_support_tiles = None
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
            # A/B hook for evaluation sweeps.  Keeping this bounded and opt-in lets the
            # harness measure whether retained MP is being undervalued without changing
            # production behavior until a setting passes the hard-opponent gates.
            if "TERMINAL_RESOURCE_WEIGHT" in os.environ:
                self.valuefn.res_w = finite_number(
                    os.environ.get("TERMINAL_RESOURCE_WEIGHT"), self.valuefn.res_w,
                    lower=0.0, upper=100.0)
            self._dense_demo_threshold = None
            self._dense_demo_defense_mode = False
            self._edge5_expert_mode = False
            self._castle_mode = False
            self._rampart_mode = False
            set_fortress_mode("funnel")
            self._adaptive_frontier_key = None
            self._opp_scout_spawns = {}
            self._opp_demo_spawns = {}
            self._opp_mobile_spawns = {}
            self._opp_mobile_spawn_ids = {}
            self._opp_scout_path_tiles = {}
            self._opp_demo_path_tiles = {}
            self._standoff_support_losses = 0
            self._standoff_pressure = False
            self._prev_support_tiles = None
            self._reserved_screen_edges = set()
            self._reserved_attack_corridor = set()
            self._enemy_breach_counts = {}
            self._enemy_breach_turns = {}
            self._reinforcement_armed_tiles = set()
            self._enemy_breach_by_turn = {}
            self._enemy_breach_ids = {}
            self._our_si_spawns = {}
            self._our_mobile_spawns = {}
            self._our_mobile_spawn_ids = {}
            self._our_demo_spawn_tiles = {}
            self._our_scout_spawn_tiles = {}
            self._our_mobile_deaths = {}
            self._our_mobile_death_ids = {}
            self._our_breach_by_turn = {}
            self._our_breach_ids = {}
            self._our_self_destructs = {}
            self._our_self_destruct_ids = {}
            self._our_si_attack_turns = set()
            self._scout_recommit_target = 0
            self._last_scout_failure_checked = -1
            self._mobile_screen_retired = False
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
            self._record_turn_start_removals(turn_state)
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
        self._update_alpha_tell(board)
        self._update_known_corridors(board)
        self._update_standoff_pressure(board)
        self._update_castle_mode(board)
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
        columns.extend(self._alpha_tell_column(board))
        columns.extend(self._cadence_threat_columns(board))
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
        if selection_mode == "sample":
            # Group-sampling (v93n, user-directed): near-duplicate rows (same
            # deploy intent through different defense atoms, or a dozen
            # special rows on a flat tell-turn matrix) SPLIT probability
            # mass, so plain inverse-CDF sampling under-weights every
            # coherent intent.  Sample the INTENT GROUP by its summed mass,
            # then play the group's argmax member.
            chosen = self._choose_grouped_action(result.policy, candidates,
                                                 preps, rng.random())
        else:
            chosen = choose_policy_action(result.policy, selection_mode,
                                          rng.random())
        chosen = max(0, min(chosen, len(preps) - 1))
        apply_ops_live(game_state, preps[chosen].ops)
        self._record_corridor_choice(candidates[chosen], preps[chosen])
        # Every substantial committed wave raises the escalating bank threshold
        # (jpaulson-style commit-don't-dribble): the next wave must be bigger.  Small
        # screens/pokes do not escalate.
        if preps[chosen].n_mobiles >= 8:
            self.waves_fired += 1
        support = sum(1 for p in result.policy if p >= 0.05)
        if (int(board.turn) == self._alpha_tell_turn
                or getattr(self, "_persistent_plug_corridor", None)):
            top = sorted(range(len(result.policy)),
                         key=lambda i: -result.policy[i])[:4]
            gamelib.debug_write(
                "[cfr] tellmix t=%d %s" % (int(board.turn), " | ".join(
                    f"{candidates[i].label}:{result.policy[i]:.2f}"
                    for i in top if i < len(candidates))))
        deploys = [f"{op[1]}@{op[2]},{op[3]}x{op[4]}" for op in preps[chosen].ops
                   if op[0] == "deploy"]
        return (f"{candidates[chosen].label} cells={len(preps) * len(columns)} "
                f"m={len(preps)}x{len(columns)} "
                f"it={result.iterations} mix={support} v={result.value:.1f} "
                f"mob={preps[chosen].n_mobiles} deploy={','.join(deploys) or '-'} "
                f"{'ok' if result.complete else 'cut'}")

    def _cannon_threshold(self, turn, cfg=None, escalated=True):
        cfg = cfg if cfg is not None else self.simcfg
        income = finite_number(cfg.mp_income(turn), 0.0, lower=0.0)
        o = self.params.offense
        multiplier = finite_number(o.get("cannon_base_income_mult", 2.4), 2.4, lower=0.0)
        if escalated:
            # Commit-don't-dribble escalation: each fired wave raises the next bar.
            # Callers pass escalated=False against an open (unsealed) opponent where
            # the proven mid-size corridor-siege timing must not be delayed; against
            # a sealed fortress only escalating commits ever score (phi fell to a
            # 21 -> 26 -> 43 scout sequence, all previous small waves bounced).
            multiplier += self.waves_fired * finite_number(
                o.get("cannon_escalation_income_mult", 0.0), 0.0, lower=0.0)
        multiplier = min(multiplier, finite_number(o.get("cannon_max_income_mult", multiplier),
                                                    multiplier, lower=0.0))
        try:
            return min(income * multiplier, cfg.cfg.mp_cap)
        except Exception:
            return income * multiplier

    def _enemy_edge_sealed(self, board):
        """True when no open friendly edge tile has a scoring path (full enemy seal)."""
        occupied = set(board.occupied)
        for spawn in sorted(MY_EDGE):
            if spawn in occupied:
                continue
            if attack_path_length(occupied, spawn) is not None:
                return False
        return True

    # ---- v91 castle relayout (dense turret-wall archetype) ----------------
    # Detector calibration (measured from gate replays, 2026-07-17):
    #   dwei_mew1   : turrets cross 41 by t11, reach 51; walls stay at 2.
    #   dwei_phi_2  : turrets CAP at 39 for the whole game; walls stay at 2.
    #   mirror v85  : max 22 turrets, 28+ walls.   lostkids_2l: 10 turrets, 42 walls.
    #   jpaulson_edge5: 11 turrets, 26 walls.  practice_turret_wall: 22 turrets, 24 walls.
    #   online archetype A (mew-family): 50-59 turrets, near-zero walls.
    #   online archetype B (fortress economy): 46-75 turrets, few walls.
    # So >=41 turrets separates the dense-wall family from every wave-capable
    # gate opponent (phi's ceiling is 39 — the misfire that lost phi 0-2 in a
    # previous SP-diversion experiment is structurally excluded), and the
    # walls<=12 guard keeps any wall-heavy builder (our own mirror family) out.
    CASTLE_MIN_TURRETS = 41
    CASTLE_MAX_WALLS = 12


    def _shield_tour_row(self, candidates, board):
        """Offer the banked wave from the launch tile that collects the most shield.

        Economy fact (user-measured online): we spent 45% of SP on supports
        vs the wall-family's 11%, yet their 5-support waves carried 2-6x our
        shield — grants accrue per path tile in range, their scouts tour
        their own half, ours cross within a few tiles of launch.  This row
        re-launches the full bank from the spawn whose static path passes
        the most of OUR OWN supports before crossing; the exact sim prices
        the realized shield like any other row.
        """
        if not candidates:
            return
        scout_cost = finite_number(board.cfg.stat(PI, False).cost_mp, 0.0,
                                   lower=0.0)
        if scout_cost <= 0.0:
            return
        affordable = min(mobile_cap(self.params),
                         int(finite_number(board.my_mp, 0.0, lower=0.0)
                             // scout_cost))
        if affordable < 20:
            return
        supports = [s for s in board.my_structs if s.t == EF]
        if len(supports) < 3:
            return
        walls = {(s.x, s.y) for s in board.my_structs}
        walls.update((s.x, s.y) for s in board.opp_structs)
        best = None
        best_key = None
        for spawn in lanes.my_spawn_tiles():
            if (int(spawn[0]), int(spawn[1])) in walls:
                continue
            try:
                path = lanes.scout_path(walls, spawn)
            except Exception:
                continue
            if not path:
                continue
            own_half = [(int(x), int(y)) for x, y in path if int(y) <= 13]
            collected = 0.0
            for s in supports:
                stat = board.cfg.stat(EF, s.up)
                r2 = (finite_number(stat.shield_range, 3.5, lower=0.5) ** 2
                      + 1.0e-9)
                if any((s.x - px) ** 2 + (s.y - py) ** 2 <= r2
                       for px, py in own_half):
                    collected += (finite_number(stat.shield_per_unit, 0.0,
                                                lower=0.0)
                                  + finite_number(stat.shield_bonus_per_y,
                                                  0.0, lower=0.0) * s.y)
            key = (-collected, len(path), int(spawn[0]), int(spawn[1]))
            if best_key is None or key < best_key:
                best_key = key
                best = (int(spawn[0]), int(spawn[1]))
        if best is None or -best_key[0] <= 0.0:
            return
        base = next((c for c in candidates if c.label == "fortress+hold"),
                    candidates[0])
        wave = [("deploy", PI, best[0], best[1], affordable)]
        candidates.insert(1, Candidate(list(base.defense_ops), wave,
                                       "shield_tour"))

    def _post_wave_support_window(self, board):
        """True in the 1-2 turns after an enemy scout wave (the safe SP slot).

        Right after a mew-class crunch fires, the corner is guaranteed quiet for
        ~5-6 turns, so a prophylactic rebuild can be deferred one turn to fund
        support upgrades.  Only used while castle mode is latched."""
        latest = -10
        for t, row in self._opp_mobile_spawns.items():
            if int(t) >= int(board.turn):
                continue
            n_scout = bounded_count(row.get(PI, 0), 4096)
            n_other = (bounded_count(row.get(EI, 0), 4096)
                       + bounded_count(row.get(SI, 0), 4096))
            if n_scout >= 8 and n_scout >= 2 * max(1, n_other):
                latest = max(latest, int(t))
        return int(board.turn) - latest in (1, 2)

    def _strike_window_wave_row(self, candidates, board):
        """Point 4 (handoff §0.4): a disciplined big shielded wave fired into the
        post-wave strike window vs latched (castle) wall opponents.

        The win vs a mew-class bot is out-PENETRATION, not out-defence (§5g):
        26+ scouts carrying 600+ shield scored 7-8 breaches in real games (§5h),
        and the best moment is the turn right AFTER its wave — its bank is spent
        and its struck corner has 3 fresh UNUPGRADED turrets (§5).  So this admits
        an all-in wave from the max-shield launch tile, but ONLY when the full
        bank (>=26 scouts) AND the shield floor (>=600 total, estimated from the
        supports in range of that launch path) are met AND we are in that window.
        Ordinary row, priced by the exact matrix; never forced.  (The launch-tile
        shield scan mirrors _shield_tour_row deliberately — kept separate so this
        discipline row cannot perturb that gated-green row.)"""
        if not (self._castle_mode and int(board.turn) >= 20 and candidates):
            return
        scout_cost = finite_number(board.cfg.stat(PI, False).cost_mp, 0.0,
                                   lower=0.0)
        if scout_cost <= 0.0:
            return
        affordable = min(mobile_cap(self.params),
                         int(finite_number(board.my_mp, 0.0, lower=0.0)
                             // scout_cost))
        if affordable < 26:
            return
        # Strike window: the turn (or one after) an enemy scout wave fired.
        waves = []
        for t, row in self._opp_mobile_spawns.items():
            if int(t) >= int(board.turn):
                continue
            n_scout = bounded_count(row.get(PI, 0), 4096)
            n_other = (bounded_count(row.get(EI, 0), 4096)
                       + bounded_count(row.get(SI, 0), 4096))
            if n_scout >= 8 and n_scout >= 2 * max(1, n_other):
                waves.append(int(t))
        if not waves or int(board.turn) - max(waves) not in (1, 2):
            return
        supports = [s for s in board.my_structs if s.t == EF]
        if len(supports) < 3:
            return
        walls = {(s.x, s.y) for s in board.my_structs}
        walls.update((s.x, s.y) for s in board.opp_structs)
        best = None
        best_key = None
        for spawn in lanes.my_spawn_tiles():
            if (int(spawn[0]), int(spawn[1])) in walls:
                continue
            try:
                path = lanes.scout_path(walls, spawn)
            except Exception:
                continue
            if not path:
                continue
            own_half = [(int(x), int(y)) for x, y in path if int(y) <= 13]
            collected = 0.0
            for s in supports:
                stat = board.cfg.stat(EF, s.up)
                r2 = (finite_number(stat.shield_range, 3.5, lower=0.5) ** 2
                      + 1.0e-9)
                if any((s.x - px) ** 2 + (s.y - py) ** 2 <= r2
                       for px, py in own_half):
                    collected += (finite_number(stat.shield_per_unit, 0.0,
                                                lower=0.0)
                                  + finite_number(stat.shield_bonus_per_y,
                                                  0.0, lower=0.0) * s.y)
            key = (-collected, len(path), int(spawn[0]), int(spawn[1]))
            if best_key is None or key < best_key:
                best_key = key
                best = (int(spawn[0]), int(spawn[1]), collected)
        if best is None:
            return
        total_shield = best[2] * affordable
        n_sup = sum(1 for s in board.my_structs if s.t == EF)
        n_up = sum(1 for s in board.my_structs if s.t == EF and s.up)
        gamelib.debug_write(
            f"[cfr] strike_diag t={int(board.turn)} scouts={affordable} "
            f"sup={n_sup}(up{n_up}) per_scout={best[2]:.1f} total~{total_shield:.0f} "
            f"sp={finite_number(board.my_sp,0.0):.0f}")
        if total_shield < 600.0:
            return
        base = next((c for c in candidates if c.label == "fortress+hold"),
                    candidates[0])
        wave = [("deploy", PI, best[0], best[1], affordable)]
        candidates.insert(1, Candidate(list(base.defense_ops), wave,
                                       "strike_window_wave"))
        gamelib.debug_write(
            f"[cfr] strike_window t={int(board.turn)} scouts={affordable} "
            f"shield~{total_shield:.0f} from ({best[0]},{best[1]})")
        # Demolisher TWIN of the strike (v93m, shield-threshold lab): on the
        # SAME floor-met window turns only — never on bank-holding turns,
        # which is exactly how v93d flipped mew to a loss twice.  Lab: vs a
        # mew-class corner scouts win at this shield level (18-26hp vs 17)
        # so CFR keeps picking scouts there; vs a rail-class deep wall the
        # shielded demo stack strips up to 29 STRUCTURES where scouts chip
        # 12 — the struct_value term prices that, and the exact sim decides
        # the shape per board.
        demo_cost = finite_number(board.cfg.stat(EI, False).cost_mp, 0.0,
                                  lower=0.0)
        affordable_demos = (int(finite_number(board.my_mp, 0.0, lower=0.0)
                                // demo_cost) if demo_cost > 0.0 else 0)
        if affordable_demos >= 10:
            demo_wave = [("deploy", EI, best[0], best[1], affordable_demos)]
            candidates.insert(2, Candidate(list(base.defense_ops), demo_wave,
                                           "strike_window_demo_twin"))

    def _corner_demo_rush_row(self, candidates, board):
        """Banked demolisher stack down a CORNER lane, strike-starvation only (v93i).

        User direction (2026-07-18): vs crunchers whose corners we already
        chew, stacked demolishers walk straight through — 17 demos dealt
        17hp + 17 structure kills on the real mew t54 board where 35 scouts
        dealt 7.  v93d falsified the naive versions TWICE (alongside the
        scout strike, and as a shield-floor fallback): ANY matrix-priced
        demo spend on bank-holding turns cannibalizes the future 600-shield
        scout strike and flipped mew to an 0/1hp loss.  So this row is
        admitted ONLY under strike STARVATION — castle mode, t>=25, and no
        20+-scout wave of ours fired in the last 12 turns (the games where
        the shield floor never matures and the bank otherwise rots) — and
        launches from the deepest CONNECTED corner-flank lanes (the blast
        family), not the max-shield spawn, per the user's read that center
        routing is what got the demos killed.  Matrix-priced, never forced."""
        if not (self._castle_mode and int(board.turn) >= 25 and candidates):
            return
        demo_cost = finite_number(board.cfg.stat(EI, False).cost_mp, 0.0,
                                  lower=0.0)
        if demo_cost <= 0.0:
            return
        affordable = min(mobile_cap(self.params),
                         int(finite_number(board.my_mp, 0.0, lower=0.0)
                             // demo_cost))
        if affordable < 12:
            return
        for t in range(max(0, int(board.turn) - 12), int(board.turn)):
            row = self._our_mobile_spawns.get(t, {})
            if bounded_count(row.get(PI, 0), 4096) >= 20:
                return  # scout strikes are landing — never touch their bank
        own_occ = {(int(s.x), int(s.y)) for s in board.my_structs}
        base = next((c for c in candidates if c.label == "fortress+hold"),
                    candidates[0])
        added = 0
        for flank in (sorted(((x, y) for (x, y) in MY_EDGE if x + y == 13),
                             key=lambda t: -t[1]),
                      sorted(((x, y) for (x, y) in MY_EDGE if x - y == 14),
                             key=lambda t: -t[1])):
            for spawn in flank:
                if spawn in board.occupied:
                    continue
                if attack_path_length(own_occ, spawn) is None:
                    continue
                wave = [("deploy", EI, spawn[0], spawn[1], affordable)]
                candidates.insert(1, Candidate(list(base.defense_ops), wave,
                                               "corner_demo_rush"))
                added += 1
                break
        if added:
            gamelib.debug_write(
                f"[cfr] corner_demo_rush t={int(board.turn)} "
                f"demos={affordable} rows={added}")

    def _update_castle_mode(self, board):
        """Latch castle on a dense turret-wall archetype; escalate to RAMPART
        (v94 forward line) when that wall attacks with DEMOLISHERS.  Both
        latches are one-way; scout-family crunchers (mew) never become
        demo-dominant so their proven castle geometry is untouched."""
        if self._castle_mode:
            if not self._rampart_mode:
                opp_demos = sum(bounded_count(row.get(EI, 0), 4096)
                                for t, row in self._opp_mobile_spawns.items()
                                if int(t) < int(board.turn))
                opp_scouts = sum(bounded_count(row.get(PI, 0), 4096)
                                 for t, row in self._opp_mobile_spawns.items()
                                 if int(t) < int(board.turn))
                center_attack = False
                for hist in (self._opp_demo_path_tiles,
                             self._opp_scout_path_tiles):
                    for t in sorted(hist, reverse=True)[:6]:
                        if any(8 <= int(x) <= 19 and int(y) in (13, 14)
                               for (x, y) in hist[t]):
                            center_attack = True
                            break
                    if center_attack:
                        break
                if (center_attack and opp_demos >= 8
                        and opp_demos >= 2 * max(1, opp_scouts)):
                    self._rampart_mode = True
                    gamelib.debug_write(
                        f"[cfr2] rampart mode latched t={int(board.turn)} "
                        f"(demos={opp_demos} scouts={opp_scouts})")
            set_fortress_mode("rampart" if self._rampart_mode else "castle")
            return
        turrets = sum(1 for s in board.opp_structs if s.t == DF)
        walls = sum(1 for s in board.opp_structs if s.t == FF)
        if turrets >= self.CASTLE_MIN_TURRETS and walls <= self.CASTLE_MAX_WALLS:
            self._castle_mode = True
            set_fortress_mode("castle")
            gamelib.debug_write(
                f"[cfr2] castle mode latched t={int(board.turn)} "
                f"(enemy turrets={turrets} walls={walls})")

    def _castle_support_ramp(self, board, enemy_pred, cap=14):
        """Corridor-aware support farm: convert the SP the castle saves into shield mass.

        Tiles come from lanes.support_corridor_tiles beside the CURRENT best launch
        path (never raw diagonal appends — those sealed our own launch corridor,
        handoff §5h).  Appended LAST to every row so fortress and reinforcement
        spend first; built supports accumulate turn over turn toward the 600+
        shield floor that makes 26+ scout waves penetrate dense walls.

        ``cap`` bounds the total support count (new + existing).  Castle mode
        uses the full 14; the unlatched big-sink passes a smaller cap so the
        cluster never grows past what a single launch path can actually
        collect (handoff §5k support-blob bug)."""
        my_supports = sum(1 for s in board.my_structs if s.t == EF)
        if my_supports >= cap:
            return []
        try:
            walls = {(int(s.x), int(s.y)) for s in board.my_structs}
            walls |= fortress_tiles()
            src = enemy_pred if enemy_pred is not None else board.opp_structs
            for s in src:
                walls.add((int(s.x), int(s.y)))
            main, _alt = _best_offense_lane(board, enemy_pred)
            spawn = (int(main[0]), int(main[1]))
            if spawn in walls:
                return []
            path = lanes.scout_path(walls, spawn)
            if not path:
                return []
            srng = finite_number(self.simcfg.stat(EF, False).shield_range, 3.5,
                                 lower=1.0)
            corr = lanes.support_corridor_tiles(walls, path, cap - my_supports, srng)
            if getattr(self, "_standoff_pressure", False):
                # r2 (user-directed): under stand-off demolisher pressure the
                # normal corridor tiles are all inside the grinder's reach and
                # get farmed the turn they build (rail: 0-2 supports alive all
                # game).  Place instead at tiles within UPGRADED shield range
                # (7.0) of our launch path but at least 5.0 from every
                # RECORDED enemy demo path tile — the supports survive and
                # the wave still collects on the way out.
                hot = self._recent_demo_hot_tiles()
                if hot:
                    up_rng = finite_number(
                        self.simcfg.stat(EF, True).shield_range, 7.0,
                        lower=1.0)
                    own_path = [(int(px), int(py)) for px, py in path
                                if int(py) <= 13]
                    r_shield2 = up_rng * up_rng + 1.0e-9
                    r_hot2 = 25.0
                    safe = []
                    for ty in range(1, 13):
                        for tx in range(max(0, 14 - ty - 13), 28):
                            if not in_bounds(tx, ty) or ty >= 14:
                                continue
                            tile = (tx, ty)
                            if (tile in walls or tile in MY_EDGE
                                    or tile in fortress_tiles()):
                                continue
                            dp = min(((tx - px) ** 2 + (ty - py) ** 2
                                      for px, py in own_path), default=1e9)
                            if dp > r_shield2:
                                continue
                            dh = min(((tx - hx) ** 2 + (ty - hy) ** 2
                                      for hx, hy in hot), default=1e9)
                            if dh <= r_hot2:
                                continue
                            safe.append((dp, -dh, tile))
                    safe.sort()
                    corr = [t for _dp, _dh, t in safe[:cap - my_supports]]
        except Exception:
            return []
        ops = []
        for (x, y) in corr:
            ops.append(("build", EF, int(x), int(y)))
            ops.append(("upg", None, int(x), int(y)))
        # existing base supports still get their upgrade (shield 2 -> 4 + y-bonus)
        # (upgrade-first reordering was tried: died t30 vs v91b's t70 — same
        # family as v91d, any queue-jump during corner-critical turns is fatal)
        for s in board.my_structs:
            if s.t == EF and not s.up:
                ops.append(("upg", None, int(s.x), int(s.y)))
        return ops

    def _blob_guarded_overflow(self, board, overflow):
        """Strip only the harmful placements from the SP sink (user a/b/c framing).

        The fixed sp_overflow_plan diagonal is zoo-tuned — phi builds and WINS on
        it, and replacing it wholesale with corridor-aware tiles loses phi 0-2 t80
        (it closes phi ~10 turns slower, the game drags, phi grows past 41 turrets
        and castle latches).  But ONLINE the same diagonal built a soft off-lane
        cluster that (c) reroutes the enemy's least-damage lane into a weaker area,
        where the cluster is then farmed (user's screenshot).  So keep the tuned
        tiles but drop exactly that harm: only a support whose placement hands the
        enemy a lane that NEWLY REACHES our edge (a breach corner that did not
        exist before) is removed.  Where the harm exists (online) it is trimmed;
        where it does not (the zoo — the diagonal sits off the corner-crunch
        descent lane and the enemy already reaches) nothing is dropped and the
        line stays byte-identical.

        (a) uselessness and (b) sealing our OWN launch corridor are deliberately
        NOT handled here: (b) is already enforced precisely, per-row, by the
        _protect_attack_corridors pass that runs after this append (a cruder
        best-lane strip here dropped 2 genuinely-useful supports in phi at t53 and
        turned the win into a loss), and (a) uselessness is not a loss-causing harm
        — the tuned diagonal shields phi's waves and is worth keeping.  Runs only
        when big_sink_due fires."""
        support_tiles = {(int(op[2]), int(op[3])) for op in overflow
                         if op[0] == "build" and op[1] == EF}
        if not support_tiles:
            return overflow
        drop = set()
        try:
            base_walls = {(int(s.x), int(s.y)) for s in board.my_structs}
            base_walls |= fortress_tiles()
            for s in board.opp_structs:
                base_walls.add((int(s.x), int(s.y)))
            # (c) enemy reroute — only an UNAMBIGUOUS harm counts: the cluster
            # opens a lane that newly REACHES our edge (a breach corner that did
            # not exist before).  A mere damage dip is NOT dropped: adding walls
            # reroutes the enemy around them, which can incidentally dodge a
            # turret and lower path-damage, but those supports' shield value
            # outweighs the minor dodge.  reached-flip fires only when the cluster
            # genuinely hands the enemy a new breach — the online blob's failure.
            cov = lanes.turret_coverage(board.my_structs, board.cfg, player=1)
            spawns = lanes.enemy_spawn_tiles()
            base_lane = lanes.least_damage_lane(base_walls, cov, spawns)
            with_walls = base_walls | support_tiles
            new_lane = lanes.least_damage_lane(with_walls, cov, spawns)
            # Reroute harm = the cluster opens a lane that newly REACHES our edge
            # (adding walls rarely does this, but corner interactions can), OR
            # rerouted the enemy's best lane to take MEANINGFULLY less turret
            # damage (>=3 dmg, ~one turret shot) by dodging around the cluster —
            # the "reroutes into a weaker area" case.  A sub-3 micro-dip is left
            # alone so a genuinely useful support is never dropped for it.
            reroute = (base_lane is not None and new_lane is not None
                       and ((new_lane[2] and not base_lane[2])
                            or (new_lane[2]
                                and new_lane[1] < base_lane[1] - 3.0)))
            if reroute:
                nspawn = (int(new_lane[0][0]), int(new_lane[0][1]))
                if nspawn not in with_walls:
                    npath = lanes.scout_path(with_walls, nspawn) or []
                    nset = {(int(x), int(y)) for x, y in npath}
                    for t in support_tiles:
                        if any(abs(t[0] - px) + abs(t[1] - py) <= 1
                               for px, py in nset):
                            drop.add(t)
        except Exception:
            return overflow
        if not drop:
            return overflow
        gamelib.debug_write(
            f"[cfr] blob guard t={int(board.turn)} dropped={len(drop)} "
            f"of {len(support_tiles)} supports")
        return [op for op in overflow if (int(op[2]), int(op[3])) not in drop]

    def _update_standoff_pressure(self, board):
        """Latch when our supports are being farmed by stand-off demolishers.

        Rail campaign r2 (user-directed: 'shield our supports better — the
        algo can come to this conclusion if it got blasted by demos early
        on').  vs rail we held 0-2 supports ALL GAME: its demo waves outrange
        upgraded turrets and eat every forward support, the fortress rebuilds
        them next turn, and the grinder eats them again — shield never
        matures and our 20-31-scout waves bounced off the wall with ZERO
        breaches.  Latch: >=3 of our supports died on turns where enemy
        demolishers were on the board (observed demo path tiles) — then stop
        rebuilding supports inside demolisher reach of their RECORDED paths
        and let the ramp place them deep instead."""
        try:
            prev = getattr(self, "_prev_support_tiles", None)
            cur = {(int(s.x), int(s.y)) for s in board.my_structs
                   if s.t == EF}
            if prev:
                lost = prev - cur
                if lost:
                    last_turn = int(board.turn) - 1
                    demo_tiles = self._opp_demo_path_tiles.get(last_turn, set())
                    if demo_tiles:
                        r2 = 5.0 * 5.0
                        farmed = sum(
                            1 for (x, y) in lost
                            if any((x - px) ** 2 + (y - py) ** 2 <= r2
                                   for (px, py) in demo_tiles))
                        if farmed:
                            self._standoff_support_losses += farmed
                            if (self._standoff_support_losses >= 3
                                    and not self._standoff_pressure):
                                self._standoff_pressure = True
                                gamelib.debug_write(
                                    f"[cfr] standoff pressure latched "
                                    f"t={int(board.turn)} "
                                    f"losses={self._standoff_support_losses}")
            self._prev_support_tiles = cur
        except Exception:
            pass

    def _recent_demo_hot_tiles(self):
        """Union of the opponent's demo path tiles over the last recorded turns."""
        hot = set()
        for t in sorted(self._opp_demo_path_tiles, reverse=True)[:6]:
            hot |= {(int(x), int(y))
                    for (x, y) in self._opp_demo_path_tiles[t]}
        return hot

    def _standoff_safe_filter(self, candidates, board):
        """Drop support BUILDS inside demolisher reach of observed demo paths."""
        if not getattr(self, "_standoff_pressure", False):
            return
        hot = self._recent_demo_hot_tiles()
        if not hot:
            return
        r2 = 5.0 * 5.0
        dropped = set()
        for candidate in candidates:
            kept = []
            for op in candidate.defense_ops:
                if op[0] == "build" and op[1] == EF:
                    tx, ty = int(op[2]), int(op[3])
                    if any((tx - px) ** 2 + (ty - py) ** 2 <= r2
                           for (px, py) in hot):
                        dropped.add((tx, ty))
                        continue
                kept.append(op)
            candidate.defense_ops = kept
        if dropped:
            gamelib.debug_write(
                f"[cfr] standoff-safe filter t={int(board.turn)} "
                f"suppressed={sorted(dropped)}")

    def _self_seal_rescue_ops(self, board):
        """Unseal our own launch pockets ASAP (v93g, user-directed).

        online-replays3 33-44: our accumulated supports DISCONNECTED every
        launch pocket by t40 — zero legal deploys for the rest of the game
        (deploy legality demands own-half connectivity), 397+ MP decayed, and
        the game was lost on points.  The v93a guard prevents building into
        that state; this is the recovery when it happens anyway (older boards,
        enemy-assisted seals).  When EVERY open MY_EDGE spawn is own-half
        disconnected, find the fewest own SUPPORT removals (never turrets or
        walls — those are load-bearing fortress) that reconnect a lane,
        preferring DEEP spawns (corner-ward lanes; corner hits >> center) and
        schedule them on every row.  Removal resolves next turn — the fastest
        unseal the engine allows."""
        if int(board.turn) < 12:
            return []
        own_occ = {(int(s.x), int(s.y)) for s in board.my_structs}
        spawns = [s for s in sorted(MY_EDGE) if s not in own_occ]
        for spawn in spawns:
            if attack_path_length(own_occ, spawn) is not None:
                return []  # at least one lane lives — not self-sealed
        supports = [s for s in board.my_structs
                    if s.t == EF and not s.rm]
        if not supports:
            return []

        def score(removed_tiles):
            occ = own_occ - set(removed_tiles)
            best = None
            for spawn in sorted(MY_EDGE):
                if spawn in occ:
                    continue
                if attack_path_length(occ, spawn) is not None:
                    depth = spawn[1]  # deeper edge spawns hug the corners
                    if best is None or depth > best:
                        best = depth
            return best

        singles = []
        for s in supports:
            got = score([(int(s.x), int(s.y))])
            if got is not None:
                singles.append((got, (int(s.x), int(s.y))))
        chosen = None
        if singles:
            singles.sort(reverse=True)
            chosen = [singles[0][1]]
        else:
            pairs = []
            tiles = [(int(s.x), int(s.y)) for s in supports][:14]
            for i in range(len(tiles)):
                for j in range(i + 1, len(tiles)):
                    got = score([tiles[i], tiles[j]])
                    if got is not None:
                        pairs.append((got, [tiles[i], tiles[j]]))
            if pairs:
                pairs.sort(reverse=True)
                chosen = pairs[0][1]
        if not chosen:
            return []
        gamelib.debug_write(
            f"[cfr] self-seal rescue t={int(board.turn)} removing {chosen}")
        return [("rm", None, int(x), int(y)) for x, y in chosen]

    def _launch_safe_support_ops(self, board, enemy_pred, candidates, ops):
        """Drop appended builds that would reroute one of OUR OWN launch lanes.

        Online evidence (user replay screenshots, 2026-07-18): appended sink/ramp
        supports paved the edge launch channel, silently rerouting our waves into
        the center where the freshly built UN-upgraded supports (shield range 2.5
        vs 7.0 upgraded) reach nothing — dead SP and a worse wave.  The
        launch-channel lab (tools/mew_geometry_lab/launch_channel_lab.py) on the
        real mew t54 board puts numbers on it: the corner blast-through wave deals
        7 hp; with the sink tiles added the wave reroutes and the best drops to 2
        hp EVEN WITH the supports fully upgraded.  _protect_attack_corridors
        cannot catch this — it only checks that a path EXISTS, and a silent
        center reroute still exists.

        Protected lanes = every spawn the current candidate rows actually deploy
        scouts/demos from (this includes the corner-blast lanes, whose static
        paths never reach an edge) plus the best-lane pair.  A build is kept only
        if, added cumulatively to the resolved walls, it leaves every protected
        lane's static path byte-identical (phi lab board: the path-preserving
        subset of the sink still collects the full upgraded-shield value, 10 hp
        vs 6 baseline — the guard costs nothing where the sink is genuinely
        good).  MY_EDGE / out-of-bounds tiles are always dropped: the tuned
        sp_overflow_plan contains (12,1) — ON the BL launch edge, against its own
        docstring — and (16,1), which is outside the diamond."""
        builds = [op for op in ops if op[0] == "build"]
        if not builds:
            return ops
        try:
            walls = {(int(s.x), int(s.y)) for s in board.my_structs}
            walls |= fortress_tiles()
            src = enemy_pred if enemy_pred is not None else board.opp_structs
            for s in src:
                walls.add((int(s.x), int(s.y)))
            spawns = set()
            for candidate in candidates:
                for op in candidate.offense_ops:
                    if op[0] == "deploy" and op[1] in (PI, EI):
                        spawns.add((int(op[2]), int(op[3])))
            main, alt = _best_offense_lane(board, enemy_pred)
            spawns.add((int(main[0]), int(main[1])))
            spawns.add((int(alt[0]), int(alt[1])))
            spawns = {s for s in spawns if s in MY_EDGE and s not in walls}
            refs = {s: tuple(lanes.scout_path(walls, s) or ())
                    for s in spawns}
            kept = set()
            drop = set()
            for op in builds:
                t = (int(op[2]), int(op[3]))
                if t in drop or t in kept or t in walls:
                    continue
                if t in MY_EDGE or t[1] >= 14 or not in_bounds(t[0], t[1]):
                    drop.add(t)
                    continue
                trial = walls | kept | {t}
                moved = False
                for s, ref in refs.items():
                    if tuple(lanes.scout_path(trial, s) or ()) != ref:
                        moved = True
                        break
                if moved:
                    drop.add(t)
                else:
                    kept.add(t)
        except Exception:
            return ops
        if not drop:
            return ops
        gamelib.debug_write(
            f"[cfr] launch guard t={int(board.turn)} dropped={sorted(drop)} "
            f"lanes={sorted(refs)}")
        return [op for op in ops if (int(op[2]), int(op[3])) not in drop]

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
        cannon_threshold = self._cannon_threshold(
            board.turn, escalated=self._enemy_edge_sealed(board))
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
        # post-wave defer un-gated (task #14, user point (b)): the 1-2 turns
        # after ANY enemy scout wave are safe for every archetype, so the
        # rebuild deferral that funds support upgrades is now general.
        if (reinforcement
                and sum(1 for s in board.my_structs if s.t == EF and s.up) < 5
                and self._post_wave_support_window(board)):
            # Post-wave SP window (V91 §6.1a + user standoff-economy directive):
            # in the 1-2 turns right AFTER mew's wave the struck corner is
            # guaranteed safe for ~5-6 turns, so the prophylactic corner REBUILD
            # (new turret positions + upgrades) can wait ONE turn while the freed
            # 6-9 SP flows to the shield-support UPGRADES the fortress plan wants
            # next.  Diagnostic: vs mew we sit at 4 supports UPGRADED 0 (~230
            # shield vs the 600 floor) because this prefixed churn eats the SP
            # first every turn; 4 UPGRADED supports ≈ 570.  REPAIRS ("rm" of
            # damaged pieces) are KEPT so the corner still recovers from the wave
            # it just took — this differs from the falsified v91c diet (which cut
            # the load-bearing turrets outright) and v91d (which diverted BEFORE
            # waves); here we defer only rebuilds, only in the safe post-wave slot.
            reinforcement = [op for op in reinforcement if op[0] == "rm"]
        if reinforcement:
            for candidate in candidates:
                candidate.defense_ops = list(reinforcement) + list(candidate.defense_ops)
        # v91 NOTE — falsified SP-reallocation levers, do NOT retry (each lost
        # earlier than v91b's t70 line vs dwei_mew1):
        #   v91a: sacrificial 1sp corners + mid-map keep       -> dead t24 (-4/30)
        #   v91c: reinforcement diet (drop unplanned clusters) -> dead t30 (-1/30)
        #   v91d: quiet-turn support promotion (breach age>=3) -> dead t24 (0/30)
        # The ~5sp/turn income vs a 6-turn crunch cadence has ZERO slack: every
        # reallocation away from the corner castle re-opens the mid-game waves.
        if self._reserved_screen_edges:
            for candidate in candidates:
                candidate.defense_ops = self._reserve_mobile_screen_tiles(
                    candidate.defense_ops, board)
        self._update_crunch_bait(board)
        if self._crunch_bait_side not in (None, "off"):
            self._apply_crunch_bait(candidates, board)
        if self._castle_mode:
            # All structural surplus becomes shield mass, via corridor-aware
            # tiles only (raw sp_overflow diagonals can seal the launch pocket).
            castle_ramp = self._launch_safe_support_ops(
                board, enemy_structs, candidates,
                self._castle_support_ramp(board, enemy_structs))
            if castle_ramp:
                for candidate in candidates:
                    candidate.defense_ops = (list(candidate.defense_ops)
                                             + list(castle_ramp))
        big_sink_due = (not self._castle_mode and int(board.turn) >= 20
                        and finite_number(board.my_sp, 0.0, lower=0.0) >= 45.0)
        if (not self._castle_mode and not big_sink_due
                and turrets >= 18 and int(board.turn) >= 12
                and finite_number(board.my_sp, 0.0, lower=0.0) >= 8.0):
            # Dense-wall support ramp: against an 18+-turret stationary wall
            # only heavily shielded waves penetrate (L9: the winning online
            # opponent wrapped 21 scouts in ~850 shield; our best is ~660).
            # Appended LAST so the fortress and breach reinforcement always
            # spend first — this only converts leftover SP into the first six
            # shield-diagonal supports instead of letting it idle until the
            # late sink threshold that a mew-class game never reaches.
            # (Priority insertion was tried and LOST THE MIRROR + PHI: 18+
            # turrets also matches our own mirror and phi, and mid-list SP
            # diversion starves the funnel against real wave pressure.)
            overflow = sp_overflow_plan()
            support_builds = [op for op in overflow
                              if op[0] == "build" and op[1] == EF][:6]
            ramp_tiles = {(op[2], op[3]) for op in support_builds}
            ramp = self._launch_safe_support_ops(
                board, enemy_structs, candidates,
                support_builds + [op for op in overflow
                                  if op[0] == "upg"
                                  and (op[2], op[3]) in ramp_tiles])
            for candidate in candidates:
                candidate.defense_ops = list(candidate.defense_ops) + ramp
        if big_sink_due:
            # SP sink: with the fortress funded and surplus SP banked, every row also
            # extends the shield diagonal / killzone.  Hoarded SP is wasted lethality
            # (a real game finished with 366 SP unspent while sending under-shielded
            # waves).  The turn gate matters: starting SP is 40, so a raw SP check
            # fires from turn 0 and diverts the OPENING into deep supports before the
            # funnel exists — that lost to four sanity opponents by turn 24.  The
            # resolver still spends fortress ops first, and corridor protection below
            # strips any build that would seal an attack row's route.
            # BLOB GUARD (handoff §0.1 / §5k; user framing a/b/c): the fixed diagonal
            # is zoo-tuned (phi builds and WINS on it; replacing it wholesale with
            # corridor-aware tiles lost phi 0-2 t80), but ONLINE it built a soft
            # off-lane cluster that (b) can seal our own MP corridor and (c) reroutes
            # the enemy's least-damage lane into a weaker area, where it gets farmed.
            # Keep the tuned tiles but strip exactly those two harmful placements so
            # the harm disappears where it exists (online) while the zoo stays
            # byte-identical (the diagonal sits off phi's corner-descent path).
            overflow = self._launch_safe_support_ops(
                board, enemy_structs, candidates,
                self._blob_guarded_overflow(board, sp_overflow_plan()))
            for candidate in candidates:
                candidate.defense_ops = list(candidate.defense_ops) + overflow
        plug_corridor = getattr(self, "_persistent_plug_corridor", None)
        if ((int(board.turn) == self._alpha_tell_turn or plug_corridor)
                and not self._flood_screen_due):
            # Before corridor protection so any patch that would seal a chosen
            # attack route is stripped per-row by the existing logic.  On
            # non-tell turns a remembered/persistent OPEN corridor (v93f)
            # re-enters the exact same sim-priced pipeline: the corridor
            # context steers the hypotheses and the plug menu to the hole.
            if int(board.turn) != self._alpha_tell_turn and plug_corridor:
                self._alpha_tell_tiles = list(plug_corridor)
            self._apply_alpha_tell_defense(candidates, board)
            self._alpha_tell_dampen_rows(candidates, board)
        self._standoff_safe_filter(candidates, board)
        rescue = self._self_seal_rescue_ops(board)
        if rescue:
            # Pathological state: forced onto every row (removals cost no SP
            # and mobility is unconditionally right when NOTHING can deploy).
            for candidate in candidates:
                candidate.defense_ops = list(rescue) + list(candidate.defense_ops)
        # INTERCEPTORS are useless vs SCOUT waves (user-directed): speed 0.25-0.5
        # << a scout wave's 1.0 so they never engage the crunch, and they move off
        # the breach — every MP on them is MP not banked for a scout strike.  Strip
        # every interceptor deploy so that MP banks for offense.  Demolishers are
        # KEPT (gauntlet scout-wave flattening + chipping non-insta-repair walls).
        # EXCEPTION (rail campaign, engine-faithful lab on the real rail t32
        # board): vs a DEMOLISHER-dominant attacker the trade inverts — an SI
        # one-shots a 5hp demo (15 dmg, r4.5), carries 40hp, costs 1 MP, and a
        # split 10-SI screen blanked rail's 11-demo wave to ZERO hp/1 structure
        # where demo screens and L/T seals did nothing (demos eat walls from
        # stand-off; seals only beat self-destructing scouts).  So the strip is
        # CONDITIONAL: when the opponent's observed mobile history is
        # demo-dominant, SI rows stay and the demo-shaped threat columns
        # (v93c/v93h) price them.  State-based; scout-family opponents (the
        # whole zoo) keep the verified strip.
        opp_demos = sum(bounded_count(row.get(EI, 0), 4096)
                        for t, row in self._opp_mobile_spawns.items()
                        if int(t) < int(board.turn))
        opp_scouts = sum(bounded_count(row.get(PI, 0), 4096)
                         for t, row in self._opp_mobile_spawns.items()
                         if int(t) < int(board.turn))
        demo_dominant_threat = (opp_demos >= 8
                                and opp_demos >= 2 * max(1, opp_scouts))
        if not demo_dominant_threat:
            for candidate in candidates:
                if any(op[0] == "deploy" and op[1] == SI
                       for op in candidate.offense_ops):
                    candidate.offense_ops = [
                        op for op in candidate.offense_ops
                        if not (op[0] == "deploy" and op[1] == SI)]
        # shield_tour un-gated (task #14, user point (b)): the max-shield
        # re-launch is a general offense idea, not a wall-only one — it
        # self-guards (>=20 affordable scouts, >=3 supports) and the matrix
        # prices it.  The strike/demolisher discipline rows stay castle-only
        # (their win math is wall-specific).
        self._shield_tour_row(candidates, board)
        if self._castle_mode:
            self._strike_window_wave_row(candidates, board)
            self._corner_demo_rush_row(candidates, board)
        self._protect_attack_corridors(candidates, board)
        self._apply_failed_scout_bank(candidates, board)
        return candidates[:cap]

    def _cold_crack_lanes(self, board):
        """Launch tiles whose big scout waves repeatedly self-destructed for nothing.

        Same n=2 rule as demolisher lanes but applied to seal-crack scout waves: two
        eight-plus scout waves from a tile with zero breaches that turn mark it cold
        for twelve turns.  A real game repeated thirteen 14-19 scout cracks in a row;
        this makes the third impossible.  NOTE: an earlier variant also ROTATED cold
        demolisher lanes; self-play ablation showed that breaks the staged corridor
        siege (which deliberately re-uses its lane), so cold status only suppresses
        crack waves and never moves corridor demolishers."""
        failures = {}
        last_failure = {}
        for turn in sorted(self._our_scout_spawn_tiles):
            if int(turn) >= int(board.turn):
                continue
            breaches = self._our_breach_by_turn.get(turn, {})
            wave_breached = sum(bounded_count(breaches.get(unit, 0), 4096)
                                for unit in (PI, EI)) > 0
            for tile, count in self._our_scout_spawn_tiles[turn].items():
                if bounded_count(count, 4096) < 8:
                    continue
                key = (int(tile[0]), int(tile[1]))
                if wave_breached:
                    failures[key] = 0
                else:
                    failures[key] = failures.get(key, 0) + 1
                    last_failure[key] = int(turn)
        horizon = int(board.turn) - 12
        return {tile for tile, count in failures.items()
                if count >= 2 and last_failure.get(tile, -10000) > horizon}

    def _protect_attack_corridors(self, candidates, board):
        """Reroute onto an open edge; cut an owned wall only when every route is sealed."""
        for candidate in candidates:
            offensive = [op for op in candidate.offense_ops
                         if op[0] == "deploy" and op[1] in (PI, EI)]
            if not offensive:
                continue
            prep = resolve_my_plan(board, candidate.defense_ops, [],
                                   max_mobiles=mobile_cap(self.params))
            own_occupied = {(int(s.x), int(s.y)) for s in prep.structs}
            occupied = set(own_occupied)
            occupied.update((int(s.x), int(s.y)) for s in board.opp_structs)
            replacements = {}
            for op in offensive:
                original = (int(op[2]), int(op[3]))
                if (original not in occupied
                        and attack_path_length(occupied, original) is not None):
                    continue
                # Demolishers with a connected friendly corridor are useful even when the
                # opponent has filled its entire target edge: they attack those structures and
                # create the opening for a later scout wave. Scouts are held until that opening.
                if (op[1] == EI and original not in own_occupied
                        and attack_path_length(own_occupied, original) is not None):
                    candidate.label += "+enemy_edge_siege"
                    continue
                # A candidate can close a route that was open at turn start by constructing the
                # last funnel wall before deploying its mobiles.  Omit that new build from this
                # attack row; hold rows may still finish the wall on turns without an attack.
                planned_builds = {}
                for dop in candidate.defense_ops:
                    if dop[0] == "build" and len(dop) >= 4:
                        tile = (int(dop[2]), int(dop[3]))
                        if tile not in board.occupied and tile in occupied:
                            planned_builds.setdefault(tile, int(dop[1]))
                # Two individually harmless walls can jointly complete a seal.  Search singles
                # first, then pairs; this stays tiny because only newly affordable builds appear
                # here and avoids an exponential search inside every matrix row.
                planned_openers = []
                build_tiles = sorted(planned_builds)[:24]
                groups = list(combinations(build_tiles, 1))
                groups.extend(combinations(build_tiles, 2))
                for group in groups:
                    removed = set(group)
                    defense = [candidate_op for candidate_op in candidate.defense_ops
                               if not (len(candidate_op) >= 4
                                       and (int(candidate_op[2]), int(candidate_op[3])) in removed)]
                    trial = resolve_my_plan(board, defense, [],
                                            max_mobiles=mobile_cap(self.params))
                    trial_occupied = {(int(s.x), int(s.y)) for s in trial.structs}
                    trial_occupied.update((int(s.x), int(s.y)) for s in board.opp_structs)
                    length = attack_path_length(trial_occupied, original)
                    if length is None:
                        continue
                    type_rank = sum({FF: 0, EF: 1, DF: 2}.get(
                        planned_builds[tile], 3) for tile in group)
                    planned_openers.append((len(group), type_rank, length, group,
                                            defense, trial_occupied))
                if planned_openers:
                    _count, _rank, _length, _group, defense, trial_occupied = min(
                        planned_openers)
                    candidate.defense_ops = defense
                    occupied = trial_occupied
                    candidate.label += "+corridor_build_hold"
                    continue
                alternatives = []
                for spawn in sorted(MY_EDGE):
                    if spawn in board.occupied:
                        continue
                    # Do not build on the launch tile in the same deployment phase.  Re-resolve
                    # the defense because the removed build can itself be what preserves a path.
                    defense = [dop for dop in candidate.defense_ops
                               if not (len(dop) >= 4
                                       and (int(dop[2]), int(dop[3])) == spawn)]
                    trial = resolve_my_plan(board, defense, [],
                                            max_mobiles=mobile_cap(self.params))
                    trial_occupied = {(int(s.x), int(s.y)) for s in trial.structs}
                    trial_occupied.update((int(s.x), int(s.y)) for s in board.opp_structs)
                    length = attack_path_length(trial_occupied, spawn)
                    if length is None:
                        continue
                    distance = abs(spawn[0] - original[0]) + abs(spawn[1] - original[1])
                    alternatives.append((distance, length, -spawn[1], spawn[0], spawn, defense))
                if alternatives:
                    _distance, _length, _ny, _x, spawn, defense = min(alternatives)
                    replacements[original] = spawn
                    candidate.defense_ops = defense
                    occupied.discard(spawn)
                elif (op[1] == PI and original not in own_occupied
                      and attack_path_length(own_occupied, original) is not None):
                    # The only remaining seal is the enemy target edge.  A MASSED wave
                    # stays available as a deliberate seal crack (concentrated
                    # self-destruct beyond one turn of enemy rebuild); lanes whose big
                    # cracks already failed twice are suppressed (n=2, no rotation).
                    if (bounded_count(op[4], 4096) >= SCOUT_SEAL_CRACK_MIN
                            and original not in self._cold_crack_lanes(board)):
                        candidate.label += "+scout_seal_crack"
                        continue
                    candidate.offense_ops = [candidate_op
                                             for candidate_op in candidate.offense_ops
                                             if candidate_op is not op]
                    candidate.label += "+enemy_edge_scout_hold"
            if replacements:
                candidate.offense_ops = [
                    ((op[0], op[1], replacements[(int(op[2]), int(op[3]))][0],
                      replacements[(int(op[2]), int(op[3]))][1], op[4])
                     if op[0] == "deploy" and (int(op[2]), int(op[3])) in replacements
                     else op)
                    for op in candidate.offense_ops
                ]
                candidate.label += "+open_lane"

        # Final legality backstop for same-turn construction.  If a PI/EI row still resolves to
        # zero mobiles, retry it without any *new* build from this turn.  Existing defenses are
        # untouched.  This covers multi-wall seals and launch-tile occupation without an
        # exponential subset search, while hold rows remain free to continue the fortress.
        for candidate in candidates:
            offensive = [op for op in candidate.offense_ops
                         if op[0] == "deploy" and op[1] in (PI, EI)]
            if not offensive:
                continue
            prepared = resolve_my_plan(board, candidate.defense_ops, candidate.offense_ops,
                                       max_mobiles=mobile_cap(self.params))
            if prepared.n_mobiles > 0:
                continue
            defense = [op for op in candidate.defense_ops
                       if not (op[0] == "build" and len(op) >= 4
                               and (int(op[2]), int(op[3])) not in board.occupied)]
            trial = resolve_my_plan(board, defense, candidate.offense_ops,
                                    max_mobiles=mobile_cap(self.params))
            if trial.n_mobiles > 0:
                candidate.defense_ops = defense
                candidate.label += "+corridor_new_build_hold"

        requested = sorted({(int(op[2]), int(op[3]))
                            for candidate in candidates for op in candidate.offense_ops
                            if op[0] == "deploy" and op[1] in (PI, EI)})
        occupied = {(int(s.x), int(s.y)) for s in board.my_structs}
        blocked = [spawn for spawn in requested
                   if spawn in occupied or attack_path_length(occupied, spawn) is None]
        if not self._reserved_attack_corridor and blocked:
            # Offer one explicit release row, but retain the closed hold rows.  A one-ply matrix
            # must never be allowed to turn a future mobility benefit into a mandatory present
            # defensive sacrifice (self-play showed that forced cut loses a 30-0 fortress).
            hypothetical = set(occupied)
            planned = set()
            for _ in range(2):
                still_blocked = [spawn for spawn in blocked
                                 if attack_path_length(hypothetical, spawn) is None]
                if not still_blocked:
                    break
                choices = []
                for struct in board.my_structs:
                    tile = (int(struct.x), int(struct.y))
                    if tile not in hypothetical:
                        continue
                    lengths = [attack_path_length(hypothetical - {tile}, spawn)
                               for spawn in still_blocked]
                    opened = sum(length is not None for length in lengths)
                    if opened <= 0:
                        continue
                    type_rank = {FF: 0, EF: 1, DF: 2}.get(int(struct.t), 3)
                    path_total = sum(length for length in lengths if length is not None)
                    choices.append((type_rank, bool(struct.up), -opened, path_total,
                                    int(struct.y), int(struct.x), tile))
                if not choices:
                    break
                tile = min(choices)[-1]
                planned.add(tile)
                hypothetical.discard(tile)
            if planned:
                release_min_mp = finite_number(
                    self.params.offense.get("corridor_release_min_mp", 20.0),
                    20.0, lower=4.0, upper=mobile_cap(self.params))
                quiet_turns = int(board.turn) - int(getattr(
                    self, "_last_enemy_breach_turn", -10000))
                if board.my_mp >= release_min_mp and quiet_turns >= 3:
                    # With a real wave banked, make demolition a one-turn commitment.  Removal
                    # remains pending during this action phase, so it does not weaken the current
                    # defense; the following turn attacks through the opening and then releases
                    # the reservation so the fortress can rebuild it.
                    removals = [("rm", None, x, y) for x, y in sorted(planned)]
                    for candidate in candidates:
                        defense = [op for op in candidate.defense_ops
                                   if not (len(op) >= 4
                                           and (int(op[2]), int(op[3])) in planned)]
                        candidate.defense_ops = removals + defense
                        candidate.offense_ops = [
                            op for op in candidate.offense_ops
                            if op[0] != "deploy" or op[1] not in (PI, EI, SI)
                        ]
                        candidate.corridor_release_tiles = set(planned)
                        candidate.label += "+forced_corridor_release"
                    return
                source = next((candidate for candidate in candidates
                               if any(op[0] == "deploy" and op[1] in (PI, EI)
                                      and (int(op[2]), int(op[3])) in blocked
                                      for op in candidate.offense_ops)), candidates[0])
                defense = [op for op in source.defense_ops
                           if not (len(op) >= 4 and (int(op[2]), int(op[3])) in planned)]
                removals = [("rm", None, x, y) for x, y in sorted(planned)]
                release = Candidate(removals + defense,
                                    [op for op in source.offense_ops
                                     if not (op[0] == "deploy" and op[1] in (PI, EI))],
                                    source.label + "+optional_corridor_release")
                release.corridor_release_tiles = set(planned)
                candidates.insert(0, release)
                for candidate in candidates[1:]:
                    before = len(candidate.offense_ops)
                    candidate.offense_ops = [
                        op for op in candidate.offense_ops
                        if not (op[0] == "deploy" and op[1] in (PI, EI)
                                and (int(op[2]), int(op[3])) in blocked)
                    ]
                    if len(candidate.offense_ops) != before:
                        candidate.label += "+sealed_hold"

        reserved = {(int(x), int(y)) for x, y in self._reserved_attack_corridor}
        if not reserved:
            return
        waiting = any((int(struct.x), int(struct.y)) in reserved
                      for struct in board.my_structs)
        for candidate in candidates:
            kept = [op for op in candidate.defense_ops
                    if not (len(op) >= 4 and (int(op[2]), int(op[3])) in reserved)]
            removals = []
            for struct in board.my_structs:
                tile = (int(struct.x), int(struct.y))
                if tile in reserved and not bool(struct.rm):
                    removals.append(("rm", None, tile[0], tile[1]))
            candidate.defense_ops = removals + kept
            if waiting and any(op[0] == "deploy" and op[1] in (PI, EI)
                               for op in candidate.offense_ops):
                candidate.offense_ops = [op for op in candidate.offense_ops
                                         if not (op[0] == "deploy" and op[1] in (PI, EI))]
                candidate.label += "+corridor_release_hold"

    def _record_corridor_choice(self, candidate, prep):
        """Persist a chosen demolition, then allow rebuilding after the routed attack."""
        previously_open = bool(self._reserved_attack_corridor)
        newly_released = set(getattr(candidate, "corridor_release_tiles", set()))
        self._reserved_attack_corridor.update(newly_released)
        scouts_attacked = any(op[0] == "deploy" and op[1] == PI
                              for op in getattr(prep, "ops", []))
        # Enemy-edge demolisher siege may require multiple turns. Keep our corridor reserved
        # through those waves; restore the fortress only after scouts use the resulting breach.
        if previously_open and scouts_attacked and not newly_released:
            self._reserved_attack_corridor.clear()

    def _failed_scout_recommit_due(self, board):
        """Combine a failed half-commit with the bank already available next turn."""
        prior = int(board.turn) - 1
        cost = finite_number(board.cfg.stat(PI, False).cost_mp, 0.0, lower=0.0)
        affordable = min(mobile_cap(self.params), int(board.my_mp // cost)) if cost > 0 else 0
        if prior > self._last_scout_failure_checked:
            self._last_scout_failure_checked = prior
            spawned = bounded_count(self._our_mobile_spawns.get(prior, {}).get(PI, 0), 4096)
            breached = bounded_count(self._our_breach_by_turn.get(prior, {}).get(PI, 0), 4096)
            died = bounded_count(self._our_mobile_deaths.get(prior, {}).get(PI, 0), 4096)
            doubled = min(mobile_cap(self.params), 2 * spawned)
            # This targets the observed 10+10 pathology: a partial cannon leaves enough MP to
            # afford roughly 20 on the following turn, but would otherwise half-commit again.
            # Do not turn an early all-in probe into a 15-turn reserve; self-play showed that
            # surrendering that much initiative is far more costly than the larger wave gains.
            if (spawned >= 4 and breached == 0 and died >= spawned
                    and affordable >= spawned):
                self._scout_recommit_target = max(
                    self._scout_recommit_target,
                    doubled)
            # All-in waves leave no bank, so they escape the half-commit rule
            # above and can dribble into a sealed wall forever.  Two
            # consecutive zero-breach all-ins (n=2) raise the next wave's
            # floor to 1.25x the failed size — capped at a bank the decayed
            # economy can actually reach, so the reserve can never become the
            # passive-death pathology the doubling rule already avoids.
            if (spawned >= 8 and breached == 0 and died >= spawned
                    and affordable < spawned):
                self._allin_scout_failures += 1
                self._allin_failed_size = max(self._allin_failed_size, spawned)
                if self._allin_scout_failures >= 2:
                    income = finite_number(
                        self.simcfg.mp_income(board.turn), 0.0, lower=0.0)
                    reachable = max(spawned + 2, int(3.5 * income))
                    escalated = min(mobile_cap(self.params), reachable,
                                    (self._allin_failed_size * 5 + 3) // 4)
                    self._scout_recommit_target = max(
                        self._scout_recommit_target, escalated)
            elif breached > 0:
                self._allin_scout_failures = 0
                self._allin_failed_size = 0
        if self._scout_recommit_target <= 0:
            return False
        return affordable < self._scout_recommit_target

    def _apply_failed_scout_bank(self, candidates, board):
        self._failed_scout_recommit_due(board)
        target = bounded_count(self._scout_recommit_target, mobile_cap(self.params))
        if target <= 0:
            return
        cost = finite_number(board.cfg.stat(PI, False).cost_mp, 0.0, lower=0.0)
        affordable = min(mobile_cap(self.params), int(board.my_mp // cost)) if cost > 0 else 0
        for candidate in candidates:
            committed = sum(bounded_count(op[4], mobile_cap(self.params))
                            for op in candidate.offense_ops
                            if op[0] == "deploy" and op[1] == PI and len(op) >= 5)
            # Reserve MP, not merely scouts: spending the bank on demos/interceptors prevents
            # the doubled recommit from ever materializing.  Until a row commits at least the
            # target scout count, its whole mobile action is converted to a hold.  Full all-in
            # scout rows remain available once affordable.
            if committed >= target:
                continue
            if affordable >= target and committed > 0:
                # Cannon rows intentionally commit only part of the affordable scouts.  Promote
                # such a row to the learned recommit floor instead of deadlocking behind its
                # normal half-commit parameter.  Non-scout mobile ops are removed so the resolver
                # can actually afford the promised scout count.
                remaining = target
                scout_ops = sum(1 for op in candidate.offense_ops
                                if op[0] == "deploy" and op[1] == PI and len(op) >= 5)
                rewritten = []
                seen = 0
                for op in candidate.offense_ops:
                    if op[0] == "deploy" and op[1] == PI and len(op) >= 5:
                        seen += 1
                        if seen == scout_ops:
                            count = remaining
                        else:
                            later = scout_ops - seen
                            proportional = int(round(target * bounded_count(
                                op[4], mobile_cap(self.params)) / max(1, committed)))
                            count = min(remaining - later, max(1, proportional))
                        remaining -= count
                        rewritten.append((op[0], op[1], op[2], op[3], count))
                    elif op[0] != "deploy" or op[1] not in (PI, EI, SI):
                        rewritten.append(op)
                candidate.offense_ops = rewritten
                candidate.label += "+scout_recommit"
                continue
            before = len(candidate.offense_ops)
            candidate.offense_ops = [op for op in candidate.offense_ops
                                     if op[0] != "deploy"
                                     or op[1] not in (PI, EI, SI)]
            if len(candidate.offense_ops) != before:
                candidate.label += "+scout_rebank"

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
            x, y = int(tile[0]), int(tile[1])
            if total >= 3 and y >= 4 and (recurrent or catastrophic):
                unit_type = max(by_type, key=lambda t: bounded_count(by_type[t], 4096))
                confirmed.append((total, (x, y), int(unit_type)))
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

        # A corner leak can require a route anchor just beyond direct endpoint range.
        # Replay counterfactuals show why this must stay a base turret: at five columns
        # inward its 4.5 range covers the approach and changes the route, while the
        # upgraded 3.5-range variant does neither job reliably.  Gate it on confirmed
        # corner damage so ordinary fortress geometry is unchanged.
        route_anchor = []
        if by == 13 and bx in (0, 27):
            inward = max(1, int(math.ceil(base.attack_range)))
            anchor = (bx + inward if bx == 0 else bx - inward, by)
            if (legal(anchor[0], anchor[1])
                    and anchor not in planned and anchor not in reserved):
                route_anchor.append(("build", DF, anchor[0], anchor[1]))

        replacements = []
        if self._safe_stationary_repair_window(board, unit_type):
            wall_by_tile = {(int(s.x), int(s.y)): s for s in board.my_structs
                            if s.t == FF}
            for x, y in core_walls:
                struct = wall_by_tile.get((x, y))
                if struct is None:
                    continue
                full = finite_number(board.cfg.full_hp(FF, bool(struct.up)), 0.0,
                                     lower=0.0)
                hp = finite_number(struct.hp, 0.0, lower=0.0)
                if full > 0.0 and hp <= 0.45 * full:
                    replacements.append(("rm", None, x, y))
            damaged_turrets = []
            for struct in board.my_structs:
                if struct.t != DF:
                    continue
                distance2 = (int(struct.x) - bx) ** 2 + (int(struct.y) - by) ** 2
                if distance2 > base.attack_range ** 2:
                    continue
                full = finite_number(board.cfg.full_hp(DF, bool(struct.up)), 0.0,
                                     lower=0.0)
                hp = finite_number(struct.hp, 0.0, lower=0.0)
                if full > 0.0 and hp <= 0.55 * full:
                    damaged_turrets.append((hp / full, distance2,
                                            int(struct.x), int(struct.y)))
            for _fraction, _distance2, x, y in sorted(damaged_turrets)[:3]:
                replacements.append(("rm", None, x, y))

        # An early catastrophic leak can arrive before the core's support diagonal exists.
        # Spending the next dozen SP on a full local turret cluster permanently starves that
        # shield economy and can turn an otherwise winnable damage race into passive banking.
        # Safe repairs remain immediate.  Even the replay-proven corner anchor waits for this
        # small maturity floor: spending its two SP one turn too early can remove the fourth
        # support (and the shield breakpoint) from an otherwise lethal counterattack.
        core_supports = sum(1 for struct in board.my_structs if struct.t == EF)
        breach_turns = self._enemy_breach_turns.get(breach, set())
        recurrent = len(breach_turns) >= 2
        if unit_type == PI:
            fresh = bool(breach_turns) and max(breach_turns) == int(board.turn) - 1
            if recurrent or (fresh and core_supports >= 4):
                self._reinforcement_armed_tiles.add(breach)
            if breach not in self._reinforcement_armed_tiles:
                return replacements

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
        ops = replacements + [("build", DF, x, y) for x, y in core]
        ops += route_anchor
        ops += [("build", FF, x, y) for x, y in core_walls]
        ops += [("upg", None, x, y) for x, y in core_walls]
        ops += [("build", DF, x, y) for x, y in positions]

        # Upgrade only when the actual breaching unit survives base damage but not upgraded
        # damage. Exact-config demolishers stay on the longer-ranged base turret.
        if unit_type in (PI, EI, SI):
            hp = board.cfg.stat(unit_type, False).health
            if base.dmg_mobile + 1.0e-9 < hp <= upgraded.dmg_mobile + 1.0e-9:
                inward = max(1, int(math.ceil(base.attack_range)))
                route_anchors = {(inward, 13), (27 - inward, 13)}
                turrets = [
                    s for s in board.my_structs
                    if (s.t == DF and not s.up
                        and (int(s.x), int(s.y)) not in route_anchors)
                ]
                turrets.sort(key=lambda s: ((int(s.x) - bx) ** 2 + (int(s.y) - by) ** 2,
                                            -int(s.y), int(s.x)))
                for struct in turrets[:3]:
                    ops.append(("upg", None, int(struct.x), int(struct.y)))
        return ops

    def _safe_stationary_repair_window(self, board, unit_type):
        """Allow one-turn replacement only between demonstrated, separated waves."""
        waves = []
        for turn, row in sorted(self._opp_mobile_spawns.items()):
            if int(turn) >= int(board.turn):
                continue
            if bounded_count(row.get(unit_type, 0), 4096) > 0:
                waves.append(int(turn))
        if len(waves) < 2:
            return False
        interval = waves[-1] - waves[-2]
        since = int(board.turn) - waves[-1]
        return interval >= 3 and 1 <= since < interval - 1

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
        if self._mobile_screen_demonstrably_ineffective(EI):
            return None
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
        if self._mobile_screen_demonstrably_ineffective(PI):
            return None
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

    def _mobile_screen_demonstrably_ineffective(self, enemy_type):
        """Stop repeating a costly screen after none of its units ever fires.

        A breach is not required evidence here: if the stationary board stopped the
        wave while four or more interceptors contributed zero attacks, repeating that
        mobile placement still has no defensive value.
        """
        if self._mobile_screen_retired:
            return True
        for turn, spawned in self._our_si_spawns.items():
            if (bounded_count(spawned, 4096) < 4
                    or int(turn) in self._our_si_attack_turns):
                continue
            # Interceptors with nothing to intercept prove nothing: only a
            # turn where enemy mobiles actually crossed (spawned crossers or
            # recorded breaches) is evidence the screen placement is useless.
            row = self._opp_mobile_spawns.get(int(turn), {})
            crossers = (bounded_count(row.get(PI, 0), 4096)
                        + bounded_count(row.get(EI, 0), 4096))
            breached = sum(
                bounded_count(number, 4096) for number in
                self._enemy_breach_by_turn.get(int(turn), {}).values())
            if crossers <= 0 and breached <= 0:
                continue
            self._mobile_screen_retired = True
            return True
        return False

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
        # Do not turn a close, already-productive damage race into passive defeat.  If our
        # counterattack has scored and kept the live HP gap within one small breach wave, the
        # exact matrix should retain offensive rows.  Large deficits still reserve for defense.
        starting_hp = finite_number(board.cfg.starting_hp, 30.0, lower=1.0)
        if (finite_number(board.opp_hp, starting_hp, lower=-4096.0) < starting_hp
                and finite_number(board.my_hp, starting_hp, lower=-4096.0) + 3.0
                >= finite_number(board.opp_hp, starting_hp, lower=-4096.0)):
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
        # Include the predicted boundary itself.  Under simultaneous deployment an
        # opponent may use that turn to remove its own blockers and launch on the next;
        # dumping our bank on the boundary loses both the defensive reserve and the
        # chance to attack the temporarily open formation one turn later.
        if not (2 <= interval <= 8
                and waves[-1] < int(board.turn) <= waves[-1] + interval):
            return False
        # The first turns after a learned wave fires are the strike window: the enemy
        # bank is spent and our income across the remaining cycle rebuilds the
        # defensive reserve.  With a full cannon bank already available, keep the
        # offensive rows and let the exact matrix decide; below that bank the
        # enumerator's own banking discipline still suppresses dribbles.  Without this
        # escape, a recurring opponent cadence plus an unproductive early game reserves
        # every remaining turn and the bot dies passively holding a full bank.
        if (int(board.turn) <= waves[-1] + max(1, interval // 2)
                and finite_number(board.my_mp, 0.0, lower=0.0)
                >= self._cannon_threshold(board.turn, board.cfg)):
            return False
        return True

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
        if self._mobile_screen_demonstrably_ineffective(PI):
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

    def _record_turn_start_removals(self, turn_state):
        """Record enemy stationary self-removals resolving in this turn-start frame.

        Removal deaths carry ``is_removal=True`` and land in the frame handed to
        ``on_turn`` (never in action frames), so this is the earliest and only
        planning-time view of an opponent opening its own wall.
        """
        tiles = []
        try:
            events = json.loads(turn_state).get("events", {})
            for death in events.get("death", []):
                if len(death) < 5 or not death[4]:
                    continue
                if int(death[3]) != 2 or int(death[1]) not in (FF, EF, DF):
                    continue
                tiles.append((int(death[0][0]), int(death[0][1])))
        except Exception:
            tiles = []
        self._alpha_removal_tiles = tiles

    def _update_alpha_tell(self, board):
        """Latch the same-turn massed-wave tell from healthy self-removals.

        An opponent that deletes two or more healthy pieces of its own wall while
        holding a launch-sized bank has opened a corridor for a wave THIS action
        phase: the removal refund penalty is only worth paying for an attack.
        Damaged-structure refresh removals (rebuild churn) stay below the health
        floor and never fire this.  Purely state-based; no lane or name memory.
        """
        tiles = list(getattr(self, "_alpha_removal_tiles", []))
        healthy = [tile for tile in tiles
                   if self._opp_struct_last_hp.get(tile, 0.0) >= 0.6]
        income = finite_number(self.simcfg.mp_income(board.turn), 0.0, lower=0.0)
        opp_bank = finite_number(board.opp_mp, 0.0, lower=0.0)
        banked = opp_bank + 1.0e-9 >= max(8.0, 1.2 * income)
        # v93j (user-reviewed miss, 33-40 t5): a 16-scout wave followed ONE
        # healthy removal and never latched under the n>=2 floor.  A single
        # healthy self-removal still telegraphs a wave when the bank is
        # DOUBLY launch-sized; the doubled floor keeps rolling wall-refresh
        # singles (which fire on ordinary banks) from spamming tells.
        banked2 = opp_bank + 1.0e-9 >= 2.0 * max(8.0, 1.2 * income)
        self._alpha_tell_turn = (int(board.turn)
                                 if ((len(healthy) >= 2 and banked)
                                     or (len(healthy) == 1 and banked2))
                                 else -1)
        self._alpha_tell_tiles = healthy if self._alpha_tell_turn >= 0 else []
        self._opp_struct_last_hp = {
            (int(s.x), int(s.y)):
                finite_number(s.hp, 0.0, lower=0.0)
                / max(1.0e-9, finite_number(board.cfg.full_hp(s.t, s.up), 1.0,
                                            lower=1.0e-9))
            for s in board.opp_structs}

    def _update_known_corridors(self, board):
        """Track known enemy corridors and decide if a plug is due THIS turn.

        User-directed (v93f): plug when the hole EXISTS / our plug was
        destroyed, not just the turn it opens.  Two corridor sources:
        (a) every latched removal-tell corridor is remembered for the game
            (mew-class bots re-use the same mouth every cycle);
        (b) PERSISTENT front gaps — 2-4 contiguous open columns on the
            enemy's front row (y=14), flanked by their wall on both sides,
            open >= 4 consecutive turns: the no-tell rusher archetype
            (online-replays3 33-59 / 34-2) that never fires a removal event.
        A plug is due when a known corridor is open now, our mouth seal
        there is missing or shot down (< 2 healthy walls on the T tiles),
        and the enemy bank could launch a real wave (the >=8-scout /
        >=2hp-saved hypothesis pricing downstream enforces the "5 MP is
        not a threat, don't waste SP" judgement).
        """
        self._persistent_plug_corridor = None
        try:
            occ_opp = {(int(s.x), int(s.y)) for s in board.opp_structs}
            # (a) remember this turn's latched tell corridor
            if self._alpha_tell_turn == int(board.turn) and self._alpha_tell_tiles:
                tiles = tuple(sorted((int(x), int(y))
                                     for x, y in self._alpha_tell_tiles))
                if tiles not in self._tell_corridor_memory:
                    self._tell_corridor_memory.append(tiles)
                    del self._tell_corridor_memory[:-8]
                return  # tell turn: the normal tell machinery handles it
            # (b) persistent front gaps (enemy must actually have a wall
            #     line).  The front row is NOT always y=14 — 33-59's rusher
            #     kept its line at y=15/16 — so find each column's structure
            #     nearest to us and take the median as the front, then a gap
            #     is a column with nothing at the front, flanked by columns
            #     that do hold it.
            front_y = 14
            by_col = {}
            for (x, y) in occ_opp:
                if y >= 14:
                    by_col[x] = min(int(y), by_col.get(x, 99))
            if len(by_col) >= 10 and len(board.opp_structs) >= 12:
                fronts = sorted(by_col.values())
                front_y = fronts[len(fronts) // 2]
                solid = {x for x, y0 in by_col.items() if y0 <= front_y + 1}
                for x in range(2, 26):
                    is_gap = (x not in solid
                              and any(c in solid for c in range(x - 3, x))
                              and any(c in solid
                                      for c in range(x + 1, x + 4)))
                    self._front_gap_streak[x] = (
                        self._front_gap_streak.get(x, 0) + 1 if is_gap else 0)
            # candidate corridors: remembered tells that are OPEN again now,
            # then mature persistent gaps
            candidates = []
            for tiles in reversed(self._tell_corridor_memory):
                if all(t not in occ_opp for t in tiles):
                    candidates.append([t for t in tiles])
            run = []
            for x in range(2, 26):
                if self._front_gap_streak.get(x, 0) >= 4:
                    run.append(x)
                    continue
                if 1 <= len(run) <= 4:
                    candidates.append([(c, front_y) for c in run])
                run = []
            if 1 <= len(run) <= 4:
                candidates.append([(c, front_y) for c in run])
            if not candidates:
                return
            # bank floor: same signal the tell uses (a real wave is possible)
            income = finite_number(self.simcfg.mp_income(board.turn), 0.0,
                                   lower=0.0)
            if (finite_number(board.opp_mp, 0.0, lower=0.0) + 1.0e-9
                    < max(8.0, 1.2 * income)):
                return
            own = {(int(s.x), int(s.y)): s for s in board.my_structs}
            full_wall = finite_number(board.cfg.full_hp(FF, True), 120.0,
                                      lower=1.0)
            for corridor in candidates:
                mx = int(round(sum(x for x, _y in corridor)
                               / float(len(corridor))))
                mx = min(max(mx, 1), 26)
                seal = 0
                for tile in ((mx - 1, 13), (mx, 13), (mx + 1, 13), (mx, 12)):
                    s = own.get(tile)
                    if (s is not None and s.t == FF
                            and finite_number(s.hp, 0.0, lower=0.0)
                            >= 0.5 * full_wall):
                        seal += 1
                if seal < 2:
                    self._persistent_plug_corridor = [
                        (int(x), int(y)) for x, y in corridor]
                    gamelib.debug_write(
                        f"[cfr] persistent plug due t={int(board.turn)} "
                        f"corridor={self._persistent_plug_corridor} seal={seal}")
                    return
        except Exception:
            self._persistent_plug_corridor = None

    def _alpha_tell_hypothesis_cached(self, board):
        """Once-per-turn cached list of (groups, baseline) wave hypotheses."""
        cache = getattr(self, "_alpha_hyp_cache", None)
        if cache is not None and cache[0] == int(board.turn):
            return cache[1]
        scout_cost = finite_number(board.cfg.stat(PI, False).cost_mp, 0.0,
                                   lower=0.0)
        hypotheses = []
        if scout_cost > 0.0:
            expected = int(finite_number(board.opp_mp, 0.0, lower=0.0)
                           // scout_cost)
            if expected >= 8:
                hypotheses = self._alpha_wave_hypothesis(board, expected)
        self._alpha_hyp_cache = (int(board.turn), hypotheses)
        return hypotheses

    def _apply_alpha_tell_defense(self, candidates, board):
        """React to a telegraphed same-turn wave inside the matrix game.

        Interceptors were proven useless against corridor crunch waves in
        this config and mandatory defense prefixes starved the offense, so
        neither is forced.  Instead: (a) interceptor prefixes that fail
        against ANY plausible wave shape are stripped, and (b) the best
        sim-priced corner patch is offered as its OWN row cloned from the
        safe fortress row.  The matching threat columns added in search_turn
        let CFR+ price every row against the real wave shapes and make the
        attack/defense tradeoff itself.
        """
        if not candidates:
            return
        hypotheses = self._alpha_tell_hypothesis_cached(board)
        serious = [h for h in hypotheses if h[1] >= 2.0]
        if not serious:
            return
        self._strip_futile_screens(candidates, board, serious)
        groups, baseline = serious[0]
        corridor = [(int(x), int(y))
                    for x, y in getattr(self, "_alpha_tell_tiles", [])]
        mean_x = (sum(x for x, _y in corridor) / float(len(corridor))
                  if corridor else float(groups[0][0][0]))
        menu = self._alpha_corner_menu(board, left=mean_x < 14.0,
                                       corridor=corridor)
        best_ops = None
        best_delta = baseline
        for ops in menu:
            delta = self._alpha_wave_damage(board, groups, ops)
            if delta < best_delta - 1.0e-9:
                best_delta = delta
                best_ops = ops
        if best_ops is None or baseline - best_delta < 2.0:
            return
        base = next((c for c in candidates if c.label == "fortress+hold"),
                    candidates[0])
        # Demo-threat screen rides ON the patch row (rail campaign).  The
        # standalone tell_intercept row prices fine offline (-497 vs the
        # patch's -994 against the demo columns) but the live matrix goes
        # nearly FLAT on tell turns (a dozen rows at 0.04-0.11) and sampling
        # never lands on it, while the patch row is what CFR actually picks
        # (1.00 at t20 vs rail).  patch+screen priced -496.7 offline —
        # co-optimal with the pure screen — so attach the interceptors to
        # the winning row when the threat is demo-shaped and center-crossing
        # (a corner demo rush walks past a center screen; user rule).
        screen_ops = self._demo_screen_ops(board, groups)
        label = "tell_patch+" + base.label
        if screen_ops:
            label = "tell_patch_screen+" + base.label
        patch = Candidate(list(best_ops) + list(base.defense_ops),
                          list(screen_ops), label)
        candidates.insert(0, patch)

    def _demo_screen_ops(self, board, groups):
        """Split SI screen deploys vs a CENTER-crossing demolisher threat, or []."""
        try:
            if not any(len(entry) > 2 and entry[2] == EI for entry in groups):
                return []
            if self._mobile_screen_demonstrably_ineffective(PI):
                return []
            demo_cost = finite_number(board.cfg.stat(EI, False).cost_mp, 0.0,
                                      lower=0.0)
            si_cost = finite_number(board.cfg.stat(SI, False).cost_mp, 0.0,
                                    lower=0.0)
            if demo_cost <= 0.0 or si_cost <= 0.0:
                return []
            expected_demos = int(finite_number(board.opp_mp, 0.0, lower=0.0)
                                 // demo_cost)
            count = min(expected_demos + 2,
                        int(finite_number(board.my_mp, 0.0, lower=0.0)
                            // si_cost),
                        mobile_cap(self.params))
            if count < 4:
                return []
            walls = {(s.x, s.y) for s in board.my_structs}
            walls.update((s.x, s.y) for s in board.opp_structs)
            spawn = (int(groups[0][0][0]), int(groups[0][0][1]))
            path = lanes.scout_path(walls, spawn) or []
            cross = [int(x) for x, y in path if int(y) in (13, 14)]
            center = any(8 <= x <= 19 for x in cross)
            if not center:
                observed = set()
                for t in sorted(self._opp_demo_path_tiles, reverse=True)[:4]:
                    observed |= {int(x) for (x, y) in
                                 self._opp_demo_path_tiles[t]
                                 if int(y) in (13, 14)}
                center = any(8 <= x <= 19 for x in observed)
            if not center:
                return []
            # Path-ACCURATE placement (user-directed): stage the screen at
            # the edge tiles nearest the predicted crossing column instead
            # of the fixed center-bottom mirror, so the interceptors sit in
            # the demos' actual corridor.
            xs = cross or [14]
            cx = sorted(xs)[len(xs) // 2]
            legal = [t for t in sorted(MY_EDGE)
                     if t not in walls]
            legal.sort(key=lambda t: (abs(t[0] - cx), t[1]))
            tiles = legal[:4] or screen_tiles(groups[0][0])
            ops = []
            for index, (x, y) in enumerate(tiles):
                number = count // len(tiles) + (1 if index < count % len(tiles)
                                                else 0)
                if number > 0:
                    ops.append(("deploy", SI, int(x), int(y), number))
            return ops
        except Exception:
            return []

    def _alpha_tell_dampen_rows(self, candidates, board):
        """Offer MP-dampening rows on tell turns; the tell columns price them.

        Early banked MP decays 25%/turn, so on a telegraphed-wave turn the
        real cost of spending it defensively is small; whether interceptors
        or a counter-scout run through the opened corridor beats banking is
        exactly what the payoff matrix decides once such rows EXIST.  These
        are ordinary rows, never forced; CFR+ ignores them when they price
        dead (as they provably do against a corner crunch at full speed).
        """
        if not candidates:
            return
        hypotheses = self._alpha_tell_hypothesis_cached(board)
        serious = [h for h in hypotheses if h[1] >= 2.0]
        if not serious:
            return
        base = next((c for c in candidates if c.label == "fortress+hold"),
                    candidates[0])
        groups, _baseline = serious[0]
        scout_cost = finite_number(board.cfg.stat(PI, False).cost_mp, 0.0,
                                   lower=0.0)
        expected = int(finite_number(board.opp_mp, 0.0, lower=0.0)
                       // max(1.0e-9, scout_cost))
        count = interceptor_screen_count(board, expected, self.params.flood,
                                         mobile_cap(self.params))
        # Demolisher-shaped threats use the dedicated demo-screen sizing and
        # center gate (user rule: a corner demo rush walks past a center
        # screen — no SI row then; and one 15-dmg SI shot kills a 5hp demo,
        # so size by demo count, not scout math which overbought 2x).
        demo_shaped = any(len(entry) > 2 and entry[2] == EI
                          for entry in groups)
        if demo_shaped:
            screen = self._demo_screen_ops(board, groups)
            if screen:
                candidates.insert(1, Candidate(list(base.defense_ops),
                                               list(screen),
                                               "tell_intercept"))
                gamelib.debug_write(
                    f"[cfr] tell_intercept row t={int(board.turn)} "
                    f"(demo-sized) ops={screen}")
            count = 0
        if count > 0 and not self._mobile_screen_demonstrably_ineffective(PI):
            tiles = screen_tiles(groups[0][0])
            screen = []
            for index, (x, y) in enumerate(tiles):
                number = count // len(tiles) + (1 if index < count % len(tiles)
                                                else 0)
                if number > 0:
                    screen.append(("deploy", SI, int(x), int(y), number))
            if screen:
                candidates.insert(1, Candidate(list(base.defense_ops), screen,
                                               "tell_intercept"))
                gamelib.debug_write(
                    f"[cfr] tell_intercept row t={int(board.turn)} "
                    f"count={count} tiles={tiles}")
        affordable = (int(board.my_mp // scout_cost) if scout_cost > 0 else 0)
        affordable = min(mobile_cap(self.params), affordable)
        if affordable >= 8:
            # Run at the corridor the enemy opened for its own wave: its gap
            # is a two-way door during this action phase.
            mirror = (27 - int(groups[0][0][0]), 27 - int(groups[0][0][1]))
            counter = [("deploy", PI, mirror[0], mirror[1], affordable)]
            candidates.insert(1, Candidate(list(base.defense_ops), counter,
                                           "tell_counter_scouts"))
        demo_cost = finite_number(board.cfg.stat(EI, False).cost_mp, 0.0,
                                  lower=0.0)
        n_demos = int(board.my_mp // demo_cost) if demo_cost > 0 else 0
        n_demos = min(mobile_cap(self.params), n_demos)
        if n_demos >= 4:
            # Demo screen (new-cannon.replay evidence): same-turn demolisher
            # deploys wiped two full 17-scout mew-family waves to the last
            # scout (47/45 attack events, zero breaches) — the losses came
            # on the turns the screen was NOT offered.  Demos out-damage
            # interceptors 6/frame at the same 4.5 range and the wave's
            # transit crosses their path.  Priced by the tell columns like
            # every dampening row.
            tiles = screen_tiles(groups[0][0])
            demo_ops = []
            for index, (x, y) in enumerate(tiles[:2]):
                number = n_demos // 2 + (1 if index < n_demos % 2 else 0)
                if number > 0:
                    demo_ops.append(("deploy", EI, int(x), int(y), number))
            if demo_ops:
                # Path-forcing note (handoff §0.3, user-clarified): the wave is
                # already channelled by our STANDING layout — the fortress walls
                # the edge that is not our mobile/demo lane, so the tell wave is
                # routed across the demo screen's path rather than sliding to a
                # free flank — and the tell-patch MOUTH WALL (see _alpha_corner_
                # menu) already provokes the vanguard to self-destruct on cheap
                # throwaways.  So the demo screen needs no extra per-row walls; it
                # is offered as-is and priced by the tell columns.
                candidates.insert(1, Candidate(list(base.defense_ops),
                                               demo_ops, "tell_demo_screen"))

    def _alpha_tell_column(self, board):
        """Threat columns carrying the telegraphed wave shapes."""
        plug_due = bool(getattr(self, "_persistent_plug_corridor", None))
        if ((int(board.turn) != self._alpha_tell_turn and not plug_due)
                or self._flood_screen_due):
            return []
        hypotheses = self._alpha_tell_hypothesis_cached(board)
        scout_hp = board.cfg.full_hp(PI, False)
        scout_cost = finite_number(board.cfg.stat(PI, False).cost_mp, 0.0,
                                   lower=0.0)
        columns = []
        for groups, baseline in hypotheses[:2]:
            if baseline < 2.0:
                continue
            mobiles = []
            spent = 0.0
            for entry in groups:
                (x, y), number = entry[0], entry[1]
                unit = entry[2] if len(entry) > 2 else PI
                unit_hp = board.cfg.full_hp(unit, False)
                for index in range(int(number)):
                    mobiles.append(MSpec(int(x), int(y), unit, unit_hp, 2,
                                         220000 + 1000 * len(mobiles) + index))
                spent += int(number) * finite_number(
                    board.cfg.stat(unit, False).cost_mp, 0.0, lower=0.0)
            mp_left = max(0.0, finite_number(board.opp_mp, 0.0, lower=0.0)
                          - spent)
            columns.append(OppSample(mobiles, mp_left,
                                     f"tell_wave_{len(columns)}",
                                     adversarial=True, belief_weight=2.0))
        return columns

    def _cadence_threat_columns(self, board):
        """Replay the opponent's recurring wave as a threat column (v93h).

        User: "can't our algo learn the other algo's behavior a bit?" —
        online bots repeat their attack shape on a fixed cadence (the
        no-tell rushers fired every 2-3 turns from the same tiles all
        game).  When the observed cadence says a wave is due and their bank
        affords their usual wave, replay the LAST observed wave (tiles +
        scout/demolisher mix, scaled to the current bank) as an adversarial
        column, so CFR prices plugs, gauntlet walls and demolisher screens
        against what this opponent actually keeps doing — no removal tell
        required.  Purely observed state; no opponent identity."""
        if self._flood_screen_due:
            return []
        waves = []
        for t in sorted(self._opp_mobile_spawns):
            if int(t) >= int(board.turn):
                continue
            row = self._opp_mobile_spawns[t]
            if (bounded_count(row.get(PI, 0), 4096) >= 6
                    or bounded_count(row.get(EI, 0), 4096) >= 4):
                waves.append(int(t))
        if len(waves) < 3:
            return []
        recent = waves[-4:]
        gaps = sorted(b - a for a, b in zip(recent, recent[1:]))
        cadence = gaps[len(gaps) // 2]
        if not 2 <= cadence <= 8:
            return []
        if int(board.turn) - waves[-1] < cadence:
            return []
        last = waves[-1]
        shape = []
        cost = 0.0
        for unit, rec in ((PI, self._opp_scout_spawns.get(last, {})),
                          (EI, self._opp_demo_spawns.get(last, {}))):
            unit_cost = finite_number(board.cfg.stat(unit, False).cost_mp,
                                      0.0, lower=0.0)
            for tile, count in rec.items():
                count = bounded_count(count, 4096)
                if count > 0 and unit_cost > 0.0:
                    shape.append((unit, (int(tile[0]), int(tile[1])), count))
                    cost += unit_cost * count
        if not shape or cost <= 0.0:
            return []
        bank = finite_number(board.opp_mp, 0.0, lower=0.0)
        if bank + 1.0e-9 < 0.8 * cost:
            return []  # they cannot afford their usual wave yet
        scale = min(2.0, max(0.8, bank / cost))
        mobiles = []
        spent = 0.0
        for unit, (x, y), count in shape:
            n = max(1, int(round(count * scale)))
            unit_hp = board.cfg.full_hp(unit, False)
            unit_cost = finite_number(board.cfg.stat(unit, False).cost_mp,
                                      0.0, lower=0.0)
            for index in range(n):
                mobiles.append(MSpec(x, y, unit, unit_hp, 2,
                                     230000 + 1000 * len(mobiles) + index))
            spent += n * unit_cost
        gamelib.debug_write(
            f"[cfr] cadence column t={int(board.turn)} last_wave=t{last} "
            f"cadence={cadence} units={len(mobiles)}")
        return [OppSample(mobiles, max(0.0, bank - spent), "cadence_wave",
                          adversarial=True, belief_weight=1.5)]

    def _strip_futile_screens(self, candidates, board, hypotheses):
        """Remove interceptor prefixes that fail against any plausible shape."""
        screen_ops = None
        for candidate in candidates:
            ops = []
            for op in candidate.offense_ops:
                if op[0] == "deploy" and op[1] == SI:
                    ops.append(op)
                else:
                    break
            if ops:
                screen_ops = ops
                break
        if not screen_ops:
            return
        for groups, baseline in hypotheses:
            screened = self._alpha_wave_damage(board, groups, [],
                                               offense_ops=screen_ops)
            if baseline - screened < 2.0:
                break
        else:
            return
        for candidate in candidates:
            kept = list(candidate.offense_ops)
            while kept and kept[0][0] == "deploy" and kept[0][1] == SI:
                kept.pop(0)
            candidate.offense_ops = kept

    def _alpha_wave_hypothesis(self, board, expected):
        """Plausible telegraphed-wave shapes, most damaging first.

        Returns a list of ``(spawn_groups, hp_delta)``: the worst single-stack
        spawn and the worst vanguard+body pair.  Both shapes matter: a rebuilt
        corner can hold a single stack while the phased pair crunches through,
        and a screen that stops one shape may be useless against the other.
        """
        corridor = [(int(x), int(y))
                    for x, y in getattr(self, "_alpha_tell_tiles", [])]
        # Model the opponent's OBSERVED unit mix (rail campaign): a pure
        # demolisher cannon never sends scouts, yet scout-shaped hypotheses
        # sim more raw damage and outrank the demo shape — so every
        # downstream consumer (patch menu, threat columns, screen sizing)
        # priced against a fictional wave and declined the responses that
        # beat the real one.  When the history is demo-dominant, the single
        # and pair hypotheses are built from DEMOLISHERS.
        opp_demos = sum(bounded_count(row.get(EI, 0), 4096)
                        for t, row in self._opp_mobile_spawns.items()
                        if int(t) < int(board.turn))
        opp_scouts = sum(bounded_count(row.get(PI, 0), 4096)
                         for t, row in self._opp_mobile_spawns.items()
                         if int(t) < int(board.turn))
        demo_dominant = opp_demos >= 8 and opp_demos >= 2 * max(1, opp_scouts)
        wave_unit = EI if demo_dominant else PI
        if demo_dominant:
            unit_cost = finite_number(board.cfg.stat(EI, False).cost_mp, 0.0,
                                      lower=0.0)
            if unit_cost > 0.0:
                expected = int(finite_number(board.opp_mp, 0.0, lower=0.0)
                               // unit_cost)
            if expected < 4:
                return []
        walls = {(s.x, s.y) for s in board.my_structs}
        walls.update((s.x, s.y) for s in board.opp_structs)
        open_spawns = [s for s in lanes.enemy_spawn_tiles()
                       if (int(s[0]), int(s[1])) not in walls]
        lengths = {}
        through = []
        for spawn in open_spawns:
            try:
                path = lanes.scout_path(walls, spawn)
            except Exception:
                continue
            if not path:
                continue
            lengths[spawn] = len(path)
            if corridor:
                near = min(min((int(px) - cx) ** 2 + (int(py) - cy) ** 2
                               for cx, cy in corridor)
                           for px, py in path)
                if near <= 2.0:
                    through.append(spawn)
        candidates = through if through else [s for s in open_spawns
                                              if s in lengths]
        if not candidates:
            return []
        best_single = None
        for spawn in candidates:
            groups = [((int(spawn[0]), int(spawn[1])), expected, wave_unit)]
            delta = self._alpha_wave_damage(board, groups, [])
            if best_single is None or delta > best_single[1]:
                best_single = (groups, delta)
        best_pair = None
        vanguard_n = max(3, expected // 3)
        body_n = expected - vanguard_n
        if body_n >= 4 and len(candidates) >= 2:
            # A crunch wave is a vanguard that self-destructs on the corner
            # defense plus a body arriving a few frames later through the
            # fresh hole.  Both halves must travel deep lanes: a short-path
            # vanguard arrives shieldless and alone.
            deep = sorted((s for s in candidates if lengths.get(s, 0) >= 8),
                          key=lambda s: lengths[s])
            by_length = []
            seen_lengths = set()
            for spawn in deep:
                if lengths[spawn] not in seen_lengths:
                    seen_lengths.add(lengths[spawn])
                    by_length.append(spawn)
            by_length = by_length[-8:]
            budget = 16
            for i, vanguard in enumerate(by_length):
                for body in by_length[i + 1:]:
                    gap = lengths[body] - lengths[vanguard]
                    if not 1 <= gap <= 8:
                        continue
                    if budget <= 0:
                        break
                    budget -= 1
                    groups = [((int(vanguard[0]), int(vanguard[1])),
                               vanguard_n, wave_unit),
                              ((int(body[0]), int(body[1])), body_n,
                               wave_unit)]
                    delta = self._alpha_wave_damage(board, groups, [])
                    if best_pair is None or delta > best_pair[1]:
                        best_pair = (groups, delta)
        # Demolisher-stack hypothesis (v93c).  online-replays3 game 34-6: the
        # t28 attack was TWELVE demolishers, not scouts — the scout-shaped
        # hypotheses simmed <2hp ("serious=0"), no reaction was offered, and
        # the stack chewed the corner for the game (19->7).  A massed demo
        # stack outranges upgraded turrets (r4.5 vs 3.5) and walks through
        # what stops any scout wave, so it must be priced as its own shape.
        best_demo = None
        demo_cost = finite_number(board.cfg.stat(EI, False).cost_mp, 0.0,
                                  lower=0.0)
        if demo_cost > 0.0 and not demo_dominant:  # already demo-shaped above
            expected_demo = int(finite_number(board.opp_mp, 0.0, lower=0.0)
                                // demo_cost)
            if expected_demo >= 6:
                for spawn in candidates:
                    groups = [((int(spawn[0]), int(spawn[1])),
                               expected_demo, EI)]
                    delta = self._alpha_wave_damage(board, groups, [])
                    if best_demo is None or delta > best_demo[1]:
                        best_demo = (groups, delta)
        hypotheses = [h for h in (best_single, best_pair, best_demo)
                      if h is not None]
        hypotheses.sort(key=lambda h: -h[1])
        return hypotheses

    def _alpha_corner_menu(self, board, left, corridor=()):
        """Affordable structural patches for the threatened corner, cheap first."""
        if left:
            wall_tiles = [(0, 13), (1, 13), (1, 12), (2, 11)]
            turret_tiles = [(2, 12), (2, 13), (3, 12), (3, 11), (2, 11)]
        else:
            wall_tiles = [(27, 13), (26, 13), (26, 12), (25, 11)]
            turret_tiles = [(25, 12), (25, 13), (24, 12), (24, 11), (25, 11)]
        own = {(s.x, s.y): s for s in board.my_structs}
        occupied = set(board.occupied)
        walls = [("build", FF, x, y) for x, y in wall_tiles
                 if (x, y) not in occupied]
        wall_upgrades = [("upg", None, s.x, s.y) for tile in wall_tiles
                         for s in (own.get(tile),)
                         if s is not None and s.t == FF and not s.up]
        turret_builds = []
        turret_upgrades = []
        for x, y in turret_tiles:
            existing = own.get((x, y))
            if existing is None and (x, y) not in occupied:
                turret_builds.append(("build", DF, x, y))
            elif existing is not None and existing.t == DF and not existing.up:
                turret_upgrades.append(("upg", None, x, y))
        menu = []
        if walls:
            menu.append(list(walls))
        if walls or wall_upgrades:
            menu.append(list(walls) + list(wall_upgrades))
        if turret_upgrades:
            menu.append(list(walls) + list(turret_upgrades))
        if turret_builds:
            menu.append(list(walls) + list(turret_builds))
        # Mouth stack (user-proposed): fresh SAME-TURN-UPGRADED walls at the
        # tiles right under the opened corridor absorb the vanguard's
        # self-destructs (15 dmg r1.5 each) so the crunch spends itself on
        # 2sp throwaways instead of the standing defense.  Same-turn build+
        # upgrade is legal, and upgrading a damaged base wall is an instant
        # +80hp heal for 1sp.  Fortress turret tiles are excluded so a wall
        # never squats a killzone spot.
        df_tiles = {(op[2], op[3]) for op in fortress_plan()
                    if op[0] == "build" and op[1] == DF}
        mouth = []
        for cx, _cy in corridor:
            tile = (min(max(int(cx), 0), 27), 13)
            if tile not in mouth:
                mouth.append(tile)
        corner_tile = (0, 13) if left else (27, 13)
        if corner_tile not in mouth:
            mouth.append(corner_tile)
        stack = []
        for x, y in mouth:
            if (x, y) in df_tiles:
                continue
            existing = own.get((x, y))
            if existing is None and (x, y) not in occupied:
                stack.append(("build", FF, x, y))
                stack.append(("upg", None, x, y))
            elif existing is not None and existing.t == FF and not existing.up:
                stack.append(("upg", None, x, y))
        if stack:
            menu.insert(0, list(stack))
            menu.append(list(stack) + list(walls) + list(wall_upgrades))
            # L / T lateral seals (v93e, user-directed): turrets only get a
            # few frames on a 500+-shield wave and get shaken off — the one
            # reliable answer is forcing the SELF-DESTRUCT.  A single mouth
            # wall dies to a stacked rush and the hole reopens; an L (3
            # walls: front + side + behind) or T (4 walls: three across +
            # one behind) keeps the corridor sealed locally after the front
            # wall falls, so the wave still cannot cross and spends itself.
            # All walls same-turn upgraded (120hp).  Sim-priced entries —
            # they fire only when the seal actually saves >=2hp.
            if corridor:
                seal_x = int(round(sum(x for x, _y in corridor)
                                   / float(len(corridor))))
                seal_x = min(max(seal_x, 1), 26)
                shapes = (
                    [(seal_x, 13), (seal_x + 1, 13), (seal_x, 12)],
                    [(seal_x, 13), (seal_x - 1, 13), (seal_x, 12)],
                    [(seal_x - 1, 13), (seal_x, 13), (seal_x + 1, 13),
                     (seal_x, 12)],
                    # two lines of 3 (v93f, user-directed): the answer to a
                    # PERMANENT 3-wide gap — plug first, and the second line
                    # behind it reinforces if the front is still being opened.
                    [(seal_x - 1, 13), (seal_x, 13), (seal_x + 1, 13),
                     (seal_x - 1, 12), (seal_x, 12), (seal_x + 1, 12)],
                    # full-width double line: match the corridor's own columns
                    # (a 4-wide gap outflanks a 3-wide seal)
                    [(c, y) for y in (13, 12) for c in sorted(
                        {min(max(int(cx), 1), 26) for cx, _cy in corridor})[:4]],
                )
                for shape in shapes:
                    entry = list(stack)
                    added = 0
                    for tile in shape:
                        if (tile in df_tiles
                                or not in_bounds(tile[0], tile[1])):
                            continue
                        existing = own.get(tile)
                        if existing is None and tile not in occupied:
                            entry.append(("build", FF, tile[0], tile[1]))
                            entry.append(("upg", None, tile[0], tile[1]))
                            added += 1
                        elif (existing is not None and existing.t == FF
                              and not existing.up):
                            entry.append(("upg", None, tile[0], tile[1]))
                            added += 1
                    if added:
                        menu.insert(1, entry)
        # Corridor-anchored turret plug (v93b).  The corner tiles above only
        # matter when the opened corridor IS a corner; the online-replays3
        # audit (2026-07-18) showed crunches coming down CENTER (x=14) and
        # mid-board (x=19) columns where castle mode keeps no standing
        # defense — there the wall-only mouth stack saved <2hp (nothing shoots
        # the wave) so no patch row was ever offered while 16-21-scout waves
        # took the game.  Anchor upgraded turrets one row behind the mouth at
        # the corridor's own column — the reactive analog of the deep-row that
        # blanks corner crunches point-blank.  Sim-priced like every entry.
        if corridor and stack:
            mean_x = int(round(sum(x for x, _y in corridor)
                               / float(len(corridor))))
            mean_x = min(max(mean_x, 1), 26)
            plug_builds = []
            plug_upgrades = []
            for x in (mean_x - 1, mean_x + 1, mean_x):
                tile = (x, 12)
                if tile in df_tiles:
                    continue
                existing = own.get(tile)
                if existing is None and tile not in occupied:
                    plug_builds.append(("build", DF, x, 12))
                    plug_upgrades.append(("upg", None, x, 12))
                elif existing is not None and existing.t == DF and not existing.up:
                    plug_upgrades.append(("upg", None, x, 12))
            if plug_builds or plug_upgrades:
                menu.insert(1, list(stack) + list(plug_builds))
                menu.insert(2, list(stack) + list(plug_builds)
                            + list(plug_upgrades))
        # Path-deflection walls (rail campaign, user routing principle:
        # "maintain the set of walls that pushes enemy units into the
        # gauntlet — the weakest corner/edge is the biggest problem").
        # ALL of rail's breaches land on the single uncovered edge tile
        # (9,4): its demos cross at x=18-19 and walk the open band down-left
        # past everything that shoots.  Entries seal the first legal tiles
        # of the opponent's RECORDED demo path inside our half (upstream
        # first, upgraded walls), so the reroute runs through the corner
        # gauntlet instead; the exact sim prices whether the deflection
        # actually saves hp before the row is ever offered.
        demo_path = set()
        for t in sorted(getattr(self, "_opp_demo_path_tiles", {}),
                        reverse=True)[:4]:
            demo_path |= {(int(x), int(y))
                          for (x, y) in self._opp_demo_path_tiles[t]
                          if int(y) <= 12}
        if demo_path:
            upstream = sorted(demo_path, key=lambda t: -t[1])
            for depth in (3, 5):
                entry = []
                for (x, y) in upstream:
                    if len(entry) >= 2 * depth:
                        break
                    if (x, y) in df_tiles:
                        continue
                    existing = own.get((x, y))
                    if existing is None and (x, y) not in occupied:
                        entry.append(("build", FF, x, y))
                        entry.append(("upg", None, x, y))
                    elif (existing is not None and existing.t == FF
                          and not existing.up):
                        entry.append(("upg", None, x, y))
                if entry:
                    menu.append(entry)
        full = (list(walls) + list(wall_upgrades) + list(turret_builds)
                + list(turret_upgrades))
        if full and full not in menu:
            menu.append(full)
        return menu

    def _alpha_wave_damage(self, board, spawn_groups, defense_ops,
                           offense_ops=()):
        """Exact-sim hp loss for the hypothesized wave against a patched board."""
        prep = resolve_my_plan(board, list(defense_ops), list(offense_ops))
        enemy_mobiles = []
        spent = 0.0
        for entry in spawn_groups:
            (x, y), number = entry[0], entry[1]
            unit = entry[2] if len(entry) > 2 else PI
            unit_hp = board.cfg.full_hp(unit, False)
            for index in range(int(number)):
                enemy_mobiles.append(
                    MSpec(int(x), int(y), unit, unit_hp, 2,
                          210000 + 1000 * len(enemy_mobiles) + index))
            spent += int(number) * finite_number(
                board.cfg.stat(unit, False).cost_mp, 0.0, lower=0.0)
        state = build_state(
            board.turn, prep, board.my_hp, board.opp_hp, board.opp_structs,
            enemy_mobiles, board.opp_sp,
            max(0.0, board.opp_mp - spent))
        _post, summary, _meta = simulate_action_phase_rs(
            state, board.cfg, max_frames=400, safe=True)
        return finite_number(summary.get("p1_hp_delta", 1.0e9), 1.0e9)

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

    def _update_crunch_bait(self, board):
        """Latch a bait corner after one corner-crunch breach.

        Corner rushers choose the flank that reads weakest, so the flank they
        just breached is the one they will keep probing while it stays weak.
        Keeping it deliberately weak-LOOKING and building the kill-box just
        BELOW the corner (walls, plus base turrets at y<=11 whose 4.5 range
        still covers the enemy-half approach tiles) steers every future wave
        into our strongest defense instead of splitting SP across two corners.
        """
        if self._crunch_bait_side == "off":
            return
        sides = {"left": 0, "right": 0}
        for tile, by_type in self._enemy_breach_counts.items():
            x, y = int(tile[0]), int(tile[1])
            total = sum(bounded_count(n, 4096) for n in by_type.values())
            if total >= 4 and y >= 11 and (x <= 1 or x >= 26):
                sides["left" if x <= 1 else "right"] += len(
                    self._enemy_breach_turns.get(tile, set())) or 1
        if self._crunch_bait_side is None:
            # Latch only on DEMONSTRATED weakness-seeking: two separate
            # crunches at the same corner.  One breach is not yet behavior;
            # this must generalize to the whole rusher family, not one
            # implementation's exact side-selection arithmetic.
            for side, hits in sides.items():
                if hits >= 2 and sides["left" if side == "right" else
                                       "right"] == 0:
                    self._crunch_bait_side = side
                    gamelib.debug_write(f"[cfr2] crunch bait latched: {side}")
            return
        # Self-verification: a crunch landing at the NON-bait corner
        # falsifies the steering assumption for this opponent.  Turn the
        # bait off permanently; both corners then get normal treatment.
        other = "left" if self._crunch_bait_side == "right" else "right"
        if sides[other] > 0:
            self._crunch_bait_side = "off"
            gamelib.debug_write("[cfr2] crunch bait falsified: off")

    def _apply_crunch_bait(self, candidates, board):
        """Suppress bait-window turret work; append the below-window kill-box."""
        left = self._crunch_bait_side == "left"
        window = {(x, y) for x in ((1, 2, 3) if left else (24, 25, 26))
                  for y in (12, 13)}
        if left:
            killbox = [("build", FF, 0, 13), ("build", FF, 1, 13),
                       ("build", FF, 1, 12), ("build", FF, 2, 11),
                       ("build", DF, 3, 11), ("build", DF, 3, 10),
                       ("build", DF, 4, 10), ("build", DF, 4, 11)]
        else:
            killbox = [("build", FF, 27, 13), ("build", FF, 26, 13),
                       ("build", FF, 26, 12), ("build", FF, 25, 11),
                       ("build", DF, 24, 11), ("build", DF, 24, 10),
                       ("build", DF, 23, 10), ("build", DF, 23, 11)]
        occupied = set(board.occupied)
        killbox = [op for op in killbox if (op[2], op[3]) not in occupied]
        for candidate in candidates:
            kept = []
            for op in candidate.defense_ops:
                if (len(op) >= 4 and op[0] == "upg"
                        and (int(op[2]), int(op[3])) in window):
                    # Never UPGRADE inside the census window the rusher reads:
                    # upgraded turrets are its primary count, and base range
                    # (4.5 vs 3.5) covers the approach better anyway.  Builds
                    # stay — base turrets in-window are real defense that
                    # reads weak.
                    continue
                kept.append(op)
            candidate.defense_ops = kept + list(killbox)

    def _attrition_mode(self, board):
        """Value structure grind at face value once breaching has stalled out.

        The repair-aware discount (v88) correctly zeroes futile siege value
        turn-by-turn, but it is blind to attrition: against a 50-75-turret
        wall no row ever breaches, every grind row prices as worthless, CFR
        holds, and the bank decays 25%/turn to nothing (observed online: 397
        and 756 MP spoiled in total-paralysis losses).  When the bank has been
        saturated for a while, nothing has breached for many turns, and we do
        not hold a winning position, draining the opponent's SP through
        sustained structure damage IS the plan, so the discount turns off.
        Purely state-based; resets as soon as a breach lands.
        """
        turn = int(board.turn)
        if turn < 15:
            return False
        if finite_number(board.my_hp, 0.0) > finite_number(board.opp_hp, 0.0):
            return False
        last_breach = -1
        for prior, row in self._our_breach_by_turn.items():
            if int(prior) > last_breach and sum(
                    bounded_count(n, 4096) for n in row.values()) > 0:
                last_breach = int(prior)
        if turn - last_breach <= 10:
            return False
        income = finite_number(self.simcfg.mp_income(turn), 0.0, lower=0.0)
        saturated = finite_number(board.my_mp, 0.0, lower=0.0) >= 3.0 * income
        if not saturated:
            return False
        if not self._attrition_since:
            self._attrition_since = turn
        return True

    _SPECIAL_ROW_FAMILIES = (
        "tell_patch", "tell_intercept", "tell_counter_scouts",
        "tell_demo_screen", "strike_window", "shield_tour",
        "corner_demo_rush", "scout_seal_crack")

    def _choose_grouped_action(self, policy, candidates, preps, random_unit):
        """Inverse-CDF sample over INTENT GROUPS, then argmax inside the group."""
        if not policy:
            return 0
        groups = {}
        order = []
        for i, probability in enumerate(policy):
            if i >= len(preps) or i >= len(candidates):
                break
            deploys = tuple(sorted(
                (op[1], op[2], op[3], op[4]) for op in preps[i].ops
                if op[0] == "deploy"))
            label = candidates[i].label
            family = next((f for f in self._SPECIAL_ROW_FAMILIES
                           if label.startswith(f)), "")
            key = (deploys, family)
            if key not in groups:
                groups[key] = []
                order.append(key)
            groups[key].append((i, max(0.0, float(probability))))
        if not order:
            return 0
        target = min(max(float(random_unit), 0.0), 0.9999999999999999)
        acc = 0.0
        chosen_key = order[-1]
        for key in order:
            acc += sum(p for _i, p in groups[key])
            if target < acc:
                chosen_key = key
                break
        members = groups[chosen_key]
        return max(members, key=lambda ip: (ip[1], -ip[0]))[0]

    def _payoff_matrix(self, preps, columns, enemy_structs, enemy_sp, board, should_stop):
        matrix = []
        # Pre-action enemy structure value is identical across all cells (rows differ
        # only in OUR plan; columns share enemy_structs), so compute it once.  It lets
        # the value function price siege damage net of the opponent's rebuild capacity.
        pre_opp_sv = None
        if preps and columns and not self._attrition_mode(board):
            base = build_state(board.turn, preps[0], board.my_hp, board.opp_hp,
                               enemy_structs, columns[0].mobiles, enemy_sp,
                               columns[0].mp_left)
            pre_opp_sv = self.valuefn._struct_value(base.structures, 2)
        for prep in preps:
            row = []
            for column in columns:
                if should_stop():
                    return matrix, False
                state = build_state(board.turn, prep, board.my_hp, board.opp_hp, enemy_structs,
                                    column.mobiles, enemy_sp, column.mp_left)
                post, summary, _meta = simulate_action_phase_rs(
                    state, self.simcfg, max_frames=200, safe=True)
                row.append(self.valuefn.score(post, summary, prep.n_mobiles, pre_opp_sv))
            matrix.append(row)
        return matrix, bool(matrix and all(len(row) == len(columns) for row in matrix))

    # ---- last-resort legal move ------------------------------------------
    def safe_fallback(self, game_state):
        try:
            game_state.attempt_spawn(self.sh_turret, [[3, 12], [24, 12], [13, 11], [14, 11]])
            game_state.attempt_spawn(self.sh_wall, [[0, 13], [27, 13], [13, 12], [14, 12]])
            game_state.attempt_upgrade([[3, 12], [24, 12]])
        except Exception:
            pass

    def on_action_frame(self, turn_string):
        try:
            state = json.loads(turn_string)
            events = state.get("events", {})
            turn_info = state.get("turnInfo", [])
            turn = _bounded_int(turn_info[1] if len(turn_info) >= 2 else -1, -1, -1, 10000)
            breach_ids = self._enemy_breach_ids.setdefault(turn, set())
            our_breach_ids = self._our_breach_ids.setdefault(turn, set())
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
                if unit_type not in (PI, EI, SI):
                    continue
                if owner == 1:
                    if uid not in our_breach_ids:
                        our_breach_ids.add(uid)
                        row = self._our_breach_by_turn.setdefault(
                            turn, {PI: 0, EI: 0, SI: 0})
                        row[unit_type] = bounded_count(row.get(unit_type, 0) + 1, 4096)
                    continue
                if owner != 2 or uid in breach_ids:
                    continue
                breach_ids.add(uid)
                self._last_enemy_breach_turn = max(
                    int(getattr(self, "_last_enemy_breach_turn", -10000)), turn)
                by_type = self._enemy_breach_counts.setdefault(loc, {})
                by_type[unit_type] = bounded_count(by_type.get(unit_type, 0) + 1, 4096)
                by_turn = self._enemy_breach_by_turn.setdefault(turn, {})
                by_turn[unit_type] = bounded_count(by_turn.get(unit_type, 0) + 1, 4096)
                self._enemy_breach_turns.setdefault(loc, set()).add(int(turn))
                if loc not in self.scored_on:
                    self.scored_on.append(loc)
                    self.scored_on = self.scored_on[-12:]
            if turn >= 0:
                path_tiles = self._opp_scout_path_tiles.setdefault(turn, set())
                demo_path_tiles = self._opp_demo_path_tiles.setdefault(turn, set())
                for move in events.get("move", []):
                    if len(move) < 6:
                        continue
                    try:
                        unit = int(move[3])
                        if unit not in (PI, EI) or int(move[5]) != 2:
                            continue
                        start = (int(move[0][0]), int(move[0][1]))
                        finish = (int(move[1][0]), int(move[1][1]))
                    except (TypeError, ValueError, IndexError):
                        continue
                    # demo paths recorded separately (user-directed, rail
                    # campaign): the SI screen decision needs to know WHERE
                    # the demolisher waves actually travel.
                    (path_tiles if unit == PI else demo_path_tiles).add(start)
                    (path_tiles if unit == PI else demo_path_tiles).add(finish)
                scout_counts = self._opp_scout_spawns.setdefault(turn, {})
                demo_counts = self._opp_demo_spawns.setdefault(turn, {})
                mobile_counts = self._opp_mobile_spawns.setdefault(turn, {PI: 0, EI: 0, SI: 0})
                seen_ids = self._opp_mobile_spawn_ids.setdefault(turn, set())
                our_seen_ids = self._our_mobile_spawn_ids.setdefault(turn, set())
                for spawn in events.get("spawn", []):
                    if len(spawn) < 4:
                        continue
                    loc, unit_type, _uid, owner = spawn[:4]
                    try:
                        unit_type = int(unit_type)
                        owner = int(owner)
                        if unit_type not in (PI, EI, SI):
                            continue
                        tile = (int(loc[0]), int(loc[1]))
                    except (TypeError, ValueError, IndexError):
                        continue
                    uid = str(_uid)
                    if owner == 1:
                        if uid not in our_seen_ids:
                            our_seen_ids.add(uid)
                            our_row = self._our_mobile_spawns.setdefault(
                                turn, {PI: 0, EI: 0, SI: 0})
                            our_row[unit_type] = bounded_count(
                                our_row.get(unit_type, 0) + 1, 4096)
                            if unit_type == SI:
                                self._our_si_spawns[turn] = bounded_count(
                                    self._our_si_spawns.get(turn, 0) + 1, 4096)
                            elif unit_type == EI:
                                tiles = self._our_demo_spawn_tiles.setdefault(turn, {})
                                tiles[tile] = bounded_count(tiles.get(tile, 0) + 1, 4096)
                            elif unit_type == PI:
                                tiles = self._our_scout_spawn_tiles.setdefault(turn, {})
                                tiles[tile] = bounded_count(tiles.get(tile, 0) + 1, 4096)
                        continue
                    if owner != 2:
                        continue
                    if uid in seen_ids:
                        continue
                    seen_ids.add(uid)
                    mobile_counts[unit_type] = mobile_counts.get(unit_type, 0) + 1
                    if unit_type == PI:
                        scout_counts[tile] = scout_counts.get(tile, 0) + 1
                    elif unit_type == EI:
                        demo_counts[tile] = demo_counts.get(tile, 0) + 1
                for attack in events.get("attack", []):
                    try:
                        if int(attack[3]) == SI and int(attack[6]) == 1:
                            self._our_si_attack_turns.add(turn)
                    except (TypeError, ValueError, IndexError):
                        continue
                death_ids = self._our_mobile_death_ids.setdefault(turn, set())
                for death in events.get("death", []):
                    try:
                        unit_type = int(death[1])
                        uid = str(death[2])
                        owner = int(death[3])
                    except (TypeError, ValueError, IndexError):
                        continue
                    if owner != 1 or unit_type not in (PI, EI, SI) or uid in death_ids:
                        continue
                    death_ids.add(uid)
                    row = self._our_mobile_deaths.setdefault(turn, {PI: 0, EI: 0, SI: 0})
                    row[unit_type] = bounded_count(row.get(unit_type, 0) + 1, 4096)
                destruct_ids = self._our_self_destruct_ids.setdefault(turn, set())
                for event in events.get("selfDestruct", []):
                    try:
                        unit_type = int(event[3])
                        uid = str(event[4])
                        owner = int(event[5])
                    except (TypeError, ValueError, IndexError):
                        continue
                    if owner != 1 or unit_type not in (PI, EI, SI) or uid in destruct_ids:
                        continue
                    destruct_ids.add(uid)
                    row = self._our_self_destructs.setdefault(
                        turn, {PI: 0, EI: 0, SI: 0})
                    row[unit_type] = bounded_count(row.get(unit_type, 0) + 1, 4096)
                if self._scout_recommit_target > 0:
                    spawned = bounded_count(
                        self._our_mobile_spawns.get(turn, {}).get(PI, 0), 4096)
                    if spawned >= self._scout_recommit_target:
                        self._scout_recommit_target = 0
                # The detector only needs a small rolling window.  Bounded telemetry is part of
                # the deadline guarantee even if a malformed engine repeats action frames.
                for old_turn in sorted(self._opp_mobile_spawns)[:-64]:
                    self._opp_scout_spawns.pop(old_turn, None)
                    self._opp_demo_spawns.pop(old_turn, None)
                    self._opp_mobile_spawns.pop(old_turn, None)
                    self._opp_mobile_spawn_ids.pop(old_turn, None)
                    self._opp_scout_path_tiles.pop(old_turn, None)
                    self._opp_demo_path_tiles.pop(old_turn, None)
                    self._enemy_breach_ids.pop(old_turn, None)
                    self._enemy_breach_by_turn.pop(old_turn, None)
                    self._our_si_spawns.pop(old_turn, None)
                    self._our_mobile_spawns.pop(old_turn, None)
                    self._our_mobile_spawn_ids.pop(old_turn, None)
                    self._our_mobile_deaths.pop(old_turn, None)
                    self._our_mobile_death_ids.pop(old_turn, None)
                    self._our_breach_by_turn.pop(old_turn, None)
                    self._our_breach_ids.pop(old_turn, None)
                    self._our_self_destructs.pop(old_turn, None)
                    self._our_self_destruct_ids.pop(old_turn, None)
                    self._our_si_attack_turns.discard(old_turn)
        except Exception:
            pass


if __name__ == "__main__":
    AlgoStrategy().start()
