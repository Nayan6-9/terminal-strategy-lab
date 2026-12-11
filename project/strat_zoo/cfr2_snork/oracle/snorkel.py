"""Small, gated helpers for the Snorkeldink adaptive-funnel counter.

The geometry is deliberately expressed as *mirrored pairs*, not equivalent unit
counts.  Snorkeldink compares its opponent's outer flanks before choosing a
hole, so an affordable one-sided build would recreate the weakness the counter
is intended to remove.  Costs, upgrade legality, damage, health, and mobile
affordability remain live-config derived in the caller/resolver.
"""
from __future__ import annotations

import math

from .adapter import DF, EI, FF, PI, SI
from .safety import bounded_affordable, bounded_count, finite_number

_BOARD_LAST_X = 27
_CENTER_RIGHT_X = 14


def mirror_xy(tile):
    """Return the horizontal reflection of a board tile across x=13.5."""
    return (_BOARD_LAST_X - int(tile[0]), int(tile[1]))


def is_left_flank(x):
    return int(x) < _CENTER_RIGHT_X


def snorkeldink_signature(structs, turn, params):
    """Recognize the six-turret adaptive-opening backbone, conservatively.

    The signature is intentionally structural rather than opponent-name based:
    six unupgraded outer turrets at the documented x positions, in the opponent
    half, during the opening.  A match latches only after every required point
    is visible, keeping every non-Snorkeldink matchup on the inherited path.
    """
    if not params.get("enable", True):
        return False
    try:
        if int(turn) > int(params.get("detect_max_turn", 10)):
            return False
    except (TypeError, ValueError, OverflowError):
        return False
    expected = {int(x) for x in params.get("signature_xs", [])}
    required = bounded_count(params.get("signature_min_matches", len(expected)), len(expected))
    max_unupgraded = bounded_count(
        params.get("signature_max_unupgraded_turrets", len(expected)), 128)
    if not expected or required <= 0:
        return False
    opening_turrets = [s for s in structs
                       if getattr(s, "t", None) == DF and not getattr(s, "up", False)
                       and int(getattr(s, "y", -1)) >= _CENTER_RIGHT_X]
    # Six x hits alone are not unique: Dwei's dense primary band includes the same x values.
    # Snorkeldink begins with exactly its sparse six-turret backbone, so reject a denser opening
    # before allowing any counter-specific defense to affect an otherwise verified matchup.
    if len(opening_turrets) > max_unupgraded:
        return False
    xs = {int(s.x) for s in opening_turrets}
    return len(xs & expected) >= required


def snorkeldink_flank_score(structs, left, params):
    """Return the adaptive-opening code's outer-flank wall/turret value."""
    wall_value = finite_number(params.get("flank_wall_value", 1.0), 1.0, lower=0.0)
    turret_value = finite_number(params.get("flank_turret_value", 6.0), 6.0, lower=0.0)
    total = 0.0
    for s in structs:
        x = int(getattr(s, "x", -1))
        if (left and x >= 10) or (not left and x <= 17):
            continue
        if getattr(s, "t", None) == FF:
            total += wall_value
        elif getattr(s, "t", None) == DF:
            total += turret_value
    return total


def mirror_balance_build_group(structs, occupied, params):
    """Atomically complete missing mirrors until the live outer values match.

    Detection occurs after the inherited turn-zero action, which may already
    contain an asymmetric prefix.  This repair copies only existing outer
    FF/DF pieces from the stronger side into their reflected empty squares.
    It is therefore a geometry-preserving mirror completion, not a new
    one-sided defense plan; the resolver buys the complete group or none.
    """
    left = snorkeldink_flank_score(structs, True, params)
    right = snorkeldink_flank_score(structs, False, params)
    if abs(left - right) <= 1.0e-9:
        return []
    strong_left = left > right
    remaining = abs(left - right)
    values = {
        FF: finite_number(params.get("flank_wall_value", 1.0), 1.0, lower=0.0),
        DF: finite_number(params.get("flank_turret_value", 6.0), 6.0, lower=0.0),
    }
    candidates = []
    for s in structs:
        x, y, unit = int(getattr(s, "x", -1)), int(getattr(s, "y", -1)), getattr(s, "t", None)
        if unit not in values or (x < 10) != strong_left:
            continue
        if strong_left and x >= 10:
            continue
        if not strong_left and x <= 17:
            continue
        target = mirror_xy((x, y))
        if target in occupied:
            continue
        candidates.append((unit, target[0], target[1]))
    # Turrets close a 6-point gap in one true mirror; remaining walls close odd gaps.  Stable
    # coordinate ordering keeps the same signature/state deterministic.
    candidates.sort(key=lambda item: (-values[item[0]], item[2], item[1]))
    selected = []
    for unit, x, y in candidates:
        value = values[unit]
        if value > remaining + 1.0e-9:
            continue
        selected.append((unit, x, y))
        remaining -= value
        if remaining <= 1.0e-9:
            break
    return [("build_group", tuple(selected))] if selected and remaining <= 1.0e-9 else []


