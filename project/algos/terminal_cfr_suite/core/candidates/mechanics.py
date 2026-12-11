"""Small, defensive readers for the documented public mechanics surface.

Nothing here simulates combat.  It only extracts enough public information to compile
legal, affordable actions and to reject path-sealing templates.  Every reader accepts
both the planned clean mechanics dataclasses and the existing sim/live duck types.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import math
from typing import Any, Iterable, Mapping

from .model import UNIT_IDS, UNIT_NAMES


BOARD_SIZE = 28
MOBILE_CAP = 192
ABS_LIMIT = 1.0e30


def _rethrow_terminal_interrupt(exc: BaseException) -> None:
    if getattr(exc, "_terminal_deadline", False) or isinstance(exc, (KeyboardInterrupt, SystemExit)):
        raise exc


def finite(value: Any, default: float = 0.0, *, lower: float | None = None,
           upper: float = ABS_LIMIT) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        result = float(default)
    if not math.isfinite(result):
        result = float(default)
    if lower is not None:
        result = max(float(lower), result)
    return min(float(upper), result)


def count(value: Any, default: int = 0, *, lower: int = 0, upper: int = MOBILE_CAP) -> int:
    return int(finite(value, default, lower=lower, upper=upper))


def value_of(source: Any, *names: str, default: Any = None) -> Any:
    """Read first available mapping key/attribute without invoking arbitrary callables."""
    for name in names:
        if isinstance(source, Mapping) and name in source:
            return source[name]
        try:
            return getattr(source, name)
        except (AttributeError, TypeError):
            continue
    return default


def xy_of(source: Any) -> tuple[int, int] | None:
    pair = value_of(source, "xy", "location", "loc", default=None)
    if pair is not None:
        try:
            return int(pair[0]), int(pair[1])
        except (TypeError, ValueError, IndexError):
            pass
    x = value_of(source, "x", default=None)
    y = value_of(source, "y", default=None)
    try:
        return int(x), int(y)
    except (TypeError, ValueError, OverflowError):
        return None


def unit_id(value: Any, default: int = -1) -> int:
    if isinstance(value, bool):
        return int(value)
    try:
        if isinstance(value, (int, float)):
            result = int(value)
            return result if 0 <= result < len(UNIT_NAMES) else default
    except (TypeError, ValueError, OverflowError):
        pass
    name = str(value).upper()
    return UNIT_IDS.get(name, default)


def board_size_of(state: Any, cfg: Any = None) -> int:
    for source in (state, cfg):
        if source is None:
            continue
        size = value_of(source, "board_size", "arena_size", "ARENA", default=None)
        size = count(size, BOARD_SIZE, lower=4, upper=64)
        if size:
            return size
    return BOARD_SIZE


def in_bounds(x: int, y: int, board_size: int = BOARD_SIZE) -> bool:
    """Terminal's diamond board, generalized for an even arena size."""
    size = int(board_size)
    half = size // 2
    if x < 0 or y < 0 or x >= size or y >= size:
        return False
    row_width = y + 1 if y < half else size - y
    left = half - row_width
    right = left + 2 * row_width - 1
    return left <= x <= right


