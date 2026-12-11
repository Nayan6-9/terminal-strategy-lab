"""Stdlib checkpoint loading and factorised spatial neural forward pass.

The spatial trunk is intentionally a learned per-cell 1x1 layer plus a learned
global MLP.  It produces factor logits for a constrained action decoder.  No
head performs legality checks, resource arithmetic, candidate enumeration,
simulation, matrix evaluation, or search.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any, Mapping, Sequence, Union

try:  # package import for tests / direct import for the upload entrypoint
    from .contract import (
        BOARD_SIZE, BUDGET_BINS, CHECKPOINT_FORMAT, ContractError, FEATURE_VERSION, HIDDEN,
        INTENTS, MOBILE_UNITS, PLANES, RUST_EXPORT_FORMAT, SCALARS, STATIONARY_OPS,
        checkpoint_manifest, f32_sha256, finite, sha256_json, validate_feature,
    )
except ImportError:  # pragma: no cover - exercised only by extracted python-algo layout
    from contract import (  # type: ignore
        BOARD_SIZE, BUDGET_BINS, CHECKPOINT_FORMAT, ContractError, FEATURE_VERSION, HIDDEN,
        INTENTS, MOBILE_UNITS, PLANES, RUST_EXPORT_FORMAT, SCALARS, STATIONARY_OPS,
        checkpoint_manifest, f32_sha256, finite, sha256_json, validate_feature,
    )


ARCHITECTURE = {
    "kind": "factorized_1x1_spatial_mlp", "planes": PLANES, "scalars": SCALARS,
    "hidden": HIDDEN, "stationary_ops": list(STATIONARY_OPS), "intents": list(INTENTS),
    "mobile_units": list(MOBILE_UNITS), "mobile_packets": 2, "max_stationary_steps": 4,
}

HEADS = {
    "policy": ["intent", "stationary_steps", "stationary_op", "stationary_cell", "mobile_packets",
               "mobile_unit", "mobile_cell", "mobile_count", "sp_budget", "mp_budget"],
    "auxiliary": ["wdl", "breach", "route", "damage"],
}


@dataclass(frozen=True)
class Tensor:
    shape: tuple[int, ...]
    data: tuple[float, ...]

    def at(self, row: int, column: int) -> float:
        return self.data[row * self.shape[1] + column]


@dataclass(frozen=True)
class PolicyLogits:
    intent: tuple[float, ...]
    stationary_steps: tuple[float, ...]
    stationary_op: tuple[float, ...]
    stationary_cell: tuple[tuple[float, ...], ...]
    mobile_packets: tuple[float, ...]
    mobile_unit: tuple[tuple[float, ...], ...]
    mobile_cell: tuple[tuple[float, ...], ...]
    mobile_count: tuple[tuple[float, ...], ...]
    sp_budget: tuple[float, ...]
    mp_budget: tuple[float, ...]
    wdl: tuple[float, ...]
    breach: tuple[float, ...]
    route: tuple[float, ...]
    damage: tuple[float, ...]


def _relu(values: Sequence[float]) -> list[float]:
    return [value if value > 0.0 else 0.0 for value in values]


def _linear(weight: Tensor, bias: Tensor, values: Sequence[float]) -> list[float]:
    if len(weight.shape) != 2 or weight.shape[1] != len(values):
        raise ContractError("linear tensor/input shape mismatch")
    if bias.shape != (weight.shape[0],):
        raise ContractError("linear bias shape mismatch")
    result: list[float] = []
    for row in range(weight.shape[0]):
        total = bias.data[row]
        start = row * weight.shape[1]
        for column, value in enumerate(values):
            total += weight.data[start + column] * value
        result.append(total)
    return result


def _tensor(raw: Any, name: str, shape: tuple[int, ...]) -> Tensor:
    if not isinstance(raw, Mapping) or set(raw) != {"shape", "data", "sha256"}:
        raise ContractError("tensor %s has invalid metadata" % name)
    supplied_shape = raw.get("shape")
    if supplied_shape != list(shape):
        raise ContractError("tensor %s shape differs: expected %s" % (name, list(shape)))
    data = raw.get("data")
    expected = 1
    for dimension in shape:
        expected *= dimension
    if not isinstance(data, list) or len(data) != expected:
        raise ContractError("tensor %s length differs" % name)
    values = tuple(finite(value, "tensor %s" % name) for value in data)
    if raw.get("sha256") != f32_sha256(values):
        raise ContractError("tensor %s checksum differs" % name)
    return Tensor(shape, values)


class PureNetwork:
    """Validated immutable checkpoint shared by Python and the Rust ABI."""

    _shapes = {
        "global.weight": (HIDDEN, PLANES + SCALARS), "global.bias": (HIDDEN,),
        "global2.weight": (HIDDEN, HIDDEN), "global2.bias": (HIDDEN,),
        "local.weight": (HIDDEN, PLANES), "local.bias": (HIDDEN,),
        "intent.weight": (len(INTENTS), HIDDEN), "intent.bias": (len(INTENTS),),
        "stationary_steps.weight": (4, HIDDEN), "stationary_steps.bias": (4,),
        "stationary_op.weight": (len(STATIONARY_OPS), HIDDEN), "stationary_op.bias": (len(STATIONARY_OPS),),
        "stationary_cell.weight": (len(STATIONARY_OPS), HIDDEN), "stationary_cell.bias": (len(STATIONARY_OPS),),
        "mobile_packets.weight": (3, HIDDEN), "mobile_packets.bias": (3,),
        "mobile_unit.weight": (2 * len(MOBILE_UNITS), HIDDEN), "mobile_unit.bias": (2 * len(MOBILE_UNITS),),
        "mobile_cell.weight": (2, HIDDEN), "mobile_cell.bias": (2,),
        "mobile_count.weight": (2 * len(BUDGET_BINS), HIDDEN), "mobile_count.bias": (2 * len(BUDGET_BINS),),
        "sp_budget.weight": (len(BUDGET_BINS), HIDDEN), "sp_budget.bias": (len(BUDGET_BINS),),
        "mp_budget.weight": (len(BUDGET_BINS), HIDDEN), "mp_budget.bias": (len(BUDGET_BINS),),
        "wdl.weight": (3, HIDDEN), "wdl.bias": (3,), "breach.weight": (3, HIDDEN), "breach.bias": (3,),
        "route.weight": (3, HIDDEN), "route.bias": (3,), "damage.weight": (2, HIDDEN), "damage.bias": (2,),
    }

    def __init__(self, tensors: Mapping[str, Tensor], checkpoint_id: str) -> None:
        self.tensors = dict(tensors)
        self.checkpoint_id = checkpoint_id

    @classmethod
    def from_mapping(cls, checkpoint: Mapping[str, Any]) -> "PureNetwork":
        if not isinstance(checkpoint, Mapping) or checkpoint.get("format") not in (CHECKPOINT_FORMAT, RUST_EXPORT_FORMAT):
            raise ContractError("checkpoint format differs from pure-NN ABI")
        if checkpoint.get("feature_version") != FEATURE_VERSION:
            raise ContractError("checkpoint feature ABI differs")
        if checkpoint.get("architecture") != ARCHITECTURE or checkpoint.get("heads") != HEADS:
            raise ContractError("checkpoint architecture/head contract differs")
        tensors = checkpoint.get("tensors")
        if not isinstance(tensors, Mapping) or set(tensors) != set(cls._shapes):
            raise ContractError("checkpoint tensor names differ")
        parsed = {name: _tensor(tensors[name], name, shape) for name, shape in cls._shapes.items()}
        checksums = checkpoint.get("checksums")
        if not isinstance(checksums, Mapping) or checksums.get("algorithm") != "sha256":
            raise ContractError("checkpoint manifest checksum metadata differs")
        bare = dict(checkpoint)
        bare.pop("checksums", None)
        if checksums.get("manifest_sha256") != sha256_json(checkpoint_manifest(bare)):
            raise ContractError("checkpoint manifest checksum differs")
        return cls(parsed, str(checksums["manifest_sha256"]))

    @classmethod
    def load(cls, path: Union[str, Path]) -> "PureNetwork":
        try:
            with Path(path).open("r", encoding="utf-8") as handle:
                raw = json.load(handle, parse_constant=lambda value: (_ for _ in ()).throw(ContractError("nonfinite JSON")))
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            raise ContractError("cannot load checkpoint %s: %s" % (path, exc)) from exc
        return cls.from_mapping(raw)

    def _head(self, name: str, hidden: Sequence[float]) -> tuple[float, ...]:
        return tuple(_linear(self.tensors[name + ".weight"], self.tensors[name + ".bias"], hidden))

    def forward(self, feature: Mapping[str, Any]) -> PolicyLogits:
        validate_feature(feature)
        tensor = feature["tensor"]
        scalars = [finite(value, "scalar") for value in feature["scalars"]]
        means = [sum(float(tensor[p][y][x]) for y in range(BOARD_SIZE) for x in range(BOARD_SIZE)) /
                 float(BOARD_SIZE * BOARD_SIZE) for p in range(PLANES)]
        hidden = _relu(_linear(self.tensors["global.weight"], self.tensors["global.bias"], means + scalars))
        hidden = _relu(_linear(self.tensors["global2.weight"], self.tensors["global2.bias"], hidden))
        stationary: list[list[float]] = [[] for _ in STATIONARY_OPS]
        mobile_cells: list[list[float]] = [[] for _ in range(2)]
        for y in range(BOARD_SIZE):
            for x in range(BOARD_SIZE):
                local = [float(tensor[p][y][x]) for p in range(PLANES)]
                local_hidden = _relu(_linear(self.tensors["local.weight"], self.tensors["local.bias"], local))
                mixed = [hidden[index] + local_hidden[index] for index in range(HIDDEN)]
                for operation in range(len(STATIONARY_OPS)):
                    stationary[operation].append(_linear(
                        Tensor((1, HIDDEN), self.tensors["stationary_cell.weight"].data[operation * HIDDEN:(operation + 1) * HIDDEN]),
                        Tensor((1,), (self.tensors["stationary_cell.bias"].data[operation],)), mixed)[0])
                for packet in range(2):
                    mobile_cells[packet].append(_linear(
                        Tensor((1, HIDDEN), self.tensors["mobile_cell.weight"].data[packet * HIDDEN:(packet + 1) * HIDDEN]),
                        Tensor((1,), (self.tensors["mobile_cell.bias"].data[packet],)), mixed)[0])
        unit = self._head("mobile_unit", hidden)
        count = self._head("mobile_count", hidden)
        return PolicyLogits(
            intent=self._head("intent", hidden), stationary_steps=self._head("stationary_steps", hidden),
            stationary_op=self._head("stationary_op", hidden), stationary_cell=tuple(tuple(row) for row in stationary),
            mobile_packets=self._head("mobile_packets", hidden),
            mobile_unit=(unit[:3], unit[3:]), mobile_cell=tuple(tuple(row) for row in mobile_cells),
            mobile_count=(count[:5], count[5:]), sp_budget=self._head("sp_budget", hidden),
            mp_budget=self._head("mp_budget", hidden), wdl=self._head("wdl", hidden), breach=self._head("breach", hidden),
            route=self._head("route", hidden), damage=self._head("damage", hidden),
        )


def new_zero_checkpoint() -> dict[str, Any]:
    """Deterministic test/export seed only; it is deliberately not deployed."""
    tensors: dict[str, Any] = {}
    for name, shape in PureNetwork._shapes.items():
        size = 1
        for dimension in shape:
            size *= dimension
        data = [0.0] * size
        tensors[name] = {"shape": list(shape), "data": data, "sha256": f32_sha256(data)}
    artifact = {"format": CHECKPOINT_FORMAT, "feature_version": FEATURE_VERSION,
                "architecture": ARCHITECTURE, "heads": HEADS, "tensors": tensors}
    artifact["checksums"] = {"algorithm": "sha256", "manifest_sha256": sha256_json(checkpoint_manifest(artifact))}
    return artifact
