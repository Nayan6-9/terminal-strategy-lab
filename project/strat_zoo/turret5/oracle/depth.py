"""Depth-2 lookahead (search_v3 — citadel_reference_spec §7.1 step 6).

The 1-ply search scores each candidate on a SINGLE action phase, so it cannot see the top tier's
multi-turn game: they BANK MP and dump an escalating SHIELDED wave a turn later that out-scales a
1-ply defense; and a candidate that spends SP to *complete* a fortress this turn looks identical at
1-ply to one that doesn't (both survive the sampled attack) — the payoff only shows up next turn
when the completed fortress holds a BIGGER banked wave.

Depth-2 projects the chosen candidate's post-action board one turn forward:
  1. accrue the deploy-phase economy (SP +income, MP decay-then-income) into turn T+1,
  2. our persisted fortress keeps building (defense continuation) with the projected SP,
  3. the opponent plays its BANKED best-response shielded wave (least-damage lane vs our T+1 board)
     — the worst case, so banking must still hold it,
  4. our follow-up is the better of {bank again, dump our OWN banked shielded wave} at T+1,
  5. re-simulate T+1 via the compiled core and score it.

The turn's committed score is  combined = blend*s1 + (1-blend)*s2  (spec: 0.6*s1 + 0.4*s2), so a
plan that banks now is credited for the lethal wave it enables next turn, and a plan that completes
the wall-funnel is credited for the bigger wave it will hold — exactly what 1-ply misses.

This module builds sim `State` objects directly (state.py Structure/Mobile) and reuses the
compiled action-phase core; every rollout is the same byte-exact sim the 1-ply search uses.
"""
from __future__ import annotations
import sys
from pathlib import Path

_SIMDIR = Path(__file__).resolve().parent.parent / "simlib"
sys.path.insert(0, str(_SIMDIR))
from state import State, Player, Structure, Mobile  # noqa: E402
from pathfinder import target_edge_for_spawn  # noqa: E402
from compiled_core import simulate_action_phase_rs  # noqa: E402

from . import lanes
from .adapter import FF, EF, DF, PI, EI, SI  # noqa: E402
from .enumerator import fortress_plan
from .safety import bounded_affordable, finite_number, mobile_cap


def _turret_cov(structs, cfg, player):
    """Coverage list (x, y, range^2, dmg) for `player`'s turrets among Structure objects."""
    cov = []
    for s in structs:
        if s.type_idx != DF or s.player != player:
            continue
        st = cfg.stat(DF, s.upgraded)
        if st.dmg_mobile <= 0:
            continue
        cov.append((s.xy[0], s.xy[1], st.attack_range * st.attack_range + 1e-9, float(st.dmg_mobile)))
    return cov


def _continue_defense(cfg, my_structs, sp):
    """Greedily apply the persisted fortress prefix onto surviving structures with `sp` SP.

    Mirrors adapter.resolve_my_plan's DEFENSE loop (same affordability + legality) so the projected
    board equals what algo_strategy._commit_fortress + _spend_leftover would actually build next turn.
    Returns (list[Structure] player 1, sp_left)."""
    by_pos = {}
    out = []
    uid = 1
    for s in my_structs:
        c = Structure(xy=s.xy, type_idx=s.type_idx, upgraded=s.upgraded, hp=s.hp,
                      uid=str(uid), player=1)
        by_pos[s.xy] = c
        out.append(c)
        uid += 1
    occ = set(by_pos.keys())
    # Keep the depth-two continuation on the same live-range-aware fortress geometry that the
    # enumerator and live commit use; a default plan can otherwise value a different outer ring.
    for op in fortress_plan(cfg):
        kind = op[0]
        if kind == "build":
            _, t, x, y = op
            if (x, y) in occ:
                continue
            cost = cfg.stat(t, False).cost_sp
            if cost <= 0:
                continue
            if sp + 1e-9 < cost:
                continue
            sp -= cost
            c = Structure(xy=(x, y), type_idx=t, upgraded=False, hp=cfg.full_hp(t, False),
                          uid=str(uid), player=1)
            uid += 1
            by_pos[(x, y)] = c
            out.append(c)
            occ.add((x, y))
        elif kind == "upg_pair":
            _, _, x1, y1, x2, y2 = op
            c1, c2 = by_pos.get((x1, y1)), by_pos.get((x2, y2))
            if c1 is None or c2 is None or c1.upgraded or c2.upgraded:
                continue
            b1, b2 = cfg.stat(c1.type_idx, False), cfg.stat(c2.type_idx, False)
            u1, u2 = cfg.stat(c1.type_idx, True), cfg.stat(c2.type_idx, True)
            if not getattr(b1, "upgrade", None) or not getattr(b2, "upgrade", None):
                continue
            cost1, cost2 = b1.upgrade_cost(), b2.upgrade_cost()
            if cost1 <= 0 or cost2 <= 0:
                continue
            if sp + 1e-9 < cost1 + cost2:
                # Mirror adapter.resolve_my_plan's atomic paired-upgrade reserve.  Depth-two
                # must not project filler-wall spending that the live resolver intentionally
                # preserves for the symmetric special killzone.
                break
            sp -= cost1 + cost2
            c1.upgraded = True
            c2.upgraded = True
            c1.hp = float(c1.hp + (u1.health - b1.health))
            c2.hp = float(c2.hp + (u2.health - b2.health))
        elif kind == "upg":
            _, _, x, y = op
            c = by_pos.get((x, y))
            if c is None or c.upgraded:
                continue
            base = cfg.stat(c.type_idx, False)
            up = cfg.stat(c.type_idx, True)
            # Event upgrades can intentionally exchange range for damage.  An upgrade object is
            # the legality signal; comparing only HP/range/shield would skip special.json's
            # 4.5-range/5-damage -> 3.5-range/16-damage turret upgrade here but not live.
            if not getattr(base, "upgrade", None):
                continue
            cost = base.upgrade_cost()
            if cost <= 0:
                continue
            if sp + 1e-9 < cost:
                continue
            sp -= cost
            c.upgraded = True
            c.hp = float(c.hp + (up.health - base.health))
    return out, round(sp, 4)


