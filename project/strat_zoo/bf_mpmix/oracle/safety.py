"""Small operational-safety helpers shared by the planner.

These are compute/resource bounds, not Terminal unit statistics. Valid game values pass through
unchanged; non-finite resources and hostile tiny-cost configurations are reduced to a finite,
deterministic workload that the anytime search can safely abandon before the engine hard limit.
"""
from __future__ import annotations

import math

DEFAULT_NUMERIC_ABS = 1.0e30
DEFAULT_MOBILE_CAP = 192


def finite_number(value, default=0.0, *, lower=None, upper=DEFAULT_NUMERIC_ABS):
    try:
        out = float(value)
    except (TypeError, ValueError, OverflowError):
        out = float(default)
    if math.isnan(out):
        out = float(default)
    elif math.isinf(out):
        out = float(upper if out > 0 else (lower if lower is not None else -upper))
    if lower is not None:
        out = max(float(lower), out)
    if upper is not None:
        out = min(float(upper), out)
    return out


def mobile_cap(params=None):
    raw = DEFAULT_MOBILE_CAP
    try:
        raw = params.safety.get("max_mobiles_per_player", raw)
    except Exception:
        pass
    try:
        cap = int(raw)
    except (TypeError, ValueError, OverflowError):
        cap = DEFAULT_MOBILE_CAP
    return max(1, min(cap, 4096))


def bounded_affordable(resource, cost, cap):
    """Return floor(resource/cost), capped without ever converting inf/NaN to int."""
    cap = max(0, int(cap))
    resource = finite_number(resource, 0.0, lower=0.0)
    cost = finite_number(cost, 0.0, lower=0.0)
    if cap == 0 or cost <= 0.0 or resource + 1e-9 < cost:
        return 0
    q = resource / cost
    if not math.isfinite(q) or q >= cap:
        return cap
    return max(0, min(cap, int(q + 1e-9)))


def bounded_count(value, cap):
    """Coerce an arbitrary requested count into [0, cap] without inf/NaN conversion errors."""
    cap = max(0, int(cap))
    value = finite_number(value, 0.0, lower=0.0, upper=float(cap))
    return max(0, min(cap, int(value)))