def own_territory(x: int, y: int, player: int, board_size: int = BOARD_SIZE) -> bool:
    return in_bounds(x, y, board_size) and ((y < board_size // 2) == (int(player) == 1))


def mirror_xy(x: int, y: int, board_size: int = BOARD_SIZE) -> tuple[int, int]:
    return int(board_size) - 1 - int(x), int(board_size) - 1 - int(y)


def actor_xy(x: int, y: int, player: int, board_size: int = BOARD_SIZE) -> tuple[int, int]:
    """Convert a bottom-player local template coordinate into absolute coordinates."""
    return (int(x), int(y)) if int(player) == 1 else mirror_xy(x, y, board_size)


def local_xy(x: int, y: int, player: int, board_size: int = BOARD_SIZE) -> tuple[int, int]:
    return actor_xy(x, y, player, board_size)


def spawn_tiles(player: int, board_size: int = BOARD_SIZE) -> tuple[tuple[int, int], ...]:
    half = int(board_size) // 2
    bottom = []
    for y in range(half):
        bottom.append((half - 1 - y, y))
        bottom.append((half + y, y))
    if int(player) == 2:
        return tuple(mirror_xy(x, y, board_size) for x, y in bottom)
    return tuple(bottom)


def target_tiles_for_spawn(spawn: tuple[int, int], player: int,
                           board_size: int = BOARD_SIZE) -> tuple[tuple[int, int], ...]:
    """Opponent exit edge dictated by the engine's quadrant routing rule."""
    size = int(board_size)
    half = size // 2
    x, _ = spawn
    # Work in actor-local coordinates, then map the matching top edge back.
    lx, _ly = local_xy(x, spawn[1], player, size)
    # In local bottom coordinates: left side routes to top-right, right to top-left.
    top = []
    if lx < half:
        top = [(size + half - 1 - y, y) for y in range(half, size)]
    else:
        top = [(y - half, y) for y in range(half, size)]
    if int(player) == 2:
        return tuple(mirror_xy(tx, ty, size) for tx, ty in top)
    return tuple(top)


def _neighbors(cell: tuple[int, int], blocked: set[tuple[int, int]], board_size: int):
    x, y = cell
    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        nx, ny = x + dx, y + dy
        if in_bounds(nx, ny, board_size) and (nx, ny) not in blocked:
            yield nx, ny


def shortest_path(spawn: tuple[int, int], player: int, blocked: Iterable[tuple[int, int]],
                  board_size: int = BOARD_SIZE) -> tuple[tuple[int, int], ...] | None:
    """Deterministic BFS used only as a no-self-seal guard, not a combat simulator."""
    blocked_set = set(blocked)
    if spawn in blocked_set or not in_bounds(*spawn, board_size):
        return None
    goals = set(target_tiles_for_spawn(spawn, player, board_size)) - blocked_set
    if not goals:
        return None
    q = deque([spawn])
    parent: dict[tuple[int, int], tuple[int, int] | None] = {spawn: None}
    found: tuple[int, int] | None = None
    while q:
        current = q.popleft()
        if current in goals:
            found = current
            break
        for nxt in _neighbors(current, blocked_set, board_size):
            if nxt not in parent:
                parent[nxt] = current
                q.append(nxt)
    if found is None:
        return None
    result = []
    while found is not None:
        result.append(found)
        found = parent[found]
    return tuple(reversed(result))


def has_open_route(player: int, blocked: Iterable[tuple[int, int]],
                   board_size: int = BOARD_SIZE) -> bool:
    return any(shortest_path(spawn, player, blocked, board_size) is not None
               for spawn in spawn_tiles(player, board_size))


@dataclass(frozen=True)
class PublicStructure:
    x: int
    y: int
    unit: int
    player: int
    upgraded: bool = False
    pending_removal: bool = False
    hp: float = 0.0


@dataclass(frozen=True)
class Resources:
    hp: float = 0.0
    sp: float = 0.0
    mp: float = 0.0


def _player_object(state: Any, player: int) -> Any:
    named = value_of(state, "p1" if int(player) == 1 else "p2", default=None)
    if named is not None:
        return named
    players = value_of(state, "players", "player_states", default=None)
    if isinstance(players, Mapping):
        return players.get(player, players.get(str(player), players.get(int(player) - 1)))
    if isinstance(players, (list, tuple)) and len(players) >= int(player):
        return players[int(player) - 1]
    return None


def player_resources(state: Any, player: int) -> Resources:
    src = _player_object(state, player)
    suffix = "p1" if int(player) == 1 else "p2"
    hp = value_of(src, "hp", "health", default=value_of(state, suffix + "_hp", default=0.0))
    sp = value_of(src, "sp", "SP", "cores", default=value_of(state, suffix + "_sp", default=0.0))
    mp = value_of(src, "mp", "MP", "bits", default=value_of(state, suffix + "_mp", default=0.0))
    return Resources(finite(hp, 0.0, lower=-ABS_LIMIT), finite(sp, 0.0, lower=0.0),
                     finite(mp, 0.0, lower=0.0))


def structures_of(state: Any) -> tuple[PublicStructure, ...]:
    raw = value_of(state, "structures", "stationary_units", "board_structures", default=())
    if isinstance(raw, Mapping):
        raw = raw.values()
    try:
        iterator = iter(raw)
    except TypeError:
        return ()
    result = []
    for item in iterator:
        pos = xy_of(item)
        if pos is None:
            continue
        owner = value_of(item, "player", "owner", default=None)
        if owner is None:
            index = value_of(item, "player_index", default=None)
            owner = None if index is None else count(index, 0, lower=0, upper=1) + 1
        owner = count(owner, 0, lower=0, upper=2)
        typ = unit_id(value_of(item, "unit", "type_idx", "unit_type", "type", "shorthand", default=-1))
        if owner not in (1, 2) or typ not in (0, 1, 2) or not in_bounds(*pos):
            continue
        result.append(PublicStructure(
            pos[0], pos[1], typ, owner,
            bool(value_of(item, "upgraded", "up", default=False)),
            bool(value_of(item, "pending_removal", "rm", "removing", default=False)),
            finite(value_of(item, "hp", "health", default=0.0), 0.0, lower=0.0),
        ))
    return tuple(sorted(result, key=lambda s: (s.player, s.y, s.x, s.unit, s.upgraded)))


@dataclass(frozen=True)
class UnitSpec:
    unit: int
    shorthand: str
    stationary: bool
    cost_sp: float
    cost_mp: float
    upgrade_sp: float
    upgrade_mp: float
    hp: float
    attack_range: float
    damage_mobile: float
    damage_structure: float
    shield_range: float
    shield_amount: float
    upgraded_hp: float
    upgraded_range: float
    upgraded_damage_mobile: float
    upgraded_damage_structure: float
    upgraded_shield_range: float
    upgraded_shield_amount: float
    has_upgrade: bool

    def upgrade_meaningful(self) -> bool:
        """Damage matters even where a turret trades away range on upgrade."""
        if not self.has_upgrade:
            return False
        epsilon = 1.0e-9
        return any(abs(after - before) > epsilon for before, after in (
            (self.hp, self.upgraded_hp),
            (self.attack_range, self.upgraded_range),
            (self.damage_mobile, self.upgraded_damage_mobile),
            (self.damage_structure, self.upgraded_damage_structure),
            (self.shield_range, self.upgraded_shield_range),
            (self.shield_amount, self.upgraded_shield_amount),
        ))


def _raw_config(cfg: Any) -> Mapping[str, Any] | None:
    if isinstance(cfg, Mapping):
        return cfg
    raw = value_of(cfg, "raw", default=None)
    if isinstance(raw, Mapping):
        return raw
    nested = value_of(cfg, "cfg", "config", default=None)
    raw = value_of(nested, "raw", default=None)
    if isinstance(raw, Mapping):
        return raw
    return None


def _stat(cfg: Any, unit: int, upgraded: bool) -> Any:
    fn = value_of(cfg, "stat", default=None)
    if callable(fn):
        try:
            return fn(unit, upgraded)
        except Exception as exc:
            _rethrow_terminal_interrupt(exc)
            return None
    return None


def _stat_value(stat: Any, raw: Mapping[str, Any], *names: str, default: float = 0.0) -> float:
    candidate = value_of(stat, *names, default=None)
    if candidate is None:
        candidate = value_of(raw, *names, default=default)
    return finite(candidate, default, lower=0.0)


class ConfigView:
    """Config-derived unit and economy lookup with hostile-input guards."""

    def __init__(self, cfg: Any):
        self.cfg = cfg
        self.raw = _raw_config(cfg) or {}
        self.board_size = board_size_of(None, cfg)
        unit_info = self.raw.get("unitInformation", ()) if isinstance(self.raw, Mapping) else ()
        if not isinstance(unit_info, (list, tuple)):
            unit_info = ()
        by_name = {}
        for index, entry in enumerate(unit_info):
            if isinstance(entry, Mapping):
                name = str(entry.get("shorthand", "")).upper()
                if name in UNIT_IDS:
                    by_name[name] = entry
                elif index < len(UNIT_NAMES):
                    by_name.setdefault(UNIT_NAMES[index], entry)
        self.units: dict[int, UnitSpec] = {}
        for index, name in enumerate(UNIT_NAMES):
            raw = by_name.get(name, {})
            base_stat = _stat(cfg, index, False)
            upgraded_stat = _stat(cfg, index, True)
            upgrade = raw.get("upgrade", {}) if isinstance(raw, Mapping) else {}
            if not isinstance(upgrade, Mapping):
                upgrade = {}
            # A direct config stat is authoritative when available; raw keeps compatibility
            # with the live engine's JSON config and exposes whether an upgrade exists.
            base_cost_sp = _stat_value(base_stat, raw, "cost_sp", "cost1", default=0.0)
            base_cost_mp = _stat_value(base_stat, raw, "cost_mp", "cost2", default=0.0)
            derived_upgrade_sp = value_of(base_stat, "upgrade_cost", default=None)
            if callable(derived_upgrade_sp):
                try:
                    derived_upgrade_sp = derived_upgrade_sp()
                except Exception as exc:
                    _rethrow_terminal_interrupt(exc)
                    derived_upgrade_sp = None
            up_sp = finite(upgrade.get("cost1", derived_upgrade_sp if derived_upgrade_sp is not None else base_cost_sp),
                           base_cost_sp, lower=0.0)
            up_mp = finite(upgrade.get("cost2", base_cost_mp), base_cost_mp, lower=0.0)
            has_upgrade = bool(upgrade) or upgraded_stat is not None
            self.units[index] = UnitSpec(
                index, name, index < 3,
                base_cost_sp, base_cost_mp, up_sp, up_mp,
                _stat_value(base_stat, raw, "health", "startHealth", default=0.0),
                _stat_value(base_stat, raw, "attack_range", "attackRange", default=0.0),
                _stat_value(base_stat, raw, "dmg_mobile", "attackDamageWalker", default=0.0),
                _stat_value(base_stat, raw, "dmg_struct", "attackDamageTower", default=0.0),
                _stat_value(base_stat, raw, "shield_range", "shieldRange", default=0.0),
                _stat_value(base_stat, raw, "shield_per_unit", "shieldPerUnit", default=0.0),
                _stat_value(upgraded_stat, {**raw, **upgrade}, "health", "startHealth", default=0.0),
                _stat_value(upgraded_stat, {**raw, **upgrade}, "attack_range", "attackRange", default=0.0),
                _stat_value(upgraded_stat, {**raw, **upgrade}, "dmg_mobile", "attackDamageWalker", default=0.0),
                _stat_value(upgraded_stat, {**raw, **upgrade}, "dmg_struct", "attackDamageTower", default=0.0),
                _stat_value(upgraded_stat, {**raw, **upgrade}, "shield_range", "shieldRange", default=0.0),
                _stat_value(upgraded_stat, {**raw, **upgrade}, "shield_per_unit", "shieldPerUnit", default=0.0),
                has_upgrade,
            )
        resources = self.raw.get("resources", {}) if isinstance(self.raw, Mapping) else {}
        if not isinstance(resources, Mapping):
            resources = {}
        self.starting_hp = finite(resources.get("startingHP", value_of(cfg, "starting_hp", default=1.0)),
                                  1.0, lower=1.0)
        self.sp_income = finite(resources.get("coresPerRound", value_of(cfg, "sp_per_round", default=1.0)),
                                1.0, lower=1.0)
        self.mp_income = finite(resources.get("bitsPerRound", value_of(cfg, "mp_per_round", default=1.0)),
                                1.0, lower=1.0)
        self.mp_cap = finite(resources.get("maxBits", value_of(cfg, "mp_cap", default=self.mp_income)),
                             self.mp_income, lower=1.0)

    def unit(self, unit: int) -> UnitSpec:
        return self.units.get(int(unit), self.units[0])

    @property
    def viable(self) -> bool:
        # Static, scout, and turret availability is enough to form a safe support.
        return bool(self.raw) or all(index in self.units for index in (0, 2, 3))


def enemy_turret_damage(path: Iterable[tuple[int, int]], enemy: Iterable[PublicStructure],
                        cfg: ConfigView) -> float:
    """A deterministic, config-relative lane risk proxy (not a fake simulation)."""
    enemy_turrets = [s for s in enemy if s.unit == UNIT_IDS["DF"] and not s.pending_removal]
    score = 0.0
    for px, py in path:
        for turret in enemy_turrets:
            stat = cfg.unit(turret.unit)
            rng = stat.upgraded_range if turret.upgraded else stat.attack_range
            dmg = stat.upgraded_damage_mobile if turret.upgraded else stat.damage_mobile
            if rng > 0.0 and dmg > 0.0 and (turret.x - px) ** 2 + (turret.y - py) ** 2 <= rng * rng + 1e-9:
                score += dmg
    return score
