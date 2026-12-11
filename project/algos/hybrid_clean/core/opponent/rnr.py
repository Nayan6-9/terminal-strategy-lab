"""Corrected pure-strategy RNR over a signed payoff matrix.

For row ``i`` let ``w_i = min_j M[i,j]`` and let ``v_mm = max_i w_i`` be the
pure maximin value.  The corrected, translation-invariant floor is

``w_low + tau * (v_mm - w_low)``, where ``w_low = min_i w_i``.

Positive ``tau`` and DBR are experimental policy arms.  The implementation is deterministic and
keeps the supplied row order as the final tie-break.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from collections.abc import Sequence


TAU_SWEEP: tuple[float, ...] = (0.0, 0.5, 0.75, 0.9, 1.0)


@dataclass(frozen=True, slots=True)
class RNRResult:
    tau: float
    selected_index: int
    selected_ev: float
    selected_security: float
    security_floor: float
    w_low: float
    v_mm: float
    v_pure: float
    row_evs: tuple[float, ...]
    row_security: tuple[float, ...]
    feasible: tuple[bool, ...]
    used_maximin_fallback: bool

    @property
    def selected_value(self) -> float:
        return self.selected_ev


def _finite(value: float, label: str) -> float:
    value = float(value)
    if not math.isfinite(value):
        raise ValueError(f"{label} must be finite")
    return value


def _normalise_weights(belief: Sequence[float] | None, columns: int) -> tuple[float, ...]:
    if belief is None:
        return tuple(1.0 / columns for _ in range(columns))
    if len(belief) != columns:
        raise ValueError("belief length must equal matrix column count")
    weights = tuple(_finite(weight, "belief weight") for weight in belief)
    if any(weight < 0.0 for weight in weights):
        raise ValueError("belief weights must be non-negative")
    maximum = max(weights)
    if maximum <= 0.0:
        raise ValueError("belief weights must have positive mass")
    # Rescaling before summation keeps large, finite inputs such as
    # (1e308, 1e308) from overflowing to infinity.
    scaled = tuple(weight / maximum for weight in weights)
    total = math.fsum(scaled)
    return tuple(weight / total for weight in scaled)


def _range_epsilon(rows: Sequence[Sequence[float]]) -> float:
    low = min(min(row) for row in rows)
    high = max(max(row) for row in rows)
    span = high - low
    return max(1e-12, 8.0 * math.ulp(max(1.0, span)))


def _close(left: float, right: float, epsilon: float) -> bool:
    # Never use a relative tolerance against the absolute payoff origin: doing
    # so changes decisions after adding a large constant to every matrix cell.
    return abs(left - right) <= epsilon


def _first_max(values: Sequence[float], epsilon: float) -> int:
    winner = 0
    for index in range(1, len(values)):
        if values[index] > values[winner] and not _close(values[index], values[winner], epsilon):
            winner = index
    return winner


def _validate_matrix(matrix: Sequence[Sequence[float]]) -> tuple[tuple[float, ...], ...]:
    if not matrix:
        raise ValueError("matrix must contain at least one row")
    rows = tuple(tuple(_finite(value, "matrix utility") for value in row) for row in matrix)
    columns = len(rows[0])
    if columns == 0:
        raise ValueError("matrix must contain at least one column")
    if any(len(row) != columns for row in rows):
        raise ValueError("matrix rows must have equal length")
    return rows


def corrected_security_floor(w_low: float, v_mm: float, tau: float) -> float:
    """Return the affine, signed-utility-safe RNR floor."""

    w_low = _finite(w_low, "w_low")
    v_mm = _finite(v_mm, "v_mm")
    tau = _finite(tau, "tau")
    if not 0.0 <= tau <= 1.0:
        raise ValueError("tau must be in [0, 1]")
    if v_mm < w_low:
        raise ValueError("v_mm must be at least w_low")
    if tau == 0.0:
        return w_low
    if tau == 1.0:
        return v_mm
    # The convex-combination form avoids overflowing ``v_mm - w_low`` when
    # both endpoints are finite but have opposite signs near float limits.
    return math.fsum(((1.0 - tau) * w_low, tau * v_mm))


def _normalised_matrix(
    rows: tuple[tuple[float, ...], ...],
) -> tuple[tuple[tuple[float, ...], ...], float, float]:
    """Return a common positive-affine normalization and its inverse."""

    low = min(min(row) for row in rows)
    high = max(max(row) for row in rows)
    # Halving before addition avoids overflow for two large same-sign values.
    origin = low * 0.5 + high * 0.5
    scale = max(abs(low - origin), abs(high - origin))
    if scale <= 0.0:
        return tuple(tuple(0.0 for _ in row) for row in rows), origin, 1.0
    normalised = tuple(tuple((value - origin) / scale for value in row) for row in rows)
    return normalised, origin, scale


def pure_rnr(
    matrix: Sequence[Sequence[float]],
    belief: Sequence[float] | None = None,
    tau: float = 0.0,
) -> RNRResult:
    """Select the highest-EV row above the corrected signed-utility floor.

    At ``tau=0`` the floor is ``w_low``, so every row is eligible and the result is the pure
    belief-EV choice. At ``tau=1`` exactly the pure-maximin rows are eligible.
    """

    rows = _validate_matrix(matrix)
    columns = len(rows[0])
    weights = _normalise_weights(belief, columns)
    tau = _finite(tau, "tau")
    if not 0.0 <= tau <= 1.0:
        raise ValueError("tau must be in [0, 1]")

    # Normalize every comparison with one common positive-affine transform.
    # Decisions therefore depend only on payoff differences, while even a
    # matrix spanning the full finite-float range cannot overflow subtraction.
    centered, origin, scale = _normalised_matrix(rows)
    epsilon = _range_epsilon(centered)
    centered_evs = tuple(math.fsum(value * weight for value, weight in zip(row, weights))
                         for row in centered)
    centered_security = tuple(min(row) for row in centered)
    centered_w_low = min(centered_security)
    centered_v_mm = max(centered_security)
    centered_floor = corrected_security_floor(centered_w_low, centered_v_mm, tau)
    feasible = tuple(
        security >= centered_floor or _close(security, centered_floor, epsilon)
        for security in centered_security
    )

    feasible_indices = tuple(index for index, allowed in enumerate(feasible) if allowed)
    used_fallback = not feasible_indices
    if feasible_indices:
        selected_index = feasible_indices[
            _first_max(tuple(centered_evs[index] for index in feasible_indices), epsilon)
        ]
    else:
        # This should be unreachable because the floor is bounded above by
        # v_mm. Keep a deterministic fail-safe for hostile floating inputs.
        selected_index = 0
        for index in range(1, len(rows)):
            if centered_security[index] > centered_security[selected_index] and not _close(
                centered_security[index], centered_security[selected_index], epsilon
            ):
                selected_index = index
            elif _close(centered_security[index], centered_security[selected_index], epsilon):
                if centered_evs[index] > centered_evs[selected_index] and not _close(
                    centered_evs[index], centered_evs[selected_index], epsilon
                ):
                    selected_index = index

    row_evs = tuple(origin + scale * value for value in centered_evs)
    row_security = tuple(min(row) for row in rows)
    w_low = min(row_security)
    v_mm = max(row_security)
    v_pure = max(row_evs)
    security_floor = corrected_security_floor(w_low, v_mm, tau)

    return RNRResult(
        tau=tau,
        selected_index=selected_index,
        selected_ev=row_evs[selected_index],
        selected_security=row_security[selected_index],
        security_floor=security_floor,
        w_low=w_low,
        v_mm=v_mm,
        v_pure=v_pure,
        row_evs=row_evs,
        row_security=row_security,
        feasible=feasible,
        used_maximin_fallback=used_fallback,
    )


def rnr_tau_sweep(
    matrix: Sequence[Sequence[float]],
    belief: Sequence[float] | None = None,
    taus: Sequence[float] = TAU_SWEEP,
) -> tuple[RNRResult, ...]:
    """Evaluate a deterministic ordered tau frontier."""

    return tuple(pure_rnr(matrix, belief, tau) for tau in taus)


select_pure_rnr = pure_rnr
rnr_floor = corrected_security_floor


__all__ = [
    "RNRResult",
    "TAU_SWEEP",
    "corrected_security_floor",
    "pure_rnr",
    "rnr_floor",
    "rnr_tau_sweep",
    "select_pure_rnr",
]
