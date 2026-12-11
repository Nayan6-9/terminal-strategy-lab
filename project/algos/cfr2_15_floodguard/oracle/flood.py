"""Gated, config-relative counterplay for pure scout-bank flooders.

The normal CFR action space is intentionally untouched until the strategy has
both an imminent pure-scout flood signature and proof that it is losing that
flood at one of its own scoring edges. Once that gate is passed, this module
estimates the next all-scout wave from live costs and sizes a same-lane
interceptor screen from the live scout HP / interceptor damage ratio. Geometry
is strategy policy; every game statistic comes from the active config.
"""
from __future__ import annotations

import math

from .adapter import DF, PI, EI, SI
from . import lanes
from .safety import bounded_affordable, bounded_count, finite_number
from pathfinder import BL, BR, edge_tiles, in_bounds, target_edge_for_spawn


_MY_EDGE_TILES = frozenset(edge_tiles(BL)) | frozenset(edge_tiles(BR))


def _ceil_positive(value):
    """A finite, non-negative ceil suitable for a deployment request."""
    try:
        return max(0, int(math.ceil(float(value) - 1.0e-12)))
    except (TypeError, ValueError, OverflowError):
        return 0


def own_edge_or_tip(tile):
    """Whether ``tile`` is one of our scoring-edge/tip coordinates.

    Breach events are the only authoritative proof that a mobile actually
    crossed our boundary.  Keep this geometry check here, beside the screen
    launch geometry, so the strategy never treats an interior fight as an
    edge-flood loss.
    """
    try:
        return (int(tile[0]), int(tile[1])) in _MY_EDGE_TILES
    except (TypeError, ValueError, IndexError):
        return False


def pure_scout_mobile_spend(counts, cfg, minimum_scouts, params):
    """Summarize the cumulative enemy mobile *spend* by unit type.

    The flood response is intentionally stricter than a recent-wave heuristic:
    scouts must account for almost all observed mobile MP spend, while enough
    scouts must have appeared to rule out a single probe.  Costs come from the
    live config, so this remains meaningful for event configurations where
    scout, demolisher, and interceptor prices differ.
    """
    units = (PI, EI, SI)
    observed = {unit: bounded_count((counts or {}).get(unit, 0), 1_000_000)
                for unit in units}
    spend = {}
    for unit in units:
        try:
            cost = finite_number(cfg.stat(unit, False).cost_mp, 0.0, lower=0.0)
        except (AttributeError, KeyError, TypeError, ValueError):
            cost = 0.0
        spend[unit] = observed[unit] * cost
    total_spend = sum(spend.values())
    scout_share = spend[PI] / total_spend if total_spend > 0.0 else 0.0
    minimum = max(1, bounded_count(minimum_scouts, 4096))
    min_share = finite_number(params.get("strict_min_scout_spend_share", 0.90),
                              0.90, lower=0.0, upper=1.0)
    max_non_scout = finite_number(params.get("strict_max_non_scout_spend_share", 0.10),
                                  0.10, lower=0.0, upper=1.0)
    other_share = 1.0 - scout_share if total_spend > 0.0 else 1.0
    return {
        "pure_scout": bool(observed[PI] >= minimum
                           and scout_share + 1.0e-9 >= min_share
                           and other_share <= max_non_scout + 1.0e-9),
        "scouts": observed[PI],
        "demolishers": observed[EI],
        "interceptors": observed[SI],
        "scout_spend": spend[PI],
        "other_spend": spend[EI] + spend[SI],
        "total_spend": total_spend,
        "scout_share": scout_share,
    }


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


def large_pure_scout_bursts(spawns_by_turn, current_turn, minimum_scouts, params):
    """Return recent observed bursts that look like an actual scout flood wave.

    This intentionally ignores stationary structures.  A dense funnel can be
    a flooder too; two observed *mobile* bursts plus a currently banked MP
    pool is the portable signature.  The per-burst purity check prevents a
    normal mixed scout/demo turn from arming the expensive response.
    """
    lookback = max(1, bounded_count(params.get("burst_lookback_turns", 12), 64))
    minimum = max(1, bounded_count(minimum_scouts, 4096))
    share_needed = finite_number(params.get("burst_min_scout_share", 0.90), 0.90,
                                 lower=0.0, upper=1.0)
    bursts = []
    for turn, counts in (spawns_by_turn or {}).items():
        try:
            turn = int(turn)
        except (TypeError, ValueError, OverflowError):
            continue
        if not (int(current_turn) - lookback <= turn < int(current_turn)):
            continue
        scouts = bounded_count((counts or {}).get(PI, 0), 4096)
        demolishers = bounded_count((counts or {}).get(EI, 0), 4096)
        interceptors = bounded_count((counts or {}).get(SI, 0), 4096)
        total = scouts + demolishers + interceptors
        share = float(scouts) / float(total) if total else 0.0
        if scouts >= minimum and total > 0 and share + 1.0e-9 >= share_needed:
            bursts.append((turn, scouts, total, share))
    return sorted(bursts, reverse=True)


def burst_signature(estimate, bursts, params):
    """Dense-funnel-safe flood predicate: bank + two large pure scout bursts."""
    if not estimate.get("banked", False):
        return False
    minimum = max(2, bounded_count(params.get("burst_min_prior_waves", 2), 32))
    return len(bursts or ()) >= minimum


