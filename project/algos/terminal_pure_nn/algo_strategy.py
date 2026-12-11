"""Upload entrypoint for the search-free pure neural policy.

There is no rollout, simulator, candidate matrix, CFR loop, or hand-policy
router in this module.  A valid trained checkpoint is mandatory for normal
play; without it the process safely submits an explicit zero-operation crash
fallback and is not submission-ready.
"""
from __future__ import annotations

import json
from pathlib import Path
import signal
import sys
import time
import traceback
from typing import Any, Mapping, Optional

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

try:
    import gamelib
except Exception:  # import-safe test boundary before the vendored package is staged
    gamelib = None

from runtime import CheckpointPolicy, PolicyUnavailable, explicit_crash_fallback


class _TurnDeadline(RuntimeError):
    _terminal_deadline = True


class _NoGamelibCore:
    def __init__(self) -> None:
        self.config = None


_Base = gamelib.AlgoCore if gamelib is not None else _NoGamelibCore


def _number(value: Any, default: float, lower: float, upper: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        number = default
    if number != number or number in (float("inf"), float("-inf")):
        number = default
    return max(lower, min(upper, number))


class AlgoStrategy(_Base):
    def __init__(self) -> None:
        super().__init__()
        self.config: Optional[Mapping[str, Any]] = None
        self.policy: Optional[CheckpointPolicy] = None
        self.soft_budget_s = 4.0
        self.hard_budget_s = 35.0
        self.alarm_after_s = 33.0

    def on_game_start(self, config: Mapping[str, Any]) -> None:
        self.config = config
        timings = config.get("timingAndReplay", {}) if isinstance(config, Mapping) else {}
        timings = timings if isinstance(timings, Mapping) else {}
        soft = _number(timings.get("waitTimeBotSoft", 5000.0), 5000.0, 50.0, 3600000.0) / 1000.0
        self.hard_budget_s = _number(timings.get("waitTimeBotMax", 35000.0), 35000.0, 1000.0, 3600000.0) / 1000.0
        # Bound internal work below the five-second soft budget and retain a
        # two-second hard-boundary reserve for protocol submission.
        self.soft_budget_s = min(max(0.05, soft * 0.80), max(0.05, self.hard_budget_s - 2.0))
        self.alarm_after_s = max(0.05, self.hard_budget_s - 2.0)
        try:
            self.policy = CheckpointPolicy.from_config(config)
            self._debug("[pure-nn] trained checkpoint=%s budget=%.3fs" % (self.policy.checkpoint_path, self.soft_budget_s))
        except Exception as exc:
            self.policy = None
            self._debug("[pure-nn] checkpoint unavailable; explicit hold only: %s" % str(exc)[:400])

    def _debug(self, message: str) -> None:
        try:
            if gamelib is not None:
                gamelib.debug_write(message)
        except Exception:
            pass

    def _arm_alarm(self):
        if not hasattr(signal, "setitimer") or not hasattr(signal, "SIGALRM"):
            return None
        try:
            old_handler = signal.getsignal(signal.SIGALRM)
            old_timer = signal.getitimer(signal.ITIMER_REAL)
            signal.signal(signal.SIGALRM, lambda _signum, _frame: (_ for _ in ()).throw(_TurnDeadline()))
            signal.setitimer(signal.ITIMER_REAL, self.alarm_after_s)
            return old_handler, old_timer
        except (ValueError, OSError):
            return None

    @staticmethod
    def _disarm_alarm(previous) -> None:
        if previous is None:
            return
        try:
            signal.setitimer(signal.ITIMER_REAL, 0.0)
            handler, timer = previous
            signal.signal(signal.SIGALRM, handler)
            if timer[0] > 0.0:
                signal.setitimer(signal.ITIMER_REAL, timer[0], timer[1])
        except (ValueError, OSError):
            pass

    @staticmethod
    def _submit(game_state: Any) -> None:
        try:
            builds = getattr(game_state, "_build_stack", []) if game_state is not None else []
            deploys = getattr(game_state, "_deploy_stack", []) if game_state is not None else []
            sys.stdout.write(json.dumps(builds, separators=(",", ":")) + "\n")
            sys.stdout.write(json.dumps(deploys, separators=(",", ":")) + "\n")
            sys.stdout.flush()
        except Exception:
            pass

    def on_turn(self, turn_state: str) -> None:
        started = time.monotonic()
        game_state = None
        note = "crash_fallback_hold"
        previous = self._arm_alarm()
        try:
            if self.config is None or gamelib is None:
                raise PolicyUnavailable("gamelib/config unavailable")
            game_state = gamelib.GameState(self.config, turn_state)
            game_state.suppress_warnings(True)
            if self.policy is None:
                raise PolicyUnavailable("trained checkpoint unavailable")
            plan = self.policy.decide_and_execute(game_state, started + self.soft_budget_s)
            note = "neural:%s/%d/%d" % (plan.intent, len(plan.stationary), len(plan.mobile))
        except BaseException as exc:
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            # No secondary action is attempted: the explicit hold preserves
            # whatever legal commands were accepted before an unexpected fault.
            fallback = explicit_crash_fallback()
            note = fallback.intent
            self._debug("[pure-nn] %s: %s" % (note, traceback.format_exc()[:1000]))
        finally:
            self._disarm_alarm(previous)
            self._submit(game_state)
            self._debug("[pure-nn] %s %.1fms" % (note, (time.monotonic() - started) * 1000.0))


if __name__ == "__main__":
    AlgoStrategy().start()
