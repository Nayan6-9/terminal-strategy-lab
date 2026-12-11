"""Candidate generation for the special-config turret fortress.

Emits candidate plans = (defense_ops, offense_ops) where each op list is PRIORITY-ORDERED and
placed greedily-while-affordable by adapter.resolve_my_plan. Costs/affordability are read from
the live config there; geometry (tile coordinates) is the strategy surface. hold-all-MP and
do-nothing-defense are always present so bank-vs-commit is emergent (no hardcoded EV threshold).

The special config gives the base turret a 4.5 range and makes its upgrade a shorter-range,
high-damage killzone tool.  The permanent defense therefore keeps cheap walls as *routing*
pieces and puts the SP priority on a mirrored, selectively-upgraded turret core.  Every cost,
damage, range, shield amount, and affordability decision is still supplied by the live config.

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
# The turret fortress is deliberately described as symmetric pairs instead of a hand-written
# left half.  That prevents early-SP ordering from silently creating a default weak flank.
# Coordinates are strategy geometry, not unit stats; ring selection below is range-aware.
# ---------------------------------------------------------------------------
def _mirror(x):
    return 27 - x


def _pair_tiles(left_tiles):
    """Expand canonical left-side tile coordinates to ordered left/right mirror pairs."""
    out = []
    for x, y in left_tiles:
        out.append((x, y))
        rx = _mirror(x)
        if rx != x:
            out.append((rx, y))
    return out


def _turret_range(cfg):
    """Read the base-turret coverage radius; missing config selects the conservative ring."""
    if cfg is None:
        return 0.0
    try:
        return finite_number(cfg.stat(DF, False).attack_range, 0.0, lower=0.0)
    except Exception:
        return 0.0


def _range_ring(cfg):
    """Base-turret coverage ring, augmented when live coverage misses a funnel bend.

    The high-damage upgrades intentionally stay in the close throat: special's upgrade loses
    range, so upgrading every wide coverage turret would create gaps rather than a killzone.
    """
    # A 4.5-radius base turret can cover the same incoming lane from several staggered deep
    # squares.  This second layer keeps coverage after a cheap 40-HP funnel tile is destroyed;
    # it is deliberately broad base fire, while only the focus throat trades range for damage.
    ring = [(6, 9), (8, 7), (9, 10), (7, 10), (5, 9), (2, 11),
            (10, 8), (11, 7), (6, 8)]
    attack_range = _turret_range(cfg)
    # (10, 10) is the outer bend feeding the left throat; its mirror is covered identically.
    # Measure coverage directly from the config instead of comparing against a remembered range.
    bend = (10, 10)
    covered = any((x - bend[0]) ** 2 + (y - bend[1]) ** 2
                  <= attack_range * attack_range + 1e-9
                  for x, y in _pair_tiles(ring))
    if not covered:
        ring.extend(((5, 9), (7, 8)))
    return _pair_tiles(ring)


def _upgrade_is_killzone_gain(cfg):
    """Whether this config's turret upgrade is a real mobile-killzone upgrade.

    Some Terminal configs use turret upgrades mostly for durability/range.  The special
    rules instead exchange some coverage for a large walker-damage gain, so it is correct
    to buy a few symmetric upgrades immediately rather than let a wall-only opening absorb
    the first scout flood.  The comparison is deliberately between live stats, not a
    remembered 5->16 event constant.
    """
    if cfg is None:
        return False
    try:
        base = cfg.stat(DF, False)
        upgraded = cfg.stat(DF, True)
        return (getattr(base, "upgrade", None) is not None
                and finite_number(upgraded.dmg_mobile, 0.0, lower=0.0)
                > finite_number(base.dmg_mobile, 0.0, lower=0.0))
    except Exception:
        return False


def fortress_focus_turret_tiles(cfg=None):
    """Close, upgrade-worthy turret throat.  Kept mirrored for every config."""
    # The special 4.5-range base platforms sit in staggered, *deep* bands rather than a
    # front-hugging line.  Their overlapping discs cover every top-edge entry path; upgrades
    # concentrate 16 damage at two bends of that same path.  Coordinates are paired so neither
    # half of the board offers a cheaper flank.
    return tuple(_pair_tiles(((10, 12), (7, 11), (4, 10), (3, 12))))


def fortress_turret_tiles(cfg=None):
    """All permanent turret tiles, in SP priority order (focus first, wide coverage second)."""
    focus = list(fortress_focus_turret_tiles(cfg))
    return tuple(focus + [xy for xy in _range_ring(cfg) if xy not in set(focus)])


def fortress_plan(cfg=None):
    """Return the cumulative special fortress in config-aware turret-ring form.

    The 4.5 native range uses the compact baseline ring.  If an event changes that range the
    wide base-turret ring expands/shrinks, while the protected upgraded throat remains symmetric.
    Walls are deliberately never upgraded here: they are cheap, replaceable path funnels, not
    the defensive investment.
    """
    ops = []

    def build_pair(unit, left_tiles):
        for x, y in _pair_tiles(left_tiles):
            ops.append(("build", unit, x, y))

    def upgrade_pair(left_tiles):
        for x, y in left_tiles:
            rx = _mirror(x)
            # Keep mirror upgrades atomic in the resolver.  Special's 4-SP DF upgrade can
            # otherwise consume the last four opening SP on one flank and leave its mirror base.
            ops.append(("upg_pair", None, x, y, rx, y))

    # Tier 0: establish all base 4.5-range firing positions first.  At the special opening SP,
    # buying six damage upgrades before a single funnel wall left a porous eight-turret island;
    # the base turrets already out-range scouts, so this produces immediate board coverage.
    for pair in (((10, 12),), ((7, 11),), ((4, 10),), ((3, 12),)):
        build_pair(DF, pair)

    # Tier 1: under the special rules the upgrade's walker damage is the immediate survival
    # asset.  We make the two central pairs lethal immediately, then spend the remaining opening
    # SP on eight mirrored corner/funnel plugs.  That is a deliberate balance: an all-upgrade
    # opening leaves a 40-HP-free, path-wide hole for the first scout flood; an all-wall opening
    # leaves only 5-damage turrets.  The mix remains symmetric and derives the upgrade decision
    # from the live damage stats.
    if _upgrade_is_killzone_gain(cfg):
        upgrade_pair(((10, 12),))
        upgrade_pair(((4, 10),))

    # Tier 2: inexpensive symmetric outer plugs and V arms steer both flanks into the throat.
    build_pair(FF, ((0, 13), (1, 13), (2, 12), (5, 11)))
    # Preserve enough SP to buy this whole mirrored upgrade pair on the next affordable turn;
    # a one-sided 4-SP upgrade is a permanent exploitable flank on special's asymmetric upgrade.
    if _upgrade_is_killzone_gain(cfg):
        upgrade_pair(((7, 11),))
    # These two outer corner plugs are the only wall upgrades: special's live upgrade object
    # triples their HP for the live upgrade cost, buying the killzone another firing cycle after
    # a cheap base wall would be chipped away.  The remaining walls stay disposable funnels, so
    # turret investment remains the primary structure budget.
    upgrade_pair(((0, 13),))
    upgrade_pair(((1, 13),))
    # Leave the mirrored (10,6)/(17,6) throat openings empty.  Closing that last pair cuts
    # every bottom edge from its target edge; these two legal channels instead route mobiles
    # through the adjacent upgraded turret pairs.
    build_pair(FF, ((6, 10), (7, 9), (8, 8), (9, 7),
                    (12, 5), (13, 4)))

    # Tier 3: retain base 4.5-range coverage on the outside; do not shrink these by upgrading.
    focused = set(fortress_focus_turret_tiles(cfg))
    for x, y in fortress_turret_tiles(cfg):
        if (x, y) not in focused:
            ops.append(("build", DF, x, y))

    # Tier 4: low-cost rear funnel seals; all walls remain deliberately base-level.
    build_pair(FF, ((3, 11), (4, 11), (5, 10), (11, 5), (12, 4), (13, 3)))

    # Tier 5: complete the high-damage, close-range throat.  These are upgrades rather than
    # new turrets, so the earlier base-ring coverage remains intact.  The three opening pairs
    # are harmless no-ops here when they were already upgraded at Tier 1.
    for pair in (((10, 12),), ((7, 11),), ((4, 10),), ((3, 12),)):
        upgrade_pair(pair)
    return ops


def fortress_core_plan(cfg=None):
    """The opening core required before a row may defer its permanent defense.

    In the special damage-upgrade branch this is eight native-range bases, two upgraded throat
    pairs, eight mirrored plugs, and the reserved third throat pair.  It is a literal prefix of
    the full plan, so affordability and live replay retain exactly the same order.
    """
    plan = fortress_plan(cfg)
    core_len = 19 if _upgrade_is_killzone_gain(cfg) else 16
    return plan[:core_len]


def _skeleton(cfg=None):
    return fortress_plan(cfg)


def _anchor_only(cfg=None):
    # a short, cheap prefix (corner survival + funnel start) for the earliest turns
    return fortress_plan(cfg)[:12]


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
    # The repair must be purchasable while a breach is still actionable.  Inserting it after the
    # opening core (rather than after every outer-ring/tail operation) makes a selected reactive
    # row materially different from ordinary fortress construction under scarce SP.
    full_plan = fortress_plan(cfg)
    core = fortress_core_plan(cfg)
    ops = list(core)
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
    ops.extend(full_plan[len(core):])
    return ops


def _fortress_complete(board):
    """Whether all planned permanent builds and paired killzone upgrades are real."""
    by_pos = {(s.x, s.y): s for s in board.my_structs}
    for op in fortress_plan(board.cfg):
        if op[0] == "build" and (op[2], op[3]) not in by_pos:
            return False
        if op[0] == "upg_pair":
            for xy in ((op[2], op[3]), (op[4], op[5])):
                s = by_pos.get(xy)
                if s is None or not s.up:
                    return False
    return True


def defense_atoms(board, breaches, support_shields, weak_left):
    # Until the fortress is physically complete, `anchor`/`empty` are accidental omissions of
    # the primary defensive asset—not meaningful alternatives.  Enforce the turret core through
    # scored candidate rows instead of reintroducing hard5's unmodelled post-search sweep.
    complete = _fortress_complete(board)
    atoms = [("fortress", _skeleton(board.cfg))]
    if breaches:
        atoms.append(("reactive", _reactive(breaches, board.cfg)))
    if complete:
        atoms.append(("anchor", _anchor_only(board.cfg)))
        atoms.append(("empty", []))
    return atoms


# fortress tiles (build ops) — cached; used so the cannon lane/corridor account for the funnel our
# persistence builds each turn (not just the CURRENTLY-realized board), keeping sim==live consistent.
_FORTRESS_TILES = {}


def fortress_tiles(cfg=None):
    """Built fortress squares for lane planning, cached by the live base-turret range."""
    key = round(_turret_range(cfg), 4)
    tiles = _FORTRESS_TILES.get(key)
    if tiles is None:
        tiles = {(op[2], op[3]) for op in fortress_plan(cfg) if op[0] == "build"}
        _FORTRESS_TILES[key] = tiles
    return tiles


# ---------------------------------------------------------------------------
# #6 offense: least-damage-lane scout cannon + shielded corridor + banked dump.
# ---------------------------------------------------------------------------
def _resolved_walls(board, enemy_pred):
    """Our near-future board (current structs ∪ the persisted fortress) ∪ predicted enemy structs —
    the wall set the cannon's own wave will actually path across."""
    src = enemy_pred if enemy_pred is not None else board.opp_structs
    walls = {(s.x, s.y) for s in board.my_structs}
    walls |= fortress_tiles(board.cfg)
    for s in src:
        walls.add((s.x, s.y))
    return walls, src


