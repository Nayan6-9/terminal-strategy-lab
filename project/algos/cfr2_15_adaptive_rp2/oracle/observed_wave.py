"""Bounded public action-frame evidence for repeated opponent waves.

This deliberately records only public enemy spawn events.  It is not a replay
model: completed action turns are compact signatures, and the only actionable
pattern is a repeated, pure Scout wave at one exact absolute spawn tile.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from .adapter import PI


_MAX_COMPLETED_TURNS = 8
_MAX_PENDING_TURNS = 8
_MAX_EVENTS_PER_TURN = 512


def _positive_int(value, default, upper):
    try:
        value = int(value)
    except (TypeError, ValueError, OverflowError):
        value = default
    return max(0, min(int(upper), value))


@dataclass(frozen=True)
class WaveSignature:
    unit_type: int
    spawn: tuple[int, int]
    count: int


@dataclass(frozen=True)
class CompletedWave:
    turn: int
    signatures: tuple[WaveSignature, ...]
    total: int
    pure_scout: bool
    dominant_spawn: tuple[int, int] | None


@dataclass(frozen=True)
class RepeatedScoutWave:
    spawn: tuple[int, int]
    latest_count: int
    latest_turn: int
    occurrences: int


class ObservedWaveTracker:
    """Keep at most eight completed public enemy action turns.

    Spawn events are keyed by ``(turn, uid)`` while their action turn is still
    pending.  A later deploy board calls :meth:`finalize_before`, which makes
    those signatures immutable and therefore prevents duplicate action frames
    from inflating a wave.
    """

    def __init__(self, config=None):
        self._config_enabled = config is not False and config != 0
        self.params = dict(config) if isinstance(config, dict) else {}
        self._pending = {}
        self._seen = set()
        self._completed = []
        self._finalized_through = None

    @property
    def completed_turns(self):
        return tuple(self._completed)

    def observe_action_frame(self, state):
        """Record valid public player-two mobile spawns from one action frame."""
        if not isinstance(state, dict):
            return
        info = state.get("turnInfo", [])
        if not isinstance(info, (list, tuple)) or len(info) < 2:
            return
        try:
            turn = int(info[1])
        except (TypeError, ValueError, OverflowError):
            return
        if self._finalized_through is not None and turn <= self._finalized_through:
            return
        events = state.get("events", {})
        spawns = events.get("spawn", []) if isinstance(events, dict) else []
        if not isinstance(spawns, (list, tuple)):
            return
        bucket = self._pending.setdefault(turn, {})
        for event in spawns:
            if not isinstance(event, (list, tuple)) or len(event) < 4:
                continue
            try:
                xy, kind, uid, player = event[:4]
                x, y = int(xy[0]), int(xy[1])
                kind, player = int(kind), int(player)
            except (TypeError, ValueError, OverflowError, IndexError):
                continue
            if player != 2 or kind not in (PI, PI + 1, PI + 2):
                continue
            key = (turn, str(uid))
            if key in self._seen:
                continue
            if len(bucket) >= _MAX_EVENTS_PER_TURN:
                break
            self._seen.add(key)
            bucket[str(uid)] = (kind, (x, y))
        self._trim_pending()

    def _trim_pending(self):
        while len(self._pending) > _MAX_PENDING_TURNS:
            turn = min(self._pending)
            for uid in self._pending.pop(turn):
                self._seen.discard((turn, uid))

    def finalize_before(self, before_turn):
        """Finalize action turns strictly before the live deploy turn."""
        try:
            before_turn = int(before_turn)
        except (TypeError, ValueError, OverflowError):
            return
        for turn in sorted(t for t in self._pending if t < before_turn):
            events = self._pending.pop(turn)
            for uid in events:
                self._seen.discard((turn, uid))
            self._finalize_turn(turn, events.values())
        finalized = before_turn - 1
        if self._finalized_through is None or finalized > self._finalized_through:
            self._finalized_through = finalized

    def _finalize_turn(self, turn, events):
        events = list(events)
        if not events:
            return
        signatures = Counter(events)
        packed = tuple(
            WaveSignature(kind, spawn, count)
            for (kind, spawn), count in sorted(signatures.items(),
                                               key=lambda item: (item[0][0], item[0][1]))
        )
        pure_scout = bool(events) and all(kind == PI for kind, _spawn in events)
        spawn_counts = Counter(spawn for _kind, spawn in events)
        dominant_spawn = None
        if pure_scout and spawn_counts:
            largest = max(spawn_counts.values())
            leaders = [spawn for spawn, count in spawn_counts.items() if count == largest]
            if len(leaders) == 1:
                dominant_spawn = leaders[0]
        self._completed.append(CompletedWave(
            int(turn), packed, len(events), pure_scout, dominant_spawn))
        self._completed = self._completed[-_MAX_COMPLETED_TURNS:]

    def repeated_pure_scout_wave(self, current_turn=None):
        """Return the newest exact-spawn repeated Scout wave, else ``None``.

        A false/zero control disables this feature.  The lookback is clamped to
        the eight-turn memory so public evidence cannot grow with match length.
        """
        if not self._config_enabled or not bool(self.params.get("enable", True)):
            return None
        minimum = _positive_int(self.params.get("min_scouts", 8), 8, 4096)
        lookback = _positive_int(self.params.get("lookback_turns", 8), 8,
                                 _MAX_COMPLETED_TURNS)
        if minimum <= 0 or lookback <= 0:
            return None
        if current_turn is not None:
            try:
                current_turn = int(current_turn)
            except (TypeError, ValueError, OverflowError):
                return None
        by_spawn = {}
        for wave in self._completed:
            if (not wave.pure_scout or wave.total < minimum
                    or wave.dominant_spawn is None):
                continue
            by_spawn.setdefault(wave.dominant_spawn, []).append(wave)

        candidates = []
        for spawn, waves in by_spawn.items():
            latest = waves[-1]
            if current_turn is not None and current_turn - latest.turn > lookback:
                continue
            recent = [wave for wave in waves
                      if latest.turn - wave.turn <= lookback]
            if len(recent) >= 2:
                candidates.append(RepeatedScoutWave(
                    spawn, latest.total, latest.turn, len(recent)))
        if not candidates:
            return None
        return max(candidates, key=lambda wave: (wave.latest_turn, wave.occurrences,
                                                  wave.latest_count,
                                                  -wave.spawn[0], -wave.spawn[1]))
