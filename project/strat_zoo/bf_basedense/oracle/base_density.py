"""Cheap surplus-SP BASE-turret completion for the selected live row.

The six coordinates below are a fixed, symmetric table vetted offline against the
central launch paths.  They are deliberately not generated, scored, or path-checked
at turn time.  This module adds only unupgraded DF structures; it never upgrades,
removes, deploys, simulates, or searches.
"""
from __future__ import annotations

import time

from .adapter import DF
from .safety import finite_number


_EPS = 1.0e-9

# Fixed edge/corner slots.  Keep this list small and symmetric.  Its safety is a
# property of this exact table; do not derive or extend it at runtime.
BASE_DENSITY_TILES = (
    (7, 11), (20, 11),
    (7, 12), (20, 12),
    (5, 13), (22, 13),
)


def _near_deadline(deadline, reserve_s):
    return deadline is not None and time.monotonic() >= deadline - reserve_s


def base_density_ops(board, prepared, sp_reserve, deadline=None,
                     deadline_reserve_s=0.05):
    """Return fixed BASE-turret build ops affordable above ``sp_reserve``.

    Work is O(number of our prepared structures + six fixed slots).  The resolver
    has already spent SP on the chosen baseline row; this tail spends only the
    remaining SP and has no effect on MP or the selected deployment ops.
    """
    reserve = finite_number(sp_reserve, 0.0, lower=0.0)
    sp = finite_number(getattr(prepared, "sp_left", 0.0), 0.0, lower=0.0)
    if sp <= reserve + _EPS:
        return []
    if _near_deadline(deadline, max(0.0, deadline_reserve_s)):
        return []

    try:
        cost = finite_number(board.cfg.stat(DF, False).cost_sp, 0.0, lower=0.0)
    except (AttributeError, KeyError, TypeError, ValueError):
        return []
    if cost <= 0.0:
        return []

    # The prepared row includes current structures and any same-turn baseline
    # builds.  board.occupied also protects against malformed/foreign snapshots.
    occupied = set(getattr(board, "occupied", ()))
    for structure in prepared.structs:
        occupied.add((structure.x, structure.y))

    ops = []
    for x, y in BASE_DENSITY_TILES:
        if _near_deadline(deadline, max(0.0, deadline_reserve_s)):
            break
        if sp + _EPS < reserve + cost:
            break
        tile = (x, y)
        if tile in occupied:
            continue
        # No upgrade follows: these remain BASE DF (range 4.5 in special.json).
        ops.append(("build", DF, x, y))
        sp -= cost
        occupied.add(tile)

    return ops
