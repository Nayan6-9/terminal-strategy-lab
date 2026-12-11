"""Constant-time residual-failure circuit-breaker suffix.

This module intentionally is *not* a surplus-SP spender.  The previous
densifier was allowed to upgrade and build on normal turns, which changed the
otherwise-proven v3 policy.  The only operation exposed here is a fixed,
single-base-turret suffix after ``AlgoStrategy`` has established both a v3
flood response and a later breach on the exact same scoring tile.
"""
from __future__ import annotations

import time

from .adapter import DF
from .safety import finite_number


_EPS = 1.0e-9

# Exact, immutable suffix slots for the documented scoring-edge/tip failures.
# Every slot is within base-DF range 4.5 of its key (d^2 <= 20.25).  These are
# candidates only: an occupied slot yields no operation rather than a searched
# substitute.  That keeps the live tail deterministic and O(1).
_BASE_TURRET_SUFFIX = {
    (0, 13): (3, 12),
    (27, 13): (23, 12),
    (13, 0): (16, 2),
    (14, 0): (15, 2),
    (18, 4): (20, 7),
    (19, 5): (20, 8),
}


def _near_deadline(deadline, reserve_s):
    return deadline is not None and time.monotonic() >= deadline - reserve_s


def circuit_breaker_ops(board, prepared, breach_tiles, sp_reserve=0.0,
                        deadline=None, deadline_reserve_s=0.05):
    """Return a capped base-DF suffix for residual, same-lane breaches.

    ``breach_tiles`` must already satisfy the strategy-level circuit breaker
    predicate.  No paths, placements, upgrades, walls, sorting, or simulation
    are performed here.  At most one unupgraded turret is returned for each
    known tile, and the call is atomic under the deadline guard.
    """
    trace = {
        "active": False,
        "triggered": False,
        "reason": "none",
        "tiles": [],
        "ops": [],
        "sp_before": 0.0,
        "sp_after": 0.0,
    }
    if _near_deadline(deadline, max(0.0, deadline_reserve_s)):
        trace["reason"] = "deadline"
        return [], trace

    sp = finite_number(getattr(prepared, "sp_left", 0.0), 0.0, lower=0.0)
    reserve = finite_number(sp_reserve, 0.0, lower=0.0)
    trace["sp_before"] = round(sp, 4)
    trace["sp_after"] = round(sp, 4)
    try:
        turret_cost = finite_number(board.cfg.stat(DF, False).cost_sp, 0.0, lower=0.0)
    except (AttributeError, KeyError, TypeError, ValueError):
        trace["reason"] = "config"
        return [], trace
    if turret_cost <= 0.0 or sp + _EPS < reserve + turret_cost:
        trace["reason"] = "reserve"
        return [], trace

    occupied = set()
    for index, structure in enumerate(getattr(prepared, "structs", ())):
        # A malformed/replayed board can contain far more structures than a
        # legal match.  Do not let the occupancy pass consume the caller's
        # submit reserve; return no suffix atomically instead.
        if index % 32 == 0 and _near_deadline(deadline, max(0.0, deadline_reserve_s)):
            trace["reason"] = "deadline"
            return [], trace
        try:
            occupied.add((int(structure.x), int(structure.y)))
        except (AttributeError, TypeError, ValueError):
            continue

    # The caller has already ordered/deduplicated the tiny input from action
    # frames.  Preserve that order: it is part of the fixed suffix definition.
    ops = []
    seen = set()
    for raw_tile in breach_tiles or ():
        if _near_deadline(deadline, max(0.0, deadline_reserve_s)):
            trace["reason"] = "deadline"
            return [], trace
        try:
            tile = (int(raw_tile[0]), int(raw_tile[1]))
        except (TypeError, ValueError, IndexError):
            continue
        if tile in seen:
            continue
        seen.add(tile)
        suffix = _BASE_TURRET_SUFFIX.get(tile)
        if suffix is None or suffix in occupied:
            continue
        if sp + _EPS < reserve + turret_cost:
            break
        ops.append(("build", DF, suffix[0], suffix[1]))
        occupied.add(suffix)
        sp -= turret_cost
        trace["tiles"].append(tile)

    if ops:
        trace["active"] = True
        trace["triggered"] = True
        trace["reason"] = "residual-same-lane"
        trace["ops"] = list(ops)
    trace["sp_after"] = round(max(0.0, sp), 4)
    return ops, trace


def fixed_suffix_for_tile(tile):
    """Expose the immutable policy table for capture-oracle reporting/tests."""
    try:
        return _BASE_TURRET_SUFFIX.get((int(tile[0]), int(tile[1])))
    except (TypeError, ValueError, IndexError):
        return None
