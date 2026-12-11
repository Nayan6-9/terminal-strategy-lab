"""Adaptive deterministic one-step scenario selector for Terminal's simultaneous turn.

Each turn is treated as a small normal-form game.  Rows are resolved macro-actions,
columns include both mobile threats and stationary defense responses, and every
matrix cell is an exact action-phase simulation. Public repeated motifs reweight
the scenarios; a deterministic selector commits one row. The whole turn retains
the inherited soft deadline, hard alarm, and legal safe fallback.
"""
from __future__ import annotations

import json
import os
import signal
import sys
import time
import traceback
from collections import Counter
from pathlib import Path

import gamelib

from oracle.adapter import DF, EI, FF, PI, SI, apply_ops_live, build_state, read_board, resolve_my_plan
from oracle.enumerator import Candidate, enumerate_candidates, fortress_plan
from oracle.intelligence import OpponentIntelligence
from oracle import lanes
from oracle.observed_wave import ObservedWaveTracker
from oracle.opponent_model import (OppSample, observed_repeated_scout_sample,
                                   predict_defense, sample_opponents)
from oracle.params import Params
from oracle.responses import (stationary_responses, turret_band_plan,
                              turret_carpet_plan, wall_closure_plan)
from oracle.safety import bounded_affordable, bounded_count, finite_number, mobile_cap
from oracle.scout_control import veto_zero_static_control_rows
from oracle.value import ValueFn, payoff_stats, select_one_step_scenario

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


def _dedupe_resolved_candidates(candidates, preps):
    """Retain the first candidate for each exact executable action signature.

    Base-fire precedes upgraded fortress candidates, so an unaffordable upgrade does not consume a
    row slot merely because its source plan differs. Once the upgrade resolves, its signature is
    distinct and both legal choices remain available to the scenario selector.
    """
    if len(candidates) != len(preps):
        return candidates, preps
    seen = set()
    unique_candidates, unique_preps = [], []
    for candidate, prep in zip(candidates, preps):
        if prep.sig in seen:
            continue
        seen.add(prep.sig)
        unique_candidates.append(candidate)
        unique_preps.append(prep)
    return unique_candidates, unique_preps


