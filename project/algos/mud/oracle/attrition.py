"""Bounded, config-relative memory of damage to our stationary structures.

The live board is sampled once per planning turn.  The memory deliberately
tracks settled board state rather than action-frame damage events: destroyed
pieces, retained HP debt, repairs, and pending removals therefore have one
deterministic interpretation.
"""
from __future__ import annotations

from dataclasses import dataclass
import math

from .adapter import DF, EF, FF
from .safety import finite_number


@dataclass(frozen=True)
class OwnStructureSnapshot:
    unit: int
    upgraded: bool
    hp: float
    full_hp: float
    material: float


@dataclass(frozen=True)
class AttritionEvent:
    turn: int
    sector: tuple[int, int]
    tiles: tuple[tuple[int, int], ...]
    lost_tiles: tuple[tuple[int, int], ...]
    material: float


class OwnStationaryAttritionMemory:
    """Recent local damage/loss evidence with hard size and time bounds."""

    MAX_STRUCTURES = 420
    MAX_REGIONS = 64
    MAX_EVENTS = 48
    HOT_ACTIVITY = 1.25
    PRUNE_ACTIVITY = 0.05

    def __init__(self, cfg):
        self.cfg = cfg
        base_range = finite_number(
            getattr(cfg.stat(DF, False), "attack_range", 0.0),
            0.0, lower=0.0)
        self.sector_span = max(1, int(math.ceil(base_range)))
        # Preserve one prior impulse through a normal local traversal/cadence
        # interval.  For the live 4.5-range Destructor this is six turns; the
        # value is derived from config geometry rather than a replay cadence.
        self.repeat_window = max(2, int(math.ceil(base_range)) + 1)
        self.decay = 0.30 ** (1.0 / self.repeat_window)
        self.last_turn = None
        self.snapshot: dict[tuple[int, int], OwnStructureSnapshot] = {}
        self.activity: dict[tuple[int, int], float] = {}
        self.material: dict[tuple[int, int], float] = {}
        self.events: list[AttritionEvent] = []

    def sector_for(self, tile):
        x, y = int(tile[0]), int(tile[1])
        return x // self.sector_span, y // self.sector_span

    def _snapshot(self, struct):
        unit = int(struct.t)
        upgraded = bool(getattr(struct, "up", False))
        stat = self.cfg.stat(unit, upgraded)
        configured_hp = finite_number(
            getattr(stat, "health", 0.0), 0.0, lower=0.0)
        full_hp = finite_number(
            self.cfg.full_hp(unit, upgraded)
            if hasattr(self.cfg, "full_hp") else configured_hp,
            configured_hp, lower=0.0)
        hp = finite_number(
            getattr(struct, "hp", full_hp), full_hp, lower=0.0)
        material = finite_number(
            getattr(stat, "cost_sp", 0.0), 0.0, lower=0.0)
        return OwnStructureSnapshot(
            unit, upgraded, round(hp, 6), full_hp, material)

    def update(self, board, ignored_tiles=()):
        """Compare one settled board per turn; repeated calls are no-ops.

        ``ignored_tiles`` suppresses intentional corridor/door changes.  A
        structure already marked for removal is also suppressed, so its
        disappearance on the following snapshot cannot masquerade as damage.
        """
        turn = int(board.turn)
        if self.last_turn is not None and turn <= self.last_turn:
            return False
        ignored = {(int(x), int(y)) for x, y in ignored_tiles}
        pending_removal = {
            (int(s.x), int(s.y)) for s in getattr(board, "my_structs", ())
            if bool(getattr(s, "rm", False))
        }
        current = {}
        for struct in getattr(board, "my_structs", ()):
            if bool(getattr(struct, "rm", False)):
                continue
            tile = int(struct.x), int(struct.y)
            if len(current) >= self.MAX_STRUCTURES:
                break
            current[tile] = self._snapshot(struct)

        elapsed = 1 if self.last_turn is None else max(1, turn - self.last_turn)
        decay = self.decay ** elapsed
        self.activity = {
            sector: value * decay for sector, value in self.activity.items()
            if value * decay >= self.PRUNE_ACTIVITY
        }
        self.material = {
            sector: value * decay for sector, value in self.material.items()
            if value * decay >= self.PRUNE_ACTIVITY
        }

        affected: dict[tuple[int, int], set[tuple[int, int]]] = {}
        lost: dict[tuple[int, int], set[tuple[int, int]]] = {}
        value_by_sector: dict[tuple[int, int], float] = {}
        suppressed = ignored | pending_removal
        for tile, before in self.snapshot.items():
            if tile in suppressed:
                continue
            after = current.get(tile)
            amount = 0.0
            was_lost = False
            if after is None:
                amount = before.material
                was_lost = True
            elif (after.unit == before.unit
                  and after.upgraded == before.upgraded
                  and after.hp + 1.0e-6 < before.hp):
                fraction = ((before.hp - after.hp) /
                            max(1.0e-9, before.full_hp))
                amount = before.material * max(0.0, min(1.0, fraction))
            if amount <= 0.0:
                continue
            sector = self.sector_for(tile)
            affected.setdefault(sector, set()).add(tile)
            if was_lost:
                lost.setdefault(sector, set()).add(tile)
            value_by_sector[sector] = value_by_sector.get(sector, 0.0) + amount

        for sector in sorted(affected):
            # At most one activity impulse per local region per turn.  A single
            # large volley is not confused with repeated attrition.
            self.activity[sector] = self.activity.get(sector, 0.0) + 1.0
            self.material[sector] = (
                self.material.get(sector, 0.0) + value_by_sector[sector])
            self.events.append(AttritionEvent(
                turn, sector, tuple(sorted(affected[sector])),
                tuple(sorted(lost.get(sector, ()))),
                round(value_by_sector[sector], 6)))

        if len(self.activity) > self.MAX_REGIONS:
            keep = set(sorted(
                self.activity,
                key=lambda sector: (self.activity[sector],
                                    self.material.get(sector, 0.0), sector),
                reverse=True)[:self.MAX_REGIONS])
            self.activity = {key: self.activity[key] for key in keep}
            self.material = {key: self.material.get(key, 0.0) for key in keep}
        self.events = self.events[-self.MAX_EVENTS:]
        self.snapshot = current
        self.last_turn = turn
        return True

    def hot_regions(self):
        """Return deterministic hottest-first repeated-attrition regions."""
        regions = [sector for sector, activity in self.activity.items()
                   if activity + 1.0e-9 >= self.HOT_ACTIVITY]
        return sorted(
            regions,
            key=lambda sector: (-self.activity[sector],
                                -self.material.get(sector, 0.0), sector))

    def recent_tiles(self, sector):
        """Most recently affected tiles in one region, newest first."""
        result = []
        seen = set()
        for event in reversed(self.events):
            if event.sector != sector:
                continue
            for tile in event.tiles:
                if tile not in seen:
                    seen.add(tile)
                    result.append(tile)
        return tuple(result)
