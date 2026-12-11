"""Candidate generation (search_v2 — improvements #2, #3, #6).

Emits candidate plans = (defense_ops, offense_ops) where each op list is PRIORITY-ORDERED and
placed greedily-while-affordable by adapter.resolve_my_plan. Costs/affordability are read from
the live config there; geometry (tile coordinates) is the strategy surface. hold-all-MP and
do-nothing-defense are always present so bank-vs-commit is emergent (no hardcoded EV threshold).

search_v2 changes vs v1:
  #2  `_skeleton` is now a LONG, monotone wall-funnel FORTRESS (walls interleaved BEFORE/among
      turrets so the 4-SP greedy resolver reaches them), covering the empirically-leaked low
      side-band (y~4-11 flanks) + near-corners, with a long upgrade tail. It is longer than one
      turn's SP so it keeps consuming surplus cumulatively (paired with algo_strategy persistence).
  #3  `_side_heavy` seeds BOTH corners first; `_reactive` builds a small depth cluster + wall per
      breached lane and drives off (breaches ∪ predicted-weak edge).
  #6  offense adds a least-damage-lane scout cannon (min path-damage spawn tile vs the predicted
      enemy fortress) and a shielded support-corridor combo, replacing fixed-[13/14,0] pokes.

Board geometry bottom-player-relative. Unit indices: FF=0 wall, EF=1 support, DF=2 turret,
PI=3 scout, EI=4 demolisher, SI=5 interceptor.
"""
from __future__ import annotations
from .adapter import FF, EF, DF, PI, EI, SI
from . import lanes
from .safety import bounded_affordable, bounded_count, finite_number, mobile_cap


class Candidate:
    __slots__ = ("defense_ops", "offense_ops", "label")

    def __init__(self, defense_ops, offense_ops, label):
        self.defense_ops = defense_ops
        self.offense_ops = offense_ops
        self.label = label


