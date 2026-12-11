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
from dataclasses import dataclass

from .adapter import (FF, EF, DF, PI, EI, SI, MY_EDGE,
                      attack_path_length)
from . import lanes
from .safety import bounded_affordable, bounded_count, finite_number, mobile_cap


class Candidate:
    __slots__ = ("defense_ops", "offense_ops", "label", "corridor_release_tiles",
                 "door_cycle_action", "door_cycle_turn", "door_cycle_unit",
                 "door_route_key", "door_spawn", "immediate_probe_source",
                 "late_scoring_breaches", "late_scoring_frames")

    def __init__(self, defense_ops, offense_ops, label):
        self.defense_ops = defense_ops
        self.offense_ops = offense_ops
        self.label = label
        self.corridor_release_tiles = set()
        self.door_cycle_action = None
        self.door_cycle_turn = None
        self.door_cycle_unit = None
        self.door_route_key = None
        self.door_spawn = None
        self.immediate_probe_source = None
        self.late_scoring_breaches = 0
        self.late_scoring_frames = 10000


@dataclass(frozen=True)
class SupportedDemolisherSiege:
    """One deterministic, config-priced EI first-contact opportunity."""

    spawn: tuple[int, int]
    path: tuple[tuple[int, int], ...]
    support_tiles: tuple[tuple[int, int], ...]
    shield_per_unit: float
    arb: object
    safe_lateral_dwell: int
    safe_lateral_material: float


# ---------------------------------------------------------------------------
# #2  The wall-funnel fortress. Priority-ordered: corner survival -> flank
# side-band turret ladders (each preceded by a protecting front wall) -> upgrade
# the killzone -> fill the front wall (channeling) -> deep upgrades + depth line.
# Symmetric so an adaptive lane-picker faces turrets on whichever seam it takes.
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# Fortress layout mode (v91): "funnel" is the verified default; "castle" is an
# archetype-gated alternative for dense turret-wall opponents (mew-family /
# fortress-economy bots).  algo_strategy latches the mode once per game via a
# state-based detector; every fortress_plan() call site then serves the active
# layout.  NEVER switched on opponent identity, only on observed board state.
# ---------------------------------------------------------------------------
_FORTRESS_MODE = "funnel"


def set_fortress_mode(mode):
    """Switch the fortress layout ('funnel' | 'castle').  Invalidates tile caches."""
    global _FORTRESS_MODE, _FORTRESS_TILES
    mode = "castle" if mode == "castle" else "funnel"
    if mode != _FORTRESS_MODE:
        _FORTRESS_MODE = mode
        _FORTRESS_TILES = None


def get_fortress_mode():
    return _FORTRESS_MODE


def fortress_plan():
    if _FORTRESS_MODE == "castle":
        return fortress_plan_castle()
    return fortress_plan_funnel()


