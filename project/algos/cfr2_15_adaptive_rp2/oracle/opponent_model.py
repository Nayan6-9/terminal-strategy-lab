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
from math import ceil
from .adapter import SSpec, MSpec, FF, EF, DF, PI, EI, SI, _NEW_BASE
from . import lanes
from .defense_bias import defense_bias
from .safety import (DEFAULT_MOBILE_CAP, bounded_affordable, bounded_count, finite_number,
                     mobile_cap)


class OppSample:
    __slots__ = ("mobiles", "mp_left", "label", "adversarial", "belief_weight",
                 "structures", "sp_left", "motif")

    def __init__(self, mobiles, mp_left, label, adversarial=False, belief_weight=1.0,
                 structures=None, sp_left=None, motif=None):
        self.mobiles = mobiles
        self.mp_left = mp_left
        self.label = label
        self.adversarial = adversarial
        self.belief_weight = float(belief_weight)
        self.structures = structures
        self.sp_left = sp_left
        self.motif = str(motif or label)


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
    """Return (enemy_structs incl. density-driven predicted additions, enemy_sp_left)."""
    cfg = board.cfg
    o = params.opponent
    structs = [SSpec(s.x, s.y, s.t, s.up, s.hp, 2, s.rm, s.hint) for s in board.opp_structs]
    occ = {(s.x, s.y) for s in structs}
    observed_turrets = sum(1 for s in board.opp_structs if s.t == DF)
    tcost = finite_number(cfg.stat(DF, False).cost_sp, 0.0, lower=0.0)

    # #4: density-driven target — a dense-turret fortress keeps building; predict its fill.
    frac = finite_number(o.get("pred_density_frac", 0.6), 0.6, lower=0.0, upper=8.0)
    cap = bounded_count(o.get("pred_def_max_turrets", 14), len(_PRED_DEF_TILES))
    n_min = bounded_count(o.get("pred_def_min_turrets", 1), len(_PRED_DEF_TILES))
    n_target = min(cap, int(round(observed_turrets * frac)) + n_min)
    # cap by predicted enemy SP (they earn 4/round) so the projection stays plausible
    sp = finite_number(board.opp_sp + cfg.sp_per_round, 0.0, lower=0.0)
    hint = _NEW_BASE
    n = 0
    up = observed_turrets >= o.get("fortress_turret_thresh", 8)  # upgraded fill if fortress
    if tcost <= 0.0:
        return structs, round(max(sp, 0.0), 4)
    for (x, y) in _PRED_DEF_TILES:
        if n >= n_target:
            break
        if (x, y) in occ:
            continue
        cost = finite_number(cfg.stat(DF, up).cost_sp if up else tcost, 0.0, lower=0.0)
        if cost <= 0.0:
            break
        if sp + 1e-9 < cost:
            break
        structs.append(SSpec(x, y, DF, up, cfg.full_hp(DF, up), 2, False, hint))
        hint += 1
        occ.add((x, y))
        sp -= cost
        n += 1
    return structs, round(max(sp, 0.0), 4)


def _rush(cfg, tile, unit, count, mp, shield=0.0, cap=DEFAULT_MOBILE_CAP):
    cap = max(1, bounded_count(cap, 4096))
    cost = finite_number(cfg.stat(unit, False).cost_mp, 0.0, lower=0.0)
    mp = finite_number(mp, 0.0, lower=0.0)
    if cost <= 0:
        return [], mp
    n = min(bounded_count(count, cap), bounded_affordable(mp, cost, cap))
    if n <= 0:
        return [], mp
    hint = _NEW_BASE
    mobs = []
    for _ in range(n):
        mobs.append(MSpec(tile[0], tile[1], unit, cfg.full_hp(unit, False), 2, hint, shield))
        hint += 1
    return mobs, round(mp - n * cost, 4)


def _split_scouts(cfg, tiles, mp, per_tile, shield=0.0, cap=DEFAULT_MOBILE_CAP):
    """Small split scout ping, capped by live MP and unit costs."""
    cap = max(1, bounded_count(cap, 4096))
    cost = finite_number(cfg.stat(PI, False).cost_mp, 0.0, lower=0.0)
    mp = finite_number(mp, 0.0, lower=0.0)
    if cost <= 0 or not tiles:
        return [], mp
    hint = _NEW_BASE
    mobs = []
    left = mp
    for t in tiles:
        room = cap - len(mobs)
        if room <= 0:
            break
        n = min(bounded_count(per_tile, room), bounded_affordable(left, cost, room))
        for _ in range(max(0, n)):
            mobs.append(MSpec(t[0], t[1], PI, cfg.full_hp(PI, False), 2, hint, shield))
            hint += 1
            left -= cost
    return mobs, round(left, 4)


