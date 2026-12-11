"""Dependency-free learned controller over typed, legal Terminal tools.

This is deliberately not a game solver and it is not an if/else policy.  The
runtime controller scores a finite parameterized sequence support with learned
linear policy and gate weights.  A separately named :class:`HeuristicBaseline`
is retained only as a crash/checkpoint fallback.  Every proposed operation is
checked again by the game-boundary executor before it is emitted.

The training utilities consume exact replay action-frame transitions and,
where available, exact action-phase counterfactual labels.  The critic is a
linear TD(0) value estimator; offline controller updates are critic-weighted
score-function updates, not a claim of on-policy RL.  No network, subprocess,
MCP, LLM, or non-stdlib runtime dependency is used here.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple
import hashlib
import json
import math
import random


CONTROLLER_VERSION = "terminal_tool_controller.v1"
CHECKPOINT_VERSION = "terminal_tool_controller.checkpoint.v1"
TRAJECTORY_VERSION = "terminal_tool_controller.trajectory.v1"
MAX_MEMORY_ENTRIES = 8
FEATURE_DIM = 18
LANES = ("left", "middle", "right")
TOOL_NAMES = (
    "observe",
    "diagnose_lane_corner",
    "stationary_patch",
    "probe",
    "bank",
    "alternate_lane_attack",
    "demolisher_pressure",
    "interceptor_screen",
    "execute",
)


def _finite(value: Any, default: float = 0.0, low: float = -1.0e12, high: float = 1.0e12) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if not math.isfinite(number):
        return default
    return max(low, min(high, number))


def _integer(value: Any, default: int = 0, low: int = -1000000, high: int = 1000000) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return max(low, min(high, number))


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _stable_seed(*parts: Any) -> int:
    digest = hashlib.sha256(_canonical_json(list(parts)).encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") & 0x7FFFFFFF


def _softmax(values: Sequence[float]) -> List[float]:
    if not values:
        return []
    ceiling = max(values)
    scaled = [math.exp(max(-60.0, min(60.0, value - ceiling))) for value in values]
    total = sum(scaled)
    if total <= 0.0 or not math.isfinite(total):
        return [1.0 / len(values)] * len(values)
    return [value / total for value in scaled]


def _sigmoid(value: float) -> float:
    value = max(-40.0, min(40.0, value))
    return 1.0 / (1.0 + math.exp(-value))


@dataclass(frozen=True)
class Operation:
    """One engine-bound operation proposed by a typed tool.

    ``kind`` is only ``build``, ``upgrade``, or ``mobile``.  The executor owns
    all dynamic legality: occupancy, resources, ownership, spawn edge, and
    operation ordering.  A proposal is never treated as a legal action by
    itself.
    """

    kind: str
    unit: str
    xy: Tuple[int, int]
    count: int = 1

    def validate(self) -> None:
        if self.kind not in ("build", "upgrade", "mobile"):
            raise ValueError("operation kind is invalid")
        if not isinstance(self.unit, str) or not self.unit:
            raise ValueError("operation unit is invalid")
        if not isinstance(self.xy, tuple) or len(self.xy) != 2:
            raise ValueError("operation coordinate is invalid")
        if any(type(value) is not int for value in self.xy):
            raise ValueError("operation coordinate must use integer values")
        if not (0 <= self.xy[0] < 28 and 0 <= self.xy[1] < 28):
            raise ValueError("operation coordinate is outside the board")
        if type(self.count) is not int or not (1 <= self.count <= 256):
            raise ValueError("operation count is invalid")

    def wire(self) -> Dict[str, Any]:
        self.validate()
        return {"kind": self.kind, "unit": self.unit, "xy": list(self.xy), "count": self.count}


@dataclass(frozen=True)
class ToolCall:
    """A schema-validated public tool call, independent of the game object."""

    name: str
    lane: str = "middle"
    strength: int = 1

    def validate(self) -> None:
        if self.name not in TOOL_NAMES:
            raise ValueError("unknown tool")
        if self.lane not in LANES:
            raise ValueError("unknown lane")
        if type(self.strength) is not int or not (0 <= self.strength <= 16):
            raise ValueError("tool strength must be an integer in [0, 16]")
        if self.name in ("observe", "bank", "execute") and self.strength != 0:
            raise ValueError("non-parameterized tool must have strength 0")

    def wire(self) -> Dict[str, Any]:
        self.validate()
        return {"name": self.name, "lane": self.lane, "strength": self.strength}

    @classmethod
    def from_wire(cls, value: Mapping[str, Any]) -> "ToolCall":
        if not isinstance(value, Mapping):
            raise ValueError("tool call must be an object")
        call = cls(str(value.get("name", "")), str(value.get("lane", "middle")), _integer(value.get("strength"), 0, 0, 16))
        call.validate()
        return call


@dataclass(frozen=True)
class ToolResult:
    """Bounded public outcome for one typed tool call."""

    call: ToolCall
    accepted: bool
    reason: str
    operations: Tuple[Operation, ...] = ()
    facts: Tuple[Tuple[str, float], ...] = ()

    def wire(self) -> Dict[str, Any]:
        self.call.validate()
        if not isinstance(self.accepted, bool):
            raise ValueError("tool result accepted must be boolean")
        if not isinstance(self.reason, str) or len(self.reason) > 96:
            raise ValueError("tool result reason is invalid")
        if len(self.operations) > 8 or len(self.facts) > 8:
            raise ValueError("tool result exceeds bounded public memory budget")
        for operation in self.operations:
            operation.validate()
        normalized: List[List[Any]] = []
        for key, value in self.facts:
            if not isinstance(key, str) or len(key) > 40:
                raise ValueError("tool fact key is invalid")
            normalized.append([key, round(_finite(value), 6)])
        return {
            "call": self.call.wire(), "accepted": self.accepted, "reason": self.reason,
            "operations": [operation.wire() for operation in self.operations], "facts": normalized,
        }


@dataclass
class PublicMemory:
    """A strict bounded memory of public tool outcomes, never raw game state."""

    entries: List[Dict[str, Any]] = field(default_factory=list)

    def append(self, turn: int, result: ToolResult) -> None:
        record = result.wire()
        record["turn"] = _integer(turn, 0, 0, 10000)
        self.entries.append(record)
        self.entries[:] = self.entries[-MAX_MEMORY_ENTRIES:]

    def summary(self) -> Tuple[float, float, float]:
        if not self.entries:
            return (0.0, 0.0, 0.0)
        accepted = sum(1.0 for item in self.entries if item.get("accepted")) / len(self.entries)
        failed = sum(1.0 for item in self.entries if not item.get("accepted")) / len(self.entries)
        operation_count = sum(len(item.get("operations", ())) for item in self.entries)
        return (accepted, failed, min(1.0, operation_count / 16.0))

    def wire(self) -> List[Dict[str, Any]]:
        return [dict(item) for item in self.entries]


@dataclass(frozen=True)
class PublicView:
    """Public pre-deploy state abstraction consumed by all tools and heads."""

    turn: int
    own_hp: float
    enemy_hp: float
    own_sp: float
    own_mp: float
    enemy_sp: float
    enemy_mp: float
    own_turrets: int
    enemy_turrets: int
    own_upgraded_turrets: int
    lane_pressure: Tuple[float, float, float]
    lane_breaches: Tuple[float, float, float]
    visible_enemy_mobiles: int
    hp_scale: float = 1.0
    sp_scale: float = 1.0
    mp_scale: float = 1.0

    def features(self, memory: PublicMemory) -> List[float]:
        accepted, failed, operation_load = memory.summary()
        pressure_total = max(1.0, sum(self.lane_pressure))
        return [
            1.0,
            min(1.0, max(0.0, self.turn / 100.0)),
            min(2.0, max(0.0, self.own_hp / max(1.0, self.hp_scale))),
            min(2.0, max(0.0, self.enemy_hp / max(1.0, self.hp_scale))),
            max(-2.0, min(2.0, (self.own_hp - self.enemy_hp) / max(1.0, self.hp_scale))),
            min(3.0, max(0.0, self.own_sp / max(1.0, self.sp_scale))),
            min(3.0, max(0.0, self.own_mp / max(1.0, self.mp_scale))),
            min(3.0, max(0.0, self.enemy_mp / max(1.0, self.mp_scale))),
            min(1.0, self.own_turrets / 20.0),
            min(1.0, self.enemy_turrets / 20.0),
            min(1.0, self.own_upgraded_turrets / 12.0),
            min(1.0, self.lane_pressure[0] / pressure_total),
            min(1.0, self.lane_pressure[1] / pressure_total),
            min(1.0, self.lane_pressure[2] / pressure_total),
            min(1.0, sum(self.lane_breaches) / 12.0),
            min(1.0, self.visible_enemy_mobiles / 32.0),
            accepted - failed,
            operation_load,
        ]


def _player_record(players: Mapping[str, Any], player: int) -> Mapping[str, Any]:
    result = players.get(player, players.get(str(player), players.get("p%d" % player, {})))
    return result if isinstance(result, Mapping) else {}


def _lane_for_x(x: int, actor: int) -> int:
    local_x = x if actor == 1 else 27 - x
    if local_x <= 8:
        return 0
    if local_x >= 19:
        return 2
    return 1


def _scales_from_config(config: Optional[Mapping[str, Any]]) -> Tuple[float, float, float]:
    resources = config.get("resources", {}) if isinstance(config, Mapping) else {}
    resources = resources if isinstance(resources, Mapping) else {}
    return (
        _finite(resources.get("startingHP"), 1.0, 1.0, 1000000.0),
        _finite(resources.get("startingCores"), 1.0, 1.0, 1000000.0),
        _finite(resources.get("maxBits", resources.get("startingBits")), 1.0, 1.0, 1000000.0),
    )


def public_view_from_mapping(state: Mapping[str, Any], actor: int = 1,
                             config: Optional[Mapping[str, Any]] = None) -> PublicView:
    """Construct the model abstraction from an exact replay public-state wire."""
    if not isinstance(state, Mapping) or actor not in (1, 2):
        raise ValueError("public state or actor is invalid")
    players = state.get("players", {})
    players = players if isinstance(players, Mapping) else {}
    own = _player_record(players, actor)
    enemy = _player_record(players, 3 - actor)
    own_turrets = enemy_turrets = own_upgraded = mobiles = 0
    pressure = [0.0, 0.0, 0.0]
    for key in ("structures", "stationary"):
        structures = state.get(key, ())
        if isinstance(structures, Sequence) and not isinstance(structures, (str, bytes)):
            for item in structures:
                if not isinstance(item, Mapping):
                    continue
                owner = _integer(item.get("player"), 0, 0, 2)
                unit_type = _integer(item.get("type"), -1, -1, 7)
                if unit_type == 2 and owner == actor:
                    own_turrets += 1
                    own_upgraded += 1 if bool(item.get("upgraded")) else 0
                elif unit_type == 2 and owner == 3 - actor:
                    enemy_turrets += 1
            break
    for item in state.get("mobiles", ()) if isinstance(state.get("mobiles", ()), Sequence) else ():
        if not isinstance(item, Mapping) or _integer(item.get("player"), 0, 0, 2) != 3 - actor:
            continue
        xy = item.get("xy", ())
        if not isinstance(xy, Sequence) or len(xy) != 2:
            continue
        x = _integer(xy[0], 13, 0, 27)
        unit_type = _integer(item.get("type"), 3, 3, 5)
        pressure[_lane_for_x(x, actor)] += (1.0, 1.5, 1.25)[unit_type - 3]
        mobiles += 1
    breaches = [0.0, 0.0, 0.0]
    history = state.get("history", {})
    if isinstance(history, Mapping):
        raw = history.get("breaches", {})
        if isinstance(raw, Mapping):
            items = raw.get(3 - actor, raw.get(str(3 - actor), ()))
            if not isinstance(items, Sequence) or isinstance(items, (str, bytes)):
                items = ()
            for item in items:
                if not isinstance(item, Mapping):
                    continue
                xy = item.get("xy", ())
                if isinstance(xy, Sequence) and len(xy) == 2:
                    breaches[_lane_for_x(_integer(xy[0], 13, 0, 27), actor)] += _finite(item.get("count"), 1.0, 0.0, 64.0)
    hp_scale, sp_scale, mp_scale = _scales_from_config(config)
    return PublicView(
        turn=_integer(state.get("turn"), 0, 0, 10000),
        own_hp=_finite(own.get("hp"), 0.0, 0.0, 9999.0),
        enemy_hp=_finite(enemy.get("hp"), 0.0, 0.0, 9999.0),
        own_sp=_finite(own.get("sp"), 0.0, 0.0, 9999.0),
        own_mp=_finite(own.get("mp"), 0.0, 0.0, 9999.0),
        enemy_sp=_finite(enemy.get("sp"), 0.0, 0.0, 9999.0),
        enemy_mp=_finite(enemy.get("mp"), 0.0, 0.0, 9999.0),
        own_turrets=own_turrets, enemy_turrets=enemy_turrets, own_upgraded_turrets=own_upgraded,
        lane_pressure=(pressure[0], pressure[1], pressure[2]),
        lane_breaches=(breaches[0], breaches[1], breaches[2]), visible_enemy_mobiles=mobiles,
        hp_scale=hp_scale, sp_scale=sp_scale, mp_scale=mp_scale,
    )


def public_view_from_game_state(game_state: Any) -> PublicView:
    """Adapt gamelib's public board to the same replay/runtime abstraction."""
    structures: List[Dict[str, Any]] = []
    mobiles: List[Dict[str, Any]] = []
    game_map = getattr(game_state, "game_map", None)
    if game_map is None:
        raise ValueError("game state has no public game map")
    for xy in game_map:
        try:
            units = game_map[xy]
        except (TypeError, ValueError, IndexError):
            continue
        for unit in units or ():
            unit_type = str(getattr(unit, "unit_type", ""))
            unit_info = getattr(game_state, "config", {}).get("unitInformation", [])
            shorthand = [item.get("shorthand") if isinstance(item, Mapping) else "" for item in unit_info[:6]]
            mapping = {str(value): index for index, value in enumerate(shorthand) if value}
            if unit_type not in mapping:
                continue
            record = {"xy": [int(xy[0]), int(xy[1])], "type": mapping[unit_type],
                      "player": 1 if _integer(getattr(unit, "player_index", 1), 1, 0, 1) == 0 else 2,
                      "upgraded": bool(getattr(unit, "upgraded", False))}
            (structures if bool(getattr(unit, "stationary", False)) else mobiles).append(record)
    state = {
        "turn": _integer(getattr(game_state, "turn_number", 0), 0, 0, 10000),
        "players": {1: {"hp": _finite(getattr(game_state, "my_health", 0.0)),
                          "sp": _finite(game_state.get_resource(game_state.SP, 0)),
                          "mp": _finite(game_state.get_resource(game_state.MP, 0))},
                    2: {"hp": _finite(getattr(game_state, "enemy_health", 0.0)),
                        "sp": _finite(game_state.get_resource(game_state.SP, 1)),
                        "mp": _finite(game_state.get_resource(game_state.MP, 1))}},
        "structures": structures, "mobiles": mobiles,
    }
    return public_view_from_mapping(state, 1, getattr(game_state, "config", {}))


