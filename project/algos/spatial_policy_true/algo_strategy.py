"""Standalone spatial-policy upload entrypoint with a legal fail-closed hold."""
from __future__ import annotations

import json
import os
import sys
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
try:
    import gamelib
except Exception:  # pragma: no cover - exercised by packaging smoke tests.
    gamelib = None

try:
    from .runtime import (PolicyUnavailable, StandalonePolicy, explicit_fail_closed_hold,
                          runtime_budget_seconds)
except ImportError:
    from runtime import (PolicyUnavailable, StandalonePolicy, explicit_fail_closed_hold,
                         runtime_budget_seconds)


Base = gamelib.AlgoCore if gamelib is not None else object


class AlgoStrategy(Base):
    def __init__(self):
        super().__init__()
        self.config = None
        self.policy = None
        self.mode = os.environ.get("TERMINAL_SPATIAL_TRUE_VARIANT", "standalone").strip()
        self.budget = 0.02

    def on_game_start(self, config):
        self.config = config
        self.budget = runtime_budget_seconds(config)
        try:
            # Advisory may be imported by an offline controller, but it is not
            # a submit entrypoint.  Allowing it here would knowingly emit an
            # actionless model run rather than a standalone deploy policy.
            if self.mode != "standalone":
                raise PolicyUnavailable("direct entrypoint accepts standalone only")
            path = StandalonePolicy.path_from_environment()
            self.policy = StandalonePolicy(config, path)
            self._debug("[spatial-true] standalone model=%s budget=%.3fs" % (path, self.budget))
        except Exception as exc:
            self.policy = None
            self._debug("[spatial-true] unavailable; fail-closed hold: " + str(exc)[:300])

    def _debug(self, message):
        try:
            if gamelib:
                gamelib.debug_write(message)
        except Exception:
            pass

    @staticmethod
    def _submit(state, *, hold=False):
        """Always emit the two-command Terminal protocol, including a hold."""
        if hold and state is not None:
            # Do not submit a partially decoded/executed program after an
            # exception.  The only error behavior is a legal no-op turn.
            for name in ("_build_stack", "_deploy_stack"):
                try:
                    setattr(state, name, [])
                except Exception:
                    pass
        try:
            if state is not None:
                state.submit_turn()
                return
        except Exception:
            pass
        # Construction can itself fail for a corrupt input/config.  Still
        # satisfy the engine protocol rather than leaving stdout blank/hung.
        try:
            build = [] if hold else getattr(state, "_build_stack", [])
            deploy = [] if hold else getattr(state, "_deploy_stack", [])
            sys.stdout.write(json.dumps(build, separators=(",", ":")) + "\n")
            sys.stdout.write(json.dumps(deploy, separators=(",", ":")) + "\n")
            sys.stdout.flush()
        except Exception:
            pass

    def on_turn(self, turn_state):
        started = time.monotonic()
        state = None
        hold = True
        note = "fail_closed_hold"
        try:
            # This must precede every model availability check.  A missing or
            # corrupt artifact is a routine hold, not permission to omit the
            # turn submission and hang the match.
            if gamelib is None:
                raise PolicyUnavailable("gamelib unavailable")
            state = gamelib.GameState(self.config, turn_state)
            state.suppress_warnings(True)
            if self.config is None or self.policy is None or self.mode != "standalone":
                raise PolicyUnavailable("config/model/standalone policy unavailable")
            plan = self.policy.decide_and_execute(state, started + self.budget)
            hold = False
            note = "standalone:%s/%d/%d" % (plan.intent, len(plan.stationary), len(plan.mobile))
        except BaseException as exc:
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            plan = explicit_fail_closed_hold()
            self._debug("[spatial-true] %s: %s" % (plan.intent, traceback.format_exc()[:600]))
        finally:
            self._submit(state, hold=hold)
            self._debug("[spatial-true] %s %.1fms" %
                        (note, (time.monotonic() - started) * 1000.0))

    def on_action_frame(self, turn_string):
        if self.policy is None:
            return
        try:
            frame = json.loads(turn_string) if isinstance(turn_string, str) else turn_string
            if isinstance(frame, dict):
                self.policy.observe_action_frame(frame)
        except Exception:
            # Observations may be malformed but must never suppress a turn.
            pass


if __name__ == "__main__":
    AlgoStrategy().start()
