"""Deterministic realized-outcome memory for AC-RHC offensive action signatures."""
from __future__ import annotations

from collections import Counter, deque
from collections.abc import Mapping

from .adapter import FF, EF, DF, PI, EI

_STRUCTURES = (FF, EF, DF)
_CONTROL_ATTACKERS = (PI, EI)
_SELF = 1
_ENEMY = 2


def canonical_attack_signature(ops):
    """Aggregate resolved Scout/Demolisher deploys independent of op ordering."""
    counts = Counter()
    for op in ops or ():
        if not isinstance(op, (list, tuple)) or len(op) < 5 or op[0] != "deploy":
            continue
        try:
            unit, x, y, count = int(op[1]), int(op[2]), int(op[3]), int(op[4])
        except (TypeError, ValueError, OverflowError):
            continue
        if unit in _CONTROL_ATTACKERS and count > 0:
            counts[(unit, x, y)] += count
    return tuple((unit, x, y, counts[(unit, x, y)]) for unit, x, y in sorted(counts))


def canonical_defense_signature(ops):
    """Resolved friendly structure edits that can change an attack's route/support."""
    signature = []
    for op in ops or ():
        if not isinstance(op, (list, tuple)) or len(op) < 4:
            continue
        kind = op[0]
        if kind not in ("build", "upg", "rm"):
            continue
        try:
            unit, x, y = int(op[1]), int(op[2]), int(op[3])
        except (TypeError, ValueError, OverflowError):
            continue
        signature.append((str(kind), unit, x, y))
    return tuple(sorted(signature))


def enemy_board_fingerprint(board):
    """Canonical enemy geometry/state relevant to whether an attack should be retried."""
    return tuple(sorted(
        (int(s.x), int(s.y), int(s.t), bool(s.up), round(float(s.hp), 3), bool(s.rm))
        for s in board.opp_structs
    ))


class OutcomeLedger:
    """Suppress exact zero-control retries until their enemy-board fingerprint changes."""

    def __init__(self, max_failures=128):
        self.max_failures = max(1, int(max_failures))
        self._failed_order = deque()
        self._failed = set()
        self._pending = None

    def finalize_previous(self):
        """Close the prior action only after at least one reliably attributed action frame."""
        pending = self._pending
        self._pending = None
        if pending is None or not pending["saw_reliable_frame"]:
            return False
        for unit, x, y, expected in pending["signature"]:
            if pending["observed_spawns"][(unit, x, y)] < expected:
                return False
        if pending["breaches"] > 0 or pending["stationary_damage"] > 0.0:
            return False
        key = (pending["signature"], pending["defense_signature"], pending["fingerprint"])
        if key not in self._failed:
            self._failed.add(key)
            self._failed_order.append(key)
            while len(self._failed_order) > self.max_failures:
                self._failed.discard(self._failed_order.popleft())
        return True

    def record_commit(self, turn, ops, fingerprint):
        signature = canonical_attack_signature(ops)
        if not signature:
            self._pending = None
            return False
        self._pending = {
            "turn": int(turn),
            "signature": signature,
            "defense_signature": canonical_defense_signature(ops),
            "fingerprint": tuple(fingerprint),
            "saw_reliable_frame": False,
            "observed_spawns": Counter(),
            "breaches": 0,
            "stationary_damage": 0.0,
        }
        return True

    def observe_frame(self, frame):
        pending = self._pending
        if pending is None or not isinstance(frame, Mapping):
            return False
        turn_info = frame.get("turnInfo")
        events = frame.get("events")
        if not isinstance(turn_info, (list, tuple)) or len(turn_info) < 2 \
                or not isinstance(events, Mapping):
            return False
        try:
            if int(turn_info[1]) != pending["turn"]:
                return False
        except (TypeError, ValueError, OverflowError):
            return False
        pending["saw_reliable_frame"] = True
        for event in events.get("spawn", ()):
            try:
                location, unit, owner = event[0], int(event[1]), int(event[3])
                x, y = int(location[0]), int(location[1])
            except (TypeError, ValueError, IndexError, OverflowError):
                continue
            if owner == _SELF and unit in _CONTROL_ATTACKERS:
                pending["observed_spawns"][(unit, x, y)] += 1
        for event in events.get("breach", ()):
            try:
                if int(event[4]) == _SELF:
                    pending["breaches"] += 1
            except (TypeError, ValueError, IndexError, OverflowError):
                continue
        for event in events.get("damage", ()):
            try:
                amount, unit, owner = float(event[1]), int(event[2]), int(event[4])
            except (TypeError, ValueError, IndexError, OverflowError):
                continue
            if owner == _ENEMY and unit in _STRUCTURES and amount > 0.0:
                pending["stationary_damage"] += amount
        return True

    def suppresses(self, ops, fingerprint):
        signature = canonical_attack_signature(ops)
        defense = canonical_defense_signature(ops)
        return bool(signature and (signature, defense, tuple(fingerprint)) in self._failed)

    @property
    def failed_count(self):
        return len(self._failed)
