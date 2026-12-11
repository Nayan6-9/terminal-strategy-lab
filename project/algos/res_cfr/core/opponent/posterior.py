"""Evidence-only opponent posterior for the clean family.

The posterior intentionally has no opponent identity, replay name, or private-state input.  A
caller supplies observations that were already visible at the end of a turn.  The four
observable parts are kept as one behavior signature so the posterior can be used as a belief
over complete reply patterns without inventing game-specific buckets here.

``PosteriorSnapshot.confidence`` is a diagnostic for this categorical posterior.  Live DBR does
not use it: DBR consumes the existing bounded wave-count/lane-consistency/latch adapter in
``dbr.py`` so changes in spend or structure labels cannot invert the explicit trust gate.

All ordering is canonical and all arithmetic is stdlib-only.  The posterior mean is the usual
Dirichlet-shrunk estimate ``(alpha + weighted counts) / sum(alpha + weighted counts)``.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from collections.abc import Mapping, Sequence
from typing import Any, TypeAlias


FrozenValue: TypeAlias = Any
BehaviorKey: TypeAlias = tuple[tuple[str, FrozenValue], ...]


def _sort_key(value: Any) -> str:
    """Return a stable ordering key for values produced by :func:`freeze_value`."""

    return repr(value)


def freeze_value(value: Any) -> FrozenValue:
    """Canonicalize JSON-like evidence without depending on hash randomization.

    Evidence is deliberately limited to scalar values, mappings, sequences, and sets.  Falling
    back to ``repr`` would make object addresses or identity telemetry part of a posterior key,
    so unsupported objects are rejected instead.
    """

    if value is None:
        return ("none",)
    if isinstance(value, bool):
        return ("bool", value)
    if isinstance(value, int) and not isinstance(value, bool):
        return ("int", value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("evidence values must be finite")
        return ("float", format(value, ".17g"))
    if isinstance(value, str):
        return ("str", value)
    if isinstance(value, Mapping):
        entries = [(freeze_value(key), freeze_value(item)) for key, item in value.items()]
        entries.sort(key=lambda pair: _sort_key(pair[0]))
        return ("map", tuple(entries))
    if isinstance(value, (tuple, list)):
        return ("seq", tuple(freeze_value(item) for item in value))
    if isinstance(value, (set, frozenset)):
        items = sorted((freeze_value(item) for item in value), key=_sort_key)
        return ("set", tuple(items))
    raise TypeError(f"unsupported evidence value type: {type(value).__name__}")


@dataclass(frozen=True, slots=True)
class ObservableEvidence:
    """One already-observable wave, lane, spend, and structure observation.

    ``weight`` is an evidence reliability/count weight supplied by the caller.  It is not a
    game statistic; zero-weight events are ignored and negative/non-finite weights are rejected.
    """

    wave: Any
    lane: Any
    spend: Any
    structure: Any
    weight: float = 1.0

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "ObservableEvidence":
        """Coerce a public event mapping while rejecting identity/private fields."""

        required = {"wave", "lane", "spend", "structure"}
        allowed = required | {"weight"}
        if set(value) - allowed or not required.issubset(value):
            raise ValueError("evidence mappings may contain only wave/lane/spend/structure/weight")
        return cls(
            wave=value["wave"],
            lane=value["lane"],
            spend=value["spend"],
            structure=value["structure"],
            weight=value.get("weight", 1.0),
        )

    def __post_init__(self) -> None:
        weight = float(self.weight)
        if not math.isfinite(weight) or weight < 0.0:
            raise ValueError("evidence weight must be finite and non-negative")
        object.__setattr__(self, "weight", weight)

    @property
    def key(self) -> BehaviorKey:
        """Canonical behavior signature; no player/opponent identity is included."""

        return (
            ("lane", freeze_value(self.lane)),
            ("spend", freeze_value(self.spend)),
            ("structure", freeze_value(self.structure)),
            ("wave", freeze_value(self.wave)),
        )


@dataclass(frozen=True, slots=True)
class PosteriorSnapshot:
    """Immutable posterior state returned to search/gating code."""

    probabilities: tuple[tuple[BehaviorKey, float], ...]
    alphas: tuple[tuple[BehaviorKey, float], ...]
    counts: tuple[tuple[BehaviorKey, float], ...]
    evidence_count: int
    evidence_mass: float
    effective_sample_size: float
    entropy: float
    normalized_entropy: float
    confidence: float
    prior_mass: float

    def probability(self, key: BehaviorKey) -> float:
        """Look up a probability without exposing mutable internal state."""

        for item_key, value in self.probabilities:
            if item_key == key:
                return value
        return 0.0

    @property
    def keys(self) -> tuple[BehaviorKey, ...]:
        return tuple(key for key, _ in self.probabilities)


def _ordered_items(values: Mapping[BehaviorKey, float]) -> tuple[tuple[BehaviorKey, float], ...]:
    return tuple(sorted(values.items(), key=lambda item: _sort_key(item[0])))


class DirichletOpponentPosterior:
    """Deterministic Dirichlet-shrunk posterior over observable behavior signatures.

    ``prior`` maps known signatures to positive pseudo-counts.  New signatures receive
    ``unknown_alpha``.  This avoids any dependency on an offline opponent database while still
    allowing a database adapter to pass its own observable prior later.
    """

    def __init__(
        self,
        prior: Mapping[Any, float] | None = None,
        *,
        unknown_alpha: float = 1.0,
    ) -> None:
        unknown_alpha = float(unknown_alpha)
        if not math.isfinite(unknown_alpha) or unknown_alpha <= 0.0:
            raise ValueError("unknown_alpha must be finite and positive")
        self._unknown_alpha = unknown_alpha
        self._alpha: dict[BehaviorKey, float] = {}
        self._counts: dict[BehaviorKey, float] = {}
        self._initial_prior_mass = 0.0
        self._evidence_count = 0
        self._evidence_mass = 0.0
        self._weight_square_sum = 0.0
        for raw_key, raw_alpha in (prior or {}).items():
            key = self._coerce_key(raw_key)
            alpha = float(raw_alpha)
            if not math.isfinite(alpha) or alpha <= 0.0:
                raise ValueError("prior alpha values must be finite and positive")
            if key in self._alpha:
                raise ValueError("prior contains duplicate canonical keys")
            self._alpha[key] = alpha
            self._counts[key] = 0.0
            self._initial_prior_mass += alpha

    @classmethod
    def from_history(
        cls,
        history: Sequence[ObservableEvidence | Mapping[str, Any]] = (),
        prior: Mapping[Any, float] | None = None,
        *,
        unknown_alpha: float = 1.0,
    ) -> "DirichletOpponentPosterior":
        posterior = cls(prior, unknown_alpha=unknown_alpha)
        posterior.observe_many(history)
        return posterior

    @staticmethod
    def _coerce_key(raw_key: Any) -> BehaviorKey:
        if isinstance(raw_key, ObservableEvidence):
            return raw_key.key
        if isinstance(raw_key, Mapping):
            allowed = {"wave", "lane", "spend", "structure"}
            if set(raw_key) != allowed:
                raise ValueError("behavior mappings must contain wave/lane/spend/structure")
            return ObservableEvidence(
                wave=raw_key["wave"],
                lane=raw_key["lane"],
                spend=raw_key["spend"],
                structure=raw_key["structure"],
            ).key
        if isinstance(raw_key, tuple) and len(raw_key) == 4:
            labels = {"wave", "lane", "spend", "structure"}
            if all(
                isinstance(item, tuple)
                and len(item) == 2
                and item[0] in labels
                and isinstance(item[1], tuple)
                and item[1]
                and item[1][0] in {"none", "bool", "int", "float", "str", "map", "seq", "set"}
                for item in raw_key
            ) and {item[0] for item in raw_key} == labels:
                # ``ObservableEvidence.key`` is already frozen.  Preserve it verbatim so a
                # database adapter can use snapshot keys as its prior without double-freezing.
                return tuple(sorted(raw_key, key=lambda item: item[0]))
        if isinstance(raw_key, (tuple, list)) and len(raw_key) == 4:
            # Accept the canonical four-field form as a convenience for adapters, while still
            # freezing each field so mutable lists/dicts cannot leak into the key.
            return ObservableEvidence(
                wave=raw_key[0],
                lane=raw_key[1],
                spend=raw_key[2],
                structure=raw_key[3],
            ).key
        raise TypeError("prior keys must be ObservableEvidence, a four-field sequence, or mapping")

    def observe(self, evidence: ObservableEvidence | Mapping[str, Any]) -> None:
        """Consume one visible observation in O(1) mutable state."""

        if isinstance(evidence, Mapping):
            evidence = ObservableEvidence.from_mapping(evidence)
        if not isinstance(evidence, ObservableEvidence):
            raise TypeError("observe expects ObservableEvidence or a public evidence mapping")
        weight = evidence.weight
        if weight == 0.0:
            return
        self._evidence_count += 1
        key = evidence.key
        if key not in self._alpha:
            self._alpha[key] = self._unknown_alpha
            self._counts[key] = 0.0
            self._initial_prior_mass += self._unknown_alpha
        self._counts[key] += weight
        self._alpha[key] += weight
        self._evidence_mass += weight
        self._weight_square_sum += weight * weight

    def observe_many(self, history: Sequence[ObservableEvidence | Mapping[str, Any]]) -> None:
        for evidence in history:
            self.observe(evidence)

    update = observe

    def snapshot(self) -> PosteriorSnapshot:
        ordered_alpha = _ordered_items(self._alpha)
        total_alpha = sum(alpha for _, alpha in ordered_alpha)
        if total_alpha <= 0.0:
            probabilities: tuple[tuple[BehaviorKey, float], ...] = ()
        else:
            probabilities = tuple((key, alpha / total_alpha) for key, alpha in ordered_alpha)

        if self._weight_square_sum > 0.0:
            effective_sample_size = (self._evidence_mass * self._evidence_mass) / self._weight_square_sum
        else:
            effective_sample_size = 0.0

        entropy = 0.0
        for _, probability in probabilities:
            if probability > 0.0:
                entropy -= probability * math.log(probability)
        category_count = len(probabilities)
        normalized_entropy = entropy / math.log(category_count) if category_count > 1 else 0.0
        normalized_entropy = min(1.0, max(0.0, normalized_entropy))
        concentration = 1.0 - normalized_entropy
        evidence_confidence = (
            effective_sample_size / (effective_sample_size + self._initial_prior_mass)
            if effective_sample_size > 0.0
            else 0.0
        )
        confidence = min(1.0, max(0.0, evidence_confidence * concentration))

        return PosteriorSnapshot(
            probabilities=probabilities,
            alphas=ordered_alpha,
            counts=_ordered_items(self._counts),
            evidence_count=self._evidence_count,
            evidence_mass=self._evidence_mass,
            effective_sample_size=effective_sample_size,
            entropy=entropy,
            normalized_entropy=normalized_entropy,
            confidence=confidence,
            prior_mass=self._initial_prior_mass,
        )


OpponentPosterior = DirichletOpponentPosterior
DirichletPosterior = DirichletOpponentPosterior
ObservableEvent = ObservableEvidence


def posterior_from_history(
    history: Sequence[ObservableEvidence | Mapping[str, Any]] = (),
    prior: Mapping[Any, float] | None = None,
    *,
    unknown_alpha: float = 1.0,
) -> PosteriorSnapshot:
    """Build an immutable posterior snapshot directly from public history."""

    return DirichletOpponentPosterior.from_history(
        history,
        prior,
        unknown_alpha=unknown_alpha,
    ).snapshot()


__all__ = [
    "BehaviorKey",
    "DirichletPosterior",
    "DirichletOpponentPosterior",
    "FrozenValue",
    "ObservableEvidence",
    "ObservableEvent",
    "OpponentPosterior",
    "PosteriorSnapshot",
    "freeze_value",
    "posterior_from_history",
]
