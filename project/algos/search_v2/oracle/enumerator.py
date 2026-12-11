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
        ("build", DF, 3, 10), ("build", DF, 4, 10),
        ("build", DF, 25, 11), ("build", DF, 26, 12),
        ("build", FF, 1, 12), ("build", FF, 2, 11),
        # --- Tier 1: V-funnel arms (deny flank descent -> no deep-lane breaches) ---
        ("build", FF, 6, 11), ("build", FF, 7, 10), ("build", FF, 8, 9), ("build", FF, 9, 8),
        ("build", FF, 10, 7), ("build", FF, 11, 6), ("build", FF, 12, 5), ("build", FF, 13, 4),
        ("build", FF, 17, 3), ("build", FF, 18, 4), ("build", FF, 19, 5), ("build", FF, 20, 6),
        ("build", FF, 21, 7), ("build", FF, 22, 8), ("build", FF, 23, 9), ("build", FF, 24, 10),
        ("build", FF, 14, 3), ("build", FF, 15, 3), ("build", FF, 16, 3),
        # --- Tier 2: inner-left killzone turrets + right-corner cluster ---
        ("build", DF, 6, 10), ("build", DF, 4, 9), ("build", DF, 7, 9),
        ("build", DF, 25, 12), ("build", DF, 5, 8),
        ("upg", None, 3, 10), ("upg", None, 4, 10), ("upg", None, 25, 11), ("upg", None, 26, 12),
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


def _anchor_only():
    # a short, cheap prefix (corner survival + funnel start) for the earliest turns
    return fortress_plan()[:20]


def _reactive(breaches):
    # #10: fortress base + a small depth cluster per breached lane (turret behind a covering wall),
    # so a lane the attacker actually broke gets extra iron on top of the funnel.
    ops = list(fortress_plan())
    seen = set()
    for (bx, by) in breaches:
        cy = min(max(by, 4), 11)
        for (px, py) in ((bx, cy), (bx - 1, cy), (bx + 1, cy)):
            if not (0 <= px <= 27) or (px, py) in seen:
                continue
            if px < 13 - py or px > 14 + py or py > 12:  # in-bounds bottom half
                continue
            seen.add((px, py))
            ops.append(("build", DF, px, py))
            ops.append(("upg", None, px, py))
    return ops


def defense_atoms(board, breaches, support_shields, weak_left):
    atoms = [
        ("fortress", _skeleton()),
        ("anchor", _anchor_only()),
    ]
    if breaches:
        atoms.append(("reactive", _reactive(breaches)))
    atoms.append(("empty", []))
    return atoms


# ---------------------------------------------------------------------------
# #6 offense: least-damage-lane scout cannon + shielded corridor + banked dump.
# ---------------------------------------------------------------------------
def _best_offense_lane(board, enemy_pred):
    """Min turret-damage spawn tile for OUR scouts vs the predicted enemy fortress."""
    cfg = board.cfg
    src = enemy_pred if enemy_pred is not None else board.opp_structs
    walls = {(s.x, s.y) for s in board.my_structs}
    for s in src:
        walls.add((s.x, s.y))
    cov = lanes.turret_coverage(src, cfg, player=2)
    res = lanes.least_damage_lane(walls, cov, lanes.my_spawn_tiles())
    if res is None:
        return [14, 0], [13, 0]
    tile = list(res[0])
    alt = [27 - tile[0], tile[1]]  # mirror as the alternate prong
    return tile, alt


