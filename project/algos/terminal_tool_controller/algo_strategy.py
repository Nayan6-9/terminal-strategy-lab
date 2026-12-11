"""Competition entrypoint for the learned typed-tool controller.

Runtime consumption path:
``GameState -> public view -> checkpointed controller -> typed tools ->
game-boundary legality executor -> submit_turn``.  A missing, malformed, or
untrained checkpoint selects the explicitly labeled heuristic baseline; it
never silently interprets arbitrary checkpoint bytes as a policy.
"""
from __future__ import annotations

import json
import os
import signal
import sys
import time
import traceback
from pathlib import Path

import gamelib

from controller import (
    DeterministicTools,
    HeuristicBaseline,
    LearnedToolController,
    PublicMemory,
    SequenceChoice,
    ToolCall,
    ToolResult,
    _ACTION_CALLS,
    public_view_from_game_state,
    run_sequence,
)


def _finite(value, default=0.0, lower=0.0, upper=1000000.0):
    try:
        value = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if value != value or value in (float("inf"), float("-inf")):
        return default
    return max(lower, min(upper, value))


class _TurnDeadline(RuntimeError):
    """Internal hard-boundary exception; caught before deploy submission."""


class AlgoStrategy(gamelib.AlgoCore):
    """Bounded learned control with a deterministic never-forfeit boundary."""

    def __init__(self):
        super().__init__()
        self.memory = PublicMemory()
        self.controller = None
        self.baseline = HeuristicBaseline()
        self.tools = None
        self.ready = False
        self.turn_budget_s = 3.75
        self.hard_turn_s = 35.0
        self.seed = 1337

    def on_game_start(self, config):
        self.config = config
        try:
            units = config.get("unitInformation", [])
            if not isinstance(units, list) or len(units) < 6:
                raise ValueError("config has no complete unitInformation table")
            shorthand = [item.get("shorthand") if isinstance(item, dict) else None for item in units[:6]]
            if any(not isinstance(value, str) or not value for value in shorthand):
                raise ValueError("config has an invalid shorthand")
            def resource_cost(item, resource_key):
                return _finite(item.get(resource_key, 0.0), 0.0, 0.0, 1000000.0) if isinstance(item, dict) else 0.0
            self.tools = DeterministicTools({
                "wall": shorthand[0], "turret": shorthand[2], "scout": shorthand[3],
                "demolisher": shorthand[4], "interceptor": shorthand[5],
            }, {"wall": resource_cost(units[0], "cost1"), "turret": resource_cost(units[2], "cost1"),
                "scout": resource_cost(units[3], "cost2"), "demolisher": resource_cost(units[4], "cost2"),
                "interceptor": resource_cost(units[5], "cost2")})
            timing = config.get("timingAndReplay", {}) if isinstance(config, dict) else {}
            soft = _finite(timing.get("waitTimeBotSoft", 5000), 5000.0, 50.0, 35000.0) / 1000.0
            self.hard_turn_s = _finite(timing.get("waitTimeBotMax", 35000), 35000.0, 50.0, 35000.0) / 1000.0
            # 5-second soft target: leave enough time for protocol serialization.
            self.turn_budget_s = min(3.75, max(0.05, soft - 0.50), max(0.05, self.hard_turn_s - 1.0))
            requested = os.environ.get("TERMINAL_TURN_BUDGET_S")
            if requested:
                self.turn_budget_s = min(self.turn_budget_s, _finite(requested, self.turn_budget_s, 0.05, self.turn_budget_s))
            try:
                candidate = LearnedToolController.load(Path(__file__).with_name("controller_checkpoint.json"))
                if candidate.trained:
                    self.controller = candidate
                    gamelib.debug_write("[tool-controller] trained-checkpoint")
                else:
                    gamelib.debug_write("[tool-controller] untrained checkpoint; baseline")
            except Exception as exc:
                gamelib.debug_write("[tool-controller] checkpoint rejected: " + repr(exc)[:180])
            self.ready = True
        except Exception:
            self.ready = False
            gamelib.debug_write("[tool-controller] startup failure:\n" + traceback.format_exc()[:1200])

    def _baseline_choice(self, view):
        index = self.baseline.choose(view)
        lane = max(range(3), key=lambda item: (view.lane_pressure[item] + 2.0 * view.lane_breaches[item], -item))
        calls = (ToolCall("observe", "middle", 0), ToolCall("diagnose_lane_corner", ("left", "middle", "right")[lane], 1),
                 _ACTION_CALLS[index], ToolCall("execute", "middle", 0))
        return SequenceChoice(index, None, False, 1.0, 0.0, calls)

    def _arm_hard_deadline(self):
        """Leave a serialization reserve before the 35-second engine hard limit."""
        if not hasattr(signal, "setitimer") or not hasattr(signal, "SIGALRM"):
            return None
        try:
            old_handler = signal.getsignal(signal.SIGALRM)
            old_timer = signal.getitimer(signal.ITIMER_REAL)

            def fire(_signum, _frame):
                raise _TurnDeadline("hard deadline reserve")

            signal.signal(signal.SIGALRM, fire)
            signal.setitimer(signal.ITIMER_REAL, max(0.05, self.hard_turn_s - 1.0))
            return old_handler, old_timer
        except (OSError, ValueError):
            return None

    @staticmethod
    def _disarm_hard_deadline(alarm_state):
        if alarm_state is None:
            return
        try:
            signal.setitimer(signal.ITIMER_REAL, 0.0)
            handler, timer = alarm_state
            signal.signal(signal.SIGALRM, handler)
            if timer[0] > 0.0:
                signal.setitimer(signal.ITIMER_REAL, timer[0], timer[1])
        except (OSError, ValueError):
            return

    @staticmethod
    def _emit_empty():
        try:
            sys.stdout.write("[]\n[]\n")
            sys.stdout.flush()
        except Exception:
            pass

    def on_turn(self, turn_state):
        started = time.monotonic()
        state = None
        note = "bank-fallback"
        alarm_state = self._arm_hard_deadline()
        try:
            state = gamelib.GameState(self.config, turn_state)
            state.suppress_warnings(True)
            if not self.ready or self.tools is None:
                raise RuntimeError("tool controller did not initialize")
            view = public_view_from_game_state(state)
            if time.monotonic() - started >= self.turn_budget_s:
                note = "deadline-before-select"
            else:
                if self.controller is not None:
                    choice = self.controller.select(view, self.memory, sample=False,
                                                    available_indices=self.tools.available_action_indices(view))
                    note = "learned:" + str(choice.primary_index)
                else:
                    choice = self._baseline_choice(view)
                    note = "baseline:" + str(choice.primary_index)
                _results, applied, failed = run_sequence(self.tools, choice, view, self.memory, state)
                note += " seq=%d applied=%d invalid=%d" % (len(choice.calls), applied, failed)
        except _TurnDeadline:
            note = "hard-deadline-bank-fallback"
        except Exception:
            note = "error-bank-fallback"
            gamelib.debug_write("[tool-controller] turn failure:\n" + traceback.format_exc()[:1200])
        except BaseException as exc:
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            note = "base-error-bank-fallback"
            gamelib.debug_write("[tool-controller] nonstandard failure: " + repr(exc)[:240])
        finally:
            self._disarm_hard_deadline(alarm_state)
            try:
                if state is not None:
                    state.submit_turn()
                else:
                    self._emit_empty()
            except Exception:
                self._emit_empty()
        elapsed_ms = int((time.monotonic() - started) * 1000.0)
        gamelib.debug_write("[tool-controller] %s dt=%dms budget=%dms" % (note, elapsed_ms, int(self.turn_budget_s * 1000.0)))

    def on_action_frame(self, turn_string):
        """Store only bounded public breach telemetry from exact action frames."""
        try:
            frame = json.loads(turn_string)
            info = frame.get("turnInfo", [])
            turn = int(info[1]) if isinstance(info, list) and len(info) > 1 else 0
            events = frame.get("events", {}) if isinstance(frame.get("events"), dict) else {}
            breaches = events.get("breach", []) if isinstance(events.get("breach", []), list) else []
            own_scored = sum(1 for item in breaches if isinstance(item, list) and len(item) > 4 and int(item[4]) == 1)
            result = ToolResult(ToolCall("observe", "middle", 0), True, "public-action-frame", (), (("own_scored", float(own_scored)),))
            self.memory.append(turn, result)
        except (TypeError, ValueError, KeyError, IndexError, json.JSONDecodeError):
            # Action-frame telemetry is optional and may not interfere with deploy protocol.
            return


if __name__ == "__main__":
    AlgoStrategy().start()
