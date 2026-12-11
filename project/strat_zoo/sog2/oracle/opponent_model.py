"""Opponent model (search_v2 — improvements #1, #4, #5, #7).

Two products, both CRN/seed-fixed so every candidate is scored against an identical column set:
  (1) predicted enemy DEFENSE board — now DENSITY-DRIVEN (#4): a dense-turret opponent is
      classified as a fortress and its full turret band materialized from OBSERVED density (not a
      fixed +2), so our offense paths through a realistic fortress and doomed pokes score
      correctly-bad (banking then wins the argmax).
  (2) a CRN list of enemy MOBILE samples: the KEY column is a best-response least-damage-lane
      SHIELDED scout rush vs OUR current board (#1 cheaper variant), plus alternate lanes, a
      forecast-flood column sized to projected peak MP (#7), a no-offense column, and a demo push.
      Sampled scouts carry an initial shield (#5) since every elite shields its scout cannon.

Enemy = sim player 2, spawns top edges. Geometry bottom-player-relative; config-relative stats.
"""
from __future__ import annotations
from .adapter import (SSpec, MSpec, FF, EF, DF, PI, EI, SI, _NEW_BASE,
                      _affordable_pair, _upgrade_costs)
from . import lanes
from .defense_bias import defense_bias
from .safety import DEFAULT_MOBILE_CAP, bounded_count, finite_number, mobile_cap
from .precompute import THREAT_COLUMN_SKELETONS


class OppSample:
    __slots__ = ("mobiles", "sp_left", "mp_left", "label", "adversarial", "belief_weight")

    def __init__(self, mobiles, sp_left, mp_left, label, adversarial=False, belief_weight=1.0):
        self.mobiles, self.sp_left, self.mp_left = mobiles, sp_left, mp_left
        self.label = label
        self.adversarial = adversarial
        self.belief_weight = float(belief_weight)


# enemy-side candidate turret tiles (their front band, y>=14), symmetric, front-first so the
# predicted fortress materializes where our scouts actually pass.
_PRED_DEF_TILES = [
    (3, 15), (24, 15), (13, 15), (14, 15),
    (5, 15), (22, 15), (8, 15), (19, 15),
    (0, 14), (27, 14), (1, 14), (26, 14),
    (7, 16), (20, 16), (10, 16), (17, 16),
    (11, 15), (16, 15), (13, 16), (14, 16),
    (4, 16), (23, 16), (6, 15), (21, 15),
]


def predict_defense(board, params):
    """Return predicted defense plus both resource pools remaining for enemy threat columns."""
    cfg = board.cfg
    o = params.opponent
    structs = [SSpec(s.x, s.y, s.t, s.up, s.hp, 2, s.rm, s.hint) for s in board.opp_structs]
    occ = {(s.x, s.y) for s in structs}
    observed_turrets = sum(1 for s in board.opp_structs if s.t == DF)
    base_turret = cfg.stat(DF, False)

    # #4: density-driven target — a dense-turret fortress keeps building; predict its fill.
    frac = finite_number(o.get("pred_density_frac", 0.6), 0.6, lower=0.0, upper=8.0)
    cap = bounded_count(o.get("pred_def_max_turrets", 14), len(_PRED_DEF_TILES))
    n_min = bounded_count(o.get("pred_def_min_turrets", 1), len(_PRED_DEF_TILES))
    n_target = min(cap, int(round(observed_turrets * frac)) + n_min)
    # cap by predicted enemy SP (they earn 4/round) so the projection stays plausible
    sp = finite_number(board.opp_sp + cfg.sp_per_round, 0.0, lower=0.0)
    mp = finite_number(board.opp_mp, 0.0, lower=0.0)
    hint = _NEW_BASE
    n = 0
    # Never invent an upgraded form in a config that omits an upgrade declaration.
    up = observed_turrets >= o.get("fortress_turret_thresh", 8) and bool(base_turret.upgrade)
    for (x, y) in _PRED_DEF_TILES:
        if n >= n_target:
            break
        if (x, y) in occ:
            continue
        cost_sp = finite_number(base_turret.cost_sp, 0.0, lower=0.0)
        cost_mp = finite_number(base_turret.cost_mp, 0.0, lower=0.0)
        if up:
            upgrade_sp, upgrade_mp = _upgrade_costs(base_turret)
            cost_sp += upgrade_sp
            cost_mp += upgrade_mp
        if _affordable_pair(sp, mp, cost_sp, cost_mp, 1) <= 0:
            break
        structs.append(SSpec(x, y, DF, up, cfg.full_hp(DF, up), 2, False, hint))
        hint += 1
        occ.add((x, y))
        sp -= cost_sp
        mp -= cost_mp
        n += 1
    return structs, round(max(sp, 0.0), 4), round(max(mp, 0.0), 4)


