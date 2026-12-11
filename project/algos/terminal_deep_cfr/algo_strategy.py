"""Upload entrypoint for the Terminal Deep CFR research runtime.

The game/mechanics worker is intentionally optional at import time.  Until it lands,
this entrypoint remains a deterministic, config-derived fortress-and-bank bot rather
than inventing a partial matrix or submitting an invalid action.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import signal
import sys
import time
import traceback
from typing import Any, Mapping


_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

try:
    import gamelib  # supplied by the eventual package/runtime image
except Exception:  # Unit/package tests deliberately run before gamelib is vendored.
    gamelib = None

from core.candidates import ROOT_WIDTH, generate_candidates
from core.candidates.mechanics import finite
from core.candidates.model import UNIT_NAMES
from runtime.live_adapter import (
    ReplayRejected,
    adapt_for_mechanics,
    public_state_from_live,
    replay_full_action,
)
from runtime.deep_cfr_agent import DeepCFRRuntime
from runtime.matrix_agent import MatrixAgent, generate_mechanics_provider


class _TurnDeadline(RuntimeError):
    _terminal_deadline = True


def _debug(message: str) -> None:
    try:
        if gamelib is not None:
            gamelib.debug_write(str(message)[:1500])
            return
    except Exception as exc:
        _rethrow_terminal_interrupt(exc)
        pass
    try:
        sys.stderr.write(str(message)[:1500] + "\n")
        sys.stderr.flush()
    except Exception as exc:
        _rethrow_terminal_interrupt(exc)
        pass


class _NoGamelibCore:
    """Import-safe base used only by local unit tests before packaging assets arrive."""

    def __init__(self):
        self.config = None


_AlgoBase = gamelib.AlgoCore if gamelib is not None else _NoGamelibCore


def _rethrow_terminal_interrupt(exc: BaseException) -> None:
    if getattr(exc, "_terminal_deadline", False) or isinstance(exc, (KeyboardInterrupt, SystemExit)):
        raise exc


class AlgoStrategy(_AlgoBase):
    def __init__(self):
        super().__init__()
        self.config: Mapping[str, Any] | None = None
        self._ready = False
        self._turn_submitted = False
        self._turn_budget_s = 0.0
        self._hard_turn_s = 35.0
        self._alarm_after_s = 33.0
        self._agent = MatrixAgent(root_width=ROOT_WIDTH)
        # This remains opt-in: no random/research checkpoint may alter a live
        # turn.  A validated ``training_status=trained`` average-strategy
        # artifact is loaded only when TERMINAL_DEEP_CFR_STRATEGY names it.
        self._deep_cfr = DeepCFRRuntime.from_environment()
        self._mechanics = None
        self._breach_history: list[tuple[int, int]] = []
        self._structure_ages: dict[str, int] = {}
        self._turn_times: list[float] = []
        self._action_replay_started = False

    @staticmethod
    def _bounded_number(value: Any, default: float, *, lower: float, upper: float) -> float:
        return max(lower, min(upper, finite(value, default, lower=lower, upper=upper)))

    def on_game_start(self, config):
        self.config = config
        self._ready = False
        self._structure_ages = {}
        try:
            if not isinstance(config, Mapping):
                raise ValueError("config is not a mapping")
            units = config.get("unitInformation", ())
            if not isinstance(units, (list, tuple)) or len(units) < 6:
                raise ValueError("config must define six units")
            shorthand = [unit.get("shorthand") if isinstance(unit, Mapping) else None for unit in units]
            if any(not value for value in shorthand[:6]) or {
                str(value).upper() for value in shorthand[:6] if value
            } != set(UNIT_NAMES):
                raise ValueError("canonical unit shorthands unavailable")

            timings = config.get("timingAndReplay", {})
            timings = timings if isinstance(timings, Mapping) else {}
            soft_s = self._bounded_number(timings.get("waitTimeBotSoft", 15000), 15000.0,
                                          lower=0.0, upper=3.6e6) / 1000.0
            self._hard_turn_s = self._bounded_number(timings.get("waitTimeBotMax", 35000), 35000.0,
                                                     lower=50.0, upper=3.6e6) / 1000.0
            knobs = config.get("hybridClean", {})
            knobs = knobs if isinstance(knobs, Mapping) else {}
            watchdog_fraction = self._bounded_number(knobs.get("watchdog_frac", 0.60), 0.60,
                                                      lower=0.0, upper=1.0)
            hard_fraction = self._bounded_number(knobs.get("hard_watchdog_frac", 0.75), 0.75,
                                                  lower=0.05, upper=0.95)
            submit_reserve = self._bounded_number(knobs.get("submit_reserve_s", 1.0), 1.0,
                                                   lower=0.01, upper=self._hard_turn_s)
            ceiling = max(0.0, min(self._hard_turn_s * hard_fraction,
                                   self._hard_turn_s - submit_reserve))
            self._turn_budget_s = max(0.0, min(soft_s * watchdog_fraction, ceiling))
            requested = os.environ.get("TERMINAL_TURN_BUDGET_S")
            if requested:
                # Environment can tighten a budget for a gate, never loosen the hard ceiling.
                self._turn_budget_s = min(
                    self._bounded_number(requested, self._turn_budget_s, lower=0.0, upper=ceiling), ceiling
                )
            alarm_reserve = self._bounded_number(knobs.get("alarm_reserve_s", 2.0), 2.0,
                                                  lower=0.01, upper=self._hard_turn_s)
            self._alarm_after_s = max(0.01, self._hard_turn_s - alarm_reserve)

            self._mechanics = generate_mechanics_provider()
            if self._mechanics is not None:
                # Eagerly warm an optional compiled core outside a deploy turn.  A False/failed
                # result is not fatal if the provider has a reference Python fallback.
                warmup = getattr(self._mechanics, "warmup", None) or getattr(self._mechanics, "core_available", None)
                if callable(warmup):
                    try:
                        warmup()
                    except BaseException:
                        _debug("[terminal-deep-cfr] compiled mechanics warmup unavailable; feature will fail closed")
            self._agent = MatrixAgent(root_width=ROOT_WIDTH, mechanics=self._mechanics)
            self._deep_cfr = DeepCFRRuntime.from_environment()
            self._ready = True
            provider_name = getattr(self._mechanics, "__name__", "absent") if self._mechanics is not None else "absent"
            backend = getattr(self._mechanics, "backend", "unknown") if self._mechanics is not None else "absent"
            backend = backend() if callable(backend) else backend
            _debug("[terminal-deep-cfr] ready budget=%.3fs hard=%.3fs mechanics=%s backend=%s" %
                   (self._turn_budget_s, self._hard_turn_s, provider_name, backend))
        except Exception:
            self._ready = False
            _debug("[terminal-deep-cfr] startup error:\n" + traceback.format_exc()[:1300])

    def _arm_turn_alarm(self):
        if not hasattr(signal, "setitimer") or not hasattr(signal, "SIGALRM"):
            return None
        try:
            old_handler = signal.getsignal(signal.SIGALRM)
            old_timer = signal.getitimer(signal.ITIMER_REAL)

            def fire(_signum, _frame):
                raise _TurnDeadline("hard deadline reserve reached")

            signal.signal(signal.SIGALRM, fire)
            signal.setitimer(signal.ITIMER_REAL, self._alarm_after_s)
            return old_handler, old_timer
        except (ValueError, OSError):  # unsupported platform / non-main test thread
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
    def _sanitize_live_numbers(game_state):
        try:
            for resources in getattr(game_state, "_player_resources", ()):
                if isinstance(resources, Mapping):
                    resources["SP"] = finite(resources.get("SP", 0.0), 0.0, lower=0.0)
                    resources["MP"] = finite(resources.get("MP", 0.0), 0.0, lower=0.0)
            game_state.my_health = finite(getattr(game_state, "my_health", 0.0), 0.0)
            game_state.enemy_health = finite(getattr(game_state, "enemy_health", 0.0), 0.0)
        except Exception as exc:
            _rethrow_terminal_interrupt(exc)
            pass

    def _new_game_state(self, turn_state):
        if hasattr(turn_state, "attempt_spawn"):
            return turn_state
        if gamelib is None or self.config is None:
            raise RuntimeError("gamelib unavailable")
        state = gamelib.GameState(self.config, turn_state)
        suppress = getattr(state, "suppress_warnings", None)
        if callable(suppress):
            suppress(True)
        self._sanitize_live_numbers(state)
        return state

    def _public_state(self, game_state, raw_turn_state=None, *, advance_age: bool = False):
        public = public_state_from_live(
            game_state, self._breach_history, raw_turn_state=raw_turn_state,
            previous_ages=self._structure_ages,
        )
        if advance_age:
            self._structure_ages = {structure.creation_id: structure.age
                                    for structure in public.structures if structure.creation_id}
        return public

    def _safe_action(self, game_state, deadline, public=None):
        public = public if public is not None else self._public_state(game_state)
        candidates = generate_candidates(public, 1, self.config or {}, ROOT_WIDTH, deadline)
        return candidates.safe_action

    def safe_fallback(self, game_state, deadline=None, public=None):
        """A complete candidate action, not a one-off mutation appended after search."""
        try:
            action = self._safe_action(game_state, deadline, public)
            self._replay_action(game_state, action)
        except ReplayRejected as exc:
            # Mutation may already have occurred.  Never append another action.
            _debug("[terminal-deep-cfr] safe replay rejected; submitting existing stream: %s" % exc)
        except BaseException as exc:
            _rethrow_terminal_interrupt(exc)
            # If config/state corruption prevents even a resolved safe candidate, hold/bank is
            # safer than partially applying a hand-written action with unknown costs.
            pass

    def _replay_action(self, game_state, action) -> None:
        # Live gamelib mutations are not transactional.  If the hard alarm lands
        # inside a command, do not append a second "fallback" action to a possibly
        # partially accepted stream; submit exactly once instead.
        self._action_replay_started = True
        replay_full_action(game_state, action, self.config or {})

    def _submit_once(self, game_state) -> None:
        if self._turn_submitted:
            return
        self._turn_submitted = True
        submit = getattr(game_state, "submit_turn", None) if game_state is not None else None
        if callable(submit):
            try:
                submit()  # exactly one engine-level submission
            except BaseException:
                pass
            return
        # Construction can fail before a GameState exists; emit the protocol's single empty turn.
        try:
            sys.stdout.write("[]\n[]\n")
            sys.stdout.flush()
        except Exception:
            pass

    def on_turn(self, turn_state):
        started = time.monotonic()
        game_state = None
        public = None
        note = "fallback"
        self._turn_submitted = False
        self._action_replay_started = False
        alarm_state = self._arm_turn_alarm()
        try:
            game_state = self._new_game_state(turn_state)
            if not self._ready:
                raise RuntimeError("startup incomplete")
            deadline = started + self._turn_budget_s
            public = self._public_state(game_state, turn_state, advance_age=True)
            if self._deep_cfr.ready:
                deep_decision = self._deep_cfr.choose(public, 1, self.config or {}, ROOT_WIDTH, deadline)
                self._replay_action(game_state, deep_decision.action)
                note = "deep-cfr" if deep_decision.used_strategy_network else "safe:" + deep_decision.reason
            else:
                matrix_state = adapt_for_mechanics(public, self._mechanics)
                decision = self._agent.plan(matrix_state, 1, self.config or {}, deadline=deadline,
                                            mechanics=self._mechanics)
                self._replay_action(game_state, decision.action)
                note = "matrix" if decision.used_matrix else "safe:" + decision.reason
        except _TurnDeadline:
            note = "deadline-safe"
            if game_state is not None and not self._action_replay_started:
                self.safe_fallback(game_state, public=public)
        except ReplayRejected as exc:
            # The resolved action and the live state disagreed.  Gamelib has no
            # rollback, so stop immediately and submit exactly the current stream.
            note = "replay-rejected:" + str(exc)
            _debug("[terminal-deep-cfr] " + note)
        except BaseException as exc:
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            note = "error-safe:" + type(exc).__name__
            _debug("[terminal-deep-cfr] turn error:\n" + traceback.format_exc()[:1300])
            if game_state is not None and not self._action_replay_started:
                self.safe_fallback(game_state, public=public)
        finally:
            self._disarm_turn_alarm(alarm_state)
            self._submit_once(game_state)
            elapsed = time.monotonic() - started
            self._turn_times.append(elapsed)
            if len(self._turn_times) > 32:
                self._turn_times.pop(0)
            _debug("[terminal-deep-cfr] %s %.0fms" % (note, elapsed * 1000.0))

    def on_action_frame(self, turn_string):
        """Keep only bounded public breach telemetry for future repair candidates."""
        try:
            frame = json.loads(turn_string) if isinstance(turn_string, str) else turn_string
            events = frame.get("events", {}) if isinstance(frame, Mapping) else {}
            for breach in events.get("breach", ()) if isinstance(events, Mapping) else ():
                try:
                    location = breach[0]
                    point = int(location[0]), int(location[1])
                except (TypeError, ValueError, IndexError):
                    continue
                if point not in self._breach_history:
                    self._breach_history.append(point)
            if len(self._breach_history) > 16:
                del self._breach_history[:-16]
        except Exception:
            pass


if __name__ == "__main__":
    if gamelib is None:
        _debug("[terminal-deep-cfr] gamelib missing; package is incomplete")
    else:
        AlgoStrategy().start()