_PATCH_TEMPLATES: Dict[str, Tuple[Tuple[Tuple[int, int], Tuple[int, int]], ...]] = {
    "left": (((3, 12), (4, 11)), ((4, 12), (5, 10))),
    "middle": (((12, 11), (13, 10)), ((15, 11), (14, 10))),
    "right": (((24, 12), (23, 11)), ((23, 12), (22, 10))),
}
_SPAWN_TEMPLATES = {"left": (13, 0), "middle": (14, 0), "right": (27, 13)}
_ALTERNATE_LANE = {"left": "right", "middle": "left", "right": "left"}


class DeterministicTools:
    """All typed proposal tools.  They read only :class:`PublicView`/memory."""

    def __init__(self, shorthands: Mapping[str, str], costs: Optional[Mapping[str, float]] = None) -> None:
        required = ("wall", "turret", "scout", "demolisher", "interceptor")
        if any(not isinstance(shorthands.get(key), str) or not shorthands.get(key) for key in required):
            raise ValueError("tool runtime requires config-derived unit shorthands")
        self.shorthands = dict(shorthands)
        self.costs = {key: _finite((costs or {}).get(key), 0.0, 0.0, 1000000.0) for key in required}

    def available_action_indices(self, view: PublicView) -> List[int]:
        """Config-cost feasibility mask for the learned support; engine remains final authority."""
        cost = self.costs
        available = [0]
        if view.own_sp >= cost["wall"] + cost["turret"] > 0.0:
            available.extend((1, 2, 3))
        if view.own_mp >= 2.0 * cost["scout"] > 0.0:
            available.append(4)
        if view.own_mp >= 8.0 * cost["scout"] > 0.0:
            available.append(5)
        if view.own_mp >= 3.0 * cost["demolisher"] > 0.0:
            available.append(6)
        if view.own_mp >= 3.0 * cost["interceptor"] > 0.0:
            available.extend((7, 8))
        return available

    def invoke(self, call: ToolCall, view: PublicView, memory: PublicMemory) -> ToolResult:
        try:
            call.validate()
            return self._invoke(call, view, memory)
        except (TypeError, ValueError, KeyError, IndexError) as exc:
            return ToolResult(call, False, "invalid-call:" + str(exc)[:72])

    def _invoke(self, call: ToolCall, view: PublicView, memory: PublicMemory) -> ToolResult:
        lane_index = LANES.index(call.lane)
        if call.name == "observe":
            return ToolResult(call, True, "observed", (), (("turn", float(view.turn)), ("enemy_mp", view.enemy_mp), ("visible_mobiles", float(view.visible_enemy_mobiles))))
        if call.name == "diagnose_lane_corner":
            threat = view.lane_pressure[lane_index] + view.lane_breaches[lane_index] * 2.0
            corner = 1.0 if call.lane in ("left", "right") else 0.0
            return ToolResult(call, True, "diagnosed", (), (("lane_threat", threat), ("corner", corner)))
        if call.name == "stationary_patch":
            template = _PATCH_TEMPLATES[call.lane][call.strength % len(_PATCH_TEMPLATES[call.lane])]
            operations = (Operation("build", self.shorthands["wall"], template[0]), Operation("build", self.shorthands["turret"], template[1]))
            return ToolResult(call, True, "proposed-stationary-patch", operations, (("pressure", view.lane_pressure[lane_index]),))
        if call.name == "probe":
            count = max(1, min(3, call.strength))
            return ToolResult(call, True, "proposed-probe", (Operation("mobile", self.shorthands["scout"], _SPAWN_TEMPLATES[call.lane], count),), (("count", float(count)),))
        if call.name == "bank":
            return ToolResult(call, True, "bank", (), (("saved_sp", view.own_sp), ("saved_mp", view.own_mp)))
        if call.name == "alternate_lane_attack":
            lane = _ALTERNATE_LANE[call.lane]
            count = max(2, min(12, call.strength * 2))
            return ToolResult(call, True, "proposed-alternate-attack", (Operation("mobile", self.shorthands["scout"], _SPAWN_TEMPLATES[lane], count),), (("alternate_lane", float(LANES.index(lane))),))
        if call.name == "demolisher_pressure":
            count = max(1, min(8, call.strength))
            return ToolResult(call, True, "proposed-demolisher-pressure", (Operation("mobile", self.shorthands["demolisher"], _SPAWN_TEMPLATES[call.lane], count),), (("count", float(count)),))
        if call.name == "interceptor_screen":
            count = max(1, min(8, call.strength))
            return ToolResult(call, True, "proposed-interceptor-screen", (Operation("mobile", self.shorthands["interceptor"], _SPAWN_TEMPLATES[call.lane], count),), (("count", float(count)),))
        if call.name == "execute":
            accepted, failed, load = memory.summary()
            return ToolResult(call, True, "ready-execute", (), (("memory_accepted", accepted), ("memory_failed", failed), ("memory_load", load)))
        raise ValueError("tool has no implementation")


