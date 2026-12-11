"""Submission-local, stdlib port of the ``mlterm.feature.v1`` encoder.

The replay trainer owns the canonical definition in ``tools.ml.schema``.
This module intentionally vendors that definition (rather than a near-match)
because a submitted algorithm cannot import the training tree.  Keep changes
here elementwise compatible with ``encode_state`` there.
"""
from __future__ import annotations

from collections import deque
import math
from typing import Any, Iterable, Mapping, Sequence

try:
    from .contract import BOARD, PLANES, SCALARS, finite, in_bounds
except ImportError:
    from contract import BOARD, PLANES, SCALARS, finite, in_bounds


HISTORY_TURNS = 4
MAX_TURNS_FOR_NORMALIZATION = 100
PLANE_NAMES = (
    "terrain_valid", "own_buildable", "enemy_buildable", "own_spawn", "enemy_spawn", "passable",
    "own_path_to_left_goal", "own_path_to_right_goal", "enemy_path_to_left_goal", "enemy_path_to_right_goal",
    "own_filter_hp", "own_encryptor_hp", "own_destructor_hp", "own_structure_upgraded", "own_pending_removal",
    "enemy_filter_hp", "enemy_encryptor_hp", "enemy_destructor_hp", "enemy_structure_upgraded", "enemy_pending_removal",
    "own_ping_occupancy", "own_emp_occupancy", "own_scrambler_occupancy",
    "enemy_ping_occupancy", "enemy_emp_occupancy", "enemy_scrambler_occupancy",
    "own_turret_coverage", "enemy_turret_coverage", "own_turret_damage", "enemy_turret_damage",
    "own_support_coverage", "enemy_support_coverage", "own_support_shield", "enemy_support_shield",
    "own_recent_spawn", "enemy_recent_spawn", "own_recent_breach", "enemy_recent_breach",
    "own_recent_placement", "enemy_recent_placement",
)
SCALAR_NAMES = (
    "turn_norm", "turns_remaining_norm", "own_hp_norm", "enemy_hp_norm", "own_sp_norm", "enemy_sp_norm",
    "own_mp_norm", "enemy_mp_norm", "own_sp_income_norm", "enemy_sp_income_norm", "own_mp_income_norm",
    "enemy_mp_income_norm", "own_mp_cap_fraction", "enemy_mp_cap_fraction", "own_stationary_value_norm",
    "enemy_stationary_value_norm", "own_recent_sp_spend_norm", "enemy_recent_sp_spend_norm",
    "own_recent_mp_spend_norm", "enemy_recent_mp_spend_norm", "own_sp_bank_trend_norm",
    "enemy_sp_bank_trend_norm", "own_mp_bank_trend_norm", "enemy_mp_bank_trend_norm", "own_recent_breach_norm",
    "enemy_recent_breach_norm", "own_ping_mix", "own_emp_mix", "own_scrambler_mix", "enemy_ping_mix",
    "enemy_emp_mix", "enemy_scrambler_mix", "own_left_lane_mix", "own_middle_lane_mix", "own_right_lane_mix",
    "enemy_left_lane_mix", "enemy_middle_lane_mix", "enemy_right_lane_mix",
)