def _my_walls_and_cov(board):
    """Our current committed board -> (walls set, our turret coverage) for the enemy lane finder."""
    walls = {(s.x, s.y) for s in board.my_structs}
    for s in board.opp_structs:
        walls.add((s.x, s.y))
    cov = lanes.turret_coverage(board.my_structs, board.cfg, player=1)
    return walls, cov


def jpaulson_cannon_sample(board, params):
    """Full-MP Edge5 cannon column from its fixed mirrored spawn.

    Real observed supports are already present in the rollout's enemy structures, where the
    simulator applies shielding dynamically.  Deliberately add no synthetic initial shield here:
    this is a faithful cannon macro, not a generic "two support" approximation.
    """
    cfg = board.cfg
    j = params.jpaulson
    cap = mobile_cap(params)
    mp = finite_number(board.opp_mp, 0.0, lower=0.0)
    cost = finite_number(cfg.stat(PI, False).cost_mp, 0.0, lower=0.0)
    if cost <= 0.0 or mp < cost:
        return None
    raw_tile = j.get("threat_spawn", [13, 27])
    if not isinstance(raw_tile, (list, tuple)) or len(raw_tile) < 2:
        raw_tile = [13, 27]
    tile = (int(raw_tile[0]), int(raw_tile[1]))
    mobs, mp_left = _rush(cfg, tile, PI, bounded_affordable(mp, cost, cap), mp,
                           shield=0.0, cap=cap)
    if not mobs:
        return None
    weight = finite_number(j.get("threat_belief_weight", 0.9), 0.9, lower=0.0)
    return OppSample(mobs, mp_left, "threat_jpaulson_cannon", adversarial=True,
                     belief_weight=weight)


def observed_repeated_scout_sample(board, params, repeated_wave):
    """Exact public repeated-wave column, sized by live enemy affordability.

    The observed top spawn and count are evidence, not a synthetic support
    model: Scouts deliberately start with zero invented shield.
    """
    controls = params.raw.get("observed_wave", {})
    if not isinstance(controls, dict) or not bool(controls.get("enable", True)):
        return None
    scale = finite_number(controls.get("strategy_scale", 1.25), 1.25, lower=0.0)
    weight = finite_number(controls.get("belief_weight", 0.8), 0.8, lower=0.0)
    if scale <= 0.0 or weight <= 0.0:
        return None
    try:
        x, y = int(repeated_wave.spawn[0]), int(repeated_wave.spawn[1])
        observed_count = int(repeated_wave.latest_count)
    except (AttributeError, TypeError, ValueError, OverflowError, IndexError):
        return None
    if observed_count <= 0:
        return None
    if (x, y) not in set(lanes.enemy_spawn_tiles()):
        return None
    cap = mobile_cap(params)
    mp = finite_number(board.opp_mp, 0.0, lower=0.0)
    cost = finite_number(board.cfg.stat(PI, False).cost_mp, 0.0, lower=0.0)
    if cost <= 0.0:
        return None
    desired = max(1, int(ceil(observed_count * scale)))
    affordable = bounded_affordable(mp, cost, cap)
    mobs, mp_left = _rush(board.cfg, (x, y), PI, min(desired, affordable), mp,
                           shield=0.0, cap=cap)
    if not mobs:
        return None
    return OppSample(mobs, mp_left, "threat_observed_repeated_scout", adversarial=True,
                     belief_weight=weight, motif="mobile_scout")