def _rush(cfg, tile, unit, count, sp, mp, shield=0.0, cap=DEFAULT_MOBILE_CAP):
    cap = max(1, bounded_count(cap, 4096))
    stats = cfg.stat(unit, False)
    cost_sp = finite_number(stats.cost_sp, 0.0, lower=0.0)
    cost_mp = finite_number(stats.cost_mp, 0.0, lower=0.0)
    sp = finite_number(sp, 0.0, lower=0.0)
    mp = finite_number(mp, 0.0, lower=0.0)
    n = min(bounded_count(count, cap), _affordable_pair(sp, mp, cost_sp, cost_mp, cap))
    if n <= 0:
        return [], sp, mp
    hint = _NEW_BASE
    mobs = []
    for _ in range(n):
        mobs.append(MSpec(tile[0], tile[1], unit, cfg.full_hp(unit, False), 2, hint, shield))
        hint += 1
    return mobs, round(sp - n * cost_sp, 4), round(mp - n * cost_mp, 4)


def _split_scouts(cfg, tiles, sp, mp, per_tile, shield=0.0, cap=DEFAULT_MOBILE_CAP):
    """Small split scout ping, capped by both live resource pools and unit costs."""
    cap = max(1, bounded_count(cap, 4096))
    stats = cfg.stat(PI, False)
    cost_sp = finite_number(stats.cost_sp, 0.0, lower=0.0)
    cost_mp = finite_number(stats.cost_mp, 0.0, lower=0.0)
    sp = finite_number(sp, 0.0, lower=0.0)
    mp = finite_number(mp, 0.0, lower=0.0)
    if not tiles:
        return [], sp, mp
    hint = _NEW_BASE
    mobs = []
    left_sp, left_mp = sp, mp
    for t in tiles:
        room = cap - len(mobs)
        if room <= 0:
            break
        n = min(bounded_count(per_tile, room),
                _affordable_pair(left_sp, left_mp, cost_sp, cost_mp, room))
        for _ in range(max(0, n)):
            mobs.append(MSpec(t[0], t[1], PI, cfg.full_hp(PI, False), 2, hint, shield))
            hint += 1
            left_sp -= cost_sp
            left_mp -= cost_mp
    return mobs, round(left_sp, 4), round(left_mp, 4)


def _my_walls_and_cov(board):
    """Our current committed board -> (walls set, our turret coverage) for the enemy lane finder."""
    walls = {(s.x, s.y) for s in board.my_structs}
    for s in board.opp_structs:
        walls.add((s.x, s.y))
    cov = lanes.turret_coverage(board.my_structs, board.cfg, player=1)
    return walls, cov