def fortress_plan_castle():
    """Dense-wall layout, v91b: two corner castles + an early support farm.

    HISTORY: v91a was the §5i mid-map keep with 1sp sacrificial corners.  It
    was tried and CLEANLY FALSIFIED vs dwei_mew1 (0-2 at t24 instead of t42:
    the naked corners conceded 8/11/15 breaches on waves 2/3/4, while the keep
    at x=10-17 never fired a shot — mew's crunches never cross mid-map — and
    its ~48sp consumed everything the corners freed, so supports still starved).
    Out-defending mid-game crunch waves is NECESSARY to live long enough to
    out-penetrate; only the funnel's upgraded corner clusters do that.

    v91b therefore keeps the funnel's PROVEN corner survival + corner killzone
    tiers verbatim and instead amputates the funnel's long TAIL — V-arms,
    center front, throat guards, mirrored right killzone, deep upgrades — which
    a pure corner-cruncher never touches.  The tail SP (~120sp of walls,
    turrets and upgrades) is what actually funds the shield diagonal (pulled
    far forward here) and the corridor-aware support ramp appended in
    algo_strategy, toward 26+ scout waves carrying 600+ shield (the proven
    win condition: 26 @ 533 shield scored 7-8 breaches on mew's intact wall)."""
    ops = [
        # --- Tier 0: corner survival, identical to the funnel's proven opening ---
        ("build", FF, 0, 13), ("build", FF, 27, 13), ("build", FF, 26, 13),
        ("build", DF, 2, 12),
        ("build", DF, 3, 10), ("build", DF, 4, 10),
        ("build", DF, 25, 11), ("build", DF, 26, 12),
        ("build", FF, 1, 13), ("build", FF, 1, 12), ("build", FF, 2, 11),
        # --- Tier 0.5: DEEP-ROW corner turrets (v92, geometry-lab proven + user
        #     "move the turrets up").  3 UPGRADED turrets on each breach row hit
        #     mew's shielded corner crunch POINT-BLANK as it funnels to (26,13)/
        #     (0,13): lab result 0 loss vs the real t12-t42 waves, where the
        #     set-back killzone let 23-shield scouts tank the ranged fire and
        #     breach (t12: 9, t18: 11 conceded — the "unavoidable" early ~20hp).
        #     Placed right after corner survival so they are funded first; no
        #     breaches here means no reinforcement churn, freeing SP for supports. ---
        ("build", DF, 23, 13), ("build", DF, 24, 13), ("build", DF, 25, 13),
        ("build", DF, 2, 13), ("build", DF, 3, 13), ("build", DF, 4, 13),
        ("upg", None, 23, 13), ("upg", None, 24, 13), ("upg", None, 25, 13),
        ("upg", None, 2, 13), ("upg", None, 3, 13), ("upg", None, 4, 13),
        # --- Tier 1: corner killzones + tanked corner walls (blank the crunches) ---
        ("build", DF, 6, 10), ("build", DF, 4, 9), ("build", DF, 7, 9),
        ("build", DF, 25, 12), ("build", DF, 5, 8),
        ("upg", None, 2, 12), ("upg", None, 3, 10), ("upg", None, 4, 10),
        ("upg", None, 25, 11), ("upg", None, 26, 12),
        ("upg", None, 0, 13), ("upg", None, 1, 13), ("upg", None, 1, 12),
        ("upg", None, 27, 13), ("upg", None, 26, 13),
        # --- Tier 2: shield diagonal, pulled FAR forward vs the funnel (the
        #     amputated tail's SP lands here — this is the castle's point) ---
        ("build", EF, 8, 8), ("build", EF, 9, 7), ("build", EF, 10, 6), ("build", EF, 11, 5),
        ("build", EF, 12, 4), ("build", EF, 13, 3), ("build", EF, 14, 2),
        ("upg", None, 8, 8), ("upg", None, 9, 7), ("upg", None, 10, 6), ("upg", None, 11, 5),
        ("upg", None, 12, 4), ("upg", None, 13, 3), ("upg", None, 14, 2),
        # NOTE: a 2nd shield row was tried (v92, "increase supports") and REVERTED
        # — vs mew's SP budget the extra BUILDS stole SP from UPGRADES (5 built /
        # 1 upgraded / 370 shield vs the deep-row's 7 upgraded / 789), weakening
        # the strikes (13 pts / mew@17 vs 23 pts / mew@7).  Shield comes from
        # UPGRADED supports, and we are SP-capped at ~7 upgraded; more raw
        # supports only dilute.  Keep the single upgraded diagonal.
        # --- Tier 2.5: CORNER CORRIDOR (v92, user-directed): a 2nd upgraded
        #     turret row one step behind the deep-row breach line, both corners.
        #     Adds killzone DEPTH so the late escalated waves (t30+) that chew the
        #     deep-row are shot again on the way through (geometry lab: t36 breach
        #     19->14).  Placed AFTER the support diagonal so it does not dilute the
        #     shield upgrades (offense first); builds only when SP allows. ---
        ("build", DF, 22, 12), ("build", DF, 23, 12),
        ("build", DF, 4, 12), ("build", DF, 5, 12),
        ("upg", None, 22, 12), ("upg", None, 23, 12),
        ("upg", None, 4, 12), ("upg", None, 5, 12),
        # --- Tier 3: deepen the corner killzones ---
        ("upg", None, 6, 10), ("upg", None, 4, 9), ("upg", None, 7, 9), ("upg", None, 25, 12),
        ("build", FF, 3, 11), ("build", FF, 4, 11), ("build", FF, 24, 12),
        ("upg", None, 5, 8),
        ("upg", None, 2, 11), ("upg", None, 3, 11), ("upg", None, 4, 11),
        ("upg", None, 24, 12),
    ]
    # NOTE (v92): the user's "wall the whole scoring edge except one launch hole"
    # gauntlet is EFFECTIVELY the funnel's V-arms — the right scoring edge
    # (14+y, y) IS the funnel right-arm wall line — so center-attacking opponents
    # (which do NOT latch castle) already run that gauntlet in the default funnel.
    # The castle deliberately amputates it because mew is corner-only, and the
    # geometry lab confirmed edge walls are inert vs mew's crunch (19->19).  So it
    # is NOT re-added here.
    return ops