def offense_atoms(board, params, enemy_pred=None):
    cfg = board.cfg
    e = params.enumeration
    mp = board.my_mp
    sc = cfg.stat(PI, False).cost_mp
    dc = cfg.stat(EI, False).cost_mp
    ic = cfg.stat(SI, False).cost_mp
    aff_sc = int(mp // sc) if sc > 0 else 0
    aff_dc = int(mp // dc) if dc > 0 else 0
    aff_ic = int(mp // ic) if ic > 0 else 0

    atoms = [("hold", [])]
    if mp < e["min_attack_mp"]:
        return atoms, [14, 0]

    main, alt = _best_offense_lane(board, enemy_pred)

    if aff_sc >= 1:
        atoms.append(("scout_lane", [("deploy", PI, main[0], main[1], aff_sc)]))
        atoms.append(("scout_alt", [("deploy", PI, alt[0], alt[1], aff_sc)]))
        if aff_sc >= 4:
            half = max(1, aff_sc // 2)
            atoms.append(("twoprong", [("deploy", PI, main[0], main[1], half),
                                       ("deploy", PI, alt[0], alt[1], half)]))
    if aff_dc >= 2:
        atoms.append(("demo_lane", [("deploy", EI, main[0], main[1], aff_dc)]))
    if aff_dc >= 1 and aff_sc >= 1:
        nd = min(e["mixed_demo_count"], aff_dc)
        rest = int((mp - nd * dc) // sc)
        if rest >= 1:
            atoms.append(("mixed", [("deploy", EI, main[0], main[1], nd),
                                    ("deploy", PI, main[0], main[1], rest)]))
    # DEFENSIVE interceptors aimed at the corner lanes (kill the 5-hp demolisher line that
    # out-ranges our turrets). Unlike v1's fixed-center "screen" no-op, these sit on the corner
    # approaches; the search picks them only when the sim shows they cut breaches (vs adv_demo).
    if aff_ic >= 2:
        atoms.append(("intercept", [("deploy", SI, 4, 9, max(1, aff_ic // 2)),
                                    ("deploy", SI, 23, 9, max(1, aff_ic // 2))]))
    return atoms, main


# ---------------------------------------------------------------------------
# product + hand-built shielded-cannon combos
# ---------------------------------------------------------------------------
_DEF_PRIO = {"fortress": 0, "reactive": 1, "cannon": 2, "anchor": 3, "empty": 4}
_OFF_PRIO = {"hold": 0, "scout_lane": 1, "cannon_dump": 1, "cannon_dumpL": 1, "mixed": 2,
             "demo_lane": 3, "scout_alt": 4, "twoprong": 5, "intercept": 6}


def enumerate_candidates(board, params, breaches, support_shields, enemy_pred=None):
    # weaker enemy side -> aim offense there / harden our mirror side
    left_w = sum(1 for s in board.opp_structs if s.t == DF and s.x < 14)
    right_w = sum(1 for s in board.opp_structs if s.t == DF and s.x >= 14)
    # my weaker flank (fewer turrets) -> where the enemy will attack; harden it
    my_left = sum(1 for s in board.my_structs if s.t == DF and s.x < 14)
    my_right = sum(1 for s in board.my_structs if s.t == DF and s.x >= 14)
    my_weak_left = my_left <= my_right

    defs = defense_atoms(board, breaches, support_shields, my_weak_left)
    offs, main_lane = offense_atoms(board, params, enemy_pred)

    cands = []
    seen = set()

    def _add(dname, dops, oname, oops):
        key = (tuple(dops), tuple(oops))
        if key in seen:
            return
        seen.add(key)
        prio = (_DEF_PRIO.get(dname, 9), _OFF_PRIO.get(oname, 9))
        cands.append((prio, Candidate(dops, oops, f"{dname}+{oname}")))

    for dname, dops in defs:
        for oname, oops in offs:
            _add(dname, dops, oname, oops)

    # #6c: shielded scout-cannon — the fortress already carries a support shield diagonal down the
    # center-bottom exit, so dump ALL scouts through it ([14,0]/[13,0]) where they exit SHIELDED.
    # Only meaningful once MP is banked enough to afford a wave.
    if support_shields:
        sc = board.cfg.stat(PI, False).cost_mp
        aff_sc = int(board.my_mp // sc) if sc > 0 else 0
        if aff_sc >= 4:
            base = list(fortress_plan())
            _add("cannon", base, "cannon_dump", [("deploy", PI, 14, 0, aff_sc)])
            _add("cannon", base, "cannon_dumpL", [("deploy", PI, 13, 0, aff_sc)])

    cands.sort(key=lambda z: z[0])
    cands = [c for _, c in cands]
    cap = params.enumeration["max_candidates"]
    return cands[:cap]