# ---------------------------------------------------------------------------
# #2  The wall-funnel fortress. Priority-ordered: corner survival -> flank
# side-band turret ladders (each preceded by a protecting front wall) -> upgrade
# the killzone -> fill the front wall (channeling) -> deep upgrades + depth line.
# Symmetric so an adaptive lane-picker faces turrets on whichever seam it takes.
# ---------------------------------------------------------------------------
def fortress_plan():
    # jpaulson_edge5's proven (92%) V-funnel fortress + a mirrored RIGHT killzone (jpaulson's is
    # left-biased; the mirror seals the baseline demolisher's right seam) + throat guards. The
    # funnel channels attackers into the inner-left/right upgraded turret gauntlets; a support
    # diagonal shields OUR scout caravan out of center-bottom (14,0). Ordered for CUMULATIVE build.
    ops = [
        # --- Tier 0: corner survival (both flanks) ---
        ("build", FF, 0, 13), ("build", FF, 27, 13), ("build", FF, 26, 13),
        ("build", DF, 2, 12),                                  # FIX1: cover (0,13)/(1,13)/(2,13) left corner (mirror of (26,12))
        ("build", DF, 3, 10), ("build", DF, 4, 10),
        ("build", DF, 25, 11), ("build", DF, 26, 12),
        ("build", FF, 1, 13), ("build", FF, 1, 12), ("build", FF, 2, 11),   # FIX1: (1,13) corner-wall depth
        # --- Tier 1: V-funnel arms (deny flank descent -> no deep-lane breaches) ---
        ("build", FF, 6, 11), ("build", FF, 7, 10), ("build", FF, 8, 9), ("build", FF, 9, 8),
        ("build", FF, 10, 7), ("build", FF, 11, 6), ("build", FF, 12, 5), ("build", FF, 13, 4),
        ("build", FF, 17, 3), ("build", FF, 18, 4), ("build", FF, 19, 5), ("build", FF, 20, 6),
        ("build", FF, 21, 7), ("build", FF, 22, 8), ("build", FF, 23, 9), ("build", FF, 24, 10),
        ("build", FF, 14, 3), ("build", FF, 15, 3), ("build", FF, 16, 3),
        # --- Tier 2: inner-left killzone turrets + right-corner cluster ---
        ("build", DF, 6, 10), ("build", DF, 4, 9), ("build", DF, 7, 9),
        ("build", DF, 25, 12), ("build", DF, 5, 8),
        ("upg", None, 2, 12), ("upg", None, 3, 10), ("upg", None, 4, 10), ("upg", None, 25, 11), ("upg", None, 26, 12),  # FIX1: upgrade left corner EARLY (mirror right)
        ("upg", None, 0, 13), ("upg", None, 1, 13), ("upg", None, 1, 12),  # FIX1b: TANK the left-corner walls early (survive the flood/demolishers that open (0,13))
        # --- Tier 2.5: THROAT guards + mirrored RIGHT-arm killzone (seal the (19,5) baseline seam) ---
        ("build", DF, 11, 4), ("build", DF, 16, 4),
        ("build", DF, 13, 6), ("build", DF, 14, 6),
        ("build", DF, 18, 6), ("build", DF, 20, 7), ("build", DF, 21, 9),
        ("build", DF, 19, 8), ("build", DF, 22, 10),
        ("upg", None, 11, 4), ("upg", None, 16, 4),
        ("upg", None, 18, 6), ("upg", None, 20, 7), ("upg", None, 21, 9),
        # --- Tier 3: deepen the killzone + protecting walls ---
        ("build", DF, 6, 7), ("build", DF, 7, 6),
        ("build", FF, 3, 11), ("build", FF, 4, 11), ("build", FF, 24, 12), ("build", FF, 24, 13),
        ("upg", None, 6, 10), ("upg", None, 4, 9), ("upg", None, 7, 9), ("upg", None, 25, 12),
        ("upg", None, 13, 6), ("upg", None, 14, 6),
        # --- Tier 4: shield diagonal (shields our own scout caravan out of center-bottom (14,0)) ---
        ("build", EF, 8, 8), ("build", EF, 9, 7), ("build", EF, 10, 6), ("build", EF, 11, 5),
        ("build", EF, 12, 4), ("build", EF, 13, 3), ("build", EF, 14, 2),
        ("upg", None, 5, 8), ("upg", None, 6, 7), ("upg", None, 7, 6),
        # --- Tier 5: upgrade tail (supports, then funnel walls, then corner walls) ---
        ("upg", None, 8, 8), ("upg", None, 9, 7), ("upg", None, 10, 6), ("upg", None, 11, 5),
        ("upg", None, 12, 4), ("upg", None, 13, 3), ("upg", None, 14, 2),
        ("upg", None, 19, 8), ("upg", None, 22, 10),
        ("upg", None, 2, 11), ("upg", None, 3, 11), ("upg", None, 4, 11),
        ("upg", None, 0, 13), ("upg", None, 27, 13), ("upg", None, 26, 13),
        ("upg", None, 1, 12), ("upg", None, 24, 12), ("upg", None, 24, 13),
    ]
    return ops


def _skeleton():
    return fortress_plan()


def _fortress_basefire():
    """Fortress variant that keeps range-trading turret upgrades optional.

    The event turret upgrade is a real material action (damage rises while range
    falls), so the mechanics layer must model it.  It is not, however, a
    monotone improvement that belongs unconditionally in every mature-board
    defense.  Keep wall/support upgrades in the cumulative plan and expose the
    turret-upgraded fortress as a separate row for the simulator to compare.
    """
    ops = fortress_plan()
    built_types = {
        (int(op[2]), int(op[3])): int(op[1])
        for op in ops
        if op[0] == "build"
    }
    return [
        op for op in ops
        if not (op[0] == "upg"
                and built_types.get((int(op[2]), int(op[3]))) == DF)
    ]


def _anchor_only():
    # a short, cheap prefix (corner survival + funnel start) for the earliest turns
    return fortress_plan()[:20]


