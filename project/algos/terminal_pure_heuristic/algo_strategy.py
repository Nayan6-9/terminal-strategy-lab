"""Package entrypoint for the pure procedural Terminal control."""
from __future__ import annotations

import json
import os
import signal
import sys
import time
import traceback

import gamelib

from heuristic import (BoardSnapshot, PolicyConfig, PolicyMemory, RuleToggles, UnitView,
                       choose_policy, finite)


class _TurnDeadline(RuntimeError):
    pass


class AlgoStrategy(gamelib.AlgoCore):
    """Thin runtime adapter; all policy decisions live in ``heuristic.py``."""

    def __init__(self):
        super().__init__()
        self.policy_config = None
        self.memory = PolicyMemory()
        self.rules = RuleToggles()
        self.seed = 1337
        self.ready = False
        self._alarm_after_s = 33.0

    def on_game_start(self, config):
        self.config = config
        self.memory = PolicyMemory()
        try:
            self.policy_config = PolicyConfig.from_raw(config)
            self.rules = RuleToggles.from_text(os.environ.get("TERMINAL_HEURISTIC_ABLATE", ""))
            self.seed = int(finite(os.environ.get("TERMINAL_SEED", 1337), 1337,
                                   lower=0.0, upper=2147483647.0))
            self.ready = bool(self.policy_config.valid)
            self._alarm_after_s = max(0.05, self.policy_config.hard_turn_s - 1.0)
            gamelib.debug_write("[heuristic] startup valid=%d seed=%d budget=%.2fs hard=%.2fs %s" % (
                int(self.ready), self.seed, self.policy_config.turn_budget_s,
                self.policy_config.hard_turn_s, self.rules.label()))
        except Exception:
            self.ready = False
            gamelib.debug_write("[heuristic] startup failure:\n" + traceback.format_exc()[:1200])

    def _arm_alarm(self):
        if not hasattr(signal, "setitimer") or not hasattr(signal, "SIGALRM"):
            return None
        try:
            old_handler = signal.getsignal(signal.SIGALRM)
            old_timer = signal.getitimer(signal.ITIMER_REAL)

            def fire(_signum, _frame):
                raise _TurnDeadline("hard deadline reserve")

            signal.signal(signal.SIGALRM, fire)
            signal.setitimer(signal.ITIMER_REAL, self._alarm_after_s)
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
            if old_timer[0] > 0.0:
                signal.setitimer(signal.ITIMER_REAL, old_timer[0], old_timer[1])
        except (ValueError, OSError):
            pass

    def _snapshot(self, state):
        units = []
        for y in range(28):
            low = 13 - y if y < 14 else y - 14
            high = 14 + y if y < 14 else 41 - y
            for x in range(low, high + 1):
                for unit in state.game_map[x, y]:
                    units.append(UnitView(
                        str(getattr(unit, "unit_type", "")),
                        int(getattr(unit, "player_index", 0)), x, y,
                        finite(getattr(unit, "health", 0.0), 0.0, lower=0.0),
                        bool(getattr(unit, "upgraded", False)),
                        bool(getattr(unit, "stationary", False)),
                        finite(getattr(unit, "attackRange", 0.0), 0.0, lower=0.0),
                        finite(getattr(unit, "damage_i", 0.0), 0.0, lower=0.0),
                    ))
        return BoardSnapshot(
            int(getattr(state, "turn_number", 0)),
            finite(getattr(state, "my_health", 0.0), 0.0, lower=0.0),
            finite(getattr(state, "enemy_health", 0.0), 0.0, lower=0.0),
            finite(state.get_resource(state.SP), 0.0, lower=0.0),
            finite(state.get_resource(state.MP), 0.0, lower=0.0),
            finite(state.get_resource(state.SP, 1), 0.0, lower=0.0),
            finite(state.get_resource(state.MP, 1), 0.0, lower=0.0),
            tuple(units),
        )

    @staticmethod
    def _apply(state, decision):
        for action in decision.actions:
            point = [action.x, action.y]
            if action.kind == "build":
                state.attempt_spawn(action.unit, point)
            elif action.kind == "upgrade":
                state.attempt_upgrade(point)
            elif action.kind == "deploy":
                state.attempt_spawn(action.unit, point, action.count)

    def _safe_fallback(self, state):
        """Legal, config-derived emergency action; engine affordability is final."""
        cfg = self.policy_config
        if state is None or cfg is None or not cfg.valid:
            return
        try:
            state.attempt_spawn(cfg.turret.shorthand, [[24, 12], [3, 12]])
            state.attempt_spawn(cfg.wall.shorthand, [[27, 13], [0, 13]])
            state.attempt_spawn(cfg.scout.shorthand, [14, 0], 1)
        except Exception:
            pass

    @staticmethod
    def _submit_safely(state):
        """Emit exactly the two protocol lines even after state construction fails."""
        try:
            build = getattr(state, "_build_stack", []) if state is not None else []
            deploy = getattr(state, "_deploy_stack", []) if state is not None else []
            payload = json.dumps(build, separators=(",", ":")) + "\n" + \
                json.dumps(deploy, separators=(",", ":")) + "\n"
        except Exception:
            payload = "[]\n[]\n"
        try:
            sys.stdout.write(payload)
            sys.stdout.flush()
        except Exception:
            pass

    def on_turn(self, turn_state):
        started = time.monotonic()
        state = None
        note = "safe-fallback"
        alarm = self._arm_alarm()
        try:
            state = gamelib.GameState(self.config, turn_state)
            state.suppress_warnings(True)
            if not self.ready:
                self._safe_fallback(state)
            else:
                snapshot = self._snapshot(state)
                self.memory.observe_board(snapshot, self.policy_config)
                deadline = started + self.policy_config.turn_budget_s
                decision = choose_policy(snapshot, self.policy_config, self.memory, deadline, self.rules)
                if decision.label.endswith("fallback"):
                    self._safe_fallback(state)
                else:
                    self._apply(state, decision)
                note = decision.telemetry()
        except _TurnDeadline:
            note = "hard-deadline-fallback"
            self._safe_fallback(state)
        except Exception:
            note = "error-fallback"
            gamelib.debug_write("[heuristic] turn failure:\n" + traceback.format_exc()[:1200])
            self._safe_fallback(state)
        except BaseException as exc:
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            note = "base-error-fallback"
            gamelib.debug_write("[heuristic] nonstandard failure:\n" + traceback.format_exc()[:1200])
            self._safe_fallback(state)
        finally:
            self._disarm_alarm(alarm)
        self._submit_safely(state)
        elapsed = (time.monotonic() - started) * 1000.0
        gamelib.debug_write("[heuristic] t=%s %s dt=%.0fms" % (
            getattr(state, "turn_number", "?"), note, elapsed))

    def on_action_frame(self, turn_string):
        if self.policy_config is None:
            return
        try:
            self.memory.observe_action_frame(json.loads(turn_string), self.policy_config)
        except Exception:
            # Public-memory loss must never affect the deployment protocol.
            pass


if __name__ == "__main__":
    AlgoStrategy().start()
