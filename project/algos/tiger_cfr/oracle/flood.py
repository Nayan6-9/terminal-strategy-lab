"""Gated, config-relative counterplay for pure scout-bank flooders.

The normal CFR action space is intentionally untouched until an opponent has
the *shape* of a pure flooder: a small cumulative stationary investment, an
almost entirely scout mobile history, and either repeated income-sized scout
waves or an unusually high bank.  Once that signature is observed, this module
estimates the next all-scout wave from live costs and sizes a same-lane
interceptor screen from the live scout HP / interceptor damage ratio.  Geometry
is strategy policy; every game statistic comes from the active config.
"""
from __future__ import annotations

import math

from .adapter import DF, PI, EI, SI
from . import lanes
from .safety import bounded_affordable, bounded_count, finite_number
from pathfinder import in_bounds


def _ceil_positive(value):
    """A finite, non-negative ceil suitable for a deployment request."""
    try:
        return max(0, int(math.ceil(float(value) - 1.0e-12)))
    except (TypeError, ValueError, OverflowError):
        return 0


def wave_estimate(board, simcfg, params, cap):
    """Estimate an all-scout dump from the opponent's current MP bank.

    ``expected_scouts`` is deliberately cost-derived rather than a fixed
    scout count.  The bank threshold is expressed in turns of this turn's MP
    income, so it follows economy changes across event configs.
    """
    f = params
    cfg = board.cfg
    cap = max(1, bounded_count(cap, 4096))
    scout_cost = finite_number(cfg.stat(PI, False).cost_mp, 0.0, lower=0.0)
    income = finite_number(simcfg.mp_income(board.turn), 0.0, lower=0.0)
    opp_mp = finite_number(board.opp_mp, 0.0, lower=0.0)
    if scout_cost <= 0.0:
        return {
            "banked": False, "expected_scouts": 0, "scout_cost": scout_cost,
            "income": income, "opp_mp": opp_mp, "min_wave": 0,
        }
    expected = bounded_affordable(opp_mp, scout_cost, cap)
    bank_multiple = finite_number(f.get("detect_bank_income_mult", 2.0), 2.0,
                                  lower=0.0)
    wave_income_multiple = finite_number(
        f.get("detect_wave_income_mult", 1.25), 1.25, lower=0.0)
    min_wave = _ceil_positive((income / scout_cost) * wave_income_multiple)
    banked = (opp_mp + 1.0e-9 >= income * bank_multiple
              and expected >= max(1, min_wave))
    return {
        "banked": bool(banked), "expected_scouts": expected,
        "scout_cost": scout_cost, "income": income, "opp_mp": opp_mp,
        "min_wave": min_wave,
    }


def cumulative_structure_investment(board, params):
    """Return current enemy structure investment versus cumulative SP capacity.

    A per-turn build delta says almost nothing about an established fortress:
    it may simply be spending this turn's SP on nothing.  Price every currently
    visible opponent structure (including upgrades) from the active config and
    compare both its SP value and count with what the economy could have built
    by this turn.  The count gate catches a wall-heavy defense whose cheap
    structures alone would otherwise look low-value.
    """
    cfg = board.cfg
    raw_cfg = getattr(cfg, "cfg", cfg)
    turn = finite_number(getattr(board, "turn", 0), 0.0, lower=0.0)
    start_sp = finite_number(getattr(raw_cfg, "starting_sp", 0.0), 0.0, lower=0.0)
    sp_income = finite_number(getattr(cfg, "sp_per_round", 0.0), 0.0, lower=0.0)
    available = start_sp + turn * sp_income

    count = 0
    spent = 0.0
    cheapest = None
    for unit in (0, 1, 2):
        try:
            cost = finite_number(cfg.stat(unit, False).cost_sp, 0.0, lower=0.0)
        except Exception:
            continue
        if cost > 0.0 and (cheapest is None or cost < cheapest):
            cheapest = cost
    for structure in getattr(board, "opp_structs", []) or []:
        try:
            unit = int(structure.t)
            base = cfg.stat(unit, False)
            cost = finite_number(base.cost_sp, 0.0, lower=0.0)
            if bool(getattr(structure, "up", False)):
                cost += finite_number(base.upgrade_cost(), 0.0, lower=0.0)
        except (AttributeError, TypeError, ValueError, KeyError):
            continue
        count += 1
        spent += cost

    value_fraction = finite_number(
        params.get("detect_cumulative_structure_sp_fraction", 0.18), 0.18,
        lower=0.0, upper=1.0)
    count_fraction = finite_number(
        params.get("detect_cumulative_structure_count_fraction", 0.05), 0.05,
        lower=0.0, upper=1.0)
    value_limit = available * value_fraction
    # If no stationary unit costs SP, only the value gate is meaningful.
    count_limit = None if not cheapest else max(
        1, _ceil_positive((available / cheapest) * count_fraction))
    sparse = (spent <= value_limit + 1.0e-9
              and (count_limit is None or count <= count_limit))
    return {
        "sparse": bool(sparse),
        "count": count,
        "spent": spent,
        "available": available,
        "value_limit": value_limit,
        "count_limit": count_limit,
    }


def low_structure_investment(board, params):
    """Whether the opponent's cumulative live defense is pure-flood sparse."""
    return cumulative_structure_investment(board, params)["sparse"]