def fortress_plan_funnel():
    """Replay-exact elite cannon rail with one leased launch door.

    Both 2k+ winners in the 2026-06-06 replay pair used the same opening and
    construction order: two upgraded endpoint walls, eighteen base-range
    Destructors (including the inner half of the future door), one upgraded
    support aligned to that door, then a completed front rail and a redundant
    second rail.  The door is the pair ``(8, 12)/(8, 13)``; it is normally
    occupied and is temporarily leased by ``AlgoStrategy`` for exactly one
    action phase.  Keeping the geometry here and the temporal lease in the
    controller makes self-trapping impossible without weakening the quiet-turn
    defense.

    Ordering is strategic: at the competition costs the first 22 build/upgrade
    actions consume the exact 40-SP opening, the support build consumes the
    next affordable 4 SP, its upgrade precedes further rail growth, and the
    remaining front gaps are closed before the second row expands.
    """
    ops = [
        # Replay-exact 40-SP opening (action turn 0 in both elite games).
        ("build", FF, 0, 13), ("build", FF, 27, 13),
        ("build", DF, 8, 12), ("build", DF, 8, 13),
        ("build", DF, 1, 13), ("build", DF, 3, 13),
        ("build", DF, 5, 13), ("build", DF, 7, 13),
        ("build", DF, 20, 13), ("build", DF, 22, 13),
        ("build", DF, 24, 13), ("build", DF, 26, 13),
        ("build", DF, 9, 13), ("build", DF, 11, 13),
        ("build", DF, 13, 13), ("build", DF, 14, 13),
        ("build", DF, 16, 13), ("build", DF, 18, 13),
        ("build", DF, 21, 13), ("build", DF, 25, 13),
        ("upg", None, 0, 13), ("upg", None, 27, 13),

        # The wave must pass through the shield field instead of being routed
        # away from it.  Build then upgrade before buying any more rail cells.
        ("build", EF, 9, 11), ("upg", None, 9, 11),

        # Common front-rail fill order from the two elite traces.
        ("build", DF, 2, 13),
        ("build", DF, 4, 13), ("build", DF, 6, 13),
        ("build", DF, 10, 13), ("build", DF, 12, 13),
        ("build", DF, 15, 13), ("build", DF, 17, 13),
        ("build", DF, 19, 13), ("build", DF, 23, 13),

        # One later upgraded support is the complete support budget.  The elite
        # bot built many more; this pair captures the supported aperture while
        # preserving the user's turret-dominant SP economy.
        ("build", EF, 9, 10), ("upg", None, 9, 10),

        # Redundant second rail, outside-in as observed.  (8,12) was seeded in
        # the opening and is removed together with (8,13) only for a real wave.
        ("build", DF, 1, 12), ("build", DF, 26, 12),
        ("build", DF, 2, 12), ("build", DF, 25, 12),
        ("build", DF, 3, 12), ("build", DF, 24, 12),
        ("build", DF, 4, 12), ("build", DF, 23, 12),
        ("build", DF, 5, 12), ("build", DF, 22, 12),
        ("build", DF, 6, 12), ("build", DF, 21, 12),
        ("build", DF, 7, 12), ("build", DF, 20, 12),
        ("build", DF, 9, 12), ("build", DF, 19, 12),
        ("build", DF, 10, 12), ("build", DF, 18, 12),
        ("build", DF, 11, 12), ("build", DF, 17, 12),
        ("build", DF, 12, 12), ("build", DF, 16, 12),
        ("build", DF, 13, 12), ("build", DF, 15, 12),
        ("build", DF, 14, 12),
    ]
    return ops


