"""Bounded, public replay evidence for one exact opponent scout-wave column.

This module never predicts hidden state.  It only aggregates opponent mobile spawn events that the
engine exposed in action frames, finalizes a turn once a later turn is seen, and keeps at most eight
completed waves.  It has no module-global state, so each game begins with a fresh tracker.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from .adapter import EI, PI, SI
from .safety import bounded_count, finite_number

_MOBILES = frozenset((PI, EI, SI))
_MAX_HISTORY = 8


@dataclass(frozen=True)
class CompletedWave:
    """One completed action turn's exact stationary spawn signature."""

    turn: int
    signature: tuple  # sorted ``(unit_type, x, y, count)`` entries
    total_scouts: int
    pure_scout: bool
    dominant_spawn: tuple | None


class ObservedWaveTracker:
    """Per-game public action-frame accumulator with bounded memory and UID deduplication."""

    def __init__(self):
        self._open = {}             # turn -> {(turn, uid): (type, x, y)}
        self._seen = set()          # exact public event identities while relevant
        self._completed = []        # oldest -> newest, hard-capped to eight
        self._finalized_through = -1

    @property
    def completed(self):
        return tuple(self._completed)

    def observe_action_frame(self, state):
        """Ingest an action frame; malformed/non-opponent/non-mobile events are ignored."""
        info = state.get("turnInfo", []) if isinstance(state, dict) else []
        if len(info) < 2:
            return
        try:
            turn = int(info[1])
        except (TypeError, ValueError, OverflowError):
            return
        self.finalize_before(turn)
        if turn <= self._finalized_through:
            return
        events = state.get("events", {})
        spawn_events = events.get("spawn", []) if isinstance(events, dict) else []
        turn_events = self._open.setdefault(turn, {})
        for event in spawn_events:
            if not isinstance(event, (list, tuple)) or len(event) < 4:
                continue
            try:
                xy, unit_type, uid, owner = event[:4]
                unit_type, owner = int(unit_type), int(owner)
                x, y = int(xy[0]), int(xy[1])
            except (TypeError, ValueError, OverflowError, IndexError):
                continue
            if owner != 2 or unit_type not in _MOBILES:
                continue
            key = (turn, str(uid))
            if key in self._seen:
                continue
            self._seen.add(key)
            turn_events[key] = (unit_type, x, y)

    def finalize_before(self, before_turn):
        """Freeze all observed turns strictly before ``before_turn`` in chronological order."""
        try:
            before_turn = int(before_turn)
        except (TypeError, ValueError, OverflowError):
            return
        for turn in sorted(t for t in self._open if t < before_turn):
            events = self._open.pop(turn)
            self._completed.append(self._complete(turn, events.values()))
            self._finalized_through = max(self._finalized_through, turn)
        if len(self._completed) > _MAX_HISTORY:
            self._completed = self._completed[-_MAX_HISTORY:]
        # Only unfinalized turns require duplicate protection.  Finalized turns are permanently
        # rejected above, so dropping their UIDs preserves the same result without unbounded state.
        active_turns = set(self._open)
        self._seen = {key for key in self._seen if key[0] in active_turns}

    @staticmethod
    def _complete(turn, events):
        # ``dict_values`` is truthy even when empty.  Materialize once so an action turn with no
        # opponent mobile spawns finalizes as an ordinary empty, non-qualifying observation.
        events = tuple(events)
        counts = Counter(events)
        signature = tuple(sorted((unit_type, x, y, count)
                                 for (unit_type, x, y), count in counts.items()))
        total_scouts = sum(count for (unit_type, _x, _y), count in counts.items()
                           if unit_type == PI)
        pure_scout = bool(events) and all(unit_type == PI
                                          for unit_type, _x, _y in events)
        dominant_spawn = None
        if pure_scout:
            by_spawn = Counter((x, y) for unit_type, x, y in events if unit_type == PI)
            # Largest actual concentration, then exact absolute coordinate as stable tie-break.
            dominant_spawn = min(by_spawn, key=lambda xy: (-by_spawn[xy], xy[0], xy[1]))
        return CompletedWave(turn, signature, total_scouts, pure_scout, dominant_spawn)

    def repeated_pure_scout_wave(self, current_turn, params):
        """Return the strongest repeated exact-spawn scout observation, or ``None``.

        Activation needs two finalized pure-scout waves at the same dominant absolute coordinate;
        mixed or under-sized waves never contribute.  The selected coordinate is deterministic:
        most qualifying observations, then latest turn, then lower absolute coordinate.
        """
        self.finalize_before(current_turn)
        p = dict(params or {})
        if not p.get("observed_wave_enable", True):
            return None
        lookback = bounded_count(p.get("observed_wave_lookback", _MAX_HISTORY), _MAX_HISTORY)
        min_scouts = bounded_count(p.get("observed_wave_min_scouts", 8), 4096)
        scale = finite_number(p.get("observed_wave_scale", 1.25), 1.25, lower=0.0)
        weight = finite_number(p.get("observed_wave_belief_weight", 0.20), 0.20, lower=0.0)
        if lookback <= 0 or min_scouts <= 0 or scale <= 0.0 or weight <= 0.0:
            return None
        try:
            current_turn = int(current_turn)
        except (TypeError, ValueError, OverflowError):
            return None
        recent = [wave for wave in self._completed
                  if wave.turn >= current_turn - lookback
                  and wave.pure_scout and wave.total_scouts >= min_scouts
                  and wave.dominant_spawn is not None]
        by_spawn = {}
        for wave in recent:
            by_spawn.setdefault(wave.dominant_spawn, []).append(wave)
        candidates = []
        for spawn, waves in by_spawn.items():
            if len(waves) >= 2:
                latest = max(waves, key=lambda wave: wave.turn)
                candidates.append((spawn, waves, latest))
        if not candidates:
            return None
        spawn, waves, latest = min(candidates,
                                   key=lambda item: (-len(item[1]), -item[2].turn,
                                                     item[0][0], item[0][1]))
        return CompletedWave(latest.turn, latest.signature, latest.total_scouts,
                             latest.pure_scout, spawn)