def _rush_mobs(cfg, tile, unit, mp, shield, player, uid_start, cap):
    """Size a max-`mp` rush of `unit` at `tile` (shielded). Returns (mobiles, mp_left, next_uid)."""
    cost = finite_number(cfg.stat(unit, False).cost_mp, 0.0, lower=0.0)
    mp = finite_number(mp, 0.0, lower=0.0)
    if cost <= 0 or mp < cost:
        return [], mp, uid_start
    n = bounded_affordable(mp, cost, cap)
    mobs = []
    uid = uid_start
    for _ in range(n):
        mobs.append(Mobile(xy=(tile[0], tile[1]), type_idx=unit, hp=cfg.full_hp(unit, False),
                           shield=float(shield), uid=str(uid), player=player,
                           spawn_xy=(tile[0], tile[1]),
                           target_edge=target_edge_for_spawn(tile[0], tile[1])))
        uid += 1
    return mobs, round(mp - n * cost, 4), uid


def _build_next(cfg, turn, my_structs, opp_structs, my_hp, opp_hp, p1_sp, p2_sp,
                p1_mp, p2_mp, my_tile, my_dump, my_shield, opp_tile, opp_shield, cap):
    """Assemble the pre-action State for turn T+1: my continued fortress + opp survivors, our
    optional banked dump, and the opponent's banked best-response wave. Returns (State, n_my_mobs)."""
    structures = []
    uid = 1
    for s in my_structs:
        structures.append(Structure(xy=s.xy, type_idx=s.type_idx, upgraded=s.upgraded,
                                     hp=s.hp, uid=str(uid), player=1))
        uid += 1
    for s in opp_structs:
        structures.append(Structure(xy=s.xy, type_idx=s.type_idx, upgraded=s.upgraded,
                                     hp=s.hp, uid=str(uid), player=2))
        uid += 1

    mobiles = []
    mid = 10000
    n_my = 0
    my_mp_left = p1_mp
    if my_dump:
        mobs, my_mp_left, mid = _rush_mobs(cfg, my_tile, PI, p1_mp, my_shield, 1, mid, cap)
        mobiles.extend(mobs)
        n_my = len(mobs)
    opp_mobs, p2_mp_left, mid = _rush_mobs(cfg, opp_tile, PI, p2_mp, opp_shield, 2, mid, cap)
    mobiles.extend(opp_mobs)

    st = State(turn=turn,
               p1=Player(hp=my_hp, sp=p1_sp, mp=my_mp_left),
               p2=Player(hp=opp_hp, sp=p2_sp, mp=p2_mp_left),
               structures=structures, mobiles=mobiles)
    st._trusted_core_input = True
    return st, n_my