@dataclass(frozen=True)
class SequenceChoice:
    """A selected, parameterized sequence with all sampled controller state."""

    primary_index: int
    secondary_index: Optional[int]
    gate_open: bool
    primary_probability: float
    gate_probability: float
    calls: Tuple[ToolCall, ...]


_ACTION_CALLS = (
    ToolCall("bank", "middle", 0),
    ToolCall("stationary_patch", "left", 0),
    ToolCall("stationary_patch", "middle", 1),
    ToolCall("stationary_patch", "right", 0),
    ToolCall("probe", "middle", 2),
    ToolCall("alternate_lane_attack", "left", 4),
    ToolCall("demolisher_pressure", "middle", 3),
    ToolCall("interceptor_screen", "left", 3),
    ToolCall("interceptor_screen", "right", 3),
)
ACTION_NAMES = tuple(call.name + ":" + call.lane + ":" + str(call.strength) for call in _ACTION_CALLS)


class HeuristicBaseline:
    """Explicit if/else router used only when learned checkpoint inference fails."""

    label = "heuristic-baseline-if-else-router"

    def choose(self, view: PublicView) -> int:
        threatened = max(range(3), key=lambda index: (view.lane_pressure[index] + 2.0 * view.lane_breaches[index], -index))
        if view.own_hp < view.enemy_hp and view.own_sp >= 2.0:
            return (1, 2, 3)[threatened]
        if view.own_mp >= 8.0 and view.enemy_turrets <= 3:
            return 5
        if view.visible_enemy_mobiles >= 6:
            return 7 if threatened != 2 else 8
        return 0