def sp_overflow_plan():
    """Turn every post-rail SP surplus into route-covering gun depth.

    The first eight cells are the old overflow row.  The second tier is the
    mirrored manual defense that held every supported Flint-style EI packet;
    the final tier fills uncovered descent bands without occupying a deployment
    edge.  This generic sink remains base-range only.  Upgrades are reserved for
    observed contact/reinforcement logic: applying the old static upgrade at
    ``(4, 10)`` reduced the exact post-breach worst-route coverage from 250 to
    245 despite having no evidence that this was the attacked route.
    """
    positions = [
        # Replay-observed third-row depth on the side Tiger repeatedly attacked,
        # then its mirror.  These cells preserve the x=8 door/support pocket.
        (22, 11), (21, 11), (5, 11), (6, 11),
        (23, 10), (20, 10), (4, 10), (7, 10),
        # Further base-range route depth.  No static Destructor upgrades: the
        # 4.5 range is the point of the overlapping rail.
        # Keep x=8,y=5..11 empty: it is the persistent approach to the leased
        # two-cell door, with supports offset at x=9.
        (24, 9), (19, 9), (3, 9), (11, 9),
        (21, 8), (17, 8), (6, 8), (10, 8),
        (20, 7), (15, 7), (7, 7), (12, 7),
        (18, 6), (14, 6), (9, 6),
    ]
    return [('build', DF, x, y) for x, y in positions]


def _skeleton():
    return fortress_plan()


def _base_range_fortress():
    """Keep fortress geometry while preserving every base structure's range."""
    return [op for op in fortress_plan() if op[0] != "upg"]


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


def defense_atoms(board, breaches, support_shields, weak_left):
    atoms = [
        ("fortress", _skeleton()),
        ("base_range", _base_range_fortress()),
        ("anchor", _anchor_only()),
    ]
    if breaches:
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