def _pending_refund(cfg, structures, player):
    """SP a player will reclaim from its marked-for-removal structures once turns_to_remove elapses.

    Mirrors sim.system_remove_own_unit exactly: refund = round01(cost_sp * hp_pct * refund_pct) per
    marked structure. These refunds land at turn_start_removal + turns_to_remove (config
    turnsRequiredToRemove), which is BEYOND the depth-2 (T+1) search horizon — so without this the
    search never sees the SP a removal-for-refund plan (e.g. the disposable cannon corridor) returns.
    Credit it as pending income into the T+1 economy projection. Config-relative (reads cost/refund
    from cfg); zero when nothing is marked."""
    total = 0.0
    for s in structures:
        if s.player != player or getattr(s, "turn_start_removal", None) is None:
            continue
        stat = cfg.stat(s.type_idx, s.upgraded)
        full = cfg.full_hp(s.type_idx, s.upgraded)
        hp_pct = (s.hp / full) if full > 0 else 0.0
        total += round(stat.cost_sp * hp_pct * stat.refund_pct, 1)   # round01 (nearest tenth) per struct
    return total


def depth2_score(cfg, valuefn, params, post1, turn, should_stop=None):
    """Project post1 (end of turn T action phase) one turn forward; return the T+1 value s2.

    s2 = max over {bank, dump-our-banked-wave} of value( sim(T+1) ), where the opponent always
    plays its banked best-response shielded wave (maximin). Never raises; the caller blends s2 with
    the 1-ply score. Uses the compiled core (safe=True) exactly like the 1-ply rollouts."""
    o = params.opponent
    ef_sh = cfg.stat(EF, False).shield_per_unit
    shield = o.get("sample_scout_shield", 0.0)
    if shield <= 0:
        shield = 2.0 * ef_sh

    # (1) deploy-phase economy accrual into turn T+1 (mirror gamelib: SP+income, MP decay-then-income)
    p1_mp = cfg.project_mp(post1.p1.mp, turn, 1)
    p2_mp = cfg.project_mp(post1.p2.mp, turn, 1)
    # SP+income, plus the pending refund from any structures marked for removal (they refund at
    # turn_start_removal + turns_to_remove, past this T+1 horizon — credit it so the search values
    # a removal-for-refund plan instead of ignoring the SP it returns).
    p1_sp = round(post1.p1.sp + cfg.sp_per_round + _pending_refund(cfg, post1.structures, 1), 4)
    p2_sp = round(post1.p2.sp + cfg.sp_per_round + _pending_refund(cfg, post1.structures, 2), 4)
    my_hp, opp_hp = post1.p1.hp, post1.p2.hp

    my_surv = [s for s in post1.structures if s.player == 1]
    opp_surv = [s for s in post1.structures if s.player == 2]

    # (2) our persisted fortress keeps building next turn with the projected SP
    my_structs2, p1_sp_left = _continue_defense(cfg, my_surv, p1_sp)

    # (3) opponent's banked best-response lane vs our T+1 board (worst case for our defense)
    o_walls = {s.xy for s in my_structs2} | {s.xy for s in opp_surv}
    o_cov = _turret_cov(my_structs2, cfg, player=1)
    o_lane = lanes.least_damage_lane(o_walls, o_cov, lanes.enemy_spawn_tiles())
    o_tile = o_lane[0] if o_lane else (14, 27)

    # (4a) our banked best-response lane vs their board (for the dump follow-up)
    m_walls = {s.xy for s in my_structs2} | {s.xy for s in opp_surv}
    m_cov = _turret_cov(opp_surv, cfg, player=2)
    m_lane = lanes.least_damage_lane(m_walls, m_cov, lanes.my_spawn_tiles())
    m_tile = m_lane[0] if m_lane else (14, 0)

    # (4b/5) our follow-up = better of {bank, dump}; opponent always plays its banked wave
    best = None
    rollouts = 0
    cap = mobile_cap(params)
    for dump in (False, True):
        if should_stop is not None and should_stop():
            break
        st, n_my = _build_next(cfg, turn + 1, my_structs2, opp_surv, my_hp, opp_hp,
                               p1_sp_left, p2_sp, p1_mp, p2_mp,
                               my_tile=m_tile, my_dump=dump, my_shield=shield,
                               opp_tile=o_tile, opp_shield=shield, cap=cap)
        post2, sum2, _meta = simulate_action_phase_rs(st, cfg, max_frames=200, safe=True)
        rollouts += 1
        v = valuefn.score(post2, sum2, n_my)
        if best is None or v > best:
            best = v
    if best is None:
        best = valuefn.score(post1, {
            "p1_breaches": 0, "p2_breaches": 0,
            "p1_hp_delta": 0.0, "p2_hp_delta": 0.0,
        }, 0)
    return best, rollouts, rollouts == 2
