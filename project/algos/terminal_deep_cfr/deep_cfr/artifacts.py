"""Strict stdlib strategy-network export for live Deep CFR consumption."""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import tempfile
from typing import Any, Mapping, Sequence

from .contracts import (
    ACTION_FEATURE_DIM,
    STATE_FEATURE_DIM,
    STRATEGY_ARTIFACT_SCHEMA,
    ContractError,
    canonical_json,
    finite_float,
    finite_vector,
    sha256_json,
)


def _matrix(value: Any, rows: int, columns: int, label: str) -> list:
    if not isinstance(value, list) or len(value) != rows:
        raise ContractError("%s row count differs" % label)
    return [finite_vector(row, columns, "%s[%d]" % (label, index)) for index, row in enumerate(value)]


def _layer(weight: Any, bias: Any, in_dim: int, out_dim: int, label: str) -> dict:
    return {"weight": _matrix(weight, out_dim, in_dim, label + ".weight"),
            "bias": finite_vector(bias, out_dim, label + ".bias")}


def _artifact_payload(value: Mapping[str, Any]) -> dict:
    if not isinstance(value, Mapping) or value.get("schema") != STRATEGY_ARTIFACT_SCHEMA:
        raise ContractError("not a Deep CFR strategy artifact")
    if value.get("training_status") != "trained":
        raise ContractError("untrained/research-only checkpoints cannot enter live runtime")
    player = value.get("player")
    if type(player) is not int or player not in (1, 2):
        raise ContractError("artifact player must be 1 or 2")
    hidden = value.get("hidden_dim")
    if type(hidden) is not int or hidden < 1 or hidden > 512:
        raise ContractError("artifact hidden_dim is invalid")
    state_layers = value.get("state_layers")
    action_layers = value.get("action_layers")
    head_layers = value.get("head_layers")
    if not isinstance(state_layers, list) or len(state_layers) != 2:
        raise ContractError("artifact needs two state layers")
    if not isinstance(action_layers, list) or len(action_layers) != 2:
        raise ContractError("artifact needs two action layers")
    if not isinstance(head_layers, list) or len(head_layers) != 2:
        raise ContractError("artifact needs two head layers")
    if not all(isinstance(layer, Mapping) for layer in state_layers + action_layers + head_layers):
        raise ContractError("artifact layers must be objects")
    provenance = value.get("provenance", {})
    if not isinstance(provenance, Mapping):
        raise ContractError("artifact provenance must be an object")
    return {
        "schema": STRATEGY_ARTIFACT_SCHEMA,
        "training_status": "trained",
        "player": player,
        "hidden_dim": hidden,
        "state_layers": [_layer(state_layers[0].get("weight"), state_layers[0].get("bias"), STATE_FEATURE_DIM, hidden, "state_layers[0]"),
                         _layer(state_layers[1].get("weight"), state_layers[1].get("bias"), hidden, hidden, "state_layers[1]")],
        "action_layers": [_layer(action_layers[0].get("weight"), action_layers[0].get("bias"), ACTION_FEATURE_DIM, hidden, "action_layers[0]"),
                          _layer(action_layers[1].get("weight"), action_layers[1].get("bias"), hidden, hidden, "action_layers[1]")],
        "head_layers": [_layer(head_layers[0].get("weight"), head_layers[0].get("bias"), hidden * 2, hidden, "head_layers[0]"),
                        _layer(head_layers[1].get("weight"), head_layers[1].get("bias"), hidden, 1, "head_layers[1]")],
        "provenance": dict(provenance),
    }


def validate_strategy_artifact(value: Mapping[str, Any]) -> dict:
    normalized = _artifact_payload(value)
    supplied = value.get("sha256")
    expected = sha256_json(normalized)
    if supplied != expected:
        raise ContractError("strategy artifact checksum differs")
    return normalized


def _layer_from_torch(module: Any) -> dict:
    return {"weight": module.weight.detach().cpu().float().tolist(),
            "bias": module.bias.detach().cpu().float().tolist()}


