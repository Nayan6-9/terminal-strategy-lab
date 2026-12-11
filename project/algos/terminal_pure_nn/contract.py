"""Stable, stdlib-only ABI for the pure neural Terminal policy.

The architecture is deliberately small enough for a one-CPU deployment.  It
is a learned factorised spatial network, not a search, a macro router, or a
matrix solver.  The decoder owns legality and resource arithmetic; logits own
every normal action choice once legality masks have been constructed.
"""
from __future__ import annotations

import hashlib
import json
import math
import struct
from typing import Any, Iterable, Mapping, Optional, Sequence


FEATURE_VERSION = "terminal.pure_nn.feature.v1"
CHECKPOINT_FORMAT = "terminal.pure_nn.checkpoint.v1"
RUST_EXPORT_FORMAT = "terminal.pure_nn.rust.v1"
BOARD_SIZE = 28
PLANES = 40
SCALARS = 38
HIDDEN = 32
STATIONARY_OPS = ("wall", "turret", "support", "upgrade", "remove")
INTENTS = ("bank", "build", "upgrade", "remove", "attack", "defend", "mixed")
MOBILE_UNITS = ("PI", "EI", "SI")
BUDGET_BINS = (0.0, 0.25, 0.5, 0.75, 1.0)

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
    "own_recent_mp_spend_norm", "enemy_recent_mp_spend_norm", "own_sp_bank_trend_norm", "enemy_sp_bank_trend_norm",
    "own_mp_bank_trend_norm", "enemy_mp_bank_trend_norm", "own_recent_breach_norm", "enemy_recent_breach_norm",
    "own_ping_mix", "own_emp_mix", "own_scrambler_mix", "enemy_ping_mix", "enemy_emp_mix",
    "enemy_scrambler_mix", "own_left_lane_mix", "own_middle_lane_mix", "own_right_lane_mix",
    "enemy_left_lane_mix", "enemy_middle_lane_mix", "enemy_right_lane_mix",
)


class ContractError(ValueError):
    """Raised for an incompatible checkpoint, feature, or export artifact."""


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def sha256_json(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def f32_sha256(values: Sequence[float]) -> str:
    """Hash one little-endian FP32 vector exactly as the Rust ABI does."""
    try:
        raw = b"".join(struct.pack("<f", finite(value, "tensor")) for value in values)
    except struct.error as exc:
        raise ContractError("tensor value is outside finite FP32 range") from exc
    return hashlib.sha256(raw).hexdigest()


def finite(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ContractError("%s must be a finite number" % label)
    result = float(value)
    if not math.isfinite(result):
        raise ContractError("%s must be finite" % label)
    return result


def integer(value: Any, label: str) -> int:
    result = finite(value, label)
    if result != int(result):
        raise ContractError("%s must be an integer" % label)
    return int(result)


def in_bounds(x: int, y: int) -> bool:
    if not (0 <= x < BOARD_SIZE and 0 <= y < BOARD_SIZE):
        return False
    width = y + 1 if y < 14 else BOARD_SIZE - y
    return 14 - width <= x <= 14 + width - 1


def own_spawn(x: int, y: int) -> bool:
    return in_bounds(x, y) and y < 14 and x in (13 - y, 14 + y)


def enemy_spawn(x: int, y: int) -> bool:
    return in_bounds(x, y) and y >= 14 and x in (y - 14, 41 - y)


def flatten_tensor(tensor: Sequence[Sequence[Sequence[float]]]) -> list[float]:
    if len(tensor) != PLANES:
        raise ContractError("feature tensor must have %d planes" % PLANES)
    flat: list[float] = []
    for plane_index, plane in enumerate(tensor):
        if len(plane) != BOARD_SIZE:
            raise ContractError("feature plane %d has wrong height" % plane_index)
        for row in plane:
            if len(row) != BOARD_SIZE:
                raise ContractError("feature tensor has wrong width")
            flat.extend(finite(value, "feature") for value in row)
    return flat


def validate_feature(feature: Mapping[str, Any]) -> None:
    if not isinstance(feature, Mapping) or feature.get("format") != FEATURE_VERSION:
        raise ContractError("feature format differs from %s" % FEATURE_VERSION)
    if feature.get("plane_names") != list(PLANE_NAMES) or feature.get("scalar_names") != list(SCALAR_NAMES):
        raise ContractError("feature names/order differ from the pure-NN ABI")
    flatten_tensor(feature.get("tensor", []))
    scalars = feature.get("scalars")
    if not isinstance(scalars, list) or len(scalars) != SCALARS:
        raise ContractError("feature must have %d scalars" % SCALARS)
    for value in scalars:
        finite(value, "scalar")


def _config_unit(config: Mapping[str, Any], shorthand: str) -> Mapping[str, Any]:
    units = config.get("unitInformation") if isinstance(config, Mapping) else None
    if not isinstance(units, list):
        raise ContractError("config.unitInformation must be a list")
    for unit in units:
        if isinstance(unit, Mapping) and unit.get("shorthand") == shorthand:
            return unit
    raise ContractError("config has no unit shorthand %s" % shorthand)


def unit_cost(config: Mapping[str, Any], shorthand: str, upgrade: bool = False) -> tuple[float, float]:
    unit = _config_unit(config, shorthand)
    source = unit.get("upgrade", {}) if upgrade else unit
    if not isinstance(source, Mapping):
        return (float("inf"), float("inf"))
    return (max(0.0, finite(source.get("cost1", 0.0), "SP cost")),
            max(0.0, finite(source.get("cost2", 0.0), "MP cost")))


def shorthand_map(config: Mapping[str, Any]) -> dict[str, str]:
    units = config.get("unitInformation") if isinstance(config, Mapping) else None
    if not isinstance(units, list) or len(units) < 6:
        raise ContractError("config must provide six Terminal units")
    names = [unit.get("shorthand") if isinstance(unit, Mapping) else None for unit in units[:6]]
    if any(not isinstance(value, str) or not value for value in names):
        raise ContractError("config unit shorthands are incomplete")
    return {"wall": names[0], "support": names[1], "turret": names[2],
            "PI": names[3], "EI": names[4], "SI": names[5]}


def checkpoint_manifest(checkpoint: Mapping[str, Any]) -> dict[str, Any]:
    tensors = checkpoint.get("tensors")
    if not isinstance(tensors, Mapping):
        raise ContractError("checkpoint tensors must be an object")
    return {
        "format": checkpoint.get("format"), "feature_version": checkpoint.get("feature_version"),
        "architecture": checkpoint.get("architecture"), "heads": checkpoint.get("heads"),
        "tensor_manifest": {name: {"shape": value.get("shape"), "sha256": value.get("sha256")}
                            for name, value in sorted(tensors.items()) if isinstance(value, Mapping)},
    }


def sorted_argmax(values: Sequence[float], legal: Iterable[int]) -> Optional[int]:
    """Deterministic FP32-compatible choice: score descending, index ascending."""
    allowed = [index for index in legal if 0 <= index < len(values)]
    if not allowed:
        return None
    return min(allowed, key=lambda index: (-finite(values[index], "logit"), index))
