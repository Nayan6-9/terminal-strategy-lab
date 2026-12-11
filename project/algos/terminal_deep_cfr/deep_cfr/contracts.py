"""Strict, JSON-safe contracts shared by Deep CFR collection and runtime.

The training records carry sampled counterfactual *instantaneous advantages*.
They are intentionally distinct from replay WDL, observed-action, Q, or value
labels.  Those signals may only be used by an explicit auxiliary encoder job;
they never validate as Deep CFR advantage targets here.
"""
from __future__ import annotations

import hashlib
import json
import math
from typing import Any, Iterable, Mapping, Sequence


DEEP_CFR_VERSION = "terminal.deep_cfr.v1"
ADVANTAGE_SAMPLE_SCHEMA = "terminal.deep_cfr.advantage_sample.v1"
STRATEGY_SAMPLE_SCHEMA = "terminal.deep_cfr.strategy_sample.v1"
RESERVOIR_SNAPSHOT_SCHEMA = "terminal.deep_cfr.reservoir_snapshot.v1"
STRATEGY_ARTIFACT_SCHEMA = "terminal.deep_cfr.strategy_artifact.v1"

STATE_FEATURE_DIM = 32
ACTION_FEATURE_DIM = 24


class ContractError(ValueError):
    """Raised when a Deep CFR contract would otherwise become ambiguous."""


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def sha256_json(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def finite_float(value: Any, label: str) -> float:
    if isinstance(value, bool):
        raise ContractError("%s must be a finite number" % label)
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ContractError("%s must be a finite number" % label)
    if not math.isfinite(result):
        raise ContractError("%s must be finite" % label)
    return result


def finite_vector(value: Any, dimension: int, label: str) -> list[float]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise ContractError("%s must be a sequence" % label)
    if len(value) != dimension:
        raise ContractError("%s has %d values; expected %d" % (label, len(value), dimension))
    return [finite_float(item, "%s[%d]" % (label, index)) for index, item in enumerate(value)]


def probability_vector(value: Any, count: int, label: str) -> list[float]:
    values = finite_vector(value, count, label)
    if any(item < 0.0 for item in values):
        raise ContractError("%s cannot contain negative probability" % label)
    if abs(sum(values) - 1.0) > 1.0e-6:
        raise ContractError("%s must sum to one" % label)
    return values


def nonempty_action_features(value: Any, label: str) -> list[list[float]]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)) or not value:
        raise ContractError("%s must contain at least one legal candidate" % label)
    return [finite_vector(item, ACTION_FEATURE_DIM, "%s[%d]" % (label, index))
            for index, item in enumerate(value)]


def normalized_player(value: Any, label: str = "player") -> int:
    if type(value) is not int or value not in (1, 2):
        raise ContractError("%s must be player 1 or 2" % label)
    return value


def sample_identity(record: Mapping[str, Any]) -> str:
    """Stable identity excludes reservoir-specific priority and insertion order."""
    value = dict(record)
    value.pop("reservoir_priority", None)
    value.pop("reservoir_insertion", None)
    return sha256_json(value)


def validate_advantage_sample(record: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(record, Mapping) or record.get("schema") != ADVANTAGE_SAMPLE_SCHEMA:
        raise ContractError("not a %s record" % ADVANTAGE_SAMPLE_SCHEMA)
    player = normalized_player(record.get("player"))
    iteration = record.get("iteration")
    if type(iteration) is not int or iteration < 1:
        raise ContractError("iteration must be a positive integer")
    weight = finite_float(record.get("iteration_weight"), "iteration_weight")
    if weight <= 0.0:
        raise ContractError("iteration_weight must be positive")
    sample_reach = finite_float(record.get("sampling_reach"), "sampling_reach")
    if sample_reach <= 0.0:
        raise ContractError("sampling_reach must be positive")
    state = finite_vector(record.get("state_features"), STATE_FEATURE_DIM, "state_features")
    actions = nonempty_action_features(record.get("action_features"), "action_features")
    targets = finite_vector(record.get("instantaneous_advantages"), len(actions), "instantaneous_advantages")
    hashes = record.get("action_hashes")
    if not isinstance(hashes, Sequence) or isinstance(hashes, (str, bytes)) or len(hashes) != len(actions):
        raise ContractError("action_hashes must align with action_features")
    if len({str(item) for item in hashes}) != len(hashes):
        raise ContractError("action_hashes must be unique")
    if record.get("label_source") != "external_sampling_counterfactual_advantage":
        raise ContractError("advantage labels must come from external-sampling counterfactual traversal")
    return {
        "schema": ADVANTAGE_SAMPLE_SCHEMA,
        "player": player,
        "iteration": iteration,
        "iteration_weight": weight,
        "sampling_reach": sample_reach,
        "state_features": state,
        "action_features": actions,
        "action_hashes": [str(item) for item in hashes],
        "instantaneous_advantages": targets,
        "infoset_key": str(record.get("infoset_key", "")),
        "restricted_game": dict(record.get("restricted_game", {})),
        "label_source": "external_sampling_counterfactual_advantage",
    }


def validate_strategy_sample(record: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(record, Mapping) or record.get("schema") != STRATEGY_SAMPLE_SCHEMA:
        raise ContractError("not a %s record" % STRATEGY_SAMPLE_SCHEMA)
    player = normalized_player(record.get("player"))
    iteration = record.get("iteration")
    if type(iteration) is not int or iteration < 1:
        raise ContractError("iteration must be a positive integer")
    weight = finite_float(record.get("iteration_weight"), "iteration_weight")
    realization = finite_float(record.get("realization_weight"), "realization_weight")
    if weight <= 0.0 or realization < 0.0:
        raise ContractError("strategy sample weights are invalid")
    state = finite_vector(record.get("state_features"), STATE_FEATURE_DIM, "state_features")
    actions = nonempty_action_features(record.get("action_features"), "action_features")
    policy = probability_vector(record.get("average_strategy_target"), len(actions), "average_strategy_target")
    hashes = record.get("action_hashes")
    if not isinstance(hashes, Sequence) or isinstance(hashes, (str, bytes)) or len(hashes) != len(actions):
        raise ContractError("action_hashes must align with action_features")
    if len({str(item) for item in hashes}) != len(hashes):
        raise ContractError("action_hashes must be unique")
    if record.get("label_source") != "deep_cfr_average_strategy_visit":
        raise ContractError("strategy labels must come from Deep CFR strategy visits")
    return {
        "schema": STRATEGY_SAMPLE_SCHEMA,
        "player": player,
        "iteration": iteration,
        "iteration_weight": weight,
        "realization_weight": realization,
        "state_features": state,
        "action_features": actions,
        "action_hashes": [str(item) for item in hashes],
        "average_strategy_target": policy,
        "infoset_key": str(record.get("infoset_key", "")),
        "restricted_game": dict(record.get("restricted_game", {})),
        "label_source": "deep_cfr_average_strategy_visit",
    }


def jsonl_rows(rows: Iterable[Mapping[str, Any]]) -> str:
    return "".join(canonical_json(row) + "\n" for row in rows)
