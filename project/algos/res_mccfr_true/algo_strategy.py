"""Upload entrypoint: deterministic lookup only; expensive MCCFR stays offline."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
import signal
import sys
import time
import traceback
from typing import Any, Mapping


_HERE = Path(__file__).resolve().parent
_REPO = _HERE.parents[1]
for candidate in (_REPO, _REPO / "algos" / "res_cfr", _HERE):
    if candidate.exists() and str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

try:
    import gamelib
except Exception:
    gamelib = None

from algos.res_cfr.runtime.live_adapter import (
    ReplayRejected,
    public_state_from_live,
    replay_full_action,
)
from algos.res_cfr.core.game import public_state_from_record
from algos.res_mccfr_true.runtime import AveragePolicyRuntime


class _TurnDeadline(RuntimeError):
    _terminal_deadline = True


def _debug(message: str) -> None:
    try:
        if gamelib is not None:
            gamelib.debug_write(str(message)[:1500])
            return
    except Exception:
        pass
    try:
        sys.stderr.write(str(message)[:1500] + "\n")
        sys.stderr.flush()
    except Exception:
        pass


class _NoGamelibCore:
    def __init__(self) -> None:
        self.config = None


_Base = gamelib.AlgoCore if gamelib is not None else _NoGamelibCore


class AlgoStrategy(_Base):
    def __init__(self) -> None:
        super().__init__()
        self.config: Mapping[str, Any] | None = None
        self.runtime = AveragePolicyRuntime.from_path(_HERE / "policy.json")
        self._breach_counts: dict[tuple[int, int | None, int, int, int], int] = {}
        self._seen_breaches: set[tuple[int, str, int, int, int | None]] = set()
        self._waves: dict[tuple[int, int], dict[str, Any]] = {}
        self._seen_mobile_spawns: set[tuple[int, str, int, int]] = set()
        self._ages: dict[str, int] = {}
        self._submitted = False
        self._replay_started = False
        self._hard_seconds = 33.0

    def on_game_start(self, config: Any) -> None:
        self.config = config if isinstance(config, Mapping) else None
        self._breach_counts = {}
        self._seen_breaches = set()
        self._waves = {}
        self._seen_mobile_spawns = set()
        timings = config.get("timingAndReplay", {}) if isinstance(config, Mapping) else {}
        try:
            hard = float(timings.get("waitTimeBotMax", 35000)) / 1000.0
        except (TypeError, ValueError, OverflowError):
            hard = 35.0
        self._hard_seconds = max(0.1, hard - 2.0)
        _debug("[res-mccfr-true] offline H3 average-policy lookup ready")

    def _arm(self):
        if not hasattr(signal, "setitimer") or not hasattr(signal, "SIGALRM"):
            return None
        try:
            old_handler = signal.getsignal(signal.SIGALRM)
            old_timer = signal.getitimer(signal.ITIMER_REAL)

            def fire(_signum, _frame):
                raise _TurnDeadline("hard deadline reserve")

            signal.signal(signal.SIGALRM, fire)
            signal.setitimer(signal.ITIMER_REAL, self._hard_seconds)
            return old_handler, old_timer
        except (ValueError, OSError):
            return None

    @staticmethod
    def _disarm(value) -> None:
        if value is None:
            return
        try:
            signal.setitimer(signal.ITIMER_REAL, 0.0)
            old_handler, old_timer = value
            signal.signal(signal.SIGALRM, old_handler)
            if old_timer[0] > 0.0:
                signal.setitimer(signal.ITIMER_REAL, old_timer[0], old_timer[1])
        except (ValueError, OSError):
            pass

    def _new_state(self, turn_state: Any):
        if hasattr(turn_state, "attempt_spawn"):
            return turn_state
        if gamelib is None or self.config is None:
            raise RuntimeError("gamelib/config unavailable")
        state = gamelib.GameState(self.config, turn_state)
        suppress = getattr(state, "suppress_warnings", None)
        if callable(suppress):
            suppress(True)
        return state

    def _core_state(self, live: Any):
        records = []
        for structure in live.structures:
            if not structure.creation_id or structure.engine_uid is None:
                raise ValueError("live structure identity is incomplete")
            records.append({
                # Replay adapters use the globally unique numeric engine UID as
                # logical creation identity.  Match that canonical convention
                # so an unchanged live board can receive an exact artifact hit.
                "creation_id": str(structure.engine_uid),
                "engine_uid": structure.engine_uid,
                "player": structure.player,
                "unit_type": structure.unit,
                "xy": [structure.x, structure.y],
                "hp": structure.hp,
                "upgraded": structure.upgraded,
                "age": structure.age,
                "pending_removal": structure.pending_removal,
            })
        return public_state_from_record({
            "turn": live.turn,
            "players": {
                "1": {"hp": live.p1.hp, "sp": live.p1.sp, "mp": live.p1.mp},
                "2": {"hp": live.p2.hp, "sp": live.p2.sp, "mp": live.p2.mp},
            },
            "structures": records,
            "history": live.history,
            "identity_complete": live.identity_complete,
            "history_limit": 12,
        }, cfg=self.config or {})

    def _submit_once(self, game_state: Any) -> None:
        if self._submitted:
            return
        self._submitted = True
        submit = getattr(game_state, "submit_turn", None) if game_state is not None else None
        if callable(submit):
            try:
                submit()
            except Exception:
                pass
        else:
            try:
                sys.stdout.write("[]\n[]\n")
                sys.stdout.flush()
            except Exception:
                pass

    def on_turn(self, turn_state: Any) -> None:
        started = time.monotonic()
        alarm = self._arm()
        game_state = None
        self._submitted = False
        self._replay_started = False
        note = "hold"
        try:
            game_state = self._new_state(turn_state)
            wave_history = [{
                "turn": turn,
                "kind": "mobile_wave",
                "player": player,
                "payload": {
                    "counts": dict(value["counts"]),
                    "spawns": list(value["spawns"]),
                },
            } for (turn, player), value in sorted(self._waves.items())]
            breach_history = [{
                "turn": turn,
                "kind": "breach",
                "player": player,
                "payload": {"xy": [x, y], "unit_type": unit_type, "count": count},
            } for (turn, player, x, y, unit_type), count in sorted(
                self._breach_counts.items(), key=lambda item: str(item[0]),
            )]
            public_history = sorted(
                [*breach_history, *wave_history],
                key=lambda event: (int(event.get("turn", 0)), str(event.get("kind", "")), int(event.get("player") or 0)),
            )[-24:]
            live = public_state_from_live(
                game_state,
                public_history,
                raw_turn_state=turn_state,
                previous_ages=self._ages,
            )
            public = self._core_state(live)
            self._ages = {
                "live:%d:%s" % (structure.player, structure.engine_uid): structure.age
                for structure in public.structures
            }
            # Lookup/generation is cheap; this deadline is only a conservative
            # fail-closed guard and cannot be used to launch an online solve.
            deadline = started + min(1.0, max(0.01, self._hard_seconds * 0.2))
            decision = self.runtime.plan(public, self.config or {}, deadline=deadline, seed=int(public.turn))
            self._replay_started = True
            replay_full_action(game_state, decision.action, self.config or {})
            note = decision.reason
            _debug("[res-mccfr-true] %s exact=%s distance=%s support=%d" % (
                decision.reason,
                decision.exact_state,
                decision.lookup_distance,
                len(decision.probabilities),
            ))
        except _TurnDeadline:
            note = "hard-deadline-submit-current"
        except ReplayRejected as exc:
            # Gamelib mutations are nontransactional.  Submit the existing
            # stream exactly once and never append a second fallback action.
            note = "replay-rejected:" + str(exc)
        except BaseException as exc:
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            note = "error-hold:" + type(exc).__name__
            _debug("[res-mccfr-true] " + traceback.format_exc()[:1300])
        finally:
            self._disarm(alarm)
            self._submit_once(game_state)
            _debug("[res-mccfr-true] %s %.0fms" % (note, (time.monotonic() - started) * 1000.0))

    def on_action_frame(self, turn_string: Any) -> None:
        try:
            frame = json.loads(turn_string) if isinstance(turn_string, str) else turn_string
            if not isinstance(frame, Mapping):
                return
            turn_info = frame.get("turnInfo", ())
            turn = max(0, int(turn_info[1]))
            events = frame.get("events", {})
            for breach in events.get("breach", ()) if isinstance(events, Mapping) else ():
                try:
                    x, y = int(breach[0][0]), int(breach[0][1])
                    unit_type, uid = int(breach[2]), str(breach[3])
                    player = int(breach[4]) if int(breach[4]) in (1, 2) else None
                except (TypeError, ValueError, IndexError):
                    continue
                identity = (turn, uid, x, y, player)
                if identity in self._seen_breaches:
                    continue
                self._seen_breaches.add(identity)
                key = (turn, player, x, y, unit_type)
                self._breach_counts[key] = self._breach_counts.get(key, 0) + 1
            for spawn in events.get("spawn", ()) if isinstance(events, Mapping) else ():
                try:
                    xy = [int(spawn[0][0]), int(spawn[0][1])]
                    unit_type, uid, player = int(spawn[1]), str(spawn[2]), int(spawn[3])
                except (TypeError, ValueError, IndexError):
                    continue
                if unit_type not in (3, 4, 5) or player not in (1, 2):
                    continue
                identity = (turn, uid, unit_type, player)
                if identity in self._seen_mobile_spawns:
                    continue
                self._seen_mobile_spawns.add(identity)
                value = self._waves.setdefault((turn, player), {"counts": Counter(), "spawns": []})
                value["counts"][{3: "PI", 4: "EI", 5: "SI"}[unit_type]] += 1
                value["spawns"].append([xy[0], xy[1], unit_type])
            breach_turns = sorted({key[0] for key in self._breach_counts})
            for old_turn in breach_turns[:-12]:
                for key in tuple(self._breach_counts):
                    if key[0] == old_turn:
                        self._breach_counts.pop(key, None)
            if len(self._waves) > 16:
                for key in sorted(self._waves)[:-16]:
                    self._waves.pop(key, None)
        except Exception:
            pass


if __name__ == "__main__":
    if gamelib is None:
        _debug("[res-mccfr-true] gamelib missing")
    else:
        AlgoStrategy().start()
