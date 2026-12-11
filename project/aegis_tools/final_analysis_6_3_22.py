#!/usr/bin/env python3
"""
Definitive analysis of 6-3-2026-13-31-22.replay
Aegis = player1 (p1, bottom half y=0-13), Opponent = player2 (p2, top half y=14-27)

Breach format: [[x,y], dmg, unitType, unitId, playerOwner]
  playerOwner 1 = aegis unit breaching opp edge (opp takes HP)
  playerOwner 2 = opp unit breaching aegis edge (aegis takes HP)
  A breach at y<=13 with owner=2 means opp scouts passed through aegis defenses

Death format: [[x,y], unitType, unitId, playerOwner, wasAttacked]
Spawn format: [[x,y], unitType, unitId, playerOwner]
"""
import json, collections

REPLAY = "/Users/your-user/Downloads/replays/aegis_1/l/6-3-2026-13-31-22.replay"
WALL=0; SUPPORT=1; TURRET=2; SCOUT=3; DEMO=4; INTER=5; REMOVAL=6; UPGRADE=7
UNAMES = {0:'wall',1:'support',2:'turret',3:'scout',4:'demo',5:'inter'}

def main():
    with open(REPLAY) as f:
        lines = [l.strip() for l in f if l.strip()]

    config = json.loads(lines[0])
    deploy_frames = {}
    all_breach = collections.defaultdict(list)
    all_spawn = collections.defaultdict(list)
    all_death = collections.defaultdict(list)

    for line in lines[1:]:
        frame = json.loads(line)
        ti = frame.get('turnInfo', [])
        state_type = ti[0] if len(ti)>0 else None
        turn = ti[1] if len(ti)>1 else None

        if state_type == 0:
            deploy_frames[turn] = frame

        evs = frame.get('events', {})
        if isinstance(evs, dict):
            for ev in evs.get('breach', []):
                all_breach[turn].append(ev)
            for ev in evs.get('spawn', []):
                all_spawn[turn].append(ev)
            for ev in evs.get('death', []):
                all_death[turn].append(ev)

    sorted_turns = sorted(deploy_frames.keys())

    # ========== HP / SP / MP CURVES ==========
    print("=== STATE CURVES ===")
    print(f"{'T':>3} {'P1HP':>5} {'P1SP':>6} {'P1MP':>6} {'P1ms':>6} | {'P2HP':>5} {'P2SP':>6} {'P2MP':>6} {'P2ms':>6}")
    for t in sorted_turns:
        p1 = deploy_frames[t].get('p1Stats', [])
        p2 = deploy_frames[t].get('p2Stats', [])
        def g(l,i): return round(l[i],1) if i < len(l) else '?'
        print(f"{t:>3} {g(p1,0):>5} {g(p1,1):>6} {g(p1,2):>6} {g(p1,3):>6} | {g(p2,0):>5} {g(p2,1):>6} {g(p2,2):>6} {g(p2,3):>6}")

    # ========== BREACH ANALYSIS ==========
    print("\n=== BREACH EVENTS (fully decoded) ===")
    # format: [[x,y], dmg, unitType, unitId, playerOwner]
    aegis_hp_lost_by_turn = collections.defaultdict(float)
    opp_hp_lost_by_turn = collections.defaultdict(float)
    aegis_breach_locs = collections.defaultdict(list)
    opp_breach_locs = collections.defaultdict(list)

    for t in sorted(all_breach.keys()):
        for ev in all_breach[t]:
            loc = ev[0]; dmg = ev[1]; utype = ev[2]; uid = ev[3]; owner = ev[4]
            x,y = loc[0], loc[1]
            if owner == 2:
                # opp unit breached INTO aegis territory -> aegis loses HP
                aegis_hp_lost_by_turn[t] += dmg
                aegis_breach_locs[t].append((x,y))
                print(f"  T{t}: OPP unit (type={UNAMES.get(utype,utype)}, id={uid}) breached at ({x},{y}) dmg={dmg} -> AEGIS loses HP")
            elif owner == 1:
                # aegis unit breached INTO opp territory -> opp loses HP
                opp_hp_lost_by_turn[t] += dmg
                opp_breach_locs[t].append((x,y))
                print(f"  T{t}: AEGIS unit (type={UNAMES.get(utype,utype)}, id={uid}) breached at ({x},{y}) dmg={dmg} -> OPP loses HP")

    print(f"\n  Total HP dealt to AEGIS via breaches: {sum(aegis_hp_lost_by_turn.values())}")
    print(f"  Total HP dealt to OPP via breaches:   {sum(opp_hp_lost_by_turn.values())}")

    # ========== WAVES (opp = p2 mobile units) ==========
    print("\n=== OPPONENT (P2) WAVES ===")
    for t in sorted(all_spawn.keys()):
        p2_mobile = []
        p1_mobile = []
        for ev in all_spawn[t]:
            loc=ev[0]; utype=ev[1]; uid=ev[2]; owner=ev[3]
            x,y = loc[0], loc[1]
            if utype in (SCOUT, DEMO, INTER):
                if owner == 2:
                    p2_mobile.append((utype,x,y))
                elif owner == 1:
                    p1_mobile.append((utype,x,y))

        if p2_mobile:
            counts = collections.Counter(ut for ut,x,y in p2_mobile)
            locs_by_type = collections.defaultdict(list)
            for ut,x,y in p2_mobile:
                locs_by_type[ut].append((x,y))
            parts = []
            for ut in sorted(counts):
                uniq_locs = sorted(set(locs_by_type[ut]))
                parts.append(f"{counts[ut]}x{UNAMES.get(ut,ut)}@{uniq_locs}")
            print(f"  T{t}: opp sends {', '.join(parts)}")
        if p1_mobile:
            counts = collections.Counter(ut for ut,x,y in p1_mobile)
            locs_by_type = collections.defaultdict(list)
            for ut,x,y in p1_mobile:
                locs_by_type[ut].append((x,y))
            parts = []
            for ut in sorted(counts):
                uniq_locs = sorted(set(locs_by_type[ut]))
                parts.append(f"{counts[ut]}x{UNAMES.get(ut,ut)}@{uniq_locs}")
            print(f"  T{t}: aegis sends {', '.join(parts)}")

    # ========== AEGIS STRUCTURE SUMMARY ==========
    print("\n=== AEGIS (P1) STRUCTURE HISTORY ===")
    prev_w=set(); prev_t_set=set(); prev_s=set()
    for t in sorted_turns:
        p1u = deploy_frames[t].get('p1Units', [])
        def bcset(bucket_idx):
            s = set()
            if p1u and bucket_idx < len(p1u):
                for u in p1u[bucket_idx]:
                    s.add((u[0],u[1]))
            return s
        w1 = bcset(WALL); t1 = bcset(TURRET); s1 = bcset(SUPPORT)
        upg1 = [(u[0],u[1]) for u in (p1u[UPGRADE] if p1u and len(p1u)>UPGRADE else [])]
        new_w = sorted(w1-prev_w); new_t = sorted(t1-prev_t_set); new_s = sorted(s1-prev_s)
        rm_w = sorted(prev_w-w1); rm_t = sorted(prev_t_set-t1)
        parts = []
        if new_w: parts.append(f"+walls{new_w}")
        if new_t: parts.append(f"+turrets{new_t}")
        if new_s: parts.append(f"+supports{new_s}")
        if upg1: parts.append(f"upgrades={upg1}")
        if rm_w: parts.append(f"-walls{rm_w}")
        if rm_t: parts.append(f"-turrets{rm_t}")
        if parts:
            print(f"  T{t}: {' '.join(parts)}")
        else:
            print(f"  T{t}: (no changes)")
        prev_w=w1; prev_t_set=t1; prev_s=s1

    # Total aegis structures at last turn
    last_t = sorted_turns[-1]
    p1u_last = deploy_frames[last_t].get('p1Units', [])
    def bclist(p1u, idx):
        return [(u[0],u[1],u[2]) for u in (p1u[idx] if p1u and idx < len(p1u) else [])]
    print(f"\n  Aegis final (T{last_t}):")
    print(f"    walls={bclist(p1u_last,WALL)}")
    print(f"    turrets={bclist(p1u_last,TURRET)}")
    print(f"    supports={bclist(p1u_last,SUPPORT)}")

    # ========== OPPONENT STRUCTURE SUMMARY ==========
    print("\n=== OPPONENT (P2) STRUCTURE HISTORY ===")
    prev_w2=set(); prev_t2=set(); prev_s2=set()
    for t in sorted_turns:
        p2u = deploy_frames[t].get('p2Units', [])
        def bcset2(bucket_idx):
            s = set()
            if p2u and bucket_idx < len(p2u):
                for u in p2u[bucket_idx]:
                    s.add((u[0],u[1]))
            return s
        w2 = bcset2(WALL); t2 = bcset2(TURRET); s2 = bcset2(SUPPORT)
        upg2 = [(u[0],u[1]) for u in (p2u[UPGRADE] if p2u and len(p2u)>UPGRADE else [])]
        new_w2 = sorted(w2-prev_w2); new_t2 = sorted(t2-prev_t2); new_s2 = sorted(s2-prev_s2)
        rm_w2 = sorted(prev_w2-w2); rm_t2 = sorted(prev_t2-t2)
        parts = []
        if new_w2: parts.append(f"+walls{new_w2}")
        if new_t2: parts.append(f"+turrets{new_t2}")
        if new_s2: parts.append(f"+supports{new_s2}")
        if upg2: parts.append(f"upgrades={upg2}")
        if rm_w2: parts.append(f"-walls{rm_w2}")
        if rm_t2: parts.append(f"-turrets{rm_t2}")
        if parts:
            print(f"  T{t}: {' '.join(parts)}")

    # SP SPEND pattern
    print("\n=== SP SPEND PATTERNS ===")
    print("  (SP at start of deploy frame; P2 spent ~19 SP in T1 on 6 turrets + 12 walls = 12+6*2=24 SP... actual went from 40 to 21 = spent 19)")
    for t in sorted_turns:
        p1 = deploy_frames[t].get('p1Stats', [])
        p2 = deploy_frames[t].get('p2Stats', [])
        p1sp = round(p1[1],1) if len(p1)>1 else '?'
        p2sp = round(p2[1],1) if len(p2)>1 else '?'
        print(f"  T{t}: P1_SP={p1sp} P2_SP={p2sp}")

    # ========== CONCLUSION ==========
    print("\n=== KEY CONCLUSIONS ===")
    last = sorted_turns[-1]
    p1_final = deploy_frames[last].get('p1Stats', [])
    p2_final = deploy_frames[last].get('p2Stats', [])
    print(f"  Game ended at T{last} deploy (or during T{last} action)")
    print(f"  Aegis HP: {p1_final[0] if p1_final else '?'}")
    print(f"  Opp HP:   {p2_final[0] if p2_final else '?'}")
    print(f"  Aegis SP banked without spending: {p1_final[1] if len(p1_final)>1 else '?'}")
    print(f"  Aegis MP banked: {round(p1_final[2],2) if len(p1_final)>2 else '?'}")
    print(f"  Total aegis breach-HP-losses: {sum(aegis_hp_lost_by_turn.values())}")
    print(f"  Total opp breach-HP-losses: {sum(opp_hp_lost_by_turn.values())}")
    print(f"  Total breaches each way: aegis_took={len([ev for evlist in all_breach.values() for ev in evlist if ev[4]==2])}")
    print(f"                           opp_took  ={len([ev for evlist in all_breach.values() for ev in evlist if ev[4]==1])}")

if __name__ == '__main__':
    main()
