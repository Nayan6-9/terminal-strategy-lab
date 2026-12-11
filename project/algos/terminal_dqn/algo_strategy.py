"""Deployment policy for the terminal_dqn Double-DQN research branch.

For the current public deploy state, the runtime compiles a finite, legal support
of resolved full plans and commits ``argmax_a Q_online(s,a)`` over that support.
There is no heuristic route after a valid Q checkpoint loads.  The small static
safe move exists only inside the explicit startup, checkpoint, malformed-state,
or deadline failure boundary, where a legal command is preferable to forfeiting.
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

sys.path.insert(0, str(Path(__file__).resolve().parent / "simlib"))
from oracle.adapter import apply_ops_live, read_board
from oracle.dqn import CheckpointError, DoubleDQNPolicy, config_fingerprint, masked_argmax
from oracle.params import Params
from oracle.rollout import legal_actions
from oracle.safety import finite_number

from config_sim import SimConfig  # noqa: E402


class _TurnDeadline(RuntimeError):
    _terminal_deadline = True


def _bounded_int(value, default, low, high):
    try:
        out = int(value)
    except (TypeError, ValueError, OverflowError):
        out = default
    return max(low, min(high, out))


class AlgoStrategy(gamelib.AlgoCore):
    def __init__(self):
        super().__init__()
        self.scored_on = []
        self._ready = False
        self.turn_budget_s = 3.5
        self.hard_turn_s = 35.0
        self._alarm_after_s = 34.0
        self._turn_times = []

    def on_game_start(self, config):
        self.config = config
        try:
            self.params = Params.load()
            self.dqn = dict(self.params.dqn)
            self.simcfg = SimConfig(raw=config)
            shorthands = [item.get("shorthand") for item in config.get("unitInformation", [])]
            if len(shorthands) < 6 or any(not item for item in shorthands[:6]):
                raise ValueError("config must define Terminal shorthands")
            self.sh_wall, _support, self.sh_turret = shorthands[:3]
            self.sh_scout = shorthands[3]
            timing = config.get("timingAndReplay", {})
            soft = finite_number(timing.get("waitTimeBotSoft", 5000), 5000, lower=50.0) / 1000.0
            self.hard_turn_s = finite_number(timing.get("waitTimeBotMax", 35000), 35000,
                                              lower=100.0) / 1000.0
            requested = finite_number(self.dqn.get("runtime_budget_s", 3.5), 3.5,
                                      lower=0.05, upper=max(0.05, soft))
            reserve = finite_number(self.dqn.get("runtime_reserve_s", 0.5), 0.5,
                                    lower=0.05, upper=self.hard_turn_s)
            # The normal path is constrained below the 5 s soft boundary; hard alarm remains a
            # process-safety reserve rather than an alternate decision budget.
            self.turn_budget_s = min(requested, max(0.05, soft - reserve),
                                     max(0.05, self.hard_turn_s - reserve))
            override = os.environ.get("TERMINAL_TURN_BUDGET_S")
            if override:
                self.turn_budget_s = min(self.turn_budget_s, finite_number(
                    override, self.turn_budget_s, lower=0.05, upper=self.turn_budget_s))
            self._alarm_after_s = max(0.05, self.hard_turn_s - reserve)
            default_checkpoint = Path(__file__).resolve().parent / str(
                self.dqn.get("checkpoint", "checkpoints/terminal_dqn.json"))
            checkpoint = Path(os.environ.get("TERMINAL_DQN_CHECKPOINT", str(default_checkpoint)))
            self.policy = DoubleDQNPolicy.load(str(checkpoint), config_fingerprint(config),
                                                require_posttrain=True)
            self._ready = True
            gamelib.debug_write("[dqn] ready actions=%s budget=%.2fs" %
                                (self.dqn.get("max_legal_actions", 20), self.turn_budget_s))
        except Exception:
            self._ready = False
            gamelib.debug_write("[dqn] startup/checkpoint failure:\n" + traceback.format_exc()[:1500])

    def on_turn(self, turn_state):
        start = time.monotonic()
        state = None
        note = "runtime-fallback"
        alarm = self._arm_turn_alarm()
        try:
            state = gamelib.GameState(self.config, turn_state)
            state.suppress_warnings(True)
            self._sanitize_live_state_numbers(state)
            if not self._ready:
                raise CheckpointError("trained Q checkpoint unavailable")
            note = self._q_turn(state, start)
        except _TurnDeadline:
            note = "deadline-fallback"
            self.safe_fallback(state)
        except Exception:
            note = "runtime-fallback"
            gamelib.debug_write("[dqn] turn failure:\n" + traceback.format_exc()[:1500])
            self.safe_fallback(state)
        except BaseException as exc:
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            note = "base-runtime-fallback"
            gamelib.debug_write("[dqn] nonstandard turn failure:\n" + traceback.format_exc()[:1500])
            self.safe_fallback(state)
        finally:
            self._disarm_turn_alarm(alarm)
        self._submit_safely(state)
        elapsed = time.monotonic() - start
        self._turn_times.append(elapsed)
        try:
            gamelib.debug_write("[dqn] t=%s %s dt=%dms" %
                                (state.turn_number if state is not None else "?", note, elapsed * 1000.0))
        except Exception:
            pass

    def _q_turn(self, game_state, start):
        deadline = start + self.turn_budget_s
        board = read_board(game_state, self.simcfg)
        horizon = _bounded_int(self.dqn.get("max_episode_turns", 100), 100, 1, 200)
        if time.monotonic() >= deadline:
            raise _TurnDeadline("before legal action compilation")
        actions = legal_actions(board, self.params, self.scored_on, horizon)
        if time.monotonic() >= deadline:
            raise _TurnDeadline("during legal action compilation")
        if not actions:
            raise RuntimeError("empty legal action support")
        values = self.policy.q_values(actions[0].state_features,
                                      [item.action_features for item in actions])
        # Candidate support is the legal-action mask; impossible plans never enter this vector.
        choice = masked_argmax(values, [True] * len(actions))
        apply_ops_live(game_state, actions[choice].prepared.ops)
        return "q=%+.4f a=%s support=%d" % (values[choice], actions[choice].candidate.label, len(actions))

    def _arm_turn_alarm(self):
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
        except (OSError, ValueError):
            return None

    @staticmethod
    def _disarm_turn_alarm(saved):
        if saved is None:
            return
        try:
            signal.setitimer(signal.ITIMER_REAL, 0.0)
            handler, timer = saved
            signal.signal(signal.SIGALRM, handler)
            if timer[0] > 0:
                signal.setitimer(signal.ITIMER_REAL, timer[0], timer[1])
        except (OSError, ValueError):
            pass

    @staticmethod
    def _sanitize_live_state_numbers(game_state):
        try:
            for resources in game_state._player_resources:
                resources["SP"] = finite_number(resources.get("SP", 0.0), 0.0, lower=0.0)
                resources["MP"] = finite_number(resources.get("MP", 0.0), 0.0, lower=0.0)
        except Exception:
            pass

    def safe_fallback(self, game_state):
        """Only explicit runtime/checkpoint/deadline failure path; never a Q-policy branch."""
        if game_state is None:
            return
        try:
            shorthands = [item.get("shorthand") for item in game_state.config.get("unitInformation", [])]
            if len(shorthands) < 4 or any(not item for item in shorthands[:4]):
                return
            wall, turret, scout = shorthands[0], shorthands[2], shorthands[3]
            game_state.attempt_spawn(turret, [[3, 12], [24, 12], [13, 11], [14, 11]])
            game_state.attempt_spawn(wall, [[0, 13], [27, 13], [13, 12], [14, 12]])
            game_state.attempt_upgrade([[3, 12], [24, 12]])
            game_state.attempt_spawn(scout, [14, 0], 1)
        except Exception:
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

    def on_action_frame(self, turn_string):
        try:
            frame = json.loads(turn_string)
            for breach in frame.get("events", {}).get("breach", []):
                if len(breach) >= 5 and breach[4] == 2:
                    xy = (int(breach[0][0]), int(breach[0][1]))
                    if xy not in self.scored_on:
                        self.scored_on = (self.scored_on + [xy])[-12:]
        except Exception:
            pass


if __name__ == "__main__":
    AlgoStrategy().start()