def _number(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return result if math.isfinite(result) else default


def _clamp(value: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return round(max(lo, min(hi, _number(value))), 6)


def _signed_clamp(value: float, lo: float = -1.0, hi: float = 1.0) -> float:
    return round(max(lo, min(hi, _number(value))), 6)


def _unit(config: Mapping[str, Any], index: int, upgraded: bool = False) -> dict[str, float]:
    units = config.get("unitInformation") if isinstance(config, Mapping) else None
    raw = units[index] if isinstance(units, list) and index < len(units) and isinstance(units[index], Mapping) else {}
    merged = dict(raw)
    if upgraded and isinstance(raw.get("upgrade"), Mapping):
        merged.update(raw["upgrade"])
    return {
        "hp": max(1.0, _number(merged.get("startHealth"), 1.0)),
        "sp_cost": max(0.0, _number(merged.get("cost1"))),
        "mp_cost": max(0.0, _number(merged.get("cost2"))),
        "range": max(0.0, _number(merged.get("attackRange"))),
        "damage": max(0.0, _number(merged.get("attackDamageWalker"))),
        "shield_range": max(0.0, _number(merged.get("shieldRange"))),
        "shield": max(0.0, _number(merged.get("shieldPerUnit"))),
    }


def _resources(config: Mapping[str, Any]) -> dict[str, float]:
    values = config.get("resources") if isinstance(config, Mapping) else {}
    values = values if isinstance(values, Mapping) else {}
    return {
        "starting_hp": max(1.0, _number(values.get("startingHP"), 30.0)),
        "starting_sp": max(1.0, _number(values.get("startingCores"), 40.0)),
        "starting_mp": max(1.0, _number(values.get("startingBits"), 5.0)),
        "sp_income": max(1.0, _number(values.get("coresPerRound"), 5.0)),
        "mp_income": max(1.0, _number(values.get("bitsPerRound"), 5.0)),
        "mp_cap": max(1.0, _number(values.get("maxBits"), 150.0)),
        "mp_growth": max(0.0, _number(values.get("bitGrowthRate"))),
        "mp_growth_interval": max(1.0, _number(values.get("turnIntervalForBitSchedule"), 10.0)),
    }


def _mp_income(resources: Mapping[str, float], turn: int) -> float:
    return resources["mp_income"] + resources["mp_growth"] * (max(0, int(turn)) // int(resources["mp_growth_interval"]))


def _home_buildable(x: int, y: int, own: bool) -> bool:
    return in_bounds(x, y) and (y < 14 if own else y >= 14)


def _spawn_cell(x: int, y: int, own: bool) -> bool:
    if not in_bounds(x, y):
        return False
    return y < 14 and x in (13 - y, 14 + y) if own else y >= 14 and x in (y - 14, 41 - y)


def _xy(value: Any) -> tuple[int, int] | None:
    try:
        x, y = int(value[0]), int(value[1])
    except (TypeError, ValueError, IndexError):
        return None
    return (x, y) if in_bounds(x, y) else None


def canonical_xy(xy: Sequence[int], actor: int, mirror: bool = False) -> list[int]:
    x, y = int(xy[0]), int(xy[1])
    if actor == 2:
        x, y = BOARD - 1 - x, BOARD - 1 - y
    if mirror:
        x = BOARD - 1 - x
    return [x, y]


def _new_plane() -> list[list[float]]:
    return [[0.0 for _x in range(BOARD)] for _y in range(BOARD)]


def _set(plane: list[list[float]], xy: tuple[int, int], value: float) -> None:
    x, y = xy
    if in_bounds(x, y):
        plane[y][x] = _clamp(value)


def _goal_cells(kind: str) -> list[tuple[int, int]]:
    if kind == "top_left": return [(y - 14, y) for y in range(14, 28)]
    if kind == "top_right": return [(41 - y, y) for y in range(14, 28)]
    if kind == "bottom_left": return [(13 - y, y) for y in range(14)]
    if kind == "bottom_right": return [(14 + y, y) for y in range(14)]
    raise ValueError(kind)


def _distance_plane(walls: set[tuple[int, int]], goals: Iterable[tuple[int, int]]) -> list[list[float]]:
    """Exact canonical four-neighbour BFS route field."""
    distances: dict[tuple[int, int], int] = {}
    queue: deque[tuple[int, int]] = deque()
    for xy in goals:
        if xy not in walls and in_bounds(*xy):
            distances[xy] = 0
            queue.append(xy)
    while queue:
        x, y = queue.popleft()
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nxt = (x + dx, y + dy)
            if in_bounds(*nxt) and nxt not in walls and nxt not in distances:
                distances[nxt] = distances[(x, y)] + 1
                queue.append(nxt)
    plane = _new_plane()
    for y in range(BOARD):
        for x in range(BOARD):
            if in_bounds(x, y) and (x, y) not in walls:
                plane[y][x] = _clamp(distances.get((x, y), 56) / 56.0)
    return plane


def _history_events(history: Mapping[str, Any], player: int, key: str) -> list[Mapping[str, Any]]:
    by_player = history.get(key, {}) if isinstance(history, Mapping) else {}
    result = by_player.get(player, []) if isinstance(by_player, Mapping) else []
    return result if isinstance(result, list) else []


def _event_map(plane: list[list[float]], events: Iterable[Mapping[str, Any]]) -> None:
    for event in events:
        xy = _xy(event.get("xy")) if isinstance(event, Mapping) else None
        if xy is None:
            continue
        age = max(1, int(_number(event.get("age", 1), 1)))
        count = max(1.0, _number(event.get("count", 1), 1))
        x, y = xy
        plane[y][x] = _clamp(plane[y][x] + count / age / 8.0)


def _role(player: int, actor: int) -> str:
    return "own" if player == actor else "enemy"


def encode_public_state(
    public_state: Mapping[str, Any], config: Mapping[str, Any], actor: int, *,
    history: Mapping[str, Any] | None = None, mirror: bool = False,
    state_source: str = "public_predeploy",
) -> dict[str, Any]:
    """Exact vendored port of ``tools.ml.schema.encode_state``.

    It is public for parity fixtures.  The live adapter below supplies its
    actor-frame GameState as actor 1, while direct fixtures can exercise both
    original P1 and P2 perspective inputs against the training implementation.
    """
    if actor not in (1, 2):
        raise ValueError("actor must be player 1 or 2")
    history = history or {}
    resources = _resources(config)
    planes = {name: _new_plane() for name in PLANE_NAMES}
    for y in range(BOARD):
        for x in range(BOARD):
            if in_bounds(x, y):
                planes["terrain_valid"][y][x] = 1.0
                planes["own_buildable"][y][x] = float(_home_buildable(x, y, True))
                planes["enemy_buildable"][y][x] = float(_home_buildable(x, y, False))
                planes["own_spawn"][y][x] = float(_spawn_cell(x, y, True))
                planes["enemy_spawn"][y][x] = float(_spawn_cell(x, y, False))

    structures: list[dict[str, Any]] = []
    walls: set[tuple[int, int]] = set()
    for raw in public_state.get("structures", []) if isinstance(public_state, Mapping) else []:
        if not isinstance(raw, Mapping):
            continue
        xy = _xy(raw.get("xy")); player = int(_number(raw.get("player"), 0)); unit_type = int(_number(raw.get("type"), -1))
        if xy is None or player not in (1, 2) or unit_type not in (0, 1, 2):
            continue
        local = tuple(canonical_xy(xy, actor, mirror))
        item = dict(raw); item.update({"xy": local, "player": player, "type": unit_type})
        structures.append(item); walls.add(local)
    for y in range(BOARD):
        for x in range(BOARD):
            if in_bounds(x, y) and (x, y) not in walls:
                planes["passable"][y][x] = 1.0
    for name, goal in (("own_path_to_left_goal", "top_left"), ("own_path_to_right_goal", "top_right"),
                       ("enemy_path_to_left_goal", "bottom_left"), ("enemy_path_to_right_goal", "bottom_right")):
        planes[name] = _distance_plane(walls, _goal_cells(goal))

    max_damage = max(1.0, max(_unit(config, 2, upgraded).get("damage", 0.0) for upgraded in (False, True)))
    max_shield = max(1.0, max(_unit(config, 1, upgraded).get("shield", 0.0) for upgraded in (False, True)))
    for item in structures:
        owner = _role(item["player"], actor); typ = int(item["type"]); upgraded = bool(item.get("upgraded", False)); xy = tuple(item["xy"])
        stat = _unit(config, typ, upgraded); plane = ("filter", "encryptor", "destructor")[typ]
        _set(planes[f"{owner}_{plane}_hp"], xy, _number(item.get("hp")) / stat["hp"])
        if upgraded: _set(planes[f"{owner}_structure_upgraded"], xy, 1.0)
        if item.get("pending_removal") or item.get("turn_start_removal") is not None: _set(planes[f"{owner}_pending_removal"], xy, 1.0)
        if typ == 2:
            for y in range(BOARD):
                for x in range(BOARD):
                    if in_bounds(x, y) and math.hypot(x - xy[0], y - xy[1]) <= stat["range"] + 1e-9:
                        planes[f"{owner}_turret_coverage"][y][x] = 1.0
                        planes[f"{owner}_turret_damage"][y][x] = _clamp(planes[f"{owner}_turret_damage"][y][x] + stat["damage"] / max_damage / 4.0)
        if typ == 1:
            for y in range(BOARD):
                for x in range(BOARD):
                    if in_bounds(x, y) and math.hypot(x - xy[0], y - xy[1]) <= stat["shield_range"] + 1e-9:
                        planes[f"{owner}_support_coverage"][y][x] = 1.0
                        planes[f"{owner}_support_shield"][y][x] = _clamp(planes[f"{owner}_support_shield"][y][x] + stat["shield"] / max_shield / 4.0)

    for raw in public_state.get("mobiles", []) if isinstance(public_state, Mapping) else []:
        if not isinstance(raw, Mapping):
            continue
        xy = _xy(raw.get("xy")); player = int(_number(raw.get("player"), 0)); typ = int(_number(raw.get("type"), -1))
        if xy is None or player not in (1, 2) or typ not in (3, 4, 5):
            continue
        local = tuple(canonical_xy(xy, actor, mirror)); pname = ("ping", "emp", "scrambler")[typ - 3]
        current = planes[f"{_role(player, actor)}_{pname}_occupancy"][local[1]][local[0]]
        _set(planes[f"{_role(player, actor)}_{pname}_occupancy"], local, current + 0.125)

    for source, target in (("spawns", "recent_spawn"), ("breaches", "recent_breach"), ("placements", "recent_placement")):
        for player, role in ((actor, "own"), (3 - actor, "enemy")):
            events = []
            for event in _history_events(history, player, source):
                if isinstance(event, Mapping):
                    copied = dict(event); xy = _xy(copied.get("xy"))
                    if xy is not None:
                        copied["xy"] = canonical_xy(xy, actor, mirror); events.append(copied)
            _event_map(planes[f"{role}_{target}"], events)

    players = public_state.get("players", {}) if isinstance(public_state, Mapping) else {}
    def player_stats(player: int) -> Mapping[str, Any]:
        candidate = players.get(player, players.get(str(player), {})) if isinstance(players, Mapping) else {}
        return candidate if isinstance(candidate, Mapping) else {}
    own = player_stats(actor); enemy = player_stats(3 - actor); turn = max(0, int(_number(public_state.get("turn"), 0)))
    def stationary_value(player: int) -> float:
        value = 0.0
        for item in structures:
            if item["player"] == player:
                stat = _unit(config, int(item["type"]), bool(item.get("upgraded", False)))
                value += stat["sp_cost"] * _clamp(_number(item.get("hp")) / stat["hp"])
        return value
    def average(events: Iterable[Mapping[str, Any]], key: str, denom: float) -> float:
        values = [_number(event.get(key)) for event in events if isinstance(event, Mapping)]
        return _clamp(sum(values) / max(1, len(values)) / max(1.0, denom))
    def resource_history(player: int) -> list[Mapping[str, Any]]:
        return [x for x in _history_events(history, player, "resources") if isinstance(x, Mapping)]
    def bank_trend(player: int, kind: str, cap: float) -> float:
        values = resource_history(player)
        return 0.0 if len(values) < 2 else _signed_clamp((_number(values[-1].get(kind)) - _number(values[0].get(kind))) / cap)
    def mix(player: int, typ: int | None = None, lane: int | None = None) -> float:
        events = _history_events(history, player, "spawns")
        total = sum(max(1.0, _number(event.get("count", 1))) for event in events if isinstance(event, Mapping))
        if total <= 0: return 0.0
        selected = 0.0
        for event in events:
            if not isinstance(event, Mapping): continue
            xy = _xy(event.get("xy"))
            if (typ is None or int(_number(event.get("type"), -1)) == typ) and (lane is None or (xy is not None and (0 if xy[0] < 9 else 1 if xy[0] < 19 else 2) == lane)):
                selected += max(1.0, _number(event.get("count", 1)))
        return _clamp(selected / total)
    scalars = [
        _clamp(turn / MAX_TURNS_FOR_NORMALIZATION), _clamp((MAX_TURNS_FOR_NORMALIZATION - turn) / MAX_TURNS_FOR_NORMALIZATION),
        _clamp(_number(own.get("hp")) / resources["starting_hp"]), _clamp(_number(enemy.get("hp")) / resources["starting_hp"]),
        _clamp(_number(own.get("sp")) / resources["starting_sp"]), _clamp(_number(enemy.get("sp")) / resources["starting_sp"]),
        _clamp(_number(own.get("mp")) / resources["mp_cap"]), _clamp(_number(enemy.get("mp")) / resources["mp_cap"]),
        _clamp(resources["sp_income"] / resources["starting_sp"]), _clamp(resources["sp_income"] / resources["starting_sp"]),
        _clamp(_mp_income(resources, turn) / resources["mp_cap"]), _clamp(_mp_income(resources, turn) / resources["mp_cap"]),
        _clamp(_number(own.get("mp")) / resources["mp_cap"]), _clamp(_number(enemy.get("mp")) / resources["mp_cap"]),
        _clamp(stationary_value(actor) / resources["starting_sp"]), _clamp(stationary_value(3 - actor) / resources["starting_sp"]),
        average(resource_history(actor), "sp_spent", resources["starting_sp"]), average(resource_history(3 - actor), "sp_spent", resources["starting_sp"]),
        average(resource_history(actor), "mp_spent", resources["mp_cap"]), average(resource_history(3 - actor), "mp_spent", resources["mp_cap"]),
        bank_trend(actor, "sp", resources["starting_sp"]), bank_trend(3 - actor, "sp", resources["starting_sp"]),
        bank_trend(actor, "mp", resources["mp_cap"]), bank_trend(3 - actor, "mp", resources["mp_cap"]),
        _clamp(sum(_number(x.get("count", 1)) for x in _history_events(history, actor, "breaches")) / resources["starting_hp"]),
        _clamp(sum(_number(x.get("count", 1)) for x in _history_events(history, 3 - actor, "breaches")) / resources["starting_hp"]),
        mix(actor, 3), mix(actor, 4), mix(actor, 5), mix(3 - actor, 3), mix(3 - actor, 4), mix(3 - actor, 5),
        mix(actor, lane=0), mix(actor, lane=1), mix(actor, lane=2), mix(3 - actor, lane=0), mix(3 - actor, lane=1), mix(3 - actor, lane=2),
    ]
    return {"encoding_version": "mlterm.feature.v1", "shape": [PLANES, BOARD, BOARD], "plane_names": list(PLANE_NAMES),
            "tensor": [planes[name] for name in PLANE_NAMES], "scalar_names": list(SCALAR_NAMES), "scalars": scalars,
            "perspective": "actor_bottom", "mirror": bool(mirror), "state_source": state_source}


class PublicHistory:
    """Strictly-prior public events, stored in the canonical history shape."""
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []
        self.resources: dict[tuple[int, int], dict[str, float]] = {}
        self._seen_spawns: set[tuple[int, int, str]] = set()
        self._seen_breaches: set[tuple[int, int, str]] = set()
        self._local_action_keys: set[tuple[int, int, int, tuple[int, int]]] = set()
        self._observed_turns: set[int] = set()
        self._pre_resources: dict[int, dict[int, dict[str, float]]] = {}
        self._last_turn = -1
        self._type_by_shorthand = {"FF": 0, "EF": 1, "DF": 2, "PI": 3, "EI": 4, "SI": 5}

    def set_type_by_shorthand(self, mapping: Mapping[str, int]) -> None:
        """Use the supplied config's engine type indices for local actions."""
        self._type_by_shorthand = {str(name): int(index) for name, index in mapping.items() if 0 <= int(index) <= 7}

    @staticmethod
    def _actor_frame_xy(value: Any) -> tuple[int, int] | None:
        try: x, y = int(value[0]), int(value[1])
        except (TypeError, ValueError, IndexError, OverflowError): return None
        return (x, y) if in_bounds(x, y) else None

    def _event(self, kind: str, player: int, xy: Any, count: int, turn: int, typ: int | None = None) -> None:
        point = self._actor_frame_xy(xy)
        if point is None or player not in (1, 2) or int(turn) < 0: return
        self.events.append({"kind": kind, "player": player, "xy": list(point), "count": max(1, int(count)), "turn": int(turn), "type": typ})
        self._observed_turns.add(int(turn)); self._last_turn = max(self._last_turn, int(turn))

    def own_spawn(self, shorthand: str, xy: Any, count: int, *, turn: int | None = None) -> None:
        self._local_event("spawn", 1, xy, count, turn, shorthand)

    def own_placement(self, xy: Any, *, shorthand: str | None = None, operation: str | None = None, turn: int | None = None) -> None:
        typ = 7 if operation == "upgrade" else None
        self._local_event("placement", 1, xy, 1, turn, shorthand, typ)

    def placement(self, xy: Any, *, own: bool, count: int = 1, turn: int | None = None, unit_type: int | None = None) -> None:
        self._event("placement", 1 if own else 2, xy, count, self._last_turn if turn is None else turn, unit_type)

    def observed_breach(self, xy: Any, *, own: bool, count: int = 1, turn: int | None = None) -> None:
        self._event("breach", 1 if own else 2, xy, count, self._last_turn if turn is None else turn)

    def _local_event(self, kind: str, player: int, xy: Any, count: int, turn: int | None, shorthand: str | None, explicit_type: int | None = None) -> None:
        actual_turn = self._last_turn if turn is None else int(turn)
        point = self._actor_frame_xy(xy)
        if point is None: return
        typ = explicit_type if explicit_type is not None else self._type_by_shorthand.get(str(shorthand), -1)
        if typ < 0: return
        self._local_action_keys.add((actual_turn, player, typ, point))
        self._event(kind, player, point, count, actual_turn, typ)

    def remember_predeploy_resources(self, turn: int, values: Mapping[int, Mapping[str, Any]]) -> None:
        self._pre_resources[int(turn)] = {player: {"sp": _number(value.get("sp")), "mp": _number(value.get("mp"))}
                                          for player, value in values.items() if player in (1, 2) and isinstance(value, Mapping)}
        floor = int(turn) - HISTORY_TURNS - 2
        self._pre_resources = {key: value for key, value in self._pre_resources.items() if key >= floor}

    def observe_action_frame(self, frame: Mapping[str, Any], shorthand_by_index: Mapping[int, str] | None = None) -> None:
        if not isinstance(frame, Mapping): return
        info = frame.get("turnInfo", ())
        if not isinstance(info, (list, tuple)) or len(info) < 2: return
        try: turn = int(info[1])
        except (TypeError, ValueError, OverflowError): return
        events = frame.get("events", {}); events = events if isinstance(events, Mapping) else {}
        for event in events.get("spawn", ()) if isinstance(events.get("spawn", ()), (list, tuple)) else ():
            if not isinstance(event, (list, tuple)) or len(event) < 4: continue
            try: point, typ, uid, player = self._actor_frame_xy(event[0]), int(event[1]), str(event[2]), int(event[3])
            except (TypeError, ValueError, IndexError, OverflowError): continue
            if point is None or player not in (1, 2) or typ not in (0, 1, 2, 3, 4, 5, 7): continue
            marker = (turn, player, uid)
            if marker in self._seen_spawns: continue
            self._seen_spawns.add(marker)
            if (turn, player, typ, point) in self._local_action_keys: continue
            self._event("spawn" if typ in (3, 4, 5) else "placement", player, point, 1, turn, typ)
        for event in events.get("breach", ()) if isinstance(events.get("breach", ()), (list, tuple)) else ():
            if not isinstance(event, (list, tuple)) or len(event) < 5: continue
            try: point, uid, player = self._actor_frame_xy(event[0]), str(event[3]), int(event[4])
            except (TypeError, ValueError, IndexError, OverflowError): continue
            if point is None or player not in (1, 2): continue
            marker = (turn, player, uid)
            if marker in self._seen_breaches: continue
            self._seen_breaches.add(marker); self._event("breach", player, point, 1, turn)
        pre = self._pre_resources.get(turn, {})
        for player in (1, 2):
            raw = frame.get(f"p{player}Stats", ())
            if not isinstance(raw, (list, tuple)): continue
            post = {"sp": _number(raw[1] if len(raw) > 1 else 0.0), "mp": _number(raw[2] if len(raw) > 2 else 0.0)}
            before = pre.get(player, post)
            self.resources.setdefault((turn, player), {**post, "sp_spent": max(0.0, before["sp"] - post["sp"]), "mp_spent": max(0.0, before["mp"] - post["mp"])})
            self._observed_turns.add(turn)
        self._last_turn = max(self._last_turn, turn)
        floor = self._last_turn - 1
        self._seen_spawns = {item for item in self._seen_spawns if item[0] >= floor}
        self._seen_breaches = {item for item in self._seen_breaches if item[0] >= floor}

    def canonical(self, current_turn: int) -> dict[str, dict[int, list[dict[str, Any]]]]:
        """Build the exact bounded, strictly-earlier history ABI for a turn."""
        result: dict[str, dict[int, list[dict[str, Any]]]] = {key: {1: [], 2: []} for key in ("spawns", "breaches", "placements", "resources")}
        prior = sorted(turn for turn in self._observed_turns if turn < int(current_turn))[-HISTORY_TURNS:]
        for turn in prior:
            age = max(1, int(current_turn) - turn)
            for event in self.events:
                if event["turn"] != turn: continue
                target = {"spawn": "spawns", "breach": "breaches", "placement": "placements"}.get(str(event["kind"]))
                if target is None: continue
                result[target][int(event["player"])].append({"xy": event["xy"], "type": event.get("type"), "count": event["count"], "age": age})
            for player in (1, 2):
                value = self.resources.get((turn, player))
                if value is not None: result["resources"][player].append({**value, "age": age})
        return result

    def age(self) -> None:
        """Compatibility no-op: age is computed from event turn at encoding."""


class LiveEncoder:
    """Adapt actor-frame ``gamelib.GameState`` to the canonical encoder."""
    def __init__(self, config: Mapping[str, Any], history: PublicHistory | None = None) -> None:
        self.config = config
        self.history = history or PublicHistory()
        units = config.get("unitInformation", []) if isinstance(config.get("unitInformation", []), list) else []
        self.shorthand_by_index = {index: str(raw.get("shorthand")) for index, raw in enumerate(units) if isinstance(raw, Mapping) and raw.get("shorthand")}
        self.type_by_shorthand = {name: index for index, name in self.shorthand_by_index.items()}
        self.history.set_type_by_shorthand(self.type_by_shorthand)

    def observe_action_frame(self, frame: Mapping[str, Any]) -> None:
        self.history.observe_action_frame(frame, self.shorthand_by_index)

    @staticmethod
    def _resource(game_state: Any, kind: Any, side: int) -> float:
        try: return _number(game_state.get_resource(kind, side))
        except (AttributeError, TypeError, ValueError): return 0.0

    def _public_state(self, game_state: Any) -> dict[str, Any]:
        structures: list[dict[str, Any]] = []; mobiles: list[dict[str, Any]] = []
        game_map = getattr(game_state, "game_map", ())
        try: coordinates = list(game_map)
        except TypeError: coordinates = []
        for raw_xy in coordinates:
            point = _xy(raw_xy)
            if point is None: continue
            try: units = game_map[raw_xy]
            except (KeyError, TypeError, IndexError): continue
            for unit in units or ():
                shorthand = str(getattr(unit, "unit_type", "")); typ = self.type_by_shorthand.get(shorthand, -1)
                try: player = 1 if int(getattr(unit, "player_index", 1)) == 0 else 2
                except (TypeError, ValueError, OverflowError): player = 2
                if typ in (0, 1, 2) and bool(getattr(unit, "stationary", True)):
                    structures.append({"xy": list(point), "type": typ, "player": player, "hp": _number(getattr(unit, "health", 0.0)),
                                       "upgraded": bool(getattr(unit, "upgraded", False)), "pending_removal": bool(getattr(unit, "pending_removal", False)),
                                       "turn_start_removal": getattr(unit, "turn_start_removal", None)})
                elif typ in (3, 4, 5):
                    mobiles.append({"xy": list(point), "type": typ, "player": player, "hp": _number(getattr(unit, "health", 0.0))})
        turn = max(0, int(_number(getattr(game_state, "turn_number", 0))))
        sp = getattr(game_state, "SP", 0); mp = getattr(game_state, "MP", 1)
        return {"turn": turn, "players": {1: {"hp": _number(getattr(game_state, "my_health", 0.0)), "sp": self._resource(game_state, sp, 0), "mp": self._resource(game_state, mp, 0)},
                                             2: {"hp": _number(getattr(game_state, "enemy_health", 0.0)), "sp": self._resource(game_state, sp, 1), "mp": self._resource(game_state, mp, 1)}},
                "structures": structures, "mobiles": mobiles}

    def encode(self, game_state: Any) -> dict[str, Any]:
        public = self._public_state(game_state); turn = int(public["turn"])
        self.history.remember_predeploy_resources(turn, public["players"])
        # ``canonical`` excludes events from this deployment turn, so actions
        # the policy has just issued cannot leak into their own feature.
        return encode_public_state(public, self.config, 1, history=self.history.canonical(turn), state_source="public_predeploy")