def _reactive(breaches, cfg=None):
    # #10: fortress base + a small depth cluster per breached lane (turret behind a covering wall),
    # so a lane the attacker actually broke gets extra iron on top of the funnel.
    # v6 config-RELATIVE kill-zone depth: the deepest row a reactive turret is placed at is derived
    # from the config's turret attack RANGE (a longer-range turret can sit deeper and still cover the
    # breached front), instead of a fixed row. R=2.5 -> hi=11 (reproduces v4); R=3.0 -> hi=12.
    hi = 11
    if cfg is not None:
        try:
            R = cfg.stat(DF, False).attack_range
            hi = min(12, max(9, int(round(3 + R * 3))))
        except Exception:
            hi = 11
    ops = list(fortress_plan())
    seen = set()
    for (bx, by) in breaches:
        cy = min(max(by, 4), hi)
        for (px, py) in ((bx, cy), (bx - 1, cy), (bx + 1, cy)):
            if py > 12:
                continue
            px = min(max(px, 13 - py), 14 + py)   # FIX2: snap into the diamond instead of dropping (plugs corner breaches)
            if not (0 <= px <= 27) or (px, py) in seen:
                continue
            seen.add((px, py))
            ops.append(("build", DF, px, py))
            ops.append(("upg", None, px, py))
    return ops


def _bounded_breach_turret_tiles(board, breaches, limit=3):
    """Choose empty lateral kill-zone cells near recent public breach exits.

    The legacy reactive macro only appends cells to the end of the full fortress.
    On mature boards those fixed cells are often already occupied, so the row
    resolves to the unchanged fortress even when dozens of SP are available.
    These bounded variants are distinct actions and deliberately use the current
    occupancy plus the config's base-turret range.
    """
    limit = max(0, bounded_count(limit, 3))
    if limit == 0:
        return []
    try:
        attack_range = max(0.0, finite_number(
            board.cfg.stat(DF, False).attack_range, 0.0, lower=0.0))
    except Exception:
        return []
    if attack_range <= 0.0:
        return []
    occupied = set(board.occupied)
    chosen = []
    seen_breaches = set()
    # Newest evidence first.  Lateral cells precede the path center so a repair
    # adds fire without needlessly becoming the new blocker/target.
    for raw in reversed(list(breaches or ())):
        try:
            bx, by = int(raw[0]), int(raw[1])
        except (TypeError, ValueError, IndexError, OverflowError):
            continue
        if (bx, by) in seen_breaches:
            continue
        seen_breaches.add((bx, by))
        max_dy = max(1, min(13 - by, int(attack_range)))
        for dy in range(1, max_dy + 1):
            for dx in (1, -1, 2, -2, 0, 3, -3):
                x, y = bx + dx, by + dy
                if y < 0 or y >= 14 or not (0 <= x <= 27):
                    continue
                # Own-half diamond bounds at row y.
                if x < 13 - y or x > 14 + y:
                    continue
                if (x, y) in occupied:
                    continue
                if (x - bx) ** 2 + (y - by) ** 2 > attack_range ** 2 + 1.0e-9:
                    continue
                occupied.add((x, y))
                chosen.append((x, y))
                if len(chosen) >= limit:
                    return chosen
    return chosen


def defense_atoms(board, breaches, support_shields, weak_left):
    atoms = [
        ("fortress_basefire", _fortress_basefire()),
        ("anchor", _anchor_only()),
    ]
    if breaches:
        repair_tiles = _bounded_breach_turret_tiles(board, breaches, limit=3)
        for count in range(1, len(repair_tiles) + 1):
            atoms.append((
                f"breach_turret_{count}",
                [("build", DF, x, y) for x, y in repair_tiles[:count]],
            ))
        atoms.append(("reactive", _reactive(breaches, board.cfg)))
    atoms.append(("empty", []))
    return atoms


# fortress tiles (build ops) — cached; used so the cannon lane/corridor account for the funnel our
# persistence builds each turn (not just the CURRENTLY-realized board), keeping sim==live consistent.
_FORTRESS_TILES = None


