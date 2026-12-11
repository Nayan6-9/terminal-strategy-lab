"""Compact, validated average-policy artifact and public-state lookup."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import math
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from .actions import ActionChoice, CompleteActionGenerator
from .types import ActionId, InfoSetKey, finite
from .util import config_fingerprint


SCHEMA = "res-mccfr-average-policy-v2"


def _state_bytes(state: Any) -> bytes:
    method = getattr(state, "canonical_bytes", None)
    if not callable(method):
        raise TypeError("policy state needs canonical_bytes")
    return bytes(method())


def state_hash(state: Any) -> str:
    return hashlib.sha256(_state_bytes(state)).hexdigest()


def _history_payload(event: Any) -> Any:
    method = getattr(event, "payload_dict", None)
    if callable(method):
        try:
            return method()
        except Exception:
            return None
    if isinstance(event, Mapping):
        return event.get("payload", event)
    return getattr(event, "payload", None)


def _number(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return result if math.isfinite(result) else default


def public_features(state: Any, player: int = 1, board_size: int = 28) -> tuple[float, ...]:
    """Small actor-relative vector used only for bounded nearest lookup."""

    player = 2 if int(player) == 2 else 1
    enemy = 1 if player == 2 else 2
    own = state.player(player)
    other = state.player(enemy)
    vector: list[float] = [
        float(int(getattr(state, "turn", 0)) // 2),
        round(_number(own.hp), 1), round(_number(other.hp), 1),
        round(_number(own.sp), 1), round(_number(other.sp), 1),
        round(_number(own.mp), 1), round(_number(other.mp), 1),
    ]
    counts = {(owner, unit, upgraded, pending): 0 for owner in (0, 1)
              for unit in (0, 1, 2) for upgraded in (0, 1) for pending in (0, 1)}
    corner = {(owner, side): 0 for owner in (0, 1) for side in (0, 1)}
    for structure in tuple(getattr(state, "structures", ())):
        owner = 0 if int(structure.player) == player else 1
        unit = int(structure.unit_type)
        if unit not in (0, 1, 2):
            continue
        upgraded = int(bool(structure.upgraded))
        pending = int(getattr(structure, "removal_turn", None) is not None)
        counts[(owner, unit, upgraded, pending)] += 1
        x = int(structure.xy[0])
        if player == 2:
            x = board_size - 1 - x
        if unit == 2 and (x <= 6 or x >= board_size - 7):
            corner[(owner, 0 if x < board_size // 2 else 1)] += 1
    for key in sorted(counts):
        vector.append(float(counts[key]))
    for key in sorted(corner):
        vector.append(float(corner[key]))

    # Exact public breach lane/type evidence survives in these six tail bins;
    # the next six distinguish each actor's observed PI/EI/SI wave counts.
    breach = {(side, unit): 0 for side in (0, 1) for unit in (3, 4, 5)}
    waves = {(owner, unit): 0 for owner in (0, 1) for unit in (3, 4, 5)}
    for event in tuple(getattr(state, "history", ())) [-8:]:
        kind = str(getattr(event, "kind", event.get("kind", "") if isinstance(event, Mapping) else "")).lower()
        event_player = getattr(event, "player", event.get("player") if isinstance(event, Mapping) else None)
        payload = _history_payload(event)
        if "mobile_wave" in kind and isinstance(payload, Mapping):
            try:
                owner = 0 if int(event_player) == player else 1
            except (TypeError, ValueError):
                owner = 1
            counts = payload.get("counts", {})
            if isinstance(counts, Mapping):
                for unit, name in ((3, "PI"), (4, "EI"), (5, "SI")):
                    waves[(owner, unit)] += max(0, int(_number(counts.get(name, 0))))
            continue
        if "joint_action_resolved" in kind and isinstance(payload, Mapping):
            accepted = payload.get("accepted", ())
            if isinstance(accepted, (tuple, list)):
                for operation in accepted:
                    if not isinstance(operation, Mapping) or operation.get("stream") != "mobile":
                        continue
                    try:
                        action_player, unit = int(operation.get("player")), int(operation.get("type"))
                        count = max(0, int(operation.get("count", 0)))
                    except (TypeError, ValueError):
                        continue
                    if unit in (3, 4, 5) and action_player in (1, 2):
                        waves[(0 if action_player == player else 1, unit)] += count
        if "breach" not in kind:
            continue
        try:
            if int(event_player) == player:
                continue
        except (TypeError, ValueError):
            pass
        if isinstance(payload, Mapping):
            xy = payload.get("xy", payload.get("location"))
            unit = payload.get("unit_type", payload.get("unit", 3))
            count = payload.get("count", 1)
        else:
            xy, unit, count = None, 3, 1
        try:
            x = int(xy[0])
            if player == 2:
                x = board_size - 1 - x
            unit = int(unit)
            count = max(1, int(count))
        except (TypeError, ValueError, IndexError):
            continue
        if unit in (3, 4, 5):
            breach[(0 if x < board_size // 2 else 1, unit)] += count
    for key in sorted(breach):
        vector.append(float(breach[key]))
    for key in sorted(waves):
        vector.append(float(waves[key]))
    return tuple(vector)


def feature_distance(left: Sequence[float], right: Sequence[float]) -> float:
    if len(left) != len(right):
        return math.inf
    # Resource/HP differences are scaled; discrete board/history mismatches cost one.
    result = 0.0
    for index, (a, b) in enumerate(zip(left, right)):
        scale = 2.0 if index == 0 else (5.0 if index < 7 else 1.0)
        result += abs(finite(a) - finite(b)) / scale
    return float(result)


@dataclass(frozen=True)
class PolicyAction:
    token: str
    action_id: str
    probability: float

    def __post_init__(self) -> None:
        probability = finite(self.probability, "policy probability")
        if probability < 0.0:
            raise ValueError("negative policy probability")
        if len(self.action_id) != 64:
            raise ValueError("policy action id must be a SHA-256 hex digest")
        bytes.fromhex(self.action_id)
        object.__setattr__(self, "probability", probability)


@dataclass(frozen=True)
class PolicyEntry:
    state_hash: str
    player: int
    features: tuple[float, ...]
    actions: tuple[PolicyAction, ...]
    average_weight: float
    average_visits: int
    source: str = ""

    def __post_init__(self) -> None:
        if len(self.state_hash) != 64:
            raise ValueError("state hash must be SHA-256 hex")
        bytes.fromhex(self.state_hash)
        if self.player not in (1, 2):
            raise ValueError("policy entry player must be 1 or 2")
        if not self.actions:
            raise ValueError("policy entry has empty support")
        total = sum(item.probability for item in self.actions)
        if not math.isfinite(total) or total <= 0.0:
            raise ValueError("policy entry has no positive probability")
        normalized = tuple(PolicyAction(item.token, item.action_id, item.probability / total)
                           for item in sorted(self.actions, key=lambda value: (value.token, value.action_id)))
        average_weight = finite(self.average_weight, "average accumulation weight")
        if average_weight <= 0.0:
            raise ValueError("policy entry has no positive average accumulation weight")
        average_visits = int(self.average_visits)
        if average_visits <= 0:
            raise ValueError("policy entry has no positive average accumulation visits")
        object.__setattr__(self, "features", tuple(finite(value, "feature") for value in self.features))
        object.__setattr__(self, "actions", normalized)
        object.__setattr__(self, "average_weight", average_weight)
        object.__setattr__(self, "average_visits", average_visits)


@dataclass(frozen=True)
class Lookup:
    entry: PolicyEntry
    exact: bool
    distance: float


@dataclass
class AveragePolicyArtifact:
    config_hash: str
    abstraction_hash: str
    horizon: int = 3
    entries: list[PolicyEntry] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    schema: str = SCHEMA

    def __post_init__(self) -> None:
        if self.schema != SCHEMA:
            raise ValueError("unsupported policy artifact schema")
        if len(self.config_hash) != 64 or len(self.abstraction_hash) != 64:
            raise ValueError("artifact fingerprints must be SHA-256 hex")
        bytes.fromhex(self.config_hash)
        bytes.fromhex(self.abstraction_hash)
        if int(self.horizon) < 3:
            raise ValueError("artifact horizon must contain at least three public transitions")
        self.horizon = int(self.horizon)
        self.entries = sorted(list(self.entries), key=lambda item: (item.player, item.state_hash, item.source))

    def validate_runtime(self, cfg: Any, generator: CompleteActionGenerator) -> None:
        if config_fingerprint(cfg) != self.config_hash:
            raise ValueError("runtime config fingerprint differs from solved artifact")
        if generator.spec.digest() != self.abstraction_hash:
            raise ValueError("runtime action abstraction differs from solved artifact")

    def lookup(self, state: Any, player: int = 1, *, max_distance: float = 10.0) -> Lookup | None:
        digest = state_hash(state)
        candidates = [entry for entry in self.entries if entry.player == int(player)]
        exact = [entry for entry in candidates if entry.state_hash == digest]
        if exact:
            return Lookup(exact[-1], True, 0.0)
        query = public_features(state, player)
        ranked = sorted(
            ((feature_distance(query, entry.features), entry) for entry in candidates),
            key=lambda item: (
                item[0], -item[1].average_weight, -item[1].average_visits, item[1].state_hash,
            ),
        )
        if not ranked or not math.isfinite(ranked[0][0]) or ranked[0][0] > finite(max_distance):
            return None
        return Lookup(ranked[0][1], False, ranked[0][0])

    def add_entry(self, entry: PolicyEntry) -> None:
        previous = next((item for item in self.entries
                         if item.state_hash == entry.state_hash and item.player == entry.player), None)
        if previous is None:
            self.entries.append(entry)
            self.entries.sort(key=lambda item: (item.player, item.state_hash, item.source))
            return
        total_weight = previous.average_weight + entry.average_weight
        probabilities: dict[tuple[str, str], float] = {}
        for item, weight in (
            (previous, previous.average_weight),
            (entry, entry.average_weight),
        ):
            for action in item.actions:
                key = (action.token, action.action_id)
                probabilities[key] = probabilities.get(key, 0.0) + weight * action.probability
        combined = PolicyEntry(
            state_hash=entry.state_hash,
            player=entry.player,
            features=entry.features,
            actions=tuple(PolicyAction(token, action_id, probability / total_weight)
                          for (token, action_id), probability in probabilities.items()),
            average_weight=total_weight,
            average_visits=previous.average_visits + entry.average_visits,
            source="+".join(filter(None, (previous.source, entry.source))),
        )
        self.entries.remove(previous)
        self.entries.append(combined)
        self.entries.sort(key=lambda item: (item.player, item.state_hash, item.source))

    def add_game_result(self, game: Any, result: Any, *, players: Iterable[int] = (1,), source: str = "") -> int:
        if not bool(getattr(result, "complete", False)):
            raise ValueError("partial MCCFR result cannot be published")
        added = 0
        for player in tuple(int(value) for value in players):
            for node in sorted(game._nodes.values(), key=lambda item: item.node_id):
                key: InfoSetKey = game.infoset_key(node.node_id, player)
                policy: Mapping[ActionId, float] | None = result.average_strategy.get(key)
                weight = finite(getattr(result, "average_weights", {}).get(key, 0.0),
                                "average accumulation weight")
                visits = int(getattr(result, "average_visits", {}).get(key, 0))
                if not policy or weight <= 0.0 or visits <= 0:
                    continue
                choices = tuple(game.actions(node.node_id, player))
                by_id = {choice.action_id: choice for choice in choices}
                actions = []
                for action_id, probability in sorted(policy.items()):
                    choice = by_id.get(action_id)
                    if choice is None or probability <= 0.0:
                        continue
                    actions.append(PolicyAction(choice.token, action_id.hex(), float(probability)))
                if not actions:
                    continue
                self.add_entry(PolicyEntry(
                    state_hash=state_hash(node.state),
                    player=player,
                    features=public_features(node.state, player),
                    actions=tuple(actions),
                    average_weight=weight,
                    average_visits=visits,
                    source=source,
                ))
                added += 1
        return added

    def as_dict(self) -> Mapping[str, Any]:
        return {
            "schema": self.schema,
            "config_hash": self.config_hash,
            "abstraction_hash": self.abstraction_hash,
            "horizon": self.horizon,
            "metadata": self.metadata,
            "entries": [{
                "state_hash": entry.state_hash,
                "player": entry.player,
                "features": list(entry.features),
                "average_weight": entry.average_weight,
                "average_visits": entry.average_visits,
                "source": entry.source,
                "actions": [{
                    "token": action.token,
                    "action_id": action.action_id,
                    "probability": action.probability,
                } for action in entry.actions],
            } for entry in self.entries],
        }

    def save(self, path: str | Path) -> None:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        encoded = json.dumps(self.as_dict(), sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
        temporary = target.with_suffix(target.suffix + ".tmp")
        temporary.write_text(encoded + "\n", encoding="utf-8")
        temporary.replace(target)

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "AveragePolicyArtifact":
        entries = []
        for raw in value.get("entries", ()):
            entries.append(PolicyEntry(
                state_hash=str(raw["state_hash"]),
                player=int(raw["player"]),
                features=tuple(float(item) for item in raw["features"]),
                actions=tuple(PolicyAction(
                    str(action["token"]), str(action["action_id"]), float(action["probability"]),
                ) for action in raw["actions"]),
                average_weight=float(raw.get("average_weight", 0.0)),
                average_visits=int(raw.get("average_visits", 0)),
                source=str(raw.get("source", "")),
            ))
        return cls(
            schema=str(value.get("schema", "")),
            config_hash=str(value.get("config_hash", "")),
            abstraction_hash=str(value.get("abstraction_hash", "")),
            horizon=int(value.get("horizon", 0)),
            metadata=dict(value.get("metadata", {})),
            entries=entries,
        )

    @classmethod
    def load(cls, path: str | Path) -> "AveragePolicyArtifact":
        value = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(value, Mapping):
            raise ValueError("policy artifact root must be an object")
        return cls.from_dict(value)


__all__ = [
    "AveragePolicyArtifact", "Lookup", "PolicyAction", "PolicyEntry", "SCHEMA",
    "feature_distance", "public_features", "state_hash",
]