def _best_offense_lane(board, enemy_pred):
    """Min enemy-turret-damage spawn tile for OUR scouts vs the resolved (fortress-included) board."""
    cfg = board.cfg
    walls, src = _resolved_walls(board, enemy_pred)
    cov = lanes.turret_coverage(src, cfg, player=2)
    res = lanes.least_damage_lane(walls, cov, lanes.my_spawn_tiles())
    # A sealed path self-destructs at no breach value.  Do not silently substitute a fixed
    # launcher: enemy structures (or a future fortress edit) can also seal it.
    if res is None or not res[2]:
        return None, None
    tile = list(res[0])
    alt = [27 - tile[0], tile[1]]  # mirror as the alternate prong
    return tile, alt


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
    if res is None or not res[2]:
        return None
    tile = list(res[0])

    # Corridor beside the wave's own exit path.  `cannon_corridor` was tuned as a count at
    # `cannon_shield_ref`; normalize it by the LIVE base-support shield so a balance patch that
    # weakens each support buys enough supports to preserve the intended scout effective HP.
    # The cap keeps malformed configs and a near-zero shield value from exploding candidates.
    up = bool(o.get("cannon_upgraded", False))
    shield = finite_number(cfg.stat(EF, up).shield_per_unit, 0.0, lower=0.0)
    ref_shield = finite_number(o.get("cannon_shield_ref", shield), shield, lower=0.0)
    ref_count = bounded_count(o.get("cannon_corridor", 1), 64)
    corr_cap = bounded_count(o.get("cannon_corridor_max", max(1, ref_count)), 64)
    if shield <= 0.0:
        n_corr = 0
    else:
        # ceil avoids losing a whole point of carried shield due to fractional rounding.
        n_corr = int((ref_count * ref_shield + shield - 1e-9) // shield)
        n_corr = max(0, min(corr_cap, n_corr))
    def_ops = list(fortress_plan(cfg))
    if n_corr > 0:
        srng = cfg.stat(EF, up).shield_range
        path = lanes.scout_path(walls, (tile[0], tile[1]))
        # A support beside the original path may still be a one-tile articulation point after a
        # funnel is completed.  Keep each prefix only if the selected cannon spawn still reaches
        # its target edge with those support walls present.
        def _keeps_cannon_lane_open(proposed):
            _dmg, reached, _plen = lanes.path_damage(walls | set(proposed), cov, tuple(tile))
            return reached

        corr = lanes.support_corridor_tiles(walls, path, n_corr, srng,
                                            accept=_keeps_cannon_lane_open)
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

    if not banking and main is not None:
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
            nd = min(bounded_count(e["mixed_demo_count"], cap), aff_dc)
            rest = bounded_affordable(mp - nd * dc, sc, cap - nd)
            if rest >= 1:
                atoms.append(("mixed", [("deploy", EI, main[0], main[1], nd),
                                        ("deploy", PI, main[0], main[1], rest)]))
        # Special's cheaper demolisher is a real siege asset, not just the old two-demo escort.
        # This keeps an explicit high-count demo/scout candidate; each count is calculated from
        # the live MP costs, so an event can rebalance either mobile without stale wave sizes.
        if aff_dc >= 3 and aff_sc >= 1:
            siege_demos = max(2, (2 * aff_dc + 2) // 3)
            siege_demos = min(aff_dc, siege_demos)
            siege_scouts = bounded_affordable(mp - siege_demos * dc, sc, cap - siege_demos)
            if siege_scouts >= 1:
                atoms.append(("siege_mixed", [("deploy", EI, main[0], main[1], siege_demos),
                                               ("deploy", PI, main[0], main[1], siege_scouts)]))
    # A bounded interceptor screen is a response to a plausible demolisher/scout bank, not an
    # all-MP default.  The old `aff_ic // 2` per flank spent essentially every MP every turn and
    # prevented a winning cannon.  Normalize its capacity against the live SI damage so the
    # special 15-damage screen preserves the 20-damage reference kill capacity.
    frac = finite_number(e.get("interceptor_frac", 0.25), 0.25, lower=0.0, upper=1.0)
    i_cap = bounded_count(e.get("interceptor_cap", 8), cap)
    si_dmg = finite_number(cfg.stat(SI, False).dmg_mobile, 0.0, lower=0.0)
    dmg_ref = finite_number(params.jpaulson.get("intercept_dmg_ref", si_dmg), si_dmg,
                            lower=0.0)
    dmg_scale = (dmg_ref / si_dmg) if si_dmg > 1e-9 and dmg_ref > 0.0 else 1.0
    screen_total = min(i_cap, bounded_count(round(aff_ic * frac * dmg_scale), i_cap))
    # Do not consume our own cannon bank just because an interceptor row exists.  A screen is
    # useful against an OBSERVED enemy bank/wave; against ordinary per-turn probes the upgraded
    # turret throat is the cheaper defense.  Use the live MP-income curve as the bank unit so
    # this remains valid when the special economy changes.
    income = finite_number(cfg.mp_income(board.turn), 0.0, lower=0.0)
    bank_mult = finite_number(e.get("interceptor_threat_income_mult", 2.0), 2.0,
                               lower=0.0)
    observed = bounded_count(e.get("interceptor_observed_scouts", 0), cap)
    observed_min = bounded_count(e.get("interceptor_observed_min", 3), cap)
    enemy_banked = (income > 0.0 and
                    finite_number(board.opp_mp, 0.0, lower=0.0) + 1e-9 >= bank_mult * income)
    # Continuous scout rampers spend before the resource snapshot and therefore never look
    # banked.  Their recent observed wave count is live evidence for a screen; it only admits
    # this row, leaving all counts cost- and damage-relative below.
    if screen_total >= 2 and (not banking or enemy_banked or observed >= observed_min):
        left_n = screen_total // 2
        atoms.append(("intercept", [("deploy", SI, 4, 9, left_n),
                                    ("deploy", SI, 23, 9, screen_total - left_n)]))
    return atoms, main


# ---------------------------------------------------------------------------
# product + hand-built shielded-cannon combos
# ---------------------------------------------------------------------------
_DEF_PRIO = {"fortress": 0, "reactive": 1, "cannon": 2, "anchor": 3, "empty": 4}
_OFF_PRIO = {"hold": 0, "cannon": 0, "scout_lane": 1, "siege_mixed": 2,
             "mixed": 3, "demo_lane": 4, "scout_alt": 5, "twoprong": 6, "intercept": 7}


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