def fortress_tiles():
    global _FORTRESS_TILES
    if _FORTRESS_TILES is None:
        _FORTRESS_TILES = {(op[2], op[3]) for op in fortress_plan() if op[0] == "build"}
    return _FORTRESS_TILES


# ---------------------------------------------------------------------------
# #6 offense: least-damage-lane scout cannon + shielded corridor + banked dump.
# ---------------------------------------------------------------------------
def _resolved_walls(board, enemy_pred):
    """Our near-future board (current structs ∪ the persisted fortress) ∪ predicted enemy structs —
    the wall set the cannon's own wave will actually path across."""
    src = enemy_pred if enemy_pred is not None else board.opp_structs
    walls = {(s.x, s.y) for s in board.my_structs}
    walls |= fortress_tiles()
    for s in src:
        walls.add((s.x, s.y))
    return walls, src


def _best_offense_lane(board, enemy_pred):
    """Min enemy-turret-damage spawn tile for OUR scouts vs the resolved (fortress-included) board."""
    cfg = board.cfg
    walls, src = _resolved_walls(board, enemy_pred)
    cov = lanes.turret_coverage(src, cfg, player=2)
    res = lanes.least_damage_lane(walls, cov, lanes.my_spawn_tiles())
    if res is None:
        return [14, 0], [13, 0]
    tile = list(res[0])
    alt = [27 - tile[0], tile[1]]  # mirror as the alternate prong
    return tile, alt


def _demolisher_lane(board, enemy_pred):
    """Return a productive Demolisher spawn, or None when no stationary target is reachable."""
    # A predicted simultaneous build is not an existing target.  Require public stationary state;
    # predicted structures still contribute to path risk below, but never manufacture feasibility.
    targets = board.opp_structs
    stat = board.cfg.stat(EI, False)
    if stat.dmg_struct <= 0.0 or stat.attack_range <= 0.0:
        return None
    walls, projected = _resolved_walls(board, enemy_pred)
    coverage = lanes.turret_coverage(projected, board.cfg, player=2)
    result = lanes.productive_stationary_lane(
        walls, coverage, lanes.my_spawn_tiles(), targets, stat.attack_range)
    return list(result[0]) if result is not None else None


def predicted_mobile_threat(board, params):
    """High-confidence wave signal for Interceptor feasibility.

    A single affordable mobile is ordinary economy, not a forecast.  In the absence of recent
    observed spawns, reuse the existing config-relative flood-size threshold and require that many
    affordable harmful units in the current bank.
    """
    if (bool(getattr(board, "observed_mobile_threat", False))
            or bool(getattr(board, "predicted_mobile_wave", False))):
        return True
    available = finite_number(board.opp_mp, 0.0, lower=0.0)
    min_wave = max(2, bounded_count(params.opponent.get("flood_min_scouts", 8), 4096))
    for unit in (PI, EI):
        stat = board.cfg.stat(unit, False)
        cost = finite_number(stat.cost_mp, 0.0, lower=0.0)
        harmful = (stat.breach_damage > 0.0 or stat.dmg_mobile > 0.0
                   or stat.dmg_struct > 0.0 or stat.self_destruct_mobile > 0.0
                   or stat.self_destruct_struct > 0.0)
        if (harmful and cost > 0.0
                and bounded_affordable(available, cost, min_wave) >= min_wave):
            return True
    return False


