"""Deterministic memory for exact attack routes and packet strengths.

The launch tile and full static path are part of :class:`TerminalRouteKey`.
Two spawns can merge into one tail yet reach first contact with different
support, timing, and exposure.  Outcomes are settled only from the following
turn's board plus confirmed breach telemetry, including durable target HP debt.
"""
from __future__ import annotations

from dataclasses import dataclass
import math

from .adapter import DF, EF, FF, EI, PI
from .safety import finite_number


@dataclass(frozen=True)
class TerminalRouteKey:
    """Exact static geometry for one current-board launch route."""

    spawn: tuple[int, int]
    endpoint: tuple[int, int]
    tail: tuple[tuple[int, int], ...]
    path: tuple[tuple[int, int], ...]


@dataclass(frozen=True)
class MaterialSnapshot:
    """Settled enemy material close enough to influence a terminal tail."""

    pieces: tuple[tuple[int, int, int, bool], ...]
    material: float
    health: tuple[tuple[int, int, int, bool, float], ...] = ()


@dataclass(frozen=True)
class PacketSignature:
    """Strength facts whose change makes a genuine EI/PI recommit distinct."""

    unit: int = -1
    count: int = 0
    shield_per_unit: float = 0.0


@dataclass(frozen=True)
class PendingRoute:
    turn: int
    key: TerminalRouteKey
    before: MaterialSnapshot
    unit: int = -1
    count: int = 0
    had_scoring_egress: bool = False
    shield_per_unit: float = 0.0


