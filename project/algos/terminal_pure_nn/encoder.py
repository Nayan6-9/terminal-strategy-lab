"""Actor-bottom 40x28x28 live-state encoder for the pure policy.

All magnitudes come from the current configuration.  Historical planes are
kept at zero in this first deployment because the live game API does not
provide authoritative per-event history at a deploy frame; they are never
filled from an opponent's hidden current action.
"""
from __future__ import annotations

import math
from typing import Any, Mapping, Optional

try:
    from .contract import (
        BOARD_SIZE, FEATURE_VERSION, PLANE_NAMES, SCALAR_NAMES, enemy_spawn, finite,
        in_bounds, own_spawn, shorthand_map,
    )
except ImportError:  # pragma: no cover - extracted python-algo layout
    from contract import (  # type: ignore
        BOARD_SIZE, FEATURE_VERSION, PLANE_NAMES, SCALAR_NAMES, enemy_spawn, finite,
        in_bounds, own_spawn, shorthand_map,
    )


def _number(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return result if math.isfinite(result) else default


def _unit_def(config: Mapping[str, Any], shorthand: str) -> Mapping[str, Any]:
    for item in config.get("unitInformation", []):
        if isinstance(item, Mapping) and item.get("shorthand") == shorthand:
            return item
    return {}


def _merged_unit(config: Mapping[str, Any], shorthand: str, upgraded: bool) -> Mapping[str, Any]:
    unit = dict(_unit_def(config, shorthand))
    if upgraded and isinstance(unit.get("upgrade"), Mapping):
        unit.update(unit["upgrade"])
    return unit


def _new_plane() -> list[list[float]]:
    return [[0.0 for _x in range(BOARD_SIZE)] for _y in range(BOARD_SIZE)]


def _set(plane: list[list[float]], x: int, y: int, value: float) -> None:
    if in_bounds(x, y):
        plane[y][x] = max(0.0, min(1.0, _number(value)))


def _unit_kind(shortcuts: Mapping[str, str], shorthand: str) -> Optional[int]:
    order = (shortcuts["wall"], shortcuts["support"], shortcuts["turret"],
             shortcuts["PI"], shortcuts["EI"], shortcuts["SI"])
    try:
        return order.index(shorthand)
    except ValueError:
        return None


class LiveEncoder:
    """Encodes public ``gamelib.GameState`` without any search-side state."""

    def __init__(self, config: Mapping[str, Any]) -> None:
        self.config = config
        self.shortcuts = shorthand_map(config)
        resources = config.get("resources", {}) if isinstance(config.get("resources"), Mapping) else {}
        self.starting_hp = max(1.0, _number(resources.get("startingHP"), 30.0))
        self.starting_sp = max(1.0, _number(resources.get("startingCores"), 40.0))
        self.starting_mp = max(1.0, _number(resources.get("startingBits"), 5.0))
        self.mp_cap = max(1.0, _number(resources.get("maxBits"), 150.0))
        self.sp_income = max(1.0, _number(resources.get("coresPerRound"), 5.0))
        self.mp_income = max(1.0, _number(resources.get("bitsPerRound"), 5.0))
        self.mp_growth = max(0.0, _number(resources.get("bitGrowthRate"), 0.0))
        self.mp_interval = max(1, int(_number(resources.get("turnIntervalForBitSchedule"), 10.0)))

    def _structure_value(self, game_state: Any, player: int) -> float:
        value = 0.0
        for xy in game_state.game_map:
            for unit in game_state.game_map[xy]:
                if getattr(unit, "player_index", -1) != player or not getattr(unit, "stationary", False):
                    continue
                unit_def = _unit_def(self.config, str(getattr(unit, "unit_type", "")))
                value += _number(unit_def.get("cost1"), 0.0)
                if bool(getattr(unit, "upgraded", False)) and isinstance(unit_def.get("upgrade"), Mapping):
                    value += _number(unit_def["upgrade"].get("cost1"), 0.0)
        return value

    def _coverage(self, plane: list[list[float]], damage_plane: list[list[float]], unit: Any, *, shield: bool) -> None:
        definition = _merged_unit(self.config, str(unit.unit_type), bool(getattr(unit, "upgraded", False)))
        radius = _number(definition.get("shieldRange" if shield else "attackRange"), 0.0)
        amount = _number(definition.get("shieldPerUnit" if shield else "attackDamageWalker"), 0.0)
        scale = max(1.0, amount)
        if radius <= 0.0:
            return
        ux, uy = int(unit.x), int(unit.y)
        min_x, max_x = max(0, int(math.floor(ux - radius - 1))), min(BOARD_SIZE - 1, int(math.ceil(ux + radius + 1)))
        min_y, max_y = max(0, int(math.floor(uy - radius - 1))), min(BOARD_SIZE - 1, int(math.ceil(uy + radius + 1)))
        for y in range(min_y, max_y + 1):
            for x in range(min_x, max_x + 1):
                if in_bounds(x, y) and math.hypot(x - ux, y - uy) <= radius + 0.5:
                    plane[y][x] = 1.0
                    damage_plane[y][x] = min(1.0, damage_plane[y][x] + amount / scale)

    def encode(self, game_state: Any) -> dict[str, Any]:
        planes = [_new_plane() for _ in range(len(PLANE_NAMES))]
        occupied_stationary: set[tuple[int, int]] = set()
        for y in range(BOARD_SIZE):
            for x in range(BOARD_SIZE):
                if not in_bounds(x, y):
                    continue
                planes[0][y][x] = 1.0
                planes[1][y][x] = 1.0 if y < 14 else 0.0
                planes[2][y][x] = 1.0 if y >= 14 else 0.0
                planes[3][y][x] = 1.0 if own_spawn(x, y) else 0.0
                planes[4][y][x] = 1.0 if enemy_spawn(x, y) else 0.0

        # Populate board channels first; coverage uses the authoritative live unit fields.
        for xy in game_state.game_map:
            x, y = int(xy[0]), int(xy[1])
            for unit in game_state.game_map[xy]:
                own = int(getattr(unit, "player_index", 1)) == 0
                shorthand = str(getattr(unit, "unit_type", ""))
                kind = _unit_kind(self.shortcuts, shorthand)
                if kind is None:
                    continue
                if bool(getattr(unit, "stationary", False)):
                    occupied_stationary.add((x, y))
                    base = 10 if own else 15
                    if kind < 3:
                        maximum = max(1.0, _number(getattr(unit, "max_health", 1.0), 1.0))
                        _set(planes[base + kind], x, y, _number(getattr(unit, "health", 0.0), 0.0) / maximum)
                    _set(planes[13 if own else 18], x, y, 1.0 if bool(getattr(unit, "upgraded", False)) else 0.0)
                    _set(planes[14 if own else 19], x, y, 1.0 if bool(getattr(unit, "pending_removal", False)) else 0.0)
                    if shorthand == self.shortcuts["turret"]:
                        self._coverage(planes[26 if own else 27], planes[28 if own else 29], unit, shield=False)
                    if shorthand == self.shortcuts["support"]:
                        self._coverage(planes[30 if own else 31], planes[32 if own else 33], unit, shield=True)
                elif kind >= 3:
                    _set(planes[(20 if own else 23) + (kind - 3)], x, y,
                         min(1.0, planes[(20 if own else 23) + (kind - 3)][y][x] + 0.1))

        for y in range(BOARD_SIZE):
            for x in range(BOARD_SIZE):
                if in_bounds(x, y) and (x, y) not in occupied_stationary:
                    planes[5][y][x] = 1.0
                    # A valid unblocked cell is a conservative public route feature.  It is
                    # not a solved path and therefore never masquerades as a search result.
                    planes[6][y][x] = planes[7][y][x] = planes[8][y][x] = planes[9][y][x] = 1.0

        turn = max(0, int(getattr(game_state, "turn_number", 0)))
        own_sp = _number(game_state.get_resource(game_state.SP, 0), 0.0)
        enemy_sp = _number(game_state.get_resource(game_state.SP, 1), 0.0)
        own_mp = _number(game_state.get_resource(game_state.MP, 0), 0.0)
        enemy_mp = _number(game_state.get_resource(game_state.MP, 1), 0.0)
        mp_income = self.mp_income + self.mp_growth * (turn // self.mp_interval)
        own_structures = self._structure_value(game_state, 0)
        enemy_structures = self._structure_value(game_state, 1)
        scalars = [
            turn / 100.0, max(0.0, 100.0 - turn) / 100.0,
            _number(getattr(game_state, "my_health", 0.0)) / self.starting_hp,
            _number(getattr(game_state, "enemy_health", 0.0)) / self.starting_hp,
            own_sp / self.starting_sp, enemy_sp / self.starting_sp, own_mp / self.mp_cap, enemy_mp / self.mp_cap,
            self.sp_income / self.starting_sp, self.sp_income / self.starting_sp,
            mp_income / self.mp_cap, mp_income / self.mp_cap, own_mp / self.mp_cap, enemy_mp / self.mp_cap,
            own_structures / self.starting_sp, enemy_structures / self.starting_sp,
        ]
        # History is intentionally all-zero until a replay-valid live history adapter is added.
        scalars.extend([0.0] * (len(SCALAR_NAMES) - len(scalars)))
        return {"format": FEATURE_VERSION, "plane_names": list(PLANE_NAMES), "scalar_names": list(SCALAR_NAMES),
                "tensor": planes, "scalars": [finite(value, "scalar") for value in scalars]}