def cannon_candidate(board, params, enemy_pred, cannon_threshold):
    """Task A: a genuinely LETHAL banked shielded scout cannon.

    (a) build a lane-aligned DISPOSABLE support corridor beside the wave's exit path (each support
        shields the wave once; shields carry to the enemy turrets), (b) fire only once MP has been
        BANKED past `cannon_threshold` (an ESCALATING gate, computed per-wave in algo_strategy), and
        (c) aim the FULL wave at the min-path-damage lane vs the predicted enemy board. The exact sim
        applies the corridor's shields in the rollout, so a wave that truly breaches scores high and
        the search commits it; below threshold the cannon isn't offered and the search banks.
    Returns (label, defense_ops, offense_ops) or None. Geometry/thresholds are all params-tunable."""
    cfg = board.cfg
    o = params.offense
    cap = mobile_cap(params)
    sc = finite_number(cfg.stat(PI, False).cost_mp, 0.0, lower=0.0)
    if sc <= 0:
        return None
    mp = finite_number(board.my_mp, 0.0, lower=0.0)
    if mp < cannon_threshold:
        return None
    aff_sc = bounded_affordable(mp, sc, cap)
    # v6 config-RELATIVE min wave size: max(absolute anti-dribble floor, a number of scouts equal to
    # some turns-of-MP-income) so a rich economy doesn't dribble tiny waves (jpaulson auto-scale).
    # min_income_mult defaults to 0 -> reduces to the plain absolute floor (v4-identical).
    min_scouts = max(1, bounded_count(o.get("cannon_min_scouts", 6), cap))
    mim = finite_number(o.get("cannon_min_income_mult", 0.0), 0.0, lower=0.0)
    if mim > 0:
        min_scouts = max(min_scouts, int(round(mim * cfg.mp_income(board.turn))))
    if aff_sc < min_scouts:
        return None

    walls, src = _resolved_walls(board, enemy_pred)
    cov = lanes.turret_coverage(src, cfg, player=2)
    res = lanes.least_damage_lane(walls, cov, lanes.my_spawn_tiles())
    tile = list(res[0]) if res is not None else [14, 0]

    # corridor beside the wave's own exit path (base supports = cheap +shield_per_unit each)
    n_corr = bounded_count(o.get("cannon_corridor", 3), 64)
    def_ops = list(fortress_plan())
    if n_corr > 0:
        up = bool(o.get("cannon_upgraded", False))
        srng = cfg.stat(EF, up).shield_range
        path = lanes.scout_path(walls, (tile[0], tile[1]))
        corr = lanes.support_corridor_tiles(walls, path, n_corr, srng)
        disposable = bool(o.get("cannon_disposable", True))
        for (cx, cy) in corr:
            def_ops.append(("build", EF, cx, cy))
            if up:
                def_ops.append(("upg", None, cx, cy))
            if disposable:
                def_ops.append(("rm", None, cx, cy))

    commit = finite_number(o.get("cannon_commit_frac", 1.0), 1.0, lower=0.0, upper=1.0)
    # This is an anti-dribble floor on the COMMITTED wave, not merely the affordable bank.
    n = min(aff_sc, max(min_scouts, int(round(commit * aff_sc))))
    off_ops = [("deploy", PI, tile[0], tile[1], n)]
    return "cannon", def_ops, off_ops