class TerminalRouteMemory:
    """Remember terminal failures, progress, and confirmed scoring routes.

    All geometry and material thresholds come from the live config.  A route
    remains blocked after a true failure until at least one minimum-cost
    stationary unit's worth of *settled* enemy material has disappeared from
    its terminal killbox.  A breach is the only success signal; durable
    structure removal is progress, not a fabricated score.
    """

    def __init__(self, cfg):
        self.cfg = cfg
        self.tail_length = self._tail_length()
        self.influence_radius = self._influence_radius()
        self.material_unit = self._minimum_stationary_material()
        self.pending: list[PendingRoute] = []
        self.failures: dict[
            TerminalRouteKey, dict[PacketSignature, MaterialSnapshot]
        ] = {}
        self.successes: dict[TerminalRouteKey, MaterialSnapshot] = {}
        self.progress: dict[TerminalRouteKey, MaterialSnapshot] = {}
        # Conversion evidence is deliberately narrower than generic route
        # success/progress.  A mass PI wave may inherit only a tiny PI probe's
        # score or an EI clear that remains physically open.
        self.probe_successes: dict[TerminalRouteKey, MaterialSnapshot] = {}
        self.demo_clears: dict[TerminalRouteKey, MaterialSnapshot] = {}

    def _tail_length(self):
        ranges = []
        for unit in (DF, EF):
            for upgraded in (False, True):
                stat = self.cfg.stat(unit, upgraded)
                ranges.append(finite_number(
                    getattr(stat, "attack_range", 0.0), 0.0, lower=0.0))
                ranges.append(finite_number(
                    getattr(stat, "shield_range", 0.0), 0.0, lower=0.0))
        return max(2, int(math.ceil(max(ranges, default=0.0))))

    def _influence_radius(self):
        ranges = []
        for unit in (DF, EF):
            for upgraded in (False, True):
                stat = self.cfg.stat(unit, upgraded)
                ranges.append(finite_number(
                    getattr(stat, "attack_range", 0.0), 0.0, lower=0.0))
                ranges.append(finite_number(
                    getattr(stat, "shield_range", 0.0), 0.0, lower=0.0))
        return max(1.0, max(ranges, default=0.0))

    def _minimum_stationary_material(self):
        costs = []
        for unit in (FF, EF, DF):
            for upgraded in (False, True):
                stat = self.cfg.stat(unit, upgraded)
                cost = finite_number(getattr(stat, "cost_sp", 0.0), 0.0, lower=0.0)
                if cost > 0.0:
                    costs.append(cost)
        return min(costs) if costs else 1.0

    def key_for_path(self, path):
        """Return the terminal identity for a legal, target-reaching path."""
        normalized = tuple((int(x), int(y)) for x, y in path)
        if not normalized:
            return None
        tail = normalized[-self.tail_length:]
        return TerminalRouteKey(
            spawn=normalized[0], endpoint=normalized[-1], tail=tail,
            path=normalized)

    def snapshot(self, board, key):
        """Take a config-valued settled material snapshot around ``key.tail``."""
        r2 = self.influence_radius * self.influence_radius + 1.0e-9
        pieces = []
        health = []
        material = 0.0
        for struct in getattr(board, "opp_structs", ()):
            x, y = int(struct.x), int(struct.y)
            if not any((x - tx) ** 2 + (y - ty) ** 2 <= r2
                       for tx, ty in key.tail):
                continue
            unit = int(struct.t)
            upgraded = bool(getattr(struct, "up", False))
            pieces.append((x, y, unit, upgraded))
            stat = self.cfg.stat(unit, upgraded)
            material += finite_number(getattr(stat, "cost_sp", 0.0), 0.0, lower=0.0)
            configured_hp = finite_number(
                getattr(stat, "health", 0.0), 0.0, lower=0.0)
            live_hp = finite_number(
                getattr(struct, "hp", configured_hp), configured_hp,
                lower=0.0)
            health.append((x, y, unit, upgraded, round(live_hp, 6)))
        return MaterialSnapshot(
            tuple(sorted(pieces)), material, tuple(sorted(health)))

    def commit(self, board, keys):
        """Remember routes launched this turn; settle them on a later board."""
        turn = int(board.turn)
        seen = set()
        for key in keys:
            if key is None or key in seen:
                continue
            seen.add(key)
            self.pending.append(PendingRoute(turn, key, self.snapshot(board, key)))

    def commit_typed(self, board, attempts):
        """Remember unit/count/support/egress facts for exact recommits."""
        turn = int(board.turn)
        seen = set()
        for attempt in attempts:
            if len(attempt) < 4:
                continue
            key, unit, count, had_scoring_egress = attempt[:4]
            shield_per_unit = attempt[4] if len(attempt) >= 5 else 0.0
            if key is None:
                continue
            shield_per_unit = round(finite_number(
                shield_per_unit, 0.0, lower=0.0), 3)
            identity = (key, int(unit), max(0, int(count)), shield_per_unit)
            if identity in seen:
                continue
            seen.add(identity)
            self.pending.append(PendingRoute(
                turn, key, self.snapshot(board, key), int(unit),
                max(0, int(count)), bool(had_scoring_egress),
                shield_per_unit))

    @staticmethod
    def _breached(breach_locations, turn, endpoint, unit=None):
        row = breach_locations.get(int(turn), {}) if breach_locations else {}
        value = row.get(tuple(endpoint), 0)
        if isinstance(value, dict):
            if unit is None or int(unit) < 0:
                return sum(int(count) for count in value.values()) > 0
            return int(value.get(int(unit), 0)) > 0
        return int(value) > 0

    @staticmethod
    def _durable_removal(before, after):
        before_by_tile = {(x, y): (unit, upgraded)
                          for x, y, unit, upgraded in before.pieces}
        after_by_tile = {(x, y): (unit, upgraded)
                         for x, y, unit, upgraded in after.pieces}
        removed = [tile for tile in before_by_tile if tile not in after_by_tile]
        # A replacement at the same coordinate is not durable removal, even if it
        # changes type or upgrade level; the terminal killbox is still occupied.
        return bool(removed)

    @staticmethod
    def _durable_damage(before, after):
        """Whether an unchanged live structure retained lower settled HP."""
        before_hp = {(x, y, unit, upgraded): hp
                     for x, y, unit, upgraded, hp in before.health}
        after_hp = {(x, y, unit, upgraded): hp
                    for x, y, unit, upgraded, hp in after.health}
        return any(
            identity in after_hp
            and after_hp[identity] + 1.0e-6 < hp
            for identity, hp in before_hp.items()
        )

    @staticmethod
    def _signature(unit=-1, count=0, shield_per_unit=0.0):
        return PacketSignature(
            int(unit), max(0, int(count)), round(finite_number(
                shield_per_unit, 0.0, lower=0.0), 3))

    def _forget_failures(self, key):
        self.failures.pop(key, None)

    def settle(self, board, breach_locations):
        """Apply confirmed results for routes launched before this board snapshot."""
        current_turn = int(board.turn)
        remaining = []
        for pending in self.pending:
            if pending.turn >= current_turn:
                remaining.append(pending)
                continue
            after = self.snapshot(board, pending.key)
            breached = self._breached(
                breach_locations, pending.turn, pending.key.endpoint,
                pending.unit if pending.unit >= 0 else None)
            removed = self._durable_removal(pending.before, after)
            damaged = self._durable_damage(pending.before, after)
            signature = self._signature(
                pending.unit, pending.count, pending.shield_per_unit)
            if breached:
                self.successes[pending.key] = after
                self._forget_failures(pending.key)
                self.progress.pop(pending.key, None)
                if (pending.unit == PI and 1 <= pending.count <= 2
                        and pending.had_scoring_egress):
                    self.probe_successes[pending.key] = after
            elif removed or damaged:
                # Destruction or retained target HP debt is useful siege
                # progress, but neither is a score.  In particular, a
                # productive non-removing Flint volley must not blacklist the
                # identical supported follow-up packet.
                self.progress[pending.key] = after
                self._forget_failures(pending.key)
                if pending.unit == EI and removed:
                    self.demo_clears[pending.key] = after
            else:
                self.failures.setdefault(pending.key, {})[signature] = after
                self.successes.pop(pending.key, None)
                # A later exact-route failure is stronger and fresher evidence
                # than an earlier opening on that same route.
                self.probe_successes.pop(pending.key, None)
                self.demo_clears.pop(pending.key, None)
        self.pending = remaining

    def is_blocked(self, board, key, unit=-1, count=0, shield_per_unit=0.0):
        """Whether this geometry has failed for an equal-or-stronger packet.

        A larger packet, more collected shield, or another spawn/full path is a
        real recommit and is not vetoed by weaker evidence.
        """
        rows = self.failures.get(key)
        if not rows:
            return False
        requested = self._signature(unit, count, shield_per_unit)
        if requested.unit < 0:
            relevant = list(rows.items())
        else:
            relevant = [
                (signature, failed) for signature, failed in rows.items()
                if signature.unit == requested.unit
                and signature.count >= requested.count
                and signature.shield_per_unit + 1.0e-9
                >= requested.shield_per_unit
            ]
        if not relevant:
            return False
        current = self.snapshot(board, key)
        blocked = False
        for signature, failed in relevant:
            # Re-arm after either a config-material removal or retained HP debt.
            # More construction/repairs never fabricate an improvement.
            if (current.material + self.material_unit
                    <= failed.material + 1.0e-9
                    or self._durable_damage(failed, current)):
                rows.pop(signature, None)
                continue
            blocked = True
        if not rows:
            self.failures.pop(key, None)
        return blocked

    def prefers(self, board, key):
        """A confirmed breach remains preferred while terminal material is similar."""
        success = self.successes.get(key)
        if success is None:
            return False
        current = self.snapshot(board, key)
        return abs(current.material - success.material) < self.material_unit - 1.0e-9

    def has_conversion_evidence(self, board, key, has_scoring_egress=True):
        """Authorize mass scouts only for an exact, still-open scoring route.

        No endpoint/tail-overlap approximation is used here.  Any newly rebuilt
        piece in the terminal snapshot (including a replacement or upgrade at
        the same coordinate) revokes the permission immediately.  Additional
        destruction is allowed because it only makes the recorded opening wider.
        """
        if not has_scoring_egress or key is None:
            return False
        current_pieces = set(self.snapshot(board, key).pieces)
        for evidence in (self.probe_successes, self.demo_clears):
            prior = evidence.get(key)
            if prior is None:
                continue
            if current_pieces.issubset(set(prior.pieces)):
                return True
        return False
