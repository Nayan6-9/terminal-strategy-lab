"""Upload entrypoint for the bounded simultaneous-move MCTS/RL research bot.

The live action is selected by multi-turn search only after exact mechanics,
complete public identities, and its internal soft deadline are available.
Every other path uses a deterministic legal safe candidate.  The module has no
runtime dependency beyond the vendored package and the standard library.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import signal
import sys
import time
from typing import Any, Mapping, Optional


_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

try:
    import gamelib
except Exception:
    gamelib = None

from core.candidates import generate_candidates
from core.sm_mcts_rl.exact import ExactJointModel, core_state_from_live
from core.sm_mcts_rl.learning import PolicyValueModel
from core.sm_mcts_rl.mcts import SearchConfig, SimultaneousMCTS
from runtime.live_adapter import ReplayRejected, public_state_from_live, replay_full_action


class _TurnDeadline(RuntimeError):
    _terminal_deadline = True


class _NoGamelibCore:
    def __init__(self):
        self.config = None


_AlgoBase = gamelib.AlgoCore if gamelib is not None else _NoGamelibCore
_UNIT_NAMES = ("FF", "EF", "DF", "PI", "EI", "SI")


def _finite(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return result if result == result and abs(result) != float("inf") else default


class AlgoStrategy(_AlgoBase):
    """Live adapter with exactly-once submission and deadline-safe fallback."""

    def __init__(self):
        super().__init__()
        self.config = None
        self._ready = False
        self._soft_budget_s = 0.0
        self._hard_alarm_s = 0.0
        self._model = None
        self._search = None
        self._turn_started = False
        self._action_replay_started = False
        self._turn_submitted = False
        self._raw_action_frame = None
        self._structure_ages = {}

    def _debug(self, message: str) -> None:
        try:
            if gamelib is not None:
                gamelib.debug_write("[terminal-sm-mcts-rl] " + str(message)[:1200])
        except Exception:
            pass

    def on_game_start(self, config):
        self.config = config if isinstance(config, Mapping) else None
        self._ready = False
        self._model = None
        self._search = None
        try:
            if self.config is None:
                raise ValueError("missing mapping config")
            unit_information = self.config.get("unitInformation", ())
            shorthands = set()
            for item in tuple(unit_information or ()):
                if isinstance(item, Mapping):
                    shorthand = item.get("shorthand")
                    if shorthand:
                        shorthands.add(str(shorthand).upper())
            if not set(_UNIT_NAMES).issubset(shorthands):
                raise ValueError("config has no complete canonical unit shorthand map")
            timing = self.config.get("timingAndReplay", {})
            if not isinstance(timing, Mapping):
                raise ValueError("config has no timingAndReplay mapping")
            soft_s = _finite(timing.get("waitTimeBotSoft"), -1.0) / 1000.0
            hard_s = _finite(timing.get("waitTimeBotMax"), -1.0) / 1000.0
            if soft_s <= 0.0 or hard_s <= soft_s:
                raise ValueError("invalid soft/hard timing boundary")
            # Official special config supplies 5 s soft / 35 s hard.  This
            # derives the actual boundary from config and reserves submission
            # time rather than assuming those numbers are universal constants.
            self._soft_budget_s = max(0.0, min(soft_s * 0.55, hard_s - 1.0))
            self._hard_alarm_s = max(0.01, hard_s - 1.0)
            knobs = self.config.get("terminalSmMctsRl", {})
            knobs = knobs if isinstance(knobs, Mapping) else {}
            # Conservative defaults leave room below the 5-second soft window;
            # every value remains explicitly overrideable in config for a
            # parent-run latency gate.
            width = max(1, int(_finite(knobs.get("action_width"), 4.0)))
            depth = max(1, int(_finite(knobs.get("depth"), 2.0)))
            self._depth = depth
            self._simulations = max(1, int(_finite(knobs.get("simulations"), 12.0)))
            self._seed = int(_finite(knobs.get("seed"), 0.0))
            guidance = self._load_checkpoint(knobs)
            self._model = ExactJointModel(self.config, guidance=guidance, width=width, turn_cap=100)
            self._search = SimultaneousMCTS(self._model)
            self._ready = True
            self._debug("ready budget=%.3fs depth=%d width=%d checkpoint=%s" % (
                self._soft_budget_s, depth, width,
                getattr(guidance, "checkpoint_id", "none") if guidance is not None else "none",
            ))
        except Exception as exc:
            self._debug("startup safe-only: " + type(exc).__name__)

    def _load_checkpoint(self, knobs: Mapping[str, Any]) -> Optional[PolicyValueModel]:
        candidate = knobs.get("checkpoint")
        if not isinstance(candidate, str) or not candidate:
            return None
        path = Path(candidate)
        if not path.is_absolute():
            path = _HERE / path
        try:
            return PolicyValueModel.load(str(path)) if path.is_file() else None
        except Exception as exc:
            self._debug("checkpoint rejected: " + type(exc).__name__)
            return None

    def _arm_alarm(self):
        if not hasattr(signal, "setitimer") or not hasattr(signal, "SIGALRM"):
            return None
        try:
            previous_handler = signal.getsignal(signal.SIGALRM)
            previous_timer = signal.getitimer(signal.ITIMER_REAL)

            def expire(_signum, _frame):
                raise _TurnDeadline("hard turn reserve")

            signal.signal(signal.SIGALRM, expire)
            signal.setitimer(signal.ITIMER_REAL, self._hard_alarm_s)
            return previous_handler, previous_timer
        except (OSError, ValueError):
            return None

    @staticmethod
    def _disarm_alarm(token) -> None:
        if token is None:
            return
        try:
            signal.setitimer(signal.ITIMER_REAL, 0.0)
            handler, timer = token
            signal.signal(signal.SIGALRM, handler)
            if timer[0] > 0.0:
                signal.setitimer(signal.ITIMER_REAL, timer[0], timer[1])
        except (OSError, ValueError):
            pass

    @staticmethod
    def _accepted(result: Any, expected: int) -> bool:
        if isinstance(result, bool):
            return int(result) == expected
        try:
            return int(result) == expected and float(result) == float(expected)
        except (TypeError, ValueError, OverflowError):
            return False

    def _replay_exact(self, game_state: Any, action: Any) -> None:
        names = {index: name for index, name in enumerate(_UNIT_NAMES)}
        for operation in action.ordered_stationary():
            if operation.kind == "build":
                result = game_state.attempt_spawn(names[int(operation.unit_type)], list(operation.xy))
            elif operation.kind == "upgrade":
                result = game_state.attempt_upgrade(list(operation.xy))
            else:
                result = game_state.attempt_remove(list(operation.xy))
            if not self._accepted(result, 1):
                raise ReplayRejected("exact stationary command rejected")
        for operation in action.ordered_mobile():
            result = game_state.attempt_spawn(names[int(operation.unit_type)], list(operation.xy), int(operation.count))
            if not self._accepted(result, int(operation.count)):
                raise ReplayRejected("exact mobile packet rejected")

    def _safe_fallback(self, game_state: Any, live_state: Any) -> None:
        if self._turn_started or self.config is None:
            return
        self._turn_started = True
        self._action_replay_started = True
        try:
            candidates = generate_candidates(live_state, 1, self.config, width=1, deadline=None)
            replay_full_action(game_state, candidates.safe_action, self.config)
        except Exception as exc:
            self._debug("safe action unavailable: " + type(exc).__name__)

    def _submit_once(self, game_state: Any) -> None:
        if self._turn_submitted:
            return
        self._turn_submitted = True
        submit = getattr(game_state, "submit_turn", None)
        if callable(submit):
            try:
                submit()
                return
            except Exception as exc:
                self._debug("submit_turn failed: " + type(exc).__name__)
        try:
            build = getattr(game_state, "_build_stack", [])
            deploy = getattr(game_state, "_deploy_stack", [])
            payload = json.dumps(build, separators=(",", ":")) + "\n" + json.dumps(deploy, separators=(",", ":")) + "\n"
        except Exception:
            payload = "[]\n[]\n"
        try:
            sys.stdout.write(payload)
            sys.stdout.flush()
        except Exception:
            pass

    def on_turn(self, turn_state):
        self._turn_started = False
        self._action_replay_started = False
        self._turn_submitted = False
        started = time.monotonic()
        alarm = self._arm_alarm() if self._ready else None
        game_state = None
        live_state = None
        try:
            # AlgoCore supplies the raw deploy-state JSON in production, while
            # unit tests and embedding callers may supply an already-built
            # GameState.  Keep construction inside the never-forfeit boundary.
            if isinstance(turn_state, str):
                if gamelib is None or self.config is None:
                    raise ValueError("cannot construct live GameState")
                game_state = gamelib.GameState(self.config, turn_state)
                game_state.suppress_warnings(True)
            else:
                game_state = turn_state
            if game_state is None:
                raise ValueError("missing live GameState")
            live_state = public_state_from_live(game_state, raw_turn_state=self._raw_action_frame,
                                                previous_ages=self._structure_ages)
            if not self._ready or self._model is None or self._search is None:
                self._safe_fallback(game_state, live_state)
                return
            state = core_state_from_live(live_state, self.config)
            if not state.identity_complete:
                self._safe_fallback(game_state, live_state)
                return
            turn = int(getattr(state, "turn", 0))
            seed_bytes = (str(self._seed) + "|" + str(turn)).encode("ascii")
            seed = int(hashlib.sha256(seed_bytes).hexdigest()[:16], 16)
            result = self._search.search(
                state,
                SearchConfig(max_depth=self._depth, max_simulations=self._simulations, seed=seed,
                             should_stop=lambda: time.monotonic() >= started + self._soft_budget_s),
            )
            if result.fallback:
                self._safe_fallback(game_state, live_state)
                return
            self._turn_started = True
            self._action_replay_started = True
            self._replay_exact(game_state, result.p1_action)
            self._debug("sims=%d depth=%d reuse=%s reason=%s" % (
                result.simulations, result.max_depth_reached, result.tree_reused, result.reason,
            ))
        except _TurnDeadline:
            if not self._turn_started and live_state is not None:
                self._safe_fallback(game_state, live_state)
        except Exception as exc:
            if not self._turn_started and live_state is not None:
                self._safe_fallback(game_state, live_state)
            self._debug("turn safe-only: " + type(exc).__name__)
        finally:
            self._disarm_alarm(alarm)
            self._submit_once(game_state)

    def on_action_frame(self, turn_string):
        # The raw public message carries numeric server IDs needed for exact
        # target-tie reproduction on the following deploy state.
        self._raw_action_frame = turn_string


if __name__ == "__main__":
    AlgoStrategy().start()