def sample_opponents(board, params, include_jpaulson=False):
    """CRN enemy macro-action set for the per-turn matrix game.

    The returned list is both the belief support for EV and the belief-independent threat set for
    the worst-case floor. Belief weights are used only by EV; the floor always mins over every
    returned macro-action.
    """
    cfg = board.cfg
    o = params.opponent
    bw = o.get("belief_weights", {})
    db = getattr(params, "_defense_bias_cache", None)
    if db is None:
        db = defense_bias(cfg, params)
    full_mp_lanes = db >= params.defense_bias.get("full_mp_lane_min_bias", 0.05)
    cap = mobile_cap(params)
    mp = finite_number(board.opp_mp, 0.0, lower=0.0)
    sc = finite_number(cfg.stat(PI, False).cost_mp, 0.0, lower=0.0)
    dc = finite_number(cfg.stat(EI, False).cost_mp, 0.0, lower=0.0)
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
    # Place first so bounded column selection and _dedup retain this specialized label even when
    # it is geometrically identical to the generic full-MP scout wave.
    if include_jpaulson:
        cannon = jpaulson_cannon_sample(board, params)
        if cannon is not None:
            samples.append(cannon)
    # (0) Belief prior: best-response lane at a plausible attack fraction. Keeping this first
    # preserves v7's cheap phase-1 cull behavior while phase 2 builds the full matrix.
    if mp >= sc and sc > 0:
        attack_frac = finite_number(o.get("opp_attack_mp_frac", 0.9), 0.9,
                                    lower=0.0, upper=1.0)
        pmp = mp * attack_frac
        mobs, ml = _rush(cfg, top_lanes[0], PI, bounded_affordable(pmp, sc, cap),
                         mp, shield, cap)
        samples.append(OppSample(mobs, ml, "belief_prior_br_lane", adversarial=True,
                                 belief_weight=bw.get("prior_br_lane", 0.42)))
    else:
        samples.append(OppSample([], mp, "belief_prior_none",
                                 belief_weight=bw.get("prior_none", 0.42)))

    if not o.get("adversarial", True):
        return _dedup(samples)

    # Threat set required by search_v8:
    # - no-attack/bank
    samples.append(OppSample([], mp, "threat_bank", belief_weight=bw.get("bank", 0.18)))

    # - scout rush from each key lane, sized by the belief attack fraction
    for i, t in enumerate(top_lanes):
        if mp >= sc and sc > 0:
            attack_frac = finite_number(o.get("opp_attack_mp_frac", 0.9), 0.9,
                                        lower=0.0, upper=1.0)
            pmp = mp if full_mp_lanes else mp * attack_frac
            mobs, ml = _rush(cfg, t, PI, bounded_affordable(pmp, sc, cap), mp, shield, cap)
            samples.append(OppSample(mobs, ml, f"threat_scout_lane{i}", adversarial=True,
                                     belief_weight=bw.get("scout_lane", 0.10)))

    # - demolisher line at the current attack-depth lane
    if mp >= dc and dc > 0:
        mobs, ml = _rush(cfg, top_lanes[0], EI, bounded_affordable(mp, dc, cap), mp, cap=cap)
        samples.append(OppSample(mobs, ml, "threat_demo_depth", adversarial=True,
                                 belief_weight=bw.get("demo_depth", 0.08)))

    # - both-corner ping
    if mp >= sc and sc > 0:
        left_corner = min(spawn_tiles, key=lambda t: (t[0], t[1]))
        right_corner = max(spawn_tiles, key=lambda t: (t[0], -t[1]))
        mobs, ml = _split_scouts(cfg, [left_corner, right_corner], mp,
                                 o.get("corner_ping_scouts", 1), shield, cap)
        if mobs:
            samples.append(OppSample(mobs, ml, "threat_both_corner_ping", adversarial=True,
                                     belief_weight=bw.get("both_corner_ping", 0.05)))

    # - max-MP shielded wave at the least-damage lane
    if mp >= sc and sc > 0:
        mobs, ml = _rush(cfg, top_lanes[0], PI, bounded_affordable(mp, sc, cap), mp, shield, cap)
        samples.append(OppSample(mobs, ml, "threat_maxmp_shielded_wave", adversarial=True,
                                 belief_weight=bw.get("maxmp_wave", 0.07)))

    # Keep v7's forecast flood as an additional explicit threat if the config/economy implies one.
    horizon = bounded_count(o.get("forecast_turns", 3), 32)
    peak_mp = cfg.project_mp(mp, board.turn, horizon)
    if peak_mp >= sc * o.get("flood_min_scouts", 8) and sc > 0:
        mobs, ml = _rush(cfg, top_lanes[0], PI,
                         bounded_affordable(peak_mp, sc, cap), peak_mp, shield, cap)
        samples.append(OppSample(mobs, round(ml, 4), "threat_forecast_flood", adversarial=True,
                                 belief_weight=bw.get("forecast_flood", 0.04)))

    return _dedup(samples)


def _dedup(samples):
    uniq = []
    seen = {}
    for s in samples:
        stationary = None if s.structures is None else tuple(
            sorted((x.x, x.y, x.t, bool(x.up)) for x in s.structures))
        key = (tuple((m.x, m.y, m.t, round(m.shield, 1)) for m in s.mobiles), stationary)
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
