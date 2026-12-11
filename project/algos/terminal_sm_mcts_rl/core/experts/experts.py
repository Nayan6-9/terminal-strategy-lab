"""Proposal-only mixture-of-experts boundary for the clean family.

The six experts in this module describe *proposal sources*.  They do not score, compare, or
commit actions.  A later owner supplies either a real ``FullAction`` materializer or keeps the
immutable ``CandidateSeed`` objects for candidate generation.

No geometry, unit cost, threshold, or identity field is embedded here.  The only input is a
public state plus caller-provided observable features and an explicit seed.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import math
from collections.abc import Callable, Iterable, Mapping
from typing import Any, Protocol, TypeAlias

try:  # Namespace-package import in production; direct-file fallback keeps local tests standalone.
    from ..opponent.posterior import freeze_value
except ImportError:  # pragma: no cover - only used by direct pytest collection
    from posterior import freeze_value


class FullAction(Protocol):
    """Structural type for the stable contract's complete action object."""

    def canonical_bytes(self) -> bytes:
        """Return the action's pure canonical byte representation."""


FullActionLike: TypeAlias = FullAction
_FORBIDDEN_FEATURE_KEYS = frozenset(
    {"opponent_id", "player_id", "identity", "replay_name", "opponent_name"}
)


@dataclass(frozen=True, slots=True)
class CandidateSeed:
    """An immutable request for a later candidate materializer.

    A seed is deliberately not executable and has no utility, rank, or selected-action field.
    ``features`` contains only the public, caller-supplied feature snapshot.
    """

    expert: str
    ordinal: int
    seed: int
    features: tuple[tuple[str, Any], ...]


ProposalItem: TypeAlias = CandidateSeed | FullActionLike


@dataclass(frozen=True, slots=True)
class ProposalContext:
    """Inputs available to every proposal expert.

    ``materialize`` is an integration seam.  If absent, experts return candidate seeds.  If
    supplied, it may return a real contract ``FullAction`` or a ``CandidateSeed``; the expert
    still never chooses among returned items.
    """

    state: Any
    observable_features: Mapping[str, Any]
    slots: int = 1
    seed: int = 0
    state_digest: bytes | str = b""
    materialize: Callable[[str, int, Any, Mapping[str, Any], int], ProposalItem] | None = None

    def __post_init__(self) -> None:
        slots = int(self.slots)
        if slots < 0:
            raise ValueError("proposal slots must be non-negative")
        if int(self.seed) != self.seed:
            raise ValueError("proposal seed must be integral")
        if not isinstance(self.state_digest, (bytes, str)):
            raise TypeError("state_digest must be bytes or str")
        object.__setattr__(self, "slots", slots)
        object.__setattr__(self, "seed", int(self.seed))


@dataclass(frozen=True, slots=True)
class ExpertProposal:
    """A proposal batch, with no score or final-action semantics."""

    expert: str
    items: tuple[ProposalItem, ...]

    def __post_init__(self) -> None:
        if not self.expert:
            raise ValueError("proposal expert name cannot be empty")


class ProposalExpert(Protocol):
    name: str

    def propose(self, context: ProposalContext) -> ExpertProposal:
        """Return candidate seeds or complete actions, never a selected action."""


def _stable_seed(seed: int, expert: str, ordinal: int, state_digest: bytes | str) -> int:
    digest = state_digest if isinstance(state_digest, bytes) else state_digest.encode("utf-8")
    token = b"proposal-v1\0" + digest + f"\0{int(seed)}\0{expert}\0{int(ordinal)}".encode("utf-8")
    return int.from_bytes(hashlib.sha256(token).digest()[:8], "big", signed=False)


def _canonical_features(features: Mapping[str, Any]) -> tuple[tuple[str, Any], ...]:
    if not isinstance(features, Mapping):
        raise TypeError("observable_features must be a mapping")
    # Keys are feature labels, not identities.  Restrict them to strings so ordering is stable
    # and a caller cannot smuggle an object repr into the seed.
    frozen = []
    for key, value in features.items():
        if not isinstance(key, str):
            raise TypeError("observable feature keys must be strings")
        if key.lower() in _FORBIDDEN_FEATURE_KEYS:
            raise ValueError("identity telemetry is not an observable proposal feature")
        frozen.append((key, freeze_value(value)))
    frozen.sort(key=lambda item: item[0])
    return tuple(frozen)


class _BaseProposalExpert:
    name = ""

    def propose(self, context: ProposalContext) -> ExpertProposal:
        feature_snapshot = _canonical_features(context.observable_features)
        items: list[ProposalItem] = []
        for ordinal in range(context.slots):
            derived = _stable_seed(context.seed, self.name, ordinal, context.state_digest)
            if context.materialize is None:
                item: ProposalItem = CandidateSeed(
                    expert=self.name,
                    ordinal=ordinal,
                    seed=derived,
                    features=feature_snapshot,
                )
            else:
                item = context.materialize(
                    self.name,
                    ordinal,
                    context.state,
                    context.observable_features,
                    derived,
                )
                if not isinstance(item, CandidateSeed) and not callable(getattr(item, "canonical_bytes", None)):
                    raise TypeError("materialize must return CandidateSeed or a FullAction")
            items.append(item)
        return ExpertProposal(self.name, tuple(items))