class AlgoStrategy(gamelib.AlgoCore):
    def __init__(self):
        super().__init__()
        self.seed = _bounded_int(os.environ.get("TERMINAL_SEED", 1337), 1337, 0, 2**31 - 1)
        self.scored_on = []
        self.waves_fired = 0
        # This is a one-step scenario feature, never a hard-coded takeover. The copied hard5
        # sawtooth state gates the expensive specialist macro to the cannon family only.
        self.jpaulson_mode = False
        self.jpaulson_armed = False
        self._opp_mp_prev = None
        self._opp_dumps = 0
        self._jp_next_cannon_mp = None
        self._ready = False
        self.turn_budget_s = 8.0
        self.hard_turn_s = 35.0
        self._alarm_after_s = 33.0
        self._turn_times = []
        self.intelligence = None
        self.observed_waves = None

    def on_game_start(self, config):
        self.config = config
        try:
            self.params = Params.load()
            self.cfr = dict(self.params.raw.get("cfr", {}))
            self.seed = _bounded_int(
                os.environ.get("TERMINAL_SEED", self.cfr.get("seed", self.seed)),
                self.seed, 0, 2**31 - 1)
            self.simcfg = SimConfig(raw=config)
            self.valuefn = ValueFn(self.simcfg, self.params)
            self.intelligence = OpponentIntelligence(self.params.raw.get("intelligence", {}))
            self.observed_waves = ObservedWaveTracker(
                self.params.raw.get("observed_wave", {}))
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
            gamelib.debug_write(
                f"[scenario-selector] backend={self._backend} budget={self.turn_budget_s:.2f}s")
        except Exception:
            self._ready = False
            gamelib.debug_write("[scenario-selector] startup failure:\n" +
                                traceback.format_exc()[:1500])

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
                raise RuntimeError("scenario selector setup was incomplete")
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
            gamelib.debug_write("[scenario-selector] turn failure:\n" +
                                traceback.format_exc()[:1500])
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
            gamelib.debug_write("[scenario-selector] nonstandard turn failure:\n" +
                                traceback.format_exc()[:1500])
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
            gamelib.debug_write(f"[scenario-selector] t={game_state.turn_number if game_state else '?'} "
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
        if self.observed_waves is not None:
            self.observed_waves.finalize_before(board.turn)
        self.intelligence.update_board(board)
        self._update_jpaulson_detection(board)
        opening = self._opening_prior(board)
        if opening is not None:
            prepared = resolve_my_plan(board, opening.defense_ops, opening.offense_ops,
                                       max_mobiles=mobile_cap(self.params))
            apply_ops_live(game_state, prepared.ops)
            return f"{opening.label} offline-long-horizon-prior"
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
        candidates, preps = _dedupe_resolved_candidates(kept, preps)
        safe_idx = next((i for i, c in enumerate(candidates)
                         if c.label == "fortress_basefire+hold"), 0)
        if not preps or should_stop():
            self.safe_fallback(game_state)
            return "deadline-before-prep"

        columns = self._columns(board, enemy_structs, enemy_sp)
        if not columns:
            columns = [OppSample([], board.opp_mp, "threat_bank", belief_weight=1.0)]
        preps, candidates = self._fit_matrix_budget(preps, candidates, safe_idx, len(columns))
        safe_idx = next((i for i, c in enumerate(candidates)
                         if c.label == "fortress_basefire+hold"), 0)
        matrix, complete = self._payoff_matrix(preps, columns, enemy_structs, enemy_sp, board,
                                                should_stop)
        if not complete:
            # Missing cells must never be interpreted as a zero payoff.  The already-resolved
            # The base-fire fortress row is exact, legal, and is the only deadline policy here.
            apply_ops_live(game_state, preps[safe_idx].ops)
            return "deadline-matrix-safe-row"

        weights = [getattr(column, "belief_weight", 1.0) for column in columns]
        row_stats = {index: payoff_stats(row, weights) for index, row in enumerate(matrix)}
        tau = self.intelligence.security_tau(board.turn)
        # Strategy-only ablation hook for the local scenario frontier. It never reads a game stat and
        # remains deterministic; production uses the evidence-conditioned value above.
        tau_override = os.environ.get("TERMINAL_ADAPTIVE_TAU")
        if tau_override is not None:
            tau = finite_number(tau_override, tau, lower=0.0, upper=1.0)
        # Validate only a large all-Scout row that the selector is about to commit. The previous
        # eager form simulated every Scout candidate even on hold turns, adding pure tiebreak
        # latency.  If the chosen row fails, remove it and ask the same deterministic selector for
        # the next row; therefore no zero/zero Scout row can be committed, with zero extra cells
        # when the preliminary choice is not a large all-Scout wave.
        eligible_stats = dict(row_stats)
        vetoed = set()
        while eligible_stats:
            if should_stop():
                apply_ops_live(game_state, preps[safe_idx].ops)
                return "deadline-before-scout-control-safe-row"
            decision = select_one_step_scenario(eligible_stats, tau)
            proposed = decision.best_idx
            rejected = self._scout_static_control_vetoes(
                preps, board, should_stop, safe_idx, candidate_indices=(proposed,))
            # The static-control helper deliberately fails open on a soft deadline so it never
            # invents a veto from an incomplete rollout.  At the commit boundary, however, an
            # expired search budget must retain the inherited safe-row policy rather than treating
            # that empty veto set as approval for a searched attack.
            if should_stop():
                apply_ops_live(game_state, preps[safe_idx].ops)
                return "deadline-scout-control-safe-row"
            if proposed not in rejected:
                break
            vetoed.add(proposed)
            eligible_stats.pop(proposed, None)
        if not eligible_stats:
            eligible_stats = {safe_idx: row_stats[safe_idx]}
            decision = select_one_step_scenario(eligible_stats, tau)
        chosen = max(0, min(decision.best_idx, len(preps) - 1))
        apply_ops_live(game_state, preps[chosen].ops)
        if "cannon" in candidates[chosen].label and preps[chosen].n_mobiles > 0:
            self.waves_fired += 1
        scout_repeats = self.intelligence.count("mobile_scout")
        demo_repeats = self.intelligence.count("mobile_demolisher")
        return (f"{candidates[chosen].label} cells={len(preps) * len(columns)} "
                f"m={len(preps)}x{len(columns)} "
                f"selector_tau={tau:.2f} eligible={len(decision.eligible)} veto={len(vetoed)} "
                f"intel=scout{scout_repeats}/demo{demo_repeats} "
                f"ev={decision.best_ev:.1f} worst={row_stats[chosen][1]:.1f} ok")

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

    def _opening_prior(self, board):
        """Choose the replay-derived turn-zero prior before evidence exists.

        A one-ply structure score is not a long-horizon opening evaluator.  The
        environment hook exists only for isolated local ablations; plan legality
        and all costs still resolve against the live config.
        """
        if int(board.turn) != 0:
            return None
        default = self.params.raw.get("intelligence", {}).get(
            "opening_mode", "pantheon_carpet")
        mode = str(os.environ.get("TERMINAL_ADAPTIVE_OPENING", default)).lower()
        if mode in ("matrix", "search", "off"):
            return None
        count = _bounded_int(self.params.raw.get("intelligence", {}).get(
            "opening_interceptors", 0), 0, 0, mobile_cap(self.params))
        screen = []
        if count:
            left = count // 2
            if left:
                screen.append(("deploy", SI, 4, 9, left))
            if count - left:
                screen.append(("deploy", SI, 23, 9, count - left))
        suffix = "+screen" if screen else ""
        if mode in ("pantheon", "pantheon_carpet", "carpet"):
            return Candidate(turret_carpet_plan(), screen, f"opening_pantheon_carpet{suffix}")
        if mode in ("band", "turret_band"):
            return Candidate(turret_band_plan(), screen, f"opening_turret_band{suffix}")
        if mode in ("wall", "wall_closure"):
            return Candidate(wall_closure_plan(), screen, f"opening_wall_closure{suffix}")
        return Candidate(turret_carpet_plan(), screen, f"opening_pantheon_carpet{suffix}")

    def _candidates(self, board, enemy_structs):
        cap = _bounded_int(self.cfr.get("n_candidates", 20), 20, 4, 24)
        old_cap = self.params.enumeration.get("max_candidates", cap)
        old_bank_suppress = self.params.offense.get("bank_suppress_pokes", True)
        self.params.enumeration["max_candidates"] = max(1, cap - 1)
        # Between detected Edge5 waves, preserving our own large scout bank is inferior to the
        # hard5-style demolisher counterpoke that establishes an HP lead.  This is intentionally
        # scoped to the armed archetype; the baseline selector retains its verified banking
        # discipline against the wider field.
        if self._anti_jpaulson_active() and self.params.jpaulson.get("allow_counterpokes", True):
            self.params.offense["bank_suppress_pokes"] = False
        try:
            raw = enumerate_candidates(board, self.params, self.scored_on,
                                       self.simcfg.stat(1, False).shield_per_unit > 0
                                       or self.simcfg.stat(1, True).shield_per_unit > 0,
                                       enemy_structs, self._cannon_threshold(board.turn))
        finally:
            self.params.enumeration["max_candidates"] = old_cap
            self.params.offense["bank_suppress_pokes"] = old_bank_suppress
        # The enumerator's fortress/anchor/empty/reactive atoms ARE the row action space.  Do
        # not inherit a shared fortress here: doing so would make differently labelled rows
        # resolve to the identical plan and would invalidate the matrix game.
        candidates = self._adaptive_candidates(board, enemy_structs)
        candidates.extend(Candidate(list(c.defense_ops), list(c.offense_ops), c.label)
                          for c in raw)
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
        # Stable semantic de-duplication keeps the explicitly added responses while retaining
        # the inherited base-fire fortress safe row inside the bounded matrix.
        unique = []
        seen = set()
        for candidate in candidates:
            key = (tuple(candidate.defense_ops), tuple(candidate.offense_ops))
            if key in seen:
                continue
            seen.add(key)
            unique.append(candidate)
        safe = next((candidate for candidate in unique
                     if candidate.label == "fortress_basefire+hold"), None)
        chosen = unique[:cap]
        if safe is not None and safe not in chosen:
            chosen[-1] = safe
        return chosen

    def _adaptive_candidates(self, board, enemy_structs):
        """Missing opening families plus blocked-lane attack alternatives."""
        candidates = []
        if int(board.turn) == 0:
            candidates.extend([
                Candidate(turret_carpet_plan(), [], "opening_pantheon_carpet+hold"),
                Candidate(turret_band_plan(), [], "opening_turret_band+hold"),
                Candidate(wall_closure_plan(), [], "opening_wall_closure+hold"),
            ])

        cap = mobile_cap(self.params)
        scout_cost = finite_number(board.cfg.stat(PI, False).cost_mp, 0.0, lower=0.0)
        demo_cost = finite_number(board.cfg.stat(EI, False).cost_mp, 0.0, lower=0.0)
        scouts = bounded_affordable(board.my_mp, scout_cost, cap) if scout_cost > 0 else 0
        demos = bounded_affordable(board.my_mp, demo_cost, cap) if demo_cost > 0 else 0
        threshold = self._cannon_threshold(board.turn)
        if board.my_mp + 1e-9 >= threshold and scouts >= 2:
            left = scouts // 2
            candidates.append(Candidate(
                list(fortress_plan()),
                [("deploy", PI, 13, 0, left), ("deploy", PI, 14, 0, scouts - left)],
                "adaptive_adjacent_center_scouts"))

        if demos >= 2:
            walls = {(s.x, s.y) for s in board.my_structs}
            walls.update((s.x, s.y) for s in enemy_structs)
            coverage = lanes.turret_coverage(enemy_structs, board.cfg, player=2)
            lane = lanes.least_damage_lane(walls, coverage, lanes.my_spawn_tiles())
            tile = lane[0] if lane is not None else (14, 0)
            candidates.append(Candidate(
                list(fortress_plan()),
                [("deploy", EI, int(tile[0]), int(tile[1]), demos)],
                "adaptive_demolisher_breach"))

        return candidates

    def _anti_jpaulson_active(self):
        if self.cfr.get("anti_jpaulson_always", False):
            return True
        return self.jpaulson_mode or self.jpaulson_armed

    def _update_jpaulson_detection(self, board):
        """Port hard5's actual config-relative ``up >= 11 && dumps >= 3`` latch.

        The deployed source also requires six turrets and only detects in the opening.  Unlike
        hard5, the latch only admits/biases actions in the scenario selector.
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
            gamelib.debug_write(f"[scenario-selector] jpaulson pre-arm t={board.turn} up={upgraded} "
                                f"tur={turrets} dumps={self._opp_dumps}")
        if dense and cannon:
            self.jpaulson_mode = True
            gamelib.debug_write(f"[scenario-selector] jpaulson latch t={board.turn} up={upgraded} "
                                f"tur={turrets} dumps={self._opp_dumps}")

    def _jpaulson_cannon_imminent(self, board):
        if not self._anti_jpaulson_active():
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

    def _columns(self, board, enemy_structs, enemy_sp):
        mobile_samples = sample_opponents(
            board, self.params, include_jpaulson=self._jpaulson_cannon_imminent(board))
        for sample in mobile_samples:
            label = sample.label.lower()
            if "scout" in label or "flood" in label or "cannon" in label:
                sample.motif = "mobile_scout"
            elif "demo" in label:
                sample.motif = "mobile_demolisher"
            elif "bank" in label or "none" in label:
                sample.motif = "stationary_bank"
            sample.belief_weight *= self.intelligence.attention(sample.motif)

        response_cfg = self.params.raw.get("stationary_responses", {})
        projected = stationary_responses(
            board, enemy_structs, enemy_sp, self.intelligence, response_cfg)
        stationary_samples = [OppSample(
            [], board.opp_mp, response.label, adversarial=True,
            belief_weight=response.belief_weight, structures=response.structures,
            sp_left=response.sp_left, motif=response.motif)
            for response in projected]
        # Preserve mobile diversity while guaranteeing that all stationary counter-build families
        # reach the matrix before its hard column cap.  A confirmed repeated public Scout wave
        # replaces the last generic mobile entry rather than growing the matrix.
        mobile_cap_columns = _bounded_int(
            self.cfr.get("n_mobile_columns", 6), 6, 1, 16)
        repeated = (self.observed_waves.repeated_pure_scout_wave(board.turn)
                    if self.observed_waves is not None else None)
        observed = (observed_repeated_scout_sample(board, self.params, repeated)
                    if repeated is not None else None)
        if observed is not None:
            generic = [index for index, sample in enumerate(mobile_samples[:mobile_cap_columns])
                       if sample.label != "threat_jpaulson_cannon"]
            if generic:
                mobile_samples[generic[-1]] = observed
            elif mobile_samples[:mobile_cap_columns]:
                mobile_samples[mobile_cap_columns - 1] = observed
        capped_mobile = mobile_samples[:mobile_cap_columns]
        samples = capped_mobile + stationary_samples
        requested = self.cfr.get("threat_columns", [])
        if not isinstance(requested, list) or not requested or "all" in requested:
            kept = samples
        else:
            requested = [str(token).lower() for token in requested]
            kept = [sample for sample in samples
                    if any(token in sample.label.lower() for token in requested)] or samples[:1]
            # A hand-selected historical threat list may not know the new
            # label.  Keep the observed adversarial column by replacing (not
            # appending to) the last selected generic mobile entry.
            if observed is not None and not any(sample is observed for sample in kept):
                generic = [index for index, sample in enumerate(kept)
                           if any(sample is mobile for mobile in capped_mobile)
                           and sample.label != "threat_jpaulson_cannon"]
                if generic:
                    kept[generic[-1]] = observed
        n_columns = _bounded_int(self.cfr.get("n_threat_columns", len(kept)),
                                 len(kept), 1, 24)
        result = list(kept[:n_columns])
        # Enforce the observed-wave guarantee after the global cap as well.  Small ablation/tuning
        # caps can otherwise truncate the replacement made above before it reaches the matrix.
        # Exact repeated public evidence takes the final slot deterministically; the list length
        # and rollout budget remain unchanged.
        if observed is not None and not any(sample is observed for sample in result):
            result[-1] = observed
        return result

    def _scout_static_control_vetoes(self, preps, board, should_stop, safe_idx,
                                     candidate_indices=None):
        """Fail-open exact control check against the live observed enemy board.

        This is intentionally a separate action-phase rollout from the matrix:
        no predicted opponent structures and no enemy mobiles enter the check.
        It runs only after the normal matrix is complete and before the selector chooses
        a commit, so an alarm or simulator failure restores inherited behavior.
        """
        controls = self.params.raw.get("scout_static_control", {})
        if not isinstance(controls, dict) or not bool(controls.get("enable", True)):
            return set()
        minimum = _bounded_int(controls.get("min_scouts", 8), 8, 0,
                               mobile_cap(self.params))
        if minimum <= 0:
            return set()

        def simulate(prep):
            state = build_state(board.turn, prep, board.my_hp, board.opp_hp,
                                board.opp_structs, [], board.opp_sp, board.opp_mp)
            post, summary, _meta = simulate_action_phase_rs(
                state, self.simcfg, max_frames=200, safe=True)
            return post, summary

        if candidate_indices is None:
            indices = list(range(len(preps)))
        else:
            indices = sorted({int(index) for index in candidate_indices
                              if 0 <= int(index) < len(preps)})
        selected = [preps[index] for index in indices]
        protected_local = tuple(position for position, index in enumerate(indices)
                                if index == safe_idx)
        local_vetoes = veto_zero_static_control_rows(
            selected, board.opp_structs, minimum, simulate, should_stop=should_stop,
            protected=protected_local)
        return {indices[position] for position in local_vetoes}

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
                projected_structs = (column.structures if column.structures is not None
                                     else enemy_structs)
                projected_sp = enemy_sp if column.sp_left is None else column.sp_left
                walls = {(s.x, s.y) for s in prep.structs}
                walls.update((s.x, s.y) for s in projected_structs)
                coverage = lanes.turret_coverage(projected_structs, board.cfg, player=2)
                unreachable_scouts = 0
                scout_spawns = Counter((mobile.x, mobile.y) for mobile in prep.mobiles
                                       if mobile.t == PI)
                for spawn, count in scout_spawns.items():
                    _damage, reached, _length = lanes.path_damage(walls, coverage, spawn)
                    if not reached:
                        unreachable_scouts += count
                state = build_state(board.turn, prep, board.my_hp, board.opp_hp,
                                    projected_structs, column.mobiles, projected_sp,
                                    column.mp_left)
                post, summary, _meta = simulate_action_phase_rs(
                    state, self.simcfg, max_frames=200, safe=True)
                row.append(self.valuefn.score(post, summary, prep.n_mobiles,
                                              unreachable_scouts=unreachable_scouts,
                                              n_my_scouts=sum(scout_spawns.values())))
            matrix.append(row)
        return matrix, bool(matrix and all(len(row) == len(columns) for row in matrix))

    # ---- last-resort legal move ------------------------------------------
    def safe_fallback(self, game_state):
        try:
            game_state.attempt_spawn(self.sh_turret, [[3, 12], [24, 12], [13, 11], [14, 11]])
            game_state.attempt_spawn(self.sh_wall, [[0, 13], [27, 13], [13, 12], [14, 12]])
            game_state.attempt_spawn(self.sh_scout, [14, 0], 1)
        except Exception:
            pass

    def on_action_frame(self, turn_string):
        try:
            state = json.loads(turn_string)
            if self.intelligence is not None:
                self.intelligence.observe_action_frame(state)
            if self.observed_waves is not None:
                self.observed_waves.observe_action_frame(state)
            for breach in state.get("events", {}).get("breach", []):
                if len(breach) >= 5 and breach[4] == 2:
                    loc = (int(breach[0][0]), int(breach[0][1]))
                    if loc not in self.scored_on:
                        self.scored_on.append(loc)
                        self.scored_on = self.scored_on[-12:]
        except Exception:
            pass


if __name__ == "__main__":
    AlgoStrategy().start()