def mirrored_opening_ops(include_repair=False, target_left=True):
    """Return a true mirror template, with build/upgrade actions atomic per pair.

    ``build_pair``/``upg_pair`` are expanded by ``resolve_my_plan`` only when
    both halves are affordable/legal.  The optional repair template is ordered
    target-first for the observed lane but always includes its exact reflection;
    it reinforces without handing Snorkeldink the opposite weak flank.
    """
    # Every base in the counter has an exact reflected counterpart.  Keep the two front wall
    # pairs first, then buy all long-range turret pairs before filling the outer funnel.  Since
    # each operation is atomic, *every affordable prefix* has the same Snorkeldink score on both
    # outer flanks (wall=1, turret=6), rather than merely matching at full completion.
    pairs = [
        (FF, (0, 13)), (FF, (1, 12)),
        (DF, (4, 10)), (DF, (5, 9)), (DF, (6, 8)), (DF, (8, 7)),
        (FF, (2, 11)), (FF, (3, 10)), (FF, (5, 11)), (FF, (7, 9)),
    ]
    if include_repair:
        turret = (3, 12) if target_left else mirror_xy((3, 12))
        wall = (4, 11) if target_left else mirror_xy((4, 11))
        pairs.extend(((DF, turret), (FF, wall)))
    ops = []
    for unit, left in pairs:
        right = mirror_xy(left)
        ops.append(("build_pair", unit, left[0], left[1], right[0], right[1]))
    for _unit, left in pairs:
        right = mirror_xy(left)
        ops.append(("upg_pair", None, left[0], left[1], right[0], right[1]))
    return ops


def pressure_target(pressure, params):
    """Return the concentrated flank (``True`` for left), otherwise ``None``."""
    try:
        left, right = (max(0.0, float(pressure[0])), max(0.0, float(pressure[1])))
    except (TypeError, ValueError, IndexError):
        return None
    minimum = finite_number(params.get("flank_min_pressure", 1.0), 1.0, lower=0.0)
    ratio = finite_number(params.get("flank_concentration_ratio", 1.5), 1.5,
                          lower=1.0)
    if max(left, right) + 1.0e-9 < minimum:
        return None
    if left > right * ratio:
        return True
    if right > left * ratio:
        return False
    return None


def add_flank_pressure(pressure, x, amount):
    """Accumulate observed enemy breach/structure-damage pressure by flank."""
    left, right = pressure
    amount = finite_number(amount, 0.0, lower=0.0)
    if is_left_flank(x):
        left += amount
    else:
        right += amount
    return left, right


def interceptor_screen_count(cfg, opp_mp, params, cap):
    """Screen a configurable fraction of an observed demolisher/scout flood.

    This is damage-scaled, rather than using a fixed interceptor count: the
    live SI damage and the live hostile mobile HP decide how many interceptor
    hits are budgeted.  The actual MP cap is applied by the caller after its
    planned defense spend is known.
    """
    si_damage = finite_number(cfg.stat(SI, False).dmg_mobile, 0.0, lower=0.0)
    enemy_hp = max(finite_number(cfg.stat(EI, False).health, 0.0, lower=0.0),
                   finite_number(cfg.stat(PI, False).health, 0.0, lower=0.0))
    demo_cost = finite_number(cfg.stat(EI, False).cost_mp, 0.0, lower=0.0)
    if si_damage <= 0.0 or enemy_hp <= 0.0 or demo_cost <= 0.0:
        return 0
    incoming = bounded_affordable(opp_mp, demo_cost, cap)
    if incoming <= 0:
        return 0
    fraction = finite_number(params.get("intercept_screen_frac", 0.5), 0.5,
                             lower=0.0, upper=1.0)
    target_damage = incoming * enemy_hp * fraction
    raw = int(math.ceil(target_damage / si_damage - 1.0e-12))
    floor = bounded_count(params.get("intercept_min", 1), cap)
    ceiling = bounded_count(params.get("intercept_max", cap), cap)
    return min(ceiling, max(floor, raw))