class LearnedToolController:
    """Finite learned controller with a TD critic and learned second-tool gate."""

    def __init__(self, policy: Optional[Sequence[Sequence[float]]] = None, critic: Optional[Sequence[float]] = None,
                 gate: Optional[Sequence[float]] = None, trained: bool = False, seed: int = 1337) -> None:
        self.policy = [[0.0] * FEATURE_DIM for _ in _ACTION_CALLS] if policy is None else [list(row) for row in policy]
        self.critic = [0.0] * FEATURE_DIM if critic is None else list(critic)
        self.gate = [0.0] * FEATURE_DIM if gate is None else list(gate)
        self.trained = bool(trained)
        self.seed = _integer(seed, 1337, 0, 2**31 - 1)
        self.validate()

    def validate(self) -> None:
        if len(self.policy) != len(_ACTION_CALLS) or any(len(row) != FEATURE_DIM for row in self.policy):
            raise ValueError("checkpoint policy shape differs from controller action support")
        if len(self.critic) != FEATURE_DIM or len(self.gate) != FEATURE_DIM:
            raise ValueError("checkpoint critic/gate shape differs from feature ABI")
        for value in [number for row in self.policy for number in row] + self.critic + self.gate:
            if not math.isfinite(float(value)) or abs(float(value)) > 1.0e6:
                raise ValueError("checkpoint contains invalid weight")

    @staticmethod
    def _dot(left: Sequence[float], right: Sequence[float]) -> float:
        return sum(float(a) * float(b) for a, b in zip(left, right))

    def value(self, features: Sequence[float]) -> float:
        if len(features) != FEATURE_DIM:
            raise ValueError("feature dimension is invalid")
        return self._dot(self.critic, features)

    def scores(self, features: Sequence[float], available: Sequence[int]) -> Tuple[List[float], List[float]]:
        if len(features) != FEATURE_DIM or not available:
            raise ValueError("invalid controller input support")
        logits = [self._dot(self.policy[index], features) for index in available]
        return logits, _softmax(logits)

    def select(self, view: PublicView, memory: PublicMemory, sample: bool = False,
               available_indices: Optional[Sequence[int]] = None) -> SequenceChoice:
        features = view.features(memory)
        available = sorted(set(int(index) for index in (available_indices if available_indices is not None else range(len(_ACTION_CALLS)))
                               if 0 <= int(index) < len(_ACTION_CALLS)))
        if not available:
            available = [0]
        logits, probabilities = self.scores(features, available)
        seed = _stable_seed(self.seed, view.turn, memory.wire(), "controller")
        rng = random.Random(seed)
        position = max(range(len(available)), key=lambda index: (logits[index], -available[index]))
        if sample:
            draw = rng.random()
            running = 0.0
            for index, probability in enumerate(probabilities):
                running += probability
                if draw <= running:
                    position = index
                    break
        primary = available[position]
        gate_probability = _sigmoid(self._dot(self.gate, features))
        gate_open = gate_probability >= 0.5 if not sample else rng.random() < gate_probability
        secondary: Optional[int] = None
        if gate_open:
            residual = [index for index in available if index != primary]
            if residual:
                second_logits, _ = self.scores(features, residual)
                secondary = residual[max(range(len(residual)), key=lambda index: (second_logits[index], -residual[index]))]
        lane = max(range(3), key=lambda index: (view.lane_pressure[index] + 2.0 * view.lane_breaches[index], -index))
        calls: List[ToolCall] = [ToolCall("observe", "middle", 0), ToolCall("diagnose_lane_corner", LANES[lane], 1), _ACTION_CALLS[primary]]
        if secondary is not None:
            calls.append(_ACTION_CALLS[secondary])
        calls.append(ToolCall("execute", "middle", 0))
        return SequenceChoice(primary, secondary, gate_open, probabilities[position], gate_probability, tuple(calls))

    def update(self, example: Mapping[str, Any], policy_lr: float = 0.01, critic_lr: float = 0.02,
               gate_lr: float = 0.005, gamma: float = 0.95) -> Dict[str, float]:
        """One deterministic TD critic + critic-weighted policy/gate update."""
        features = [float(value) for value in example["features"]]
        next_features = [float(value) for value in example.get("next_features", features)]
        action = _integer(example.get("action_index"), 0, 0, len(_ACTION_CALLS) - 1)
        gate_label = 1.0 if bool(example.get("gate_open", False)) else 0.0
        reward = _finite(example.get("reward"), 0.0, -100.0, 100.0)
        if len(features) != FEATURE_DIM or len(next_features) != FEATURE_DIM:
            raise ValueError("training example feature ABI is invalid")
        current = self.value(features)
        target = reward + max(0.0, min(1.0, gamma)) * self.value(next_features)
        advantage = target - current
        available = list(range(len(_ACTION_CALLS)))
        _, probabilities = self.scores(features, available)
        for index in available:
            coefficient = (1.0 if index == action else 0.0) - probabilities[index]
            for feature_index, feature in enumerate(features):
                self.policy[index][feature_index] += policy_lr * advantage * coefficient * feature
        for feature_index, feature in enumerate(features):
            self.critic[feature_index] += critic_lr * advantage * feature
        gate_probability = _sigmoid(self._dot(self.gate, features))
        for feature_index, feature in enumerate(features):
            self.gate[feature_index] += gate_lr * advantage * (gate_label - gate_probability) * feature
        self.trained = True
        self.validate()
        return {"td_target": target, "value": current, "advantage": advantage,
                "critic_squared_error": advantage * advantage, "gate_probability": gate_probability}

    def checkpoint(self) -> Dict[str, Any]:
        self.validate()
        return {"format": CHECKPOINT_VERSION, "controller_version": CONTROLLER_VERSION, "feature_dim": FEATURE_DIM,
                "action_names": list(ACTION_NAMES), "trained": self.trained, "seed": self.seed,
                "policy": [[round(float(value), 12) for value in row] for row in self.policy],
                "critic": [round(float(value), 12) for value in self.critic],
                "gate": [round(float(value), 12) for value in self.gate]}

    @classmethod
    def from_checkpoint(cls, value: Mapping[str, Any]) -> "LearnedToolController":
        if not isinstance(value, Mapping) or value.get("format") != CHECKPOINT_VERSION:
            raise ValueError("not a terminal_tool_controller checkpoint")
        if value.get("controller_version") != CONTROLLER_VERSION or value.get("feature_dim") != FEATURE_DIM:
            raise ValueError("checkpoint ABI differs from runtime controller")
        if value.get("action_names") != list(ACTION_NAMES):
            raise ValueError("checkpoint action order differs from runtime controller")
        return cls(value.get("policy"), value.get("critic"), value.get("gate"), bool(value.get("trained")), _integer(value.get("seed"), 1337, 0, 2**31 - 1))

    @classmethod
    def load(cls, path: Path) -> "LearnedToolController":
        with path.open(encoding="utf-8") as handle:
            return cls.from_checkpoint(json.load(handle))