def _enemy_path_candidates(board):
    """Return every reachable enemy spawn/path candidate deterministically."""
    walls = {(s.x, s.y) for s in board.my_structs}
    walls.update((s.x, s.y) for s in board.opp_structs)
    coverage = lanes.turret_coverage(board.my_structs, board.cfg, player=1)
    candidates = []
    for spawn in lanes.enemy_spawn_tiles():
        if spawn in walls:
            continue
        try:
            target = target_edge_for_spawn(spawn[0], spawn[1])
            damage, reached, plen = lanes.path_damage(walls, coverage, spawn)
            if not reached:
                continue
            path = list(lanes.scout_path(walls, spawn))
        except Exception:
            continue
        candidates.append({
            "spawn": (int(spawn[0]), int(spawn[1])),
            "path": path,
            "damage": float(damage),
            "length": int(plen),
            "target": target,
        })
    return candidates


def enemy_edge_paths(board):
    """Compute the weakest scoring path to *each* one of our two edges.

    The result is keyed by target edge and uses the same static, live-stat
    damage arithmetic as the policy search.  Keeping both paths rather than
    only a global winner makes an adaptive side switch observable.
    """
    by_edge = {}
    for candidate in _enemy_path_candidates(board):
        target = candidate["target"]
        old = by_edge.get(target)
        key = (round(candidate["damage"], 3), -candidate["length"], candidate["spawn"])
        old_key = None if old is None else (
            round(old["damage"], 3), -old["length"], old["spawn"])
        if old is None or key < old_key:
            by_edge[target] = candidate
    return by_edge


def weakest_enemy_edge_path(board, breach_tiles=()):
    """Choose the current weakest edge path, preferring a freshly breached seam."""
    by_edge = enemy_edge_paths(board)
    if not by_edge:
        return (13, 27), [], by_edge
    breaches = [(int(x), int(y)) for x, y in breach_tiles or ()]

    def key(candidate):
        if not breaches:
            return (1, 0, round(candidate["damage"], 3), -candidate["length"],
                    candidate["spawn"])
        distance = min(abs(px - bx) + abs(py - by)
                       for px, py in candidate["path"] for bx, by in breaches)
        # A recent proven breach is more informative than an otherwise tiny
        # damage difference, but still uses coverage as the deterministic tie-break.
        return (0 if distance == 0 else 1, distance, round(candidate["damage"], 3),
                -candidate["length"], candidate["spawn"])

    # A target edge can contain many scoring tiles.  The source implementation
    # collapsed them to one candidate before applying breach distance, which
    # made opposite-corner switches indistinguishable on symmetric boards.
    # Keep the legacy two-edge choice without breach evidence; once a real
    # scoring tile is observed, compare every reachable lane against it.
    pool = _enemy_path_candidates(board) if breaches else list(by_edge.values())
    chosen = min(pool, key=key)
    return chosen["spawn"], chosen["path"], by_edge


def least_damage_enemy_lane(board):
    """Compatibility wrapper for callers that only need the chosen path."""
    spawn, path, _by_edge = weakest_enemy_edge_path(board)
    return spawn, path


def screen_tiles(enemy_spawn):
    """Legal, lane-keyed interceptor launches near the 180-degree mirror.

    Unlike the old centre-only screen, a side-corner scout lane is screened
    from that corner's mirror.  This preserves a screen for centre lanes while
    following an adaptive opponent when it rotates toward either edge.
    """
    try:
        primary = (27 - int(enemy_spawn[0]), 27 - int(enemy_spawn[1]))
    except (TypeError, ValueError, IndexError):
        primary = (14, 0)
    candidates = sorted(_MY_EDGE_TILES,
                        key=lambda tile: (abs(tile[0] - primary[0]) + abs(tile[1] - primary[1]),
                                          tile[1], tile[0]))
    return candidates[:4]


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


def breach_reinforcement_ops(board, path, params):
    """Bounded upgrade-only reinforcement around a freshly proven breach path.

    Upgrades do not change any pathing.  The normal reactive candidate still
    supplies new turret/wall geometry when it wins CFR; this mandatory small
    overlay guarantees an immediate, safe response for either edge or a
    non-corner seam without thinning the fortress core.
    """
    limit = max(0, bounded_count(params.get("breach_reinforcement_upgrades", 2), 16))
    if limit <= 0 or not path:
        return []
    route = [(int(x), int(y)) for x, y in path if int(y) < 14]
    if not route:
        return []
    candidates = []
    for structure in getattr(board, "my_structs", []) or []:
        if getattr(structure, "t", None) != DF or bool(getattr(structure, "up", False)):
            continue
        try:
            rng = float(board.cfg.stat(DF, False).attack_range)
            distance = min((structure.x - x) ** 2 + (structure.y - y) ** 2
                           for x, y in route)
        except Exception:
            continue
        if distance <= (rng + 1.0) ** 2:
            candidates.append((distance, -int(structure.y), int(structure.x), structure))
    ops = []
    for _distance, _y, _x, structure in sorted(candidates)[:limit]:
        ops.append(("upg", None, int(structure.x), int(structure.y)))
    return ops