def offense_atoms(board, params, enemy_pred=None, cannon_threshold=1e18):
    cfg = board.cfg
    e = params.enumeration
    o = params.offense
    cap = mobile_cap(params)
    mp = finite_number(board.my_mp, 0.0, lower=0.0)
    sc = finite_number(cfg.stat(PI, False).cost_mp, 0.0, lower=0.0)
    dc = finite_number(cfg.stat(EI, False).cost_mp, 0.0, lower=0.0)
    ic = finite_number(cfg.stat(SI, False).cost_mp, 0.0, lower=0.0)
    aff_sc = bounded_affordable(mp, sc, cap)
    aff_dc = bounded_affordable(mp, dc, cap)
    aff_ic = bounded_affordable(mp, ic, cap)

    atoms = [("hold", [])]
    if mp < e["min_attack_mp"]:
        return atoms, [14, 0]

    main, alt = _best_offense_lane(board, enemy_pred)
    demo_lane = _demolisher_lane(board, enemy_pred)

    # bank discipline: when we are ACCUMULATING toward a cannon (mp below the escalating threshold),
    # suppress the small scout/demo pokes that "dribble and die" so the search banks (picks hold)
    # instead of feeding the enemy funnel — the elite commit-don't-dribble behaviour. Tunable.
    banking = mp < cannon_threshold and o.get("bank_suppress_pokes", True)

    if not banking:
        if aff_sc >= 1:
            atoms.append(("scout_lane", [("deploy", PI, main[0], main[1], aff_sc)]))
            atoms.append(("scout_alt", [("deploy", PI, alt[0], alt[1], aff_sc)]))
            if aff_sc >= 4:
                half = max(1, aff_sc // 2)
                atoms.append(("twoprong", [("deploy", PI, main[0], main[1], half),
                                           ("deploy", PI, alt[0], alt[1], half)]))
        if demo_lane is not None and aff_dc >= 2:
            atoms.append(("demo_lane", [("deploy", EI, demo_lane[0], demo_lane[1], aff_dc)]))
        if demo_lane is not None and aff_dc >= 1 and aff_sc >= 1:
            nd = min(bounded_count(e["mixed_demo_count"], cap), aff_dc)
            rest = bounded_affordable(mp - nd * dc, sc, cap - nd)
            if rest >= 1:
                atoms.append(("mixed", [("deploy", EI, demo_lane[0], demo_lane[1], nd),
                                        ("deploy", PI, main[0], main[1], rest)]))
    # DEFENSIVE interceptors aimed at the corner lanes (kill the 5-hp demolisher line that
    # out-ranges our turrets). Kept even while banking — it is defense, not a dribble poke. The
    # search picks them only when the sim shows they cut breaches (vs adv_demo).
    if aff_ic >= 2 and predicted_mobile_threat(board, params):
        atoms.append(("intercept", [("deploy", SI, 4, 9, max(1, aff_ic // 2)),
                                    ("deploy", SI, 23, 9, max(1, aff_ic // 2))]))
    return atoms, main


# ---------------------------------------------------------------------------
# product + hand-built shielded-cannon combos
# ---------------------------------------------------------------------------
_DEF_PRIO = {
    "fortress_basefire": 0,
    "breach_turret_1": 1,
    "breach_turret_2": 1,
    "breach_turret_3": 1,
    "reactive": 2,
    "cannon": 3,
    "anchor": 4,
    "empty": 5,
}
_OFF_PRIO = {"hold": 0, "cannon": 0, "scout_lane": 1, "mixed": 2,
             "demo_lane": 3, "scout_alt": 4, "twoprong": 5, "intercept": 6}


def enumerate_candidates(board, params, breaches, support_shields, enemy_pred=None,
                         cannon_threshold=1e18):
    # weaker enemy side -> aim offense there / harden our mirror side
    left_w = sum(1 for s in board.opp_structs if s.t == DF and s.x < 14)
    right_w = sum(1 for s in board.opp_structs if s.t == DF and s.x >= 14)
    # my weaker flank (fewer turrets) -> where the enemy will attack; harden it
    my_left = sum(1 for s in board.my_structs if s.t == DF and s.x < 14)
    my_right = sum(1 for s in board.my_structs if s.t == DF and s.x >= 14)
    my_weak_left = my_left <= my_right

    defs = defense_atoms(board, breaches, support_shields, my_weak_left)
    offs, main_lane = offense_atoms(board, params, enemy_pred, cannon_threshold)

    cands = []
    seen = set()

    def _add(dname, dops, oname, oops, prio=None):
        key = (tuple(dops), tuple(oops))
        if key in seen:
            return
        seen.add(key)
        if prio is None:
            prio = (_DEF_PRIO.get(dname, 9), _OFF_PRIO.get(oname, 9))
        cands.append((prio, Candidate(dops, oops, f"{dname}+{oname}")))

    # Task A: the lethal banked shielded cannon FIRST (top priority so it always survives the cap).
    if support_shields:
        cc = cannon_candidate(board, params, enemy_pred, cannon_threshold)
        if cc is not None:
            _, cdef, coff = cc
            _add("cannon", cdef, "cannon", coff, prio=(0, 0))

    for dname, dops in defs:
        for oname, oops in offs:
            _add(dname, dops, oname, oops)

    cands.sort(key=lambda z: z[0])
    cands = [c for _, c in cands]
    cap = bounded_count(params.enumeration["max_candidates"], 512)
    return cands[:cap]
