"""Dependency-free policy/value heads and genuine search-supervised updates.

The policy head is a legal-action softmax over the exact support presented to
search.  Its target is the MCTS root visit distribution.  The distinct value
head is trained on the final resolved result, or a labelled truncated return.
No observed replay action is silently promoted to a policy target.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import math
import os
import tempfile
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .mcts import action_key, public_state_key


CHECKPOINT_VERSION = "terminal.sm_mcts_rl.checkpoint.v1"
RECORD_VERSION = "terminal.sm_mcts_rl.selfplay.v1"


def _finite(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return result if math.isfinite(result) else default


def _normalise(mapping: Mapping[str, float]) -> Dict[str, float]:
    clean = {str(key): max(0.0, _finite(value)) for key, value in mapping.items()}
    total = sum(clean.values())
    if total <= 1.0e-15:
        count = len(clean)
        return {key: 1.0 / count for key in clean} if count else {}
    return {key: value / total for key, value in clean.items()}


def _softmax(logits: Mapping[str, float]) -> Dict[str, float]:
    if not logits:
        return {}
    maximum = max(logits.values())
    exponentials = {key: math.exp(max(-60.0, min(60.0, value - maximum))) for key, value in logits.items()}
    return _normalise(exponentials)


def observable_features(state: Any, actor: int, dimension: int) -> Tuple[float, ...]:
    """Fixed public-state features; actor is part of the input, never hidden action."""
    dimension = max(8, int(dimension))
    values = [0.0] * dimension
    actor = 1 if int(actor) != 2 else 2
    own = getattr(state, "p1", None) if actor == 1 else getattr(state, "p2", None)
    enemy = getattr(state, "p2", None) if actor == 1 else getattr(state, "p1", None)
    own_hp = _finite(getattr(own, "hp", 0.0))
    enemy_hp = _finite(getattr(enemy, "hp", 0.0))
    scale = max(1.0, abs(own_hp), abs(enemy_hp))
    values[0] = max(-1.0, min(1.0, own_hp / scale))
    values[1] = max(-1.0, min(1.0, enemy_hp / scale))
    own_sp, enemy_sp = _finite(getattr(own, "sp", 0.0)), _finite(getattr(enemy, "sp", 0.0))
    own_mp, enemy_mp = _finite(getattr(own, "mp", 0.0)), _finite(getattr(enemy, "mp", 0.0))
    values[2] = max(-1.0, min(1.0, (own_sp - enemy_sp) / max(1.0, abs(own_sp), abs(enemy_sp))))
    values[3] = max(-1.0, min(1.0, (own_mp - enemy_mp) / max(1.0, abs(own_mp), abs(enemy_mp))))
    turn = max(0.0, _finite(getattr(state, "turn", 0.0)))
    values[4] = turn / max(1.0, turn + 1.0)
    values[5] = 1.0 if actor == 1 else -1.0
    try:
        state_id = public_state_key(state)
    except (TypeError, ValueError):
        state_id = hashlib.sha256(b"unavailable-public-state").hexdigest()
    digest = hashlib.sha256((state_id + "|" + str(actor)).encode("ascii")).digest()
    for index, byte in enumerate(digest):
        slot = 6 + (index % max(1, dimension - 6))
        values[slot] += (float(byte) / 127.5) - 1.0
    return tuple(values)


@dataclass(frozen=True)
class TrainingExample:
    """One actor-oriented supervision record with explicit label provenance."""

    game_id: str
    turn: int
    actor: int
    features: Tuple[float, ...]
    legal_actions: Tuple[str, ...]
    visit_target: Mapping[str, float]
    value_target: float
    return_kind: str  # ``resolved`` or ``truncated``

    def __post_init__(self) -> None:
        if self.actor not in (1, 2):
            raise ValueError("actor must be 1 or 2")
        if self.return_kind not in ("resolved", "truncated"):
            raise ValueError("return_kind must be resolved or truncated")
        if not self.legal_actions:
            raise ValueError("policy target needs a non-empty legal support")
        if set(self.visit_target) - set(self.legal_actions):
            raise ValueError("policy target names an action outside its exact legal support")
        if not math.isfinite(_finite(self.value_target, float("nan"))):
            raise ValueError("value target must be finite")

    def as_record(self) -> Mapping[str, Any]:
        return {
            "schema": RECORD_VERSION, "game_id": self.game_id, "turn": self.turn,
            "actor": self.actor, "features": list(self.features),
            "legal_actions": list(self.legal_actions), "visit_target": dict(self.visit_target),
            "value_target": self.value_target, "return_kind": self.return_kind,
        }

    @classmethod
    def from_record(cls, record: Mapping[str, Any]) -> "TrainingExample":
        if record.get("schema") != RECORD_VERSION:
            raise ValueError("unsupported self-play record schema")
        features = tuple(_finite(value) for value in tuple(record.get("features", ()) or ()))
        actions = tuple(str(value) for value in tuple(record.get("legal_actions", ()) or ()))
        raw_target = record.get("visit_target", {})
        if not isinstance(raw_target, Mapping):
            raise ValueError("visit_target must be a mapping")
        target = _normalise({str(key): _finite(value) for key, value in raw_target.items()})
        return cls(str(record.get("game_id", "")), int(record.get("turn", 0)), int(record.get("actor", 0)),
                   features, actions, target, _finite(record.get("value_target"), float("nan")),
                   str(record.get("return_kind", "")))


class PolicyValueModel:
    """Compact linear legal-action policy head plus separate tanh value head."""

    def __init__(self, dimension: int = 64, policy_weights: Optional[Mapping[str, Sequence[float]]] = None,
                 value_weights: Optional[Sequence[float]] = None, checkpoint_id: str = "untrained") -> None:
        self.dimension = max(8, int(dimension))
        self.policy_weights = {
            str(key): self._vector(value) for key, value in (policy_weights or {}).items()
        }
        self.value_weights = self._vector(value_weights or ())
        self.checkpoint_id = str(checkpoint_id)

    def _vector(self, values: Sequence[float]) -> List[float]:
        result = [_finite(value) for value in tuple(values)[:self.dimension]]
        return result + [0.0] * (self.dimension - len(result))

    @staticmethod
    def _dot(left: Sequence[float], right: Sequence[float]) -> float:
        return sum(float(a) * float(b) for a, b in zip(left, right))

    def _features(self, state: Any, actor: int) -> Tuple[float, ...]:
        return observable_features(state, actor, self.dimension)

    def policy_prior(self, state: Any, actor: int, actions: Sequence[Any]) -> Mapping[str, float]:
        features = self._features(state, actor)
        keys = [action_key(action, actor) for action in actions]
        logits = {key: self._dot(self.policy_weights.get(key, [0.0] * self.dimension), features) for key in keys}
        return _softmax(logits)

    def value(self, state: Any, actor: int) -> float:
        return math.tanh(self._dot(self.value_weights, self._features(state, actor)))

    def to_checkpoint(self) -> Mapping[str, Any]:
        payload = {
            "schema": CHECKPOINT_VERSION, "dimension": self.dimension,
            "policy_weights": self.policy_weights, "value_weights": self.value_weights,
        }
        wire = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
        payload["checkpoint_id"] = hashlib.sha256(wire).hexdigest()
        return payload

    @classmethod
    def from_checkpoint(cls, payload: Mapping[str, Any]) -> "PolicyValueModel":
        if payload.get("schema") != CHECKPOINT_VERSION:
            raise ValueError("unsupported policy/value checkpoint")
        dimension = int(payload.get("dimension", 0))
        weights = payload.get("policy_weights", {})
        value = payload.get("value_weights", ())
        if not isinstance(weights, Mapping) or not isinstance(value, Sequence):
            raise ValueError("malformed policy/value checkpoint")
        model = cls(dimension, weights, value, str(payload.get("checkpoint_id", "loaded")))
        expected = model.to_checkpoint()["checkpoint_id"]
        declared = str(payload.get("checkpoint_id", ""))
        if declared and declared != expected:
            raise ValueError("checkpoint digest mismatch")
        model.checkpoint_id = expected
        return model

    def save(self, path: str) -> str:
        payload = self.to_checkpoint()
        directory = os.path.dirname(os.path.abspath(path))
        if not os.path.isdir(directory):
            os.makedirs(directory)
        handle, temporary = tempfile.mkstemp(prefix=".terminal-sm-mcts-rl-", suffix=".json", dir=directory)
        try:
            with os.fdopen(handle, "w") as stream:
                json.dump(payload, stream, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        except Exception:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise
        self.checkpoint_id = str(payload["checkpoint_id"])
        return self.checkpoint_id

    @classmethod
    def load(cls, path: str) -> "PolicyValueModel":
        with open(path, "r") as stream:
            payload = json.load(stream)
        if not isinstance(payload, Mapping):
            raise ValueError("checkpoint must be a JSON mapping")
        return cls.from_checkpoint(payload)


@dataclass
class TrainMetrics:
    examples: int = 0
    policy_cross_entropy: float = 0.0
    value_mse: float = 0.0


class SearchTrainer:
    """Online SGD for the policy visits and return/value targets."""

    def __init__(self, model: PolicyValueModel, policy_lr: float = 0.05, value_lr: float = 0.02) -> None:
        self.model = model
        self.policy_lr = max(0.0, _finite(policy_lr, 0.05))
        self.value_lr = max(0.0, _finite(value_lr, 0.02))

    def update(self, example: TrainingExample) -> TrainMetrics:
        features = self.model._vector(example.features)
        target = _normalise({key: example.visit_target.get(key, 0.0) for key in example.legal_actions})
        logits = {key: self.model._dot(self.model.policy_weights.get(key, [0.0] * self.model.dimension), features)
                  for key in example.legal_actions}
        predicted = _softmax(logits)
        policy_loss = 0.0
        for key in example.legal_actions:
            desired = target.get(key, 0.0)
            probability = max(1.0e-12, predicted.get(key, 0.0))
            policy_loss -= desired * math.log(probability)
            weights = self.model.policy_weights.setdefault(key, [0.0] * self.model.dimension)
            gradient = desired - probability
            for index, feature in enumerate(features):
                weights[index] += self.policy_lr * gradient * feature
        raw_value = self.model._dot(self.model.value_weights, features)
        predicted_value = math.tanh(raw_value)
        target_value = max(-1.0, min(1.0, _finite(example.value_target)))
        error = target_value - predicted_value
        for index, feature in enumerate(features):
            self.model.value_weights[index] += self.value_lr * error * (1.0 - predicted_value * predicted_value) * feature
        return TrainMetrics(1, policy_loss, error * error)

    def fit(self, examples: Iterable[TrainingExample], epochs: int = 1) -> TrainMetrics:
        rows = tuple(examples)
        aggregate = TrainMetrics()
        for _epoch in range(max(1, int(epochs))):
            for example in rows:
                metric = self.update(example)
                aggregate.examples += 1
                aggregate.policy_cross_entropy += metric.policy_cross_entropy
                aggregate.value_mse += metric.value_mse
        if aggregate.examples:
            aggregate.policy_cross_entropy /= aggregate.examples
            aggregate.value_mse /= aggregate.examples
        # The derived digest becomes part of exact-tree context, so a changed
        # checkpoint cannot accidentally reuse pre-training node statistics.
        self.model.checkpoint_id = str(self.model.to_checkpoint()["checkpoint_id"])
        return aggregate


def load_jsonl(path: str) -> Tuple[TrainingExample, ...]:
    rows = []
    with open(path, "r") as stream:
        for line_number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
                if not isinstance(record, Mapping):
                    raise ValueError("record is not a mapping")
                rows.append(TrainingExample.from_record(record))
            except (TypeError, ValueError, json.JSONDecodeError) as exc:
                raise ValueError("invalid self-play row %d: %s" % (line_number, exc)) from exc
    return tuple(rows)
