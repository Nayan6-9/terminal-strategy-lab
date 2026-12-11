"""Exact static-control eligibility check for resolved all-Scout rows."""
from __future__ import annotations

from .adapter import PI


def is_all_scout_row(prepared, minimum):
    """Whether the resolved plan actually deploys a sufficiently large Scout-only wave."""
    try:
        minimum = int(minimum)
        mobiles = list(prepared.mobiles)
    except (AttributeError, TypeError, ValueError, OverflowError):
        return False
    return minimum > 0 and len(mobiles) >= minimum and all(mobile.t == PI for mobile in mobiles)


def observed_stationary_destroyed(observed_structures, post):
    """Count destroyed live enemy stationary structures, excluding pre-marked removals."""
    before = {
        (int(structure.x), int(structure.y), int(structure.t))
        for structure in observed_structures
        if not bool(getattr(structure, "rm", False))
    }
    after = {
        (int(structure.xy[0]), int(structure.xy[1]), int(structure.type_idx))
        for structure in getattr(post, "structures", [])
        if int(getattr(structure, "player", 0)) == 2
    }
    return len(before - after)


def is_zero_static_control(prepared, observed_structures, post, summary, minimum):
    """True only for the specific zero-breach / zero-destroyed control outcome."""
    if not is_all_scout_row(prepared, minimum):
        return False
    try:
        breaches = int(summary.get("p1_breaches", 0))
    except (AttributeError, TypeError, ValueError, OverflowError):
        return False
    return breaches <= 0 and observed_stationary_destroyed(observed_structures, post) == 0


def veto_zero_static_control_rows(preps, observed_structures, minimum, simulate,
                                  should_stop=None, protected=()):
    """Run one exact control rollout per eligible row and return rejected indices.

    Any simulator error or deadline returns an empty set, deliberately restoring
    the inherited matrix/scenario-selector behavior rather than risking an unsafe rejection.
    """
    try:
        protected = {int(index) for index in protected}
        vetoed = set()
        for index, prep in enumerate(preps):
            if index in protected or not is_all_scout_row(prep, minimum):
                continue
            if should_stop is not None and should_stop():
                return set()
            post, summary = simulate(prep)
            if is_zero_static_control(prep, observed_structures, post, summary, minimum):
                vetoed.add(index)
        return vetoed
    except (KeyboardInterrupt, SystemExit):
        raise
    except BaseException as exc:
        # Preserve the strategy's outer hard-deadline boundary.  Simulator panics and ordinary
        # control failures fail open, but the asynchronous alarm must still reach ``on_turn``.
        if getattr(exc, "_terminal_deadline", False):
            raise
        return set()