def sample_opponents(board, params, available_sp=None, available_mp=None):
    """CRN enemy macro-action set for the per-turn matrix game.

    The returned list is both the belief support for EV and the belief-independent threat set for
    the worst-case floor. Belief weights are used only by EV; the floor always mins over every
    returned macro-action.
    """
    cfg = board.cfg
    # Static CRN column identities are initialized once; only their state-dependent payloads
    # (lane, count, resources) are built per turn.  Keeping this explicit is the hook for a
    # future column expert/gate without compromising the shared-column guarantee.
    column_kinds = frozenset(THREAT_COLUMN_SKELETONS)
    o = params.opponent
    bw = o.get("belief_weights", {})
    db = getattr(params, "_defense_bias_cache", None)
    if db is None:
        db = defense_bias(cfg, params)
    full_mp_lanes = db >= params.defense_bias.get("full_mp_lane_min_bias", 0.05)
    cap = mobile_cap(params)
    sp = finite_number(board.opp_sp if available_sp is None else available_sp, 0.0, lower=0.0)
    mp = finite_number(board.opp_mp if available_mp is None else available_mp, 0.0, lower=0.0)
    scout = cfg.stat(PI, False)
    demo = cfg.stat(EI, False)
    sc_sp, sc_mp = finite_number(scout.cost_sp, 0.0, lower=0.0), finite_number(scout.cost_mp, 0.0, lower=0.0)
    dc_sp, dc_mp = finite_number(demo.cost_sp, 0.0, lower=0.0), finite_number(demo.cost_mp, 0.0, lower=0.0)
    can_scout = _affordable_pair(sp, mp, sc_sp, sc_mp, 1) > 0
    can_demo = _affordable_pair(sp, mp, dc_sp, dc_mp, 1) > 0
    shield = finite_number(o.get("sample_scout_shield", 0.0), 0.0, lower=0.0)
    if shield <= 0:
        # default: ~2 base supports' worth of shield (config-relative)
        shield = 2.0 * cfg.stat(EF, False).shield_per_unit

    walls, cov = _my_walls_and_cov(board)
    spawn_tiles = lanes.enemy_spawn_tiles()

    # rank the enemy's lanes by damage-taken vs OUR board; the min-damage lane is their best response
    ranked = []
    for t in spawn_tiles:
        if t in walls:
            continue
        dmg, reached, plen = lanes.path_damage(walls, cov, t)
        ranked.append(((0 if reached else 1, round(dmg, 3), -plen), t))
    ranked.sort(key=lambda z: z[0])
    n_lanes = bounded_count(o.get("n_lane_samples", 3), len(spawn_tiles))
    top_lanes = [t for _, t in ranked[:n_lanes]]
    if not top_lanes:
        top_lanes = [(0, 14), (27, 14)]

    samples = []
    # (0) Belief prior: best-response lane at a plausible attack fraction. Keeping this first
    # preserves v7's cheap phase-1 cull behavior while phase 2 builds the full matrix.
    if can_scout and "belief_prior" in column_kinds:
        attack_frac = finite_number(o.get("opp_attack_mp_frac", 0.9), 0.9,
                                    lower=0.0, upper=1.0)
        psp, pmp = sp * attack_frac, mp * attack_frac
        planned = _affordable_pair(psp, pmp, sc_sp, sc_mp, cap)
        mobs, sl, ml = _rush(cfg, top_lanes[0], PI, planned, sp, mp, shield, cap)
        samples.append(OppSample(mobs, sl, ml, "belief_prior_br_lane", adversarial=True,
                                 belief_weight=bw.get("prior_br_lane", 0.42)))
    else:
        samples.append(OppSample([], sp, mp, "belief_prior_none",
                                 belief_weight=bw.get("prior_none", 0.42)))

    if not o.get("adversarial", True):
        return _dedup(samples)

    # Threat set required by search_v8:
    # - no-attack/bank
    if "bank" in column_kinds:
        samples.append(OppSample([], sp, mp, "threat_bank", belief_weight=bw.get("bank", 0.18)))

    # - scout rush from each key lane, sized by the belief attack fraction
    for i, t in enumerate(top_lanes):
        if can_scout and "scout_lane" in column_kinds:
            attack_frac = finite_number(o.get("opp_attack_mp_frac", 0.9), 0.9,
                                        lower=0.0, upper=1.0)
            psp = sp if full_mp_lanes else sp * attack_frac
            pmp = mp if full_mp_lanes else mp * attack_frac
            planned = _affordable_pair(psp, pmp, sc_sp, sc_mp, cap)
            mobs, sl, ml = _rush(cfg, t, PI, planned, sp, mp, shield, cap)
            samples.append(OppSample(mobs, sl, ml, f"threat_scout_lane{i}", adversarial=True,
                                     belief_weight=bw.get("scout_lane", 0.10)))

    # - demolisher line at the current attack-depth lane
    if can_demo and "demo_depth" in column_kinds:
        planned = _affordable_pair(sp, mp, dc_sp, dc_mp, cap)
        mobs, sl, ml = _rush(cfg, top_lanes[0], EI, planned, sp, mp, cap=cap)
        samples.append(OppSample(mobs, sl, ml, "threat_demo_depth", adversarial=True,
                                 belief_weight=bw.get("demo_depth", 0.08)))

    # - both-corner ping
    if can_scout and "both_corner_ping" in column_kinds:
        left_corner = min(spawn_tiles, key=lambda t: (t[0], t[1]))
        right_corner = max(spawn_tiles, key=lambda t: (t[0], -t[1]))
        mobs, sl, ml = _split_scouts(cfg, [left_corner, right_corner], sp, mp,
                                 o.get("corner_ping_scouts", 1), shield, cap)
        if mobs:
            samples.append(OppSample(mobs, sl, ml, "threat_both_corner_ping", adversarial=True,
                                     belief_weight=bw.get("both_corner_ping", 0.05)))

    # - max-MP shielded wave at the least-damage lane
    if can_scout and "maxmp_wave" in column_kinds:
        planned = _affordable_pair(sp, mp, sc_sp, sc_mp, cap)
        mobs, sl, ml = _rush(cfg, top_lanes[0], PI, planned, sp, mp, shield, cap)
        samples.append(OppSample(mobs, sl, ml, "threat_maxmp_shielded_wave", adversarial=True,
                                 belief_weight=bw.get("maxmp_wave", 0.07)))

    # Keep v7's forecast flood as an additional explicit threat if the config/economy implies one.
    horizon = bounded_count(o.get("forecast_turns", 3), 32)
    peak_sp = sp + horizon * cfg.sp_per_round
    peak_mp = cfg.project_mp(mp, board.turn, horizon)
    flood_count = _affordable_pair(peak_sp, peak_mp, sc_sp, sc_mp, cap)
    if "forecast_flood" in column_kinds and flood_count >= bounded_count(o.get("flood_min_scouts", 8), cap):
        mobs, sl, ml = _rush(cfg, top_lanes[0], PI, flood_count,
                             peak_sp, peak_mp, shield, cap)
        samples.append(OppSample(mobs, sl, ml, "threat_forecast_flood", adversarial=True,
                                 belief_weight=bw.get("forecast_flood", 0.04)))

    return _dedup(samples)


def _dedup(samples):
    uniq = []
    seen = {}
    for s in samples:
        key = (tuple((m.x, m.y, m.t, round(m.shield, 1)) for m in s.mobiles),
               round(s.sp_left, 4), round(s.mp_left, 4))
        if key in seen:
            prev = uniq[seen[key]]
            prev.belief_weight += s.belief_weight
            prev.adversarial = prev.adversarial or s.adversarial
            if s.label.startswith("threat_") and not prev.label.startswith("threat_"):
                prev.label = s.label
            continue
        seen[key] = len(uniq)
        uniq.append(s)
    return uniq