class GeneralistExpert(_BaseProposalExpert):
    name = "generalist"


class SiegeExpert(_BaseProposalExpert):
    name = "siege"


class ScoutRushExpert(_BaseProposalExpert):
    name = "scout_rush"


class MazeExpert(_BaseProposalExpert):
    name = "maze"


class AdaptiveGapExpert(_BaseProposalExpert):
    name = "adaptive_gap"


class ReactiveExpert(_BaseProposalExpert):
    name = "reactive"


EXPERT_NAMES: tuple[str, ...] = (
    "generalist",
    "siege",
    "scout_rush",
    "maze",
    "adaptive_gap",
    "reactive",
)


def six_proposal_experts() -> tuple[ProposalExpert, ...]:
    """Build the fixed six-member registry in canonical order."""

    return (
        GeneralistExpert(),
        SiegeExpert(),
        ScoutRushExpert(),
        MazeExpert(),
        AdaptiveGapExpert(),
        ReactiveExpert(),
    )


def propose_all(
    context: ProposalContext,
    experts: Iterable[ProposalExpert] | None = None,
) -> tuple[ExpertProposal, ...]:
    """Collect proposals in caller-supplied/canonical expert order without selecting one."""

    registry = tuple(experts) if experts is not None else six_proposal_experts()
    return tuple(expert.propose(context) for expert in registry)


@dataclass(frozen=True, slots=True)
class ProposalSlot:
    """An allocation reservation; it intentionally contains no action or score."""

    expert: str
    ordinal: int


@dataclass(frozen=True, slots=True)
class SlotAllocation:
    """Deterministic expert quota output for a proposal producer."""

    slots: tuple[ProposalSlot, ...]
    generalist_slots: int
    specialist_slots: int
    generalist_floor: float

    @property
    def owners(self) -> tuple[str, ...]:
        return tuple(slot.expert for slot in self.slots)


def allocate_slots(
    total_slots: int,
    experts: Iterable[str] | None = None,
    *,
    generalist_name: str = "generalist",
    generalist_floor: float = 0.5,
) -> SlotAllocation:
    """Reserve proposal slots with a hard generalist floor.

    The function allocates *owners*, not candidate actions.  Specialist slots are apportioned by
    canonical round-robin order, which makes allocation independent of dictionary/set order and
    gives every available specialist a chance without introducing a hidden selector.
    """

    total_slots = int(total_slots)
    if total_slots < 0:
        raise ValueError("total_slots must be non-negative")
    generalist_floor = float(generalist_floor)
    if not math.isfinite(generalist_floor) or not 0.5 <= generalist_floor <= 1.0:
        raise ValueError("generalist_floor must be finite and in [0.5, 1.0]")
    if not isinstance(generalist_name, str) or not generalist_name:
        raise ValueError("generalist_name cannot be empty")

    names = set(experts if experts is not None else EXPERT_NAMES)
    names.add(generalist_name)
    names = {name for name in names if isinstance(name, str) and name}
    specialists = tuple(sorted(name for name in names if name != generalist_name))
    generalist_count = int(math.ceil(total_slots * generalist_floor))
    specialist_count = total_slots - generalist_count

    reservations: list[ProposalSlot] = [
        ProposalSlot(generalist_name, ordinal) for ordinal in range(generalist_count)
    ]
    if specialists:
        for ordinal in range(specialist_count):
            reservations.append(ProposalSlot(specialists[ordinal % len(specialists)], ordinal))
    else:
        # A caller may intentionally register only a generalist.  Remaining reservations still
        # belong to that producer; the floor remains satisfied and no action is selected.
        reservations.extend(
            ProposalSlot(generalist_name, generalist_count + ordinal)
            for ordinal in range(specialist_count)
        )
        generalist_count = total_slots
        specialist_count = 0

    return SlotAllocation(
        slots=tuple(reservations),
        generalist_slots=generalist_count,
        specialist_slots=specialist_count,
        generalist_floor=generalist_floor,
    )


allocate_proposal_slots = allocate_slots


__all__ = [
    "AdaptiveGapExpert",
    "CandidateSeed",
    "EXPERT_NAMES",
    "ExpertProposal",
    "FullAction",
    "GeneralistExpert",
    "MazeExpert",
    "ProposalContext",
    "ProposalExpert",
    "ProposalItem",
    "ProposalSlot",
    "ReactiveExpert",
    "ScoutRushExpert",
    "SiegeExpert",
    "SlotAllocation",
    "allocate_proposal_slots",
    "allocate_slots",
    "propose_all",
    "six_proposal_experts",
]
