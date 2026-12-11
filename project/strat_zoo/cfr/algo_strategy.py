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
import random
import signal
import sys
import time
import traceback
from pathlib import Path

import gamelib

from oracle.adapter import DF, PI, SI, apply_ops_live, build_state, read_board, resolve_my_plan
from oracle.cfr import choose_policy_action, solve_cfr_plus
from oracle.enumerator import Candidate, enumerate_candidates, fortress_plan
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
            self.valuefn = ValueFn(self.simcfg, self.params)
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
        result = solve_cfr_plus(
            matrix, weights, iterations, should_stop,
            finite_number(self.cfr.get("opponent_prior_mix", 0.15), 0.15,
                          lower=0.0, upper=1.0))
        if not result.policy:
            self.safe_fallback(game_state)
            return "empty-policy"
        rng = random.Random((self.seed * 1000003 + int(board.turn) * 9176) & 0x7FFFFFFF)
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
        self.params.enumeration["max_candidates"] = max(1, cap - 1)
        try:
            raw = enumerate_candidates(board, self.params, self.scored_on,
                                       self.simcfg.stat(1, False).shield_per_unit > 0
                                       or self.simcfg.stat(1, True).shield_per_unit > 0,
                                       enemy_structs, self._cannon_threshold(board.turn))
        finally:
            self.params.enumeration["max_candidates"] = old_cap
        # The enumerator's fortress/anchor/empty/reactive atoms ARE the row action space.  Do
        # not inherit a shared fortress here: doing so would make differently labelled rows
        # resolve to the identical plan and would invalidate the matrix game.
        candidates = [Candidate(list(c.defense_ops), list(c.offense_ops), c.label)
                      for c in raw[:max(1, cap - 1)]]
        # The interceptor counter remains an ordinary row rather than an irreversible
        # hard5-style takeover.  It is introduced only after the observable dense-upgrade
        # signature that makes this expensive, specialized macro relevant; otherwise the
        # one-ply evaluator values unused interceptors too highly (resource_weight is tuned
        # to zero in the inherited value function).
        if self._anti_jpaulson_active(board):
            anti = self._anti_jpaulson_candidate(board)
            seen = {(tuple(c.defense_ops), tuple(c.offense_ops)) for c in candidates}
            if (tuple(anti.defense_ops), tuple(anti.offense_ops)) not in seen:
                candidates.append(anti)
        return candidates[:cap]

    def _anti_jpaulson_active(self, board):
        if self.cfr.get("anti_jpaulson_always", False):
            return True
        j = self.params.jpaulson
        upgraded = sum(1 for s in board.opp_structs if getattr(s, "up", False))
        turrets = sum(1 for s in board.opp_structs if s.t == DF)
        return (upgraded >= _bounded_int(j.get("detect_min_upgraded", 11), 11, 1, 128)
                and turrets >= _bounded_int(j.get("detect_min_turrets", 6), 6, 1, 128))

    def _anti_jpaulson_candidate(self, board):
        j = self.params.jpaulson
        cap = mobile_cap(self.params)
        count = _bounded_int(j.get("intercept_base", 6), 6, 0, cap)
        count += int(finite_number(j.get("intercept_per_mp", 0.5), 0.5, lower=0.0)
                     * finite_number(board.opp_mp, 0.0, lower=0.0))
        count = min(count, _bounded_int(j.get("intercept_max", 20), 20, 0, cap))
        tiles = [tuple(t) for t in j.get("intercept_tiles", [[13, 0], [14, 0]])
                 if isinstance(t, (list, tuple)) and len(t) >= 2]
        if not tiles:
            tiles = [(13, 0), (14, 0)]
        offense = []
        for index, tile in enumerate(tiles):
            n = count // len(tiles) + (1 if index < count % len(tiles) else 0)
            if n > 0:
                offense.append(("deploy", SI, int(tile[0]), int(tile[1]), n))
        defense = list(fortress_plan())
        for tile in j.get("channel_turrets", []):
            if isinstance(tile, (list, tuple)) and len(tile) >= 2:
                defense.append(("build", DF, int(tile[0]), int(tile[1])))
                defense.append(("upg", None, int(tile[0]), int(tile[1])))
        return Candidate(defense, offense, "anti_jpaulson_interceptor")

    def _columns(self, board):
        samples = sample_opponents(board, self.params)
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