def scout_dominant_mobile_history(counts, minimum_scouts, params):
    """Summarize whether observed enemy mobiles are overwhelmingly scouts.

    We require income-sized scout evidence, rather than treating an empty
    history as pure.  That keeps the high-bank exception from arming against an
    unknown bot before it has demonstrated scout behavior.
    """
    scouts = bounded_count((counts or {}).get(PI, 0), 4096)
    demolishers = bounded_count((counts or {}).get(EI, 0), 4096)
    interceptors = bounded_count((counts or {}).get(SI, 0), 4096)
    total = scouts + demolishers + interceptors
    minimum = max(1, bounded_count(minimum_scouts, 4096))
    required_share = finite_number(params.get("detect_min_scout_mobile_share", 0.95),
                                   0.95, lower=0.0, upper=1.0)
    share = float(scouts) / float(total) if total else 0.0
    return {
        "scout_dominant": bool(scouts >= minimum and share + 1.0e-9 >= required_share),
        "scouts": scouts,
        "demolishers": demolishers,
        "interceptors": interceptors,
        "total": total,
        "share": share,
    }


def confirmed_signature(estimate, quiet_build, scout_dominant, observed_waves, params):
    """Confirm only the pure-flood signature, never a generic bank pattern."""
    if not estimate.get("banked", False) or not quiet_build or not scout_dominant:
        return False
    min_waves = max(2, bounded_count(params.get("detect_min_prior_waves", 2), 32))
    income = max(1.0e-9, finite_number(estimate.get("income", 0.0), 0.0, lower=0.0))
    high_multiple = finite_number(params.get("detect_high_bank_income_mult", 3.0), 3.0,
                                  lower=0.0)
    high_bank = finite_number(estimate.get("opp_mp", 0.0), 0.0, lower=0.0) \
        + 1.0e-9 >= income * high_multiple
    return bool(high_bank or observed_waves >= min_waves)


def least_damage_enemy_lane(board):
    """Return the enemy's current least-turret-damage spawn and its static path."""
    walls = {(s.x, s.y) for s in board.my_structs}
    walls.update((s.x, s.y) for s in board.opp_structs)
    coverage = lanes.turret_coverage(board.my_structs, board.cfg, player=1)
    result = lanes.least_damage_lane(walls, coverage, lanes.enemy_spawn_tiles())
    if result is None:
        return (13, 27), []
    tile = (int(result[0][0]), int(result[0][1]))
    try:
        return tile, list(lanes.scout_path(walls, tile))
    except Exception:
        return tile, []


def screen_tiles(enemy_spawn):
    """Back-center launches whose trajectories meet the mirrored enemy lane."""
    try:
        primary_x = 27 - int(enemy_spawn[0])
    except (TypeError, ValueError, IndexError):
        primary_x = 14
    # Keep the direct 180-degree mirror for the two center lanes; a wider
    # lane simply resolves to its nearest center-side launch.
    primary_x = 13 if primary_x < 14 else 14
    other_x = 27 - primary_x
    # All are legal bottom-edge tiles.  The first tile is the exact 180-degree
    # mirror of the threat spawn; the nearby tiles give a large screen room to
    # form without turning the whole response into an arbitrary fixed lane.
    return [(primary_x, 0), (other_x, 0),
            (primary_x + 1 if primary_x == 14 else primary_x - 1, 1),
            (other_x - 1 if other_x == 13 else other_x + 1, 1)]


def interceptor_screen_count(board, expected_scouts, params, cap):
    """Return an affordable, damage-scaled interceptor count for the wave."""
    cfg = board.cfg
    cap = max(1, bounded_count(cap, 4096))
    scout_hp = finite_number(cfg.stat(PI, False).health, 0.0, lower=0.0)
    interceptor_damage = finite_number(cfg.stat(SI, False).dmg_mobile, 0.0, lower=0.0)
    interceptor_cost = finite_number(cfg.stat(SI, False).cost_mp, 0.0, lower=0.0)
    if expected_scouts <= 0 or scout_hp <= 0.0 or interceptor_damage <= 0.0 \
            or interceptor_cost <= 0.0:
        return 0
    hits_per_scout = _ceil_positive(scout_hp / interceptor_damage)
    margin = finite_number(params.get("screen_damage_margin", 1.0), 1.0,
                           lower=0.0)
    wanted = _ceil_positive(expected_scouts * hits_per_scout * margin)
    affordable = bounded_affordable(finite_number(board.my_mp, 0.0, lower=0.0),
                                    interceptor_cost, cap)
    ceiling = bounded_count(params.get("screen_mobile_cap", cap), cap)
    return min(affordable, ceiling, wanted)


def lane_defense_ops(board, path, params):
    """Lightly reinforce the threatened lane without changing any path.

    A reactive wall can reroute both the incoming lane and our own cannon/scout
    route, or occupy a tile reserved by the normal fortress.  Upgrade-only
    reinforcement has no pathing footprint, so the screen stays additive.
    """
    upgrades = max(0, bounded_count(params.get("lane_reinforcement_pairs", 1), 16))
    if upgrades <= 0:
        return []
    own = {(s.x, s.y): s for s in board.my_structs}
    ops = []
    chosen = set()
    # The enemy enters our territory around y=13.  Upgrade an existing
    # neighboring turret closest to that route; never add a wall or turret.
    for x, y in sorted(path, key=lambda p: (-p[1], p[0])):
        if len(ops) >= upgrades or not (4 <= int(y) <= 13):
            continue
        x, y = int(x), int(y)
        side = 1 if x < 14 else -1
        turret = (x + side, y - 1)
        if not in_bounds(turret[0], turret[1]) or turret[1] >= 14 or turret in chosen:
            continue
        existing = own.get(turret)
        if existing is not None and existing.t == DF and not existing.up:
            ops.append(("upg", None, turret[0], turret[1]))
            chosen.add(turret)
    return ops
