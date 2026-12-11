"""Versioned immutable action values used at the clean game boundary.

The action payload intentionally contains only legal *realized* operations.  Labels
and candidate provenance live outside the canonical bytes, which means two templates
that resolve to the same deploy deduplicate correctly.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
from typing import Any, Iterable, Mapping, Sequence


CANONICAL_ACTION_VERSION = 1
DEFAULT_BOARD_SIZE = 28
UNIT_NAMES = ("FF", "EF", "DF", "PI", "EI", "SI")
UNIT_IDS = {name: index for index, name in enumerate(UNIT_NAMES)}


def _canonical_unit(unit: Any) -> Any:
    """Return a JSON-stable unit token without relying on object reprs."""
    if isinstance(unit, bool):
        return int(unit)
    if isinstance(unit, int):
        return unit
    if isinstance(unit, float) and unit.is_integer():
        return int(unit)
    value = str(unit).upper()
    return UNIT_IDS.get(value, value)


def _actor_xy(x: int, y: int, player: int, board_size: int) -> tuple[int, int]:
    """Map absolute player-two coordinates into player-one canonical orientation."""
    if int(player) == 2:
        return int(board_size) - 1 - int(x), int(board_size) - 1 - int(y)
    return int(x), int(y)


@dataclass(frozen=True, order=True)
class StationaryOp:
    """One ordered stationary command: build, upgrade, or remove."""

    kind: str
    unit: Any
    x: int
    y: int

    def canonical_tuple(self, player: int, board_size: int) -> tuple[Any, ...]:
        x, y = _actor_xy(self.x, self.y, player, board_size)
        return str(self.kind), _canonical_unit(self.unit), x, y


@dataclass(frozen=True, order=True)
class MobileOp:
    """One ordered mobile deploy command, with its resolved count."""

    unit: Any
    x: int
    y: int
    count: int

    def canonical_tuple(self, player: int, board_size: int) -> tuple[Any, ...]:
        x, y = _actor_xy(self.x, self.y, player, board_size)
        return _canonical_unit(self.unit), x, y, int(self.count)


@dataclass(frozen=True)
class FullAction:
    """Complete stationary plus mobile deploy for exactly one player.

    The operation order is semantic: affordability and build/upgrade interactions are
    resolved in this order by the candidate compiler and must be replayed identically
    by a mechanics backend.  ``label`` is intentionally excluded from canonical bytes.
    """

    stationary: tuple[StationaryOp, ...] = field(default_factory=tuple)
    mobile: tuple[MobileOp, ...] = field(default_factory=tuple)
    label: str = ""
    board_size: int = DEFAULT_BOARD_SIZE

    def canonical_bytes(self, player: int) -> bytes:
        return canonical_action(self, player)

    def digest(self, player: int) -> str:
        return hashlib.sha256(self.canonical_bytes(player)).hexdigest()

    @property
    def is_hold(self) -> bool:
        return not self.stationary and not self.mobile

    def replay_ops(self) -> tuple[tuple[Any, ...], ...]:
        """Legacy-compatible resolved grammar used by live and sim adapters."""
        stationary = tuple((op.kind, op.unit, op.x, op.y, 1) for op in self.stationary)
        mobile = tuple(("deploy", op.unit, op.x, op.y, op.count) for op in self.mobile)
        return stationary + mobile


def canonical_action(action: FullAction, player: int) -> bytes:
    """Pure versioned representation stable across processes and player orientation."""
    board_size = max(1, int(getattr(action, "board_size", DEFAULT_BOARD_SIZE)))
    payload = {
        "v": CANONICAL_ACTION_VERSION,
        "board": board_size,
        "stationary": [op.canonical_tuple(player, board_size) for op in action.stationary],
        "mobile": [op.canonical_tuple(player, board_size) for op in action.mobile],
    }
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=True).encode("ascii")


@dataclass(frozen=True)
class CandidateSet:
    """A deterministic support plus provenance for required root actions."""

    actions: tuple[FullAction, ...]
    player: int
    requested_width: int
    tag_indexes: tuple[tuple[str, int], ...] = field(default_factory=tuple)
    diagnostics: tuple[tuple[str, str], ...] = field(default_factory=tuple)

    def __iter__(self):
        return iter(self.actions)

    def __len__(self) -> int:
        return len(self.actions)

    @property
    def tags(self) -> Mapping[str, int]:
        return dict(self.tag_indexes)

    def action_for_tag(self, tag: str, default: FullAction | None = None) -> FullAction | None:
        index = self.tags.get(str(tag))
        if index is None or not (0 <= index < len(self.actions)):
            return default
        return self.actions[index]

    @property
    def hold_action(self) -> FullAction:
        return self.action_for_tag("hold", self.actions[0] if self.actions else FullAction()) or FullAction()

    @property
    def safe_action(self) -> FullAction:
        return self.action_for_tag("safe", self.hold_action) or self.hold_action

    @property
    def hard_action(self) -> FullAction:
        return self.action_for_tag("hard", self.safe_action) or self.safe_action

    def hashes(self) -> tuple[str, ...]:
        return tuple(action.digest(self.player) for action in self.actions)


def as_full_action(
    stationary: Iterable[StationaryOp] = (),
    mobile: Iterable[MobileOp] = (),
    *,
    label: str = "",
    board_size: int = DEFAULT_BOARD_SIZE,
) -> FullAction:
    return FullAction(tuple(stationary), tuple(mobile), str(label), int(board_size))