def export_strategy_artifact(model: Any, player: int, provenance: Mapping[str, Any]) -> dict:
    """Export only a completed strategy network, never a random initializer."""
    if player not in (1, 2):
        raise ContractError("player must be 1 or 2")
    completed_epoch = provenance.get("completed_epoch") if isinstance(provenance, Mapping) else None
    identity = provenance.get("identity") if isinstance(provenance, Mapping) else None
    if type(completed_epoch) is not int or completed_epoch < 1 or not isinstance(identity, Mapping):
        raise ContractError("strategy export requires completed training epoch and checkpoint identity")
    try:
        hidden = int(model.hidden)
        raw = {
            "schema": STRATEGY_ARTIFACT_SCHEMA,
            "training_status": "trained",
            "player": player,
            "hidden_dim": hidden,
            "state_layers": [_layer_from_torch(model.state_encoder[0]), _layer_from_torch(model.state_encoder[2])],
            "action_layers": [_layer_from_torch(model.action_encoder[0]), _layer_from_torch(model.action_encoder[2])],
            "head_layers": [_layer_from_torch(model.head[0]), _layer_from_torch(model.head[2])],
            "provenance": dict(provenance),
        }
    except (AttributeError, TypeError) as exc:
        raise ContractError("model is not the Deep CFR candidate MLP") from exc
    normalized = _artifact_payload(raw)
    raw["sha256"] = sha256_json(normalized)
    validate_strategy_artifact(raw)
    return raw


def write_strategy_artifact(path: str, artifact: Mapping[str, Any]) -> None:
    validate_strategy_artifact(artifact)
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(prefix="." + destination.name + ".", suffix=".tmp", dir=str(destination.parent))
    try:
        with os.fdopen(descriptor, "w") as handle:
            handle.write(canonical_json(dict(artifact)) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_name, str(destination))
    except BaseException:
        try:
            os.unlink(temporary_name)
        except OSError:
            pass
        raise


def read_strategy_artifact(path: str) -> "StrategyArtifact":
    try:
        with Path(path).open("r", encoding="utf-8") as handle:
            value = json.load(handle)
    except (OSError, ValueError) as exc:
        raise ContractError("cannot read strategy artifact") from exc
    return StrategyArtifact(validate_strategy_artifact(value))


def _relu(values: Sequence[float]) -> list:
    return [max(0.0, float(value)) for value in values]


def _linear(values: Sequence[float], layer: Mapping[str, Any]) -> list:
    result = []
    for row, bias in zip(layer["weight"], layer["bias"]):
        result.append(sum(float(left) * float(right) for left, right in zip(row, values)) + float(bias))
    return result


class StrategyArtifact(object):
    """No-Torch inference implementation for the trained average strategy net."""

    def __init__(self, value: Mapping[str, Any]) -> None:
        self.value = dict(value)
        self.player = int(value["player"])

    def scores(self, state: Sequence[float], actions: Sequence[Sequence[float]]) -> list:
        state_value = finite_vector(state, STATE_FEATURE_DIM, "runtime state_features")
        action_values = [finite_vector(action, ACTION_FEATURE_DIM, "runtime action_features") for action in actions]
        if not action_values:
            raise ContractError("runtime requires at least one legal action")
        state_embedding = _relu(_linear(state_value, self.value["state_layers"][0]))
        state_embedding = _relu(_linear(state_embedding, self.value["state_layers"][1]))
        scores = []
        for action in action_values:
            action_embedding = _relu(_linear(action, self.value["action_layers"][0]))
            action_embedding = _relu(_linear(action_embedding, self.value["action_layers"][1]))
            hidden = _relu(_linear(state_embedding + action_embedding, self.value["head_layers"][0]))
            scores.append(_linear(hidden, self.value["head_layers"][1])[0])
        return scores

    def probabilities(self, state: Sequence[float], actions: Sequence[Sequence[float]]) -> list:
        scores = self.scores(state, actions)
        maximum = max(scores)
        exps = [math.exp(max(-80.0, min(80.0, value - maximum))) for value in scores]
        total = sum(exps)
        return [value / total for value in exps]
