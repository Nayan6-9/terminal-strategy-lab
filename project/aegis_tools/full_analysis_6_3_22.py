#!/usr/bin/env python3
"""
Full analysis of 6-3-2026-13-31-22.replay
Aegis = player1 (p1), Opponent = player2 (p2)
Event format: events is a dict with keys: selfDestruct, breach, damage, shield, move, spawn, death, attack, melee
Spawn entry: [[x,y], unitType, id, owner]  (owner: 1=p1/aegis, 2=p2/opp)
Breach entry: [[x,y], damage, id, owner]   (owner of the unit that breached)
Unit type: 0=wall, 1=support, 2=turret, 3=scout, 4=demo, 5=inter
p1Units/p2Units buckets: [walls, supports, turrets, scouts, demos, inters, removals, upgrades]
  each unit: [x, y, hp, id]
turnInfo: [stateType, turn, frameIdx, ?]  stateType=0 -> deploy frame
"""
import json, collections

REPLAY = "/Users/your-user/Downloads/replays/aegis_1/l/6-3-2026-13-31-22.replay"

WALL=0; SUPPORT=1; TURRET=2; SCOUT=3; DEMO=4; INTER=5; REMOVAL=6; UPGRADE=7
UNAMES = {0:'wall',1:'support',2:'turret',3:'scout',4:'demo',5:'inter'}

