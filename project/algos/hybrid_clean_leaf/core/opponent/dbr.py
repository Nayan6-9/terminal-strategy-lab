"""Deterministic DBR over evidence the existing opponent gate already tracks.

DBR is not called by :func:`pure_rnr`.  The deployable experiment seam consumes only
turn, qualifying/consistent wave counts, and the anti-jpaulson latch.  The generic
scalar-confidence function remains for offline compatibility, but is not the live
evidence adapter.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from collections.abc import Sequence

try:
    from .rnr import RNRResult, pure_rnr
except ImportError:  # pragma: no cover - direct pytest collection fallback
    from rnr import RNRResult, pure_rnr


@dataclass(frozen=True, slots=True)
class DBRConfig:
    """Policy knobs for the experimental confidence-to-tau mapping."""

    low_confidence_scale: float = 1.25
    high_confidence_scale: float = 0.5
    consistent_wave_threshold: int = 3
    early_turn_end: int = 5

    def __post_init__(self) -> None:
        low = float(self.low_confidence_scale)
        high = float(self.high_confidence_scale)
        if (
            not math.isfinite(low)
            or not math.isfinite(high)
            or low < 1.0
            or not 0.0 <= high <= 1.0
            or low < high
        ):
            raise ValueError("DBR requires low-confidence scale >= 1 and high-confidence scale in [0, 1]")
        threshold = int(self.consistent_wave_threshold)
        early = int(self.early_turn_end)
        if threshold < 1 or early < 0:
            raise ValueError("DBR evidence thresholds must be positive/non-negative")
        object.__setattr__(self, "low_confidence_scale", low)
        object.__setattr__(self, "high_confidence_scale", high)
        object.__setattr__(self, "consistent_wave_threshold", threshold)
        object.__setattr__(self, "early_turn_end", early)


@dataclass(frozen=True, slots=True)
class ExistingTelemetryEvidence:
    """Trust inputs derived from the existing public opponent-model signals.

    ``observed_waves`` and ``consistent_waves`` are counts derived from the
    already tracked wave/lane history (for example ``_opp_scout_spawns``).
    ``jpaulson_latched`` is the existing fixed-lane/archetype latch. No opponent
    identity, replay name, or private action is accepted here.
    """

    turn: int
    observed_waves: int = 0
    consistent_waves: int = 0
    jpaulson_latched: bool = False

    def __post_init__(self) -> None:
        turn = int(self.turn)
        observed = int(self.observed_waves)
        consistent = int(self.consistent_waves)
        if turn < 0 or observed < 0 or consistent < 0 or consistent > observed:
            raise ValueError("invalid existing-telemetry evidence counts")
        if not isinstance(self.jpaulson_latched, bool):
            raise TypeError("jpaulson_latched must be the existing boolean latch")
        object.__setattr__(self, "turn", turn)
        object.__setattr__(self, "observed_waves", observed)
        object.__setattr__(self, "consistent_waves", consistent)


def confidence_from_existing_telemetry(
    evidence: ExistingTelemetryEvidence,
    config: DBRConfig = DBRConfig(),
) -> float:
    """Return explicit trust with hard endpoints from the existing gate signals."""

    if not isinstance(evidence, ExistingTelemetryEvidence):
        raise TypeError("evidence must be ExistingTelemetryEvidence")
    if evidence.jpaulson_latched or evidence.consistent_waves >= config.consistent_wave_threshold:
        return 1.0
    # Anything short of the explicit existing gate remains thin evidence.  In
    # particular, one or two same-lane waves must not partially relax security,
    # and three waves on inconsistent lanes must not count as identification.
    if (
        evidence.turn <= config.early_turn_end
        or evidence.observed_waves < config.consistent_wave_threshold
        or evidence.consistent_waves < config.consistent_wave_threshold
    ):
        return 0.0
    return 0.0


def confidence_adaptive_tau(
    base_tau: float,
    confidence: float,
    config: DBRConfig = DBRConfig(),
) -> float:
    """Map an explicit scalar trust score to an experimental tau.

    This compatibility helper is useful for offline calibrated experiments.  Live DBR must use
    :func:`dbr_tau_from_existing_telemetry`, not a generic posterior-entropy score.
    """

    base_tau = float(base_tau)
    confidence = float(confidence)
    if not math.isfinite(base_tau) or not 0.0 <= base_tau <= 1.0:
        raise ValueError("base_tau must be in [0, 1]")
    if not math.isfinite(confidence) or not 0.0 <= confidence <= 1.0:
        raise ValueError("confidence must be in [0, 1]")
    scale = (
        config.low_confidence_scale * (1.0 - confidence)
        + config.high_confidence_scale * confidence
    )
    return min(1.0, max(0.0, base_tau * scale))


@dataclass(frozen=True, slots=True)
class ExperimentalDBRResult:
    base_tau: float
    effective_tau: float
    confidence: float
    rnr: RNRResult

    @property
    def selected_index(self) -> int:
        return self.rnr.selected_index

    @property
    def experimental(self) -> bool:
        return True


def experimental_dbr_rnr(
    matrix: Sequence[Sequence[float]],
    belief: Sequence[float] | None,
    base_tau: float,
    confidence: float,
    config: DBRConfig = DBRConfig(),
) -> ExperimentalDBRResult:
    """Offline-only compatibility wrapper for a caller-supplied calibrated confidence."""

    effective_tau = confidence_adaptive_tau(base_tau, confidence, config)
    return ExperimentalDBRResult(
        base_tau=float(base_tau),
        effective_tau=effective_tau,
        confidence=float(confidence),
        rnr=pure_rnr(matrix, belief, effective_tau),
    )


def dbr_tau_from_existing_telemetry(
    base_tau: float,
    evidence: ExistingTelemetryEvidence,
    config: DBRConfig = DBRConfig(),
) -> float:
    """Return live DBR tau using only the existing bounded evidence signals."""

    confidence = confidence_from_existing_telemetry(evidence, config)
    return confidence_adaptive_tau(base_tau, confidence, config)


def experimental_dbr_from_existing_telemetry(
    matrix: Sequence[Sequence[float]],
    belief: Sequence[float] | None,
    base_tau: float,
    evidence: ExistingTelemetryEvidence,
    config: DBRConfig = DBRConfig(),
) -> ExperimentalDBRResult:
    """Opt-in DBR using only the already-tracked public evidence adapter."""

    confidence = confidence_from_existing_telemetry(evidence, config)
    effective_tau = dbr_tau_from_existing_telemetry(base_tau, evidence, config)
    return ExperimentalDBRResult(
        base_tau=float(base_tau),
        effective_tau=effective_tau,
        confidence=confidence,
        rnr=pure_rnr(matrix, belief, effective_tau),
    )


__all__ = [
    "DBRConfig",
    "ExistingTelemetryEvidence",
    "ExperimentalDBRResult",
    "confidence_adaptive_tau",
    "confidence_from_existing_telemetry",
    "dbr_tau_from_existing_telemetry",
    "experimental_dbr_from_existing_telemetry",
    "experimental_dbr_rnr",
]
