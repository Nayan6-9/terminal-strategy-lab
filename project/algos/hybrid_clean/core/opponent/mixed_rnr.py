"""Neutral seeded distribution sampler; mixed RNR itself is deliberately disabled.

Sampling an arbitrary probability vector is not a mixed Restricted Nash Response.  Until a
distribution-level solver supplies and verifies the security certificate, the legacy mixed-RNR
entry points fail closed instead of presenting this sampler as a game solver.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import math
from collections.abc import Sequence
from typing import Protocol


class MixedRNRDisabledError(RuntimeError):
    """Raised when the disabled mixed-RNR compatibility API is invoked."""


@dataclass(frozen=True, slots=True)
class DistributionSampleRequest:
    """A neutral request to sample an already-computed distribution.

    This type makes no RNR or security claim.
    """

    probabilities: tuple[float, ...]
    game_seed: int
    turn: int
    namespace: str = "seeded-policy-sample-v1"


@dataclass(frozen=True, slots=True)
class MixedRNRRequest:
    """Legacy request retained only so old imports fail with an explicit diagnostic."""

    probabilities: tuple[float, ...]
    game_seed: int
    turn: int
    namespace: str = "mixed-rnr-disabled-v1"


class SeededDistributionSamplerProtocol(Protocol):

    def select(
        self,
        probabilities: Sequence[float],
        *,
        game_seed: int,
        turn: int,
        namespace: str = "seeded-policy-sample-v1",
    ) -> int:
        """Select an index from an already-computed distribution using a local seed."""


def _validate_probabilities(probabilities: Sequence[float]) -> tuple[float, ...]:
    values = tuple(float(value) for value in probabilities)
    if not values:
        raise ValueError("policy distribution cannot be empty")
    if any(not math.isfinite(value) or value < 0.0 for value in values):
        raise ValueError("policy probabilities must be finite and non-negative")
    maximum = max(values)
    if maximum <= 0.0:
        raise ValueError("policy probabilities must have positive mass")
    scaled = tuple(value / maximum for value in values)
    total = math.fsum(scaled)
    return tuple(value / total for value in scaled)


class SeededDistributionSampler:
    """Minimal deterministic sampler with no RNR/security claim."""

    def select(
        self,
        probabilities: Sequence[float],
        *,
        game_seed: int,
        turn: int,
        namespace: str = "seeded-policy-sample-v1",
    ) -> int:
        values = _validate_probabilities(probabilities)
        token = f"{namespace}\0{int(game_seed)}\0{int(turn)}".encode("utf-8")
        digest = hashlib.sha256(token).digest()
        # An exact 53-bit unit float is guaranteed to be in [0, 1); converting
        # the full 256-bit integer to float can round the largest values to 1.
        draw = (int.from_bytes(digest[:8], "big", signed=False) >> 11) / float(1 << 53)
        cumulative = 0.0
        for index, probability in enumerate(values):
            cumulative += probability
            if draw < cumulative or index == len(values) - 1:
                return index
        return len(values) - 1

    choose = select


def seeded_policy_sample(request: DistributionSampleRequest) -> int:
    """Sample a neutral policy distribution reproducibly."""

    if not isinstance(request, DistributionSampleRequest):
        raise TypeError("request must be DistributionSampleRequest")
    return SeededDistributionSampler().select(
        request.probabilities,
        game_seed=request.game_seed,
        turn=request.turn,
        namespace=request.namespace,
    )


class SeededMixedRNRScaffold:
    """Disabled compatibility class; it never samples an uncertified policy."""

    experimental = True

    def select(self, *args: object, **kwargs: object) -> int:
        raise MixedRNRDisabledError(
            "mixed RNR is disabled: no distribution-level constrained solver/certificate exists"
        )

    choose = select


# Retain the imported protocol name without allowing it to imply a working solver.
SeededMixedRNR = SeededMixedRNRScaffold


def seeded_mixed_rnr(request: MixedRNRRequest) -> int:
    """Fail closed until a true constrained mixed-RNR solver is implemented."""

    del request
    raise MixedRNRDisabledError(
        "mixed RNR is disabled: use seeded_policy_sample only for neutral sampling"
    )


__all__ = [
    "DistributionSampleRequest",
    "MixedRNRRequest",
    "MixedRNRDisabledError",
    "SeededDistributionSampler",
    "SeededDistributionSamplerProtocol",
    "SeededMixedRNR",
    "SeededMixedRNRScaffold",
    "seeded_policy_sample",
    "seeded_mixed_rnr",
]