def supported_demolisher_siege(board, count, max_supports=2):
    """Return the best live EI range-arbitrage lane, including support shield.

    The catalogue's scout lane is not a reliable EI lane: a slower 5-HP packet
    has different first-contact geometry, and banking used to suppress the EI
    row entirely.  This bounded scan prices every legal friendly edge spawn,
    at most two already-built or affordable path supports, and the target's
    *live* HP.  It is deterministic and returns only genuinely productive
    contact; callers can therefore prioritize it without admitting a blind
    demolisher dump.
    """
    count = max(0, int(count))
    max_supports = max(0, min(2, int(max_supports)))
    if count < 4 or max_supports <= 0:
        return None

    occupied = {(int(x), int(y)) for x, y in board.occupied}
    own_occupied = {(int(s.x), int(s.y)) for s in board.my_structs}
    existing = sorted(
        (s for s in board.my_structs if int(s.t) == EF),
        key=lambda s: (int(s.x), int(s.y)),
    )
    support_base = board.cfg.stat(EF, False)
    support_up = board.cfg.stat(EF, True)
    build_cost = finite_number(
        getattr(support_base, "cost_sp", 0.0), 0.0, lower=0.0)
    try:
        upgrade_cost = finite_number(
            support_base.upgrade_cost(), 0.0, lower=0.0)
    except (AttributeError, TypeError):
        upgrade_cost = 0.0
    per_support_cost = build_cost + upgrade_cost
    open_slots = max(0, max_supports - len(existing))
    if per_support_cost > 0.0:
        open_slots = min(open_slots, int(finite_number(
            board.my_sp, 0.0, lower=0.0) // per_support_cost))
    else:
        open_slots = 0

    shield_range = finite_number(
        getattr(support_up, "shield_range", 0.0), 0.0, lower=0.0)
    preferred = {(24, 10): 0, (23, 10): 1}
    choices = []
    for raw_spawn in sorted(MY_EDGE):
        spawn = (int(raw_spawn[0]), int(raw_spawn[1]))
        if spawn in occupied or attack_path_length(own_occupied, spawn) is None:
            continue
        full_path = tuple((int(x), int(y)) for x, y in lanes.scout_path(
            occupied, spawn))
        if not full_path:
            continue

        contact_probe = lanes.demolisher_range_arb(
            spawn, full_path, board.opp_structs, board.cfg, count=count,
            shield_per_unit=0.0)
        if contact_probe.contact_index is None:
            continue
        contact_path = full_path[:contact_probe.contact_index + 1]

        shield = 0.0
        support_rows = []
        for support in existing:
            stat = board.cfg.stat(EF, bool(getattr(support, "up", False)))
            radius = finite_number(
                getattr(stat, "shield_range", 0.0), 0.0, lower=0.0)
            radius2 = radius * radius + 1.0e-9
            first_index = next((index for index, (x, y) in enumerate(contact_path)
                                if ((int(support.x) - x) ** 2
                                    + (int(support.y) - y) ** 2 <= radius2)), None)
            if first_index is None:
                continue
            amount = finite_number(
                getattr(stat, "shield_per_unit", 0.0), 0.0, lower=0.0)
            amount += finite_number(
                getattr(stat, "shield_bonus_per_y", 0.0), 0.0, lower=0.0) \
                * int(support.y)
            if amount > 0.0:
                support_rows.append((-amount, first_index, int(support.x),
                                     int(support.y), amount))
        support_rows.sort()
        selected_supports = support_rows[:max_supports]
        supporting = len(selected_supports)
        shield = sum(row[4] for row in selected_supports)

        new_tiles = ()
        lane_open_slots = min(open_slots, max_supports - supporting)
        if lane_open_slots > 0 and shield_range > 0.0:
            new_tiles = tuple(lanes.support_corridor_tiles(
                occupied, contact_path, lane_open_slots, shield_range, max_y=13))
            for _x, y in new_tiles:
                supporting += 1
                shield += finite_number(
                    getattr(support_up, "shield_per_unit", 0.0),
                    0.0, lower=0.0)
                shield += finite_number(
                    getattr(support_up, "shield_bonus_per_y", 0.0),
                    0.0, lower=0.0) * int(y)
        if supporting <= 0 or shield <= 0.0:
            continue

        arb = lanes.demolisher_range_arb(
            spawn, full_path, board.opp_structs, board.cfg, count=count,
            shield_per_unit=shield)
        if not arb.productive:
            continue
        dwell = (lanes.demolisher_safe_lateral_dwell(
            full_path, board.opp_structs, board.cfg,
            start_index=arb.contact_index or 0,
            attackers=arb.post_contact_survivors,
            contact_attackers=arb.survivors)
                 if arb.post_contact_survivors > 0
                 else lanes.SafeLateralDwell(0, 0.0))
        # Flint's shelf cells are only a deterministic tie-break.  Live target
        # debt/range value always chooses the lane first.
        tie = preferred.get(spawn, 2)
        choices.append((
            -int(dwell.steps), -float(dwell.target_material),
            -float(arb.score), -float(arb.progress),
            -int(bool(arb.safe_contact)), float(arb.pre_contact_exposure),
            float(arb.contact_exposure), len(full_path), tie, spawn,
            full_path, new_tiles, shield, arb, dwell,
        ))
    if not choices:
        return None
    (_dwell, _dwell_material, _score, _progress, _safe, _pre, _contact,
     _length, _tie, spawn, path, support_tiles, shield, arb, dwell) = min(choices)
    return SupportedDemolisherSiege(
        spawn=spawn, path=tuple(path),
        support_tiles=tuple(support_tiles),
        shield_per_unit=float(shield), arb=arb,
        safe_lateral_dwell=int(dwell.steps),
        safe_lateral_material=float(dwell.target_material))


def _echelon_atom(board, enemy_pred, main, aff_sc):
    """Two-echelon scout wave (user-proposed 2026-07-17): a vanguard third launched on
    a strictly SHORTER path self-destructs on the blocking structure inside the action
    phase, and the main body arriving frames later runs through the opening before any
    between-turn repair is possible.  Offered as an ordinary candidate row; the exact
    simulation prices it (self-destructs and mid-phase re-pathing are modelled)."""
    walls, _src = _resolved_walls(board, enemy_pred)
    main = (int(main[0]), int(main[1]))
    main_path = lanes.scout_path(walls, main)
    if not main_path:
        return None
    best = None
    for tile in lanes.my_spawn_tiles():
        tile = (int(tile[0]), int(tile[1]))
        if tile == main or tile in board.occupied:
            continue
        if (tile[0] < 14) != (main[0] < 14):
            continue  # same flank: both echelons share one lane and target edge
        path = lanes.scout_path(walls, tile)
        if not path or len(path) > len(main_path) - 3:
            continue
        if best is None or len(path) < best[1]:
            best = (tile, len(path))
    if best is None:
        return None
    vanguard = max(3, aff_sc // 3)
    body = aff_sc - vanguard
    if body < 6:
        return None
    return ("echelon", [("deploy", PI, best[0][0], best[0][1], vanguard),
                        ("deploy", PI, main[0], main[1], body)])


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
    n_corr = min(2, bounded_count(o.get("cannon_corridor", 2), 64))
    def_ops = list(fortress_plan())
    if n_corr > 0:
        # The live config makes the upgrade free and expands shield range from
        # 2.5 to 7 while adding Y-scaled shield.  A base support is dominated.
        up = True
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
        if aff_dc >= 2:
            atoms.append(("demo_lane", [("deploy", EI, main[0], main[1], aff_dc)]))
        if aff_sc >= 9:
            echelon = _echelon_atom(board, enemy_pred, main, aff_sc)
            if echelon is not None:
                atoms.append(echelon)
        # Same-turn demolisher+scout waves are intentionally NOT offered: scouts
        # outrun demolishers, so the scouts arrive unshielded by the demo screen and
        # the wave dies piecewise (user-banned 2026-07-17).  Sequenced turns (demo
        # siege, then scouts through the opening) remain the supported combination.
    # DEFENSIVE interceptors aimed at the corner lanes (kill the 5-hp demolisher line that
    # out-ranges our turrets). Kept even while banking — it is defense, not a dribble poke. The
    # search picks them only when the sim shows they cut breaches (vs adv_demo).
    if aff_ic >= 2:
        atoms.append(("intercept", [("deploy", SI, 4, 9, max(1, aff_ic // 2)),
                                    ("deploy", SI, 23, 9, max(1, aff_ic // 2))]))
    return atoms, main


# ---------------------------------------------------------------------------
# product + hand-built shielded-cannon combos
# ---------------------------------------------------------------------------
_DEF_PRIO = {"fortress": 0, "base_range": 1, "reactive": 2,
             "cannon": 3, "anchor": 4, "empty": 5}
_OFF_PRIO = {"hold": 0, "demo_lane": 0, "cannon": 1, "scout_lane": 2,
             "mixed": 3, "echelon": 3, "scout_alt": 4, "twoprong": 5,
             "intercept": 6}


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
