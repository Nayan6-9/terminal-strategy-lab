"""Opponent model (citadel_reference_spec.md §7.4, discovery_methods_plan E3).

Two products, both CRN/seed-fixed so every candidate is scored against an identical column set:
  (1) predicted enemy DEFENSE board  -> folded into the enemy structures once per turn, so our
      offense is pathed through `current ∪ predicted` (E3: fixes attack over-valuation).
  (2) a fixed list of enemy MOBILE samples: a heuristic prior + adversarial injection (a
      no-offense sample + max-MP scout rushes from center/corners + a demolisher push), so the
      search defends threats the prior never saw (A4 robustness).

v1 uses heuristic priors (no ranked-replay prior yet). Enemy = sim player 2, spawns top edges.
"""
from __future__ import annotations
from .adapter import SSpec, MSpec, FF, EF, DF, PI, EI, SI, _NEW_BASE


class OppSample:
    __slots__ = ("mobiles", "mp_left", "label")

    def __init__(self, mobiles, mp_left, label):
        self.mobiles = mobiles
        self.mp_left = mp_left
        self.label = label


# candidate enemy front-turret tiles (their side; y>=14). Filled where currently empty.
_PRED_DEF_TILES = [(3, 15), (24, 15), (13, 15), (14, 15), (8, 15), (19, 15)]


def predict_defense(board, params):
    """Return (enemy_structs incl. predicted additions, enemy_sp_left)."""
    cfg = board.cfg
    structs = [SSpec(s.x, s.y, s.t, s.up, s.hp, 2, s.rm, s.hint) for s in board.opp_structs]
    occ = {(s.x, s.y) for s in structs}
    sp = board.opp_sp
    tcost = cfg.stat(DF, False).cost_sp
    n = 0
    hint = _NEW_BASE
    for (x, y) in _PRED_DEF_TILES:
        if n >= params.opponent["pred_def_max_turrets"]:
            break
        if (x, y) in occ or sp + 1e-9 < tcost:
            continue
        structs.append(SSpec(x, y, DF, False, cfg.full_hp(DF, False), 2, False, hint))
        hint += 1
        occ.add((x, y))
        sp -= tcost
        n += 1
    return structs, round(sp, 4)


def _rush(cfg, tile, unit, count, mp):
    cost = cfg.stat(unit, False).cost_mp
    if cost <= 0:
        return [], mp
    n = min(count, int(mp // cost))
    if n <= 0:
        return [], mp
    hint = _NEW_BASE
    mobs = []
    for _ in range(n):
        mobs.append(MSpec(tile[0], tile[1], unit, cfg.full_hp(unit, False), 2, hint))
        hint += 1
    return mobs, round(mp - n * cost, 4)


def sample_opponents(board, params):
    """Fixed CRN list of enemy mobile samples: prior first, then adversarial injections."""
    cfg = board.cfg
    o = params.opponent
    mp = board.opp_mp
    launchers = o["opp_launchers"]
    center_l, center_r = launchers[0], launchers[1]     # [13,27]->my right, [14,27]->my left
    corner_a = launchers[2] if len(launchers) > 2 else center_l
    corner_b = launchers[3] if len(launchers) > 3 else center_r
    sc = cfg.stat(PI, False).cost_mp
    dc = cfg.stat(EI, False).cost_mp

    # my weaker side -> enemy prior aims there.  fewer of my turrets on left => my left is weak
    my_left = sum(1 for s in board.my_structs if s.t == DF and s.x < 14)
    my_right = sum(1 for s in board.my_structs if s.t == DF and s.x >= 14)
    prior_tile = center_r if my_left <= my_right else center_l   # [14,27] hits my left

    samples = []
    # (0) prior: a scout rush sized to a fraction of their MP at my weaker side (or nothing if poor)
    if mp >= sc and sc > 0:
        pmp = mp * o["opp_attack_mp_frac"]
        mobs, ml = _rush(cfg, prior_tile, PI, int(pmp // sc), mp)
        samples.append(OppSample(mobs, ml, "prior_scout"))
    else:
        samples.append(OppSample([], mp, "prior_none"))

    if not o.get("adversarial", True):
        return samples

    # adversarial injections (always simulated so defense is robust to the unseen)
    samples.append(OppSample([], mp, "adv_none"))
    for tile, name in ((center_l, "adv_scout_R"), (center_r, "adv_scout_L"),
                       (corner_a, "adv_scout_cA"), (corner_b, "adv_scout_cB")):
        if mp >= sc and sc > 0:
            mobs, ml = _rush(cfg, tile, PI, int(mp // sc), mp)
            samples.append(OppSample(mobs, ml, name))
    if mp >= 2 * dc and dc > 0:
        mobs, ml = _rush(cfg, prior_tile, EI, int(mp // dc), mp)
        samples.append(OppSample(mobs, ml, "adv_demo"))

    # dedup by (mobile signature)
    uniq = []
    seen = set()
    for s in samples:
        key = tuple((m.x, m.y, m.t) for m in s.mobiles)
        if key in seen:
            continue
        seen.add(key)
        uniq.append(s)
    return uniq