def main():
    with open(REPLAY) as f:
        lines = [l.strip() for l in f if l.strip()]

    # Line 0 = config JSON
    config = json.loads(lines[0])

    # Collect deploy frames and all action frames
    deploy_frames = {}   # turn -> frame at stateType==0
    all_events_by_turn = collections.defaultdict(lambda: {'spawn':[], 'breach':[], 'death':[], 'attack':[]})

    for line in lines[1:]:
        frame = json.loads(line)
        ti = frame.get('turnInfo', [None,None,None,None])
        state_type = ti[0]
        turn = ti[1]

        if state_type == 0:
            deploy_frames[turn] = frame

        evs = frame.get('events', {})
        if isinstance(evs, dict):
            for ev in evs.get('spawn', []):
                all_events_by_turn[turn]['spawn'].append(ev)
            for ev in evs.get('breach', []):
                all_events_by_turn[turn]['breach'].append(ev)
            for ev in evs.get('death', []):
                all_events_by_turn[turn]['death'].append(ev)
            for ev in evs.get('attack', []):
                all_events_by_turn[turn]['attack'].append(ev)

    sorted_turns = sorted(deploy_frames.keys())

    # ========== STATE CURVES ==========
    print("=== STATE CURVES (at deploy frame) ===")
    print(f"{'T':>3} {'P1_HP':>6} {'P1_SP':>7} {'P1_MP':>7} {'P1_ms':>7} | {'P2_HP':>6} {'P2_SP':>7} {'P2_MP':>7} {'P2_ms':>7}")
    for t in sorted_turns:
        fr = deploy_frames[t]
        p1 = fr.get('p1Stats', [])
        p2 = fr.get('p2Stats', [])
        def g(lst, i): return round(lst[i],2) if i < len(lst) else '?'
        print(f"{t:>3} {g(p1,0):>6} {g(p1,1):>7} {g(p1,2):>7} {g(p1,3):>7} | {g(p2,0):>6} {g(p2,1):>7} {g(p2,2):>7} {g(p2,3):>7}")

    # ========== P2 (OPPONENT) STRUCTURE LAYOUT ==========
    print("\n=== OPPONENT (P2) STRUCTURE BUILDS (deploy frame diffs) ===")
    prev_walls = set(); prev_turrets = set(); prev_supports = set()

    def bucket_coords(p2u, idx):
        s = set()
        if p2u and idx < len(p2u):
            for u in p2u[idx]:
                s.add((u[0], u[1]))
        return s

    for t in sorted_turns:
        p2u = deploy_frames[t].get('p2Units', [])
        walls = bucket_coords(p2u, WALL)
        turrets = bucket_coords(p2u, TURRET)
        supports = bucket_coords(p2u, SUPPORT)
        upgrades = p2u[UPGRADE] if len(p2u) > UPGRADE else []

        new_w = sorted(walls - prev_walls)
        new_t = sorted(turrets - prev_turrets)
        new_s = sorted(supports - prev_supports)
        rm_w = sorted(prev_walls - walls)
        rm_t = sorted(prev_turrets - turrets)

        if new_w or new_t or new_s or upgrades or rm_w or rm_t:
            parts = []
            if new_w: parts.append(f"+walls{new_w}")
            if new_t: parts.append(f"+turrets{new_t}")
            if new_s: parts.append(f"+supports{new_s}")
            if upgrades: parts.append(f"upgrades={upgrades}")
            if rm_w: parts.append(f"-walls{rm_w}")
            if rm_t: parts.append(f"-turrets{rm_t}")
            print(f"  T{t}: {' '.join(parts)}")

        prev_walls = walls; prev_turrets = turrets; prev_supports = supports

    # Full layout at T0-T5
    print("\n  --- P2 Full Layout T0-T5 ---")
    for t in range(6):
        if t not in deploy_frames: continue
        p2u = deploy_frames[t].get('p2Units', [])
        walls = [(u[0],u[1]) for u in (p2u[WALL] if len(p2u)>WALL else [])]
        turrets = [(u[0],u[1],u[2]) for u in (p2u[TURRET] if len(p2u)>TURRET else [])]
        supports = [(u[0],u[1]) for u in (p2u[SUPPORT] if len(p2u)>SUPPORT else [])]
        upg = [(u[0],u[1]) for u in (p2u[UPGRADE] if len(p2u)>UPGRADE else [])]
        p2sp = deploy_frames[t].get('p2Stats',[])
        print(f"  T{t}: walls={walls}")
        print(f"       turrets={turrets}")
        print(f"       supports={supports} upgrades={upg}")
        print(f"       p2SP={p2sp[1] if len(p2sp)>1 else '?'}")

    # ========== AEGIS (P1) STRUCTURE BUILDS ==========
    print("\n=== AEGIS (P1) STRUCTURE BUILDS ===")
    prev_walls1 = set(); prev_turrets1 = set(); prev_supports1 = set()
    for t in sorted_turns:
        p1u = deploy_frames[t].get('p1Units', [])
        walls1 = set()
        turrets1 = set()
        supports1 = set()
        if p1u:
            for u in (p1u[WALL] if len(p1u)>WALL else []):
                walls1.add((u[0],u[1]))
            for u in (p1u[TURRET] if len(p1u)>TURRET else []):
                turrets1.add((u[0],u[1]))
            for u in (p1u[SUPPORT] if len(p1u)>SUPPORT else []):
                supports1.add((u[0],u[1]))
        upg1 = p1u[UPGRADE] if p1u and len(p1u)>UPGRADE else []

        new_w1 = sorted(walls1 - prev_walls1)
        new_t1 = sorted(turrets1 - prev_turrets1)
        new_s1 = sorted(supports1 - prev_supports1)
        rm_w1 = sorted(prev_walls1 - walls1)
        rm_t1 = sorted(prev_turrets1 - turrets1)

        if new_w1 or new_t1 or new_s1 or upg1 or rm_w1 or rm_t1:
            parts = []
            if new_w1: parts.append(f"+walls{new_w1}")
            if new_t1: parts.append(f"+turrets{new_t1}")
            if new_s1: parts.append(f"+supports{new_s1}")
            if upg1: parts.append(f"upgrades={upg1}")
            if rm_w1: parts.append(f"-walls{rm_w1}")
            if rm_t1: parts.append(f"-turrets{rm_t1}")
            print(f"  T{t}: {' '.join(parts)}")

        prev_walls1 = walls1; prev_turrets1 = turrets1; prev_supports1 = supports1

    # Full layout at T0
    t0 = sorted_turns[0] if sorted_turns else 0
    if t0 in deploy_frames:
        p1u = deploy_frames[t0].get('p1Units', [])
        w1 = [(u[0],u[1]) for u in (p1u[WALL] if len(p1u)>WALL else [])]
        t1 = [(u[0],u[1]) for u in (p1u[TURRET] if len(p1u)>TURRET else [])]
        s1 = [(u[0],u[1]) for u in (p1u[SUPPORT] if len(p1u)>SUPPORT else [])]
        print(f"\n  [Aegis T0 full] walls={w1} turrets={t1} supports={s1}")

    # ========== WAVES: spawn events ==========
    print("\n=== WAVE COMPOSITION (spawn events by turn) ===")
    for t in sorted(all_events_by_turn.keys()):
        spawns = all_events_by_turn[t]['spawn']
        p1_mobile = []
        p2_mobile = []
        # spawn: [[x,y], unitType, id, owner]
        for ev in spawns:
            if not isinstance(ev, list) or len(ev) < 4: continue
            loc = ev[0]; utype = ev[1]; uid = ev[2]; owner = ev[3]
            x,y = loc[0], loc[1]
            # Mobile units: scout=3, demo=4, inter=5
            if utype in (SCOUT, DEMO, INTER):
                if owner == 2:
                    p2_mobile.append((utype, x, y))
                elif owner == 1:
                    p1_mobile.append((utype, x, y))

        if p1_mobile or p2_mobile:
            def fmt_wave(mlist):
                counts = collections.Counter()
                locs = collections.defaultdict(list)
                for ut, x, y in mlist:
                    counts[ut] += 1
                    locs[ut].append((x,y))
                parts = []
                for ut in sorted(counts):
                    name = UNAMES.get(ut, f'type{ut}')
                    uniq_locs = sorted(set(locs[ut]))
                    parts.append(f"{counts[ut]}x{name}@{uniq_locs}")
                return ', '.join(parts)
            p1_str = fmt_wave(p1_mobile) if p1_mobile else '-'
            p2_str = fmt_wave(p2_mobile) if p2_mobile else '-'
            print(f"  T{t}: aegis=[{p1_str}] opp=[{p2_str}]")

    # ========== BREACH EVENTS ==========
    print("\n=== BREACH EVENTS ===")
    # breach: [[x,y], damage, id, owner]  owner = owner of the unit that breached
    total_p1_take = 0  # opp units breaching aegis's edge (owner==2)
    total_p2_take = 0  # aegis units breaching opp's edge (owner==1)
    for t in sorted(all_events_by_turn.keys()):
        breaches = all_events_by_turn[t]['breach']
        for ev in breaches:
            if not isinstance(ev, list) or len(ev) < 4: continue
            loc = ev[0]; dmg = ev[1]; uid = ev[2]; owner = ev[3]
            x,y = loc[0], loc[1]
            print(f"  T{t}: ({x},{y}) dmg={dmg} unit_owner={owner} ({'opp unit hits aegis' if owner==2 else 'aegis unit hits opp'})")
            if owner == 2:
                total_p1_take += 1
            else:
                total_p2_take += 1
    print(f"  Total opp-unit breaches (aegis takes HP): {total_p1_take}")
    print(f"  Total aegis-unit breaches (opp takes HP): {total_p2_take}")

    # ========== FINAL STATE ==========
    print("\n=== FINAL STATE ===")
    last_turn = max(deploy_frames.keys())
    p1f = deploy_frames[last_turn].get('p1Stats', [])
    p2f = deploy_frames[last_turn].get('p2Stats', [])
    print(f"  Last deploy turn: {last_turn}")
    print(f"  P1 (aegis): HP={p1f[0] if p1f else '?'} SP={p1f[1] if len(p1f)>1 else '?'} MP={p1f[2] if len(p1f)>2 else '?'} time={p1f[3] if len(p1f)>3 else '?'}ms")
    print(f"  P2 (opp):   HP={p2f[0] if p2f else '?'} SP={p2f[1] if len(p2f)>1 else '?'} MP={p2f[2] if len(p2f)>2 else '?'} time={p2f[3] if len(p2f)>3 else '?'}ms")

    # SP spend tracking: difference between expected and actual
    print("\n=== SP BANK OVER TURNS ===")
    print(f"{'T':>3} {'P1_SP':>7} {'P2_SP':>7} {'P1_MP':>7} {'P2_MP':>7}")
    for t in sorted_turns:
        fr = deploy_frames[t]
        p1 = fr.get('p1Stats', [])
        p2 = fr.get('p2Stats', [])
        def gs(lst, i): return round(lst[i],2) if i < len(lst) else '?'
        print(f"{t:>3} {gs(p1,1):>7} {gs(p2,1):>7} {gs(p1,2):>7} {gs(p2,2):>7}")

    # ========== AEGIS UPGRADES DETAIL ==========
    print("\n=== AEGIS UPGRADE HISTORY (p1Units[UPGRADE] per turn) ===")
    prev_upg = set()
    for t in sorted_turns:
        p1u = deploy_frames[t].get('p1Units', [])
        upg = p1u[UPGRADE] if p1u and len(p1u)>UPGRADE else []
        curr_upg = set()
        for u in upg:
            curr_upg.add((u[0],u[1]))
        new_upg = curr_upg - prev_upg
        if new_upg:
            print(f"  T{t}: new upgrades at {sorted(new_upg)}")
        prev_upg = curr_upg

    # ========== P2 UPGRADE HISTORY ==========
    print("\n=== OPPONENT UPGRADE HISTORY (p2Units[UPGRADE] per turn) ===")
    prev_upg2 = set()
    for t in sorted_turns:
        p2u = deploy_frames[t].get('p2Units', [])
        upg = p2u[UPGRADE] if p2u and len(p2u)>UPGRADE else []
        curr_upg2 = set()
        for u in upg:
            curr_upg2.add((u[0],u[1]))
        new_upg2 = curr_upg2 - prev_upg2
        if new_upg2:
            print(f"  T{t}: new upgrades at {sorted(new_upg2)}")
        prev_upg2 = curr_upg2

    # ========== CHECK FRAME COUNT PER TURN ==========
    print(f"\n=== TURNS COVERAGE ===")
    print(f"Deploy frames: {sorted(deploy_frames.keys())}")
    print(f"Action event turns: {sorted(all_events_by_turn.keys())}")

if __name__ == '__main__':
    main()
