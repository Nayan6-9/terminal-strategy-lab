"""Student-of-Games-style Terminal research prototype.

Each turn resolves our macro candidates against a fixed set of opponent threat columns using the
bundled Rust simulator.  A small regret-matching game solver selects a row, then projects only a
few equilibrium-supported rows one action phase forward.  Planning is anytime and capped below
the 15-second soft deadline; exceptions and the independent hard watchdog always submit a legal
two-line command payload.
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

from oracle.adapter import EF, apply_ops_live, read_board, resolve_my_plan
from oracle.enumerator import enumerate_candidates
from oracle.opponent_model import predict_defense, sample_opponents
from oracle.params import Params
from oracle.safety import finite_number
from oracle.sog_search import choose
from oracle.value import ValueFn

sys.path.insert(0, str(Path(__file__).resolve().parent / "simlib"))
from compiled_core import backend as sim_backend, core_available  # noqa: E402
from config_sim import SimConfig  # noqa: E402


class _TurnDeadline(RuntimeError):
    """An alarm exception which the simulator must not convert into a slow fallback."""
    _terminal_deadline = True


class AlgoStrategy(gamelib.AlgoCore):
    """A self-contained, deadline-safe AlgoCore implementation."""

    def __init__(self):
        super().__init__()
        self.seed = int(os.environ.get("TERMINAL_SEED", "1337"))
        random.seed(self.seed)
        self._ready = False
        self.turn_budget_s = 1.0
        self.alarm_after_s = 14.5
        self.hard_turn_s = 35.0
        self.scored_on = []

    def on_game_start(self, config):
        self.config = config
        try:
            self.params = Params.load()
            self.params.search["seed"] = self.seed
            self.simcfg = SimConfig(raw=config)
            self.valuefn = ValueFn(self.simcfg, self.params)
            units = config.get("unitInformation", [])
            if len(units) < 6:
                raise ValueError("expected the six Terminal unit definitions")
            self.sh_wall, self.sh_turret, self.sh_interceptor = (
                units[0]["shorthand"], units[2]["shorthand"], units[5]["shorthand"])

            timing = config.get("timingAndReplay", {})
            soft_s = finite_number(timing.get("waitTimeBotSoft", 15000), 15000, lower=0.0) / 1000.0
            self.hard_turn_s = max(0.05, finite_number(
                timing.get("waitTimeBotMax", 35000), 35000, lower=50.0) / 1000.0)
            reserve = finite_number(self.params.safety.get("submit_reserve_s", 0.75), 0.75,
                                    lower=0.05, upper=self.hard_turn_s)
            cap = min(
                finite_number(self.params.search.get("turn_budget_cap_s", 14.0), 14.0,
                              lower=0.05, upper=14.0),
                finite_number(self.params.search.get("deadline_s", 14.0), 14.0,
                              lower=0.05, upper=14.0),
            )
            fraction = finite_number(self.params.search.get("watchdog_frac", 0.72), 0.72,
                                     lower=0.05, upper=1.0)
            self.turn_budget_s = max(0.01, min(cap, soft_s * fraction, self.hard_turn_s - reserve))
            alarm_reserve = finite_number(self.params.safety.get("alarm_reserve_s", 0.5), 0.5,
                                          lower=0.05, upper=self.hard_turn_s)
            # This is intentionally independent of the configured soft value: the prototype's
            # contract is never to spend more than fifteen seconds planning.
            self.alarm_after_s = max(0.01, min(14.75, self.hard_turn_s - alarm_reserve))

            core_available()  # load the Rust extension outside the turn deadline
            self.backend = sim_backend()
            self._ready = True
            gamelib.debug_write(f"[sog] backend={self.backend} budget={self.turn_budget_s:.2f}s")
        except Exception:
            self._ready = False
            gamelib.debug_write("[sog] startup error:\n" + traceback.format_exc()[:1200])

    def on_turn(self, turn_state):
        """Run planning inside two independent safety boundaries and always emit a command."""
        started = time.monotonic()
        game_state, note = None, "empty-fallback"
        alarm_state = self._arm_alarm()
        try:
            # Constructor is deliberately inside the boundary: malformed turn JSON still gets an
            # empty legal response rather than raising before submission.
            game_state = gamelib.GameState(self.config, turn_state)
            game_state.suppress_warnings(True)
            if not self._ready:
                raise RuntimeError("startup was incomplete")
            note = self._plan_turn(game_state, started)
        except _TurnDeadline:
            note = "deadline-fallback"
            if game_state is not None:
                self._safe_fallback(game_state)
        except Exception:
            note = "error-fallback"
            gamelib.debug_write("[sog] turn error:\n" + traceback.format_exc()[:1200])
            if game_state is not None:
                self._safe_fallback(game_state)
        finally:
            self._disarm_alarm(alarm_state)
            self._submit_safely(game_state)
        try:
            gamelib.debug_write(f"[sog] t={getattr(game_state, 'turn_number', '?')} {note} "
                                f"{(time.monotonic() - started) * 1000:.0f}ms")
        except Exception:
            pass

    def _plan_turn(self, game_state, started):
        deadline = started + self.turn_budget_s

        def should_stop():
            return time.monotonic() >= deadline

        board = read_board(game_state, self.simcfg)
        if should_stop():
            self._safe_fallback(game_state)
            return "deadline-before-enumeration"
        enemy_structs, enemy_sp, enemy_mp = predict_defense(board, self.params)
        shielded = self.simcfg.stat(EF, False).shield_per_unit > 0 or \
            self.simcfg.stat(EF, True).shield_per_unit > 0
        cannon_gate = self.simcfg.mp_income(board.turn) * finite_number(
            self.params.search.get("cannon_income_multiple", 3.0), 3.0, lower=0.0)
        candidates = enumerate_candidates(board, self.params, self.scored_on, shielded,
                                           enemy_pred=enemy_structs, cannon_threshold=cannon_gate)
        candidate_cap = int(finite_number(self.params.search.get("n_candidates", len(candidates)),
                                           len(candidates), lower=1.0, upper=float(len(candidates))))
        candidates = candidates[:candidate_cap]
        if should_stop() or not candidates:
            self._safe_fallback(game_state)
            return "deadline-or-no-candidates"

        cap = self.params.safety.get("max_mobiles_per_player", 160)
        preps = [resolve_my_plan(board, c.defense_ops, c.offense_ops, max_mobiles=cap)
                 for c in candidates]
        samples = sample_opponents(board, self.params, enemy_sp, enemy_mp)
        # A hold row exists in the enumerator.  Prefer fortress+hold for any incomplete matrix,
        # otherwise the first resolved candidate remains a legal no-crash fallback.
        safe_index = next((i for i, c in enumerate(candidates)
                           if c.label == "fortress+hold"), 0)
        result = choose(preps, candidates, board, enemy_structs, samples,
                        self.valuefn, self.simcfg, self.params, should_stop, safe_index)
        chosen = preps[max(0, min(result.index, len(preps) - 1))]
        apply_ops_live(game_state, chosen.ops)
        return f"{result.note} r={result.rollouts} {candidates[result.index].label}"

    def _safe_fallback(self, game_state):
        """Cheap legal defense used only if search cannot finish; affordability stays in gamelib."""
        try:
            game_state.attempt_spawn(self.sh_turret, [[3, 12], [24, 12]])
            game_state.attempt_spawn(self.sh_wall, [[0, 13], [27, 13], [3, 13], [24, 13]])
            game_state.attempt_upgrade([[3, 12], [24, 12]])
            # Interceptors are defensive and remain harmless if no MP is available.
            game_state.attempt_spawn(self.sh_interceptor, [13, 0], 2)
        except Exception:
            pass

    def on_action_frame(self, turn_string):
        """Retain a tiny, bounded breach trace for the reactive defense macro action."""
        try:
            events = json.loads(turn_string).get("events", {})
            for breach in events.get("breach", []):
                if len(breach) < 5 or int(breach[4]) != 2:
                    continue  # player 2 is the live enemy; it scored on our bottom side
                loc = (int(breach[0][0]), int(breach[0][1]))
                if loc not in self.scored_on:
                    self.scored_on.append(loc)
            del self.scored_on[:-12]
        except Exception:
            pass

    def _arm_alarm(self):
        if not hasattr(signal, "setitimer") or not hasattr(signal, "SIGALRM"):
            return None
        try:
            old_handler, old_timer = signal.getsignal(signal.SIGALRM), signal.getitimer(signal.ITIMER_REAL)

            def fire(_signum, _frame):
                raise _TurnDeadline("Student-of-Games hard reserve reached")

            signal.signal(signal.SIGALRM, fire)
            signal.setitimer(signal.ITIMER_REAL, self.alarm_after_s)
            return old_handler, old_timer
        except (ValueError, OSError):
            return None

    @staticmethod
    def _disarm_alarm(state):
        if state is None:
            return
        try:
            signal.setitimer(signal.ITIMER_REAL, 0.0)
            old_handler, old_timer = state
            signal.signal(signal.SIGALRM, old_handler)
            if old_timer[0] > 0:
                signal.setitimer(signal.ITIMER_REAL, old_timer[0], old_timer[1])
        except (ValueError, OSError):
            pass

    @staticmethod
    def _submit_safely(game_state):
        """Write exactly the protocol's build/deploy lines, including after construction failure."""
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


if __name__ == "__main__":
    AlgoStrategy().start()