def execute_operations(game_state: Any, operations: Iterable[Operation]) -> Tuple[int, int]:
    """Apply only operations legal at the exact game boundary.

    This is the final legality authority.  Invalid or stale proposals are
    skipped, counted, and cannot crash the turn.  ``gamelib`` deducts resources
    and mutates its own action stack, so checks are performed in proposal order.
    """
    applied = failed = 0
    for operation in operations:
        try:
            operation.validate()
            xy = [operation.xy[0], operation.xy[1]]
            if operation.kind in ("build", "mobile"):
                count = operation.count if operation.kind == "mobile" else 1
                if bool(game_state.can_spawn(operation.unit, xy, count)):
                    result = game_state.attempt_spawn(operation.unit, xy, count)
                    applied += max(0, _integer(result, 0, 0, 256))
                else:
                    failed += 1
            elif operation.kind == "upgrade":
                result = game_state.attempt_upgrade(xy)
                applied += max(0, _integer(result, 0, 0, 1))
            else:
                failed += 1
        except (AttributeError, TypeError, ValueError, KeyError, IndexError):
            failed += 1
    return applied, failed


def run_sequence(tools: DeterministicTools, choice: SequenceChoice, view: PublicView, memory: PublicMemory,
                 game_state: Optional[Any] = None) -> Tuple[List[ToolResult], int, int]:
    """Run typed tools, append bounded public results, then legally execute."""
    results: List[ToolResult] = []
    proposed: List[Operation] = []
    for call in choice.calls:
        result = tools.invoke(call, view, memory)
        results.append(result)
        memory.append(view.turn, result)
        if result.accepted and call.name != "execute":
            proposed.extend(result.operations)
    if game_state is None:
        return results, 0, 0
    return results, *execute_operations(game_state, proposed)


def action_index_for_name(value: str) -> int:
    """Stable action-support lookup used by replay/counterfactual trajectory tools."""
    if value in ACTION_NAMES:
        return ACTION_NAMES.index(value)
    aliases = {"bank": 0, "patch": 2, "probe": 4, "alternate": 5, "demolisher": 6, "interceptor": 7}
    if value in aliases:
        return aliases[value]
    raise ValueError("unknown trajectory action label")
