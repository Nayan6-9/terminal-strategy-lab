#!/usr/bin/env python3
"""Analyze replay: 6-3-2026-13-31-22.replay. Aegis = player1 (bottom half)."""
import json, sys, collections

REPLAY = "/Users/your-user/Downloads/replays/aegis_1/l/6-3-2026-13-31-22.replay"

# Unit type indices: [walls, supports, turrets, scouts, demolishers, interceptors, removals, upgrades]
WALL=0; SUPPORT=1; TURRET=2; SCOUT=3; DEMO=4; INTER=5; REMOVAL=6; UPGRADE=7

def coord(unit): return (unit[0], unit[1])

def parse():
    config = None
    turns = {}  # turn -> {'p1':..., 'p2':..., 'p1u':..., 'p2u':..., 'events':[]}

    with open(REPLAY) as f:
        lines = f.readlines()

    config = json.loads(lines[0])

    for line in lines[1:]:
        line = line.strip()
        if not line:
            continue
        frame = json.loads(line)
        ti = frame.get('turnInfo', [None, None, None])
        state_type, turn, frame_idx = ti[0], ti[1], ti[2]

        if state_type == 0:  # deploy frame (start of turn)
            t = turns.setdefault(turn, {'p1':None,'p2':None,'p1u':None,'p2u':None,'events':[]})
            t['p1'] = frame.get('p1Stats', [])
            t['p2'] = frame.get('p2Stats', [])
            t['p1u'] = frame.get('p1Units', [])
            t['p2u'] = frame.get('p2Units', [])

        # Collect breach/spawn events from ALL frames
        events = frame.get('events', [])
        for ev in events:
            etype = ev.get('type', ev[0] if isinstance(ev, list) else None)
            if etype in ('breach', 'spawn', 1, 3):
                t2 = turns.setdefault(turn, {'p1':None,'p2':None,'p1u':None,'p2u':None,'events':[]})
                t2['events'].append(ev)

    return config, turns

def main():
    config, turns = parse()

    sorted_turns = sorted(turns.keys())
    print(f"=== TURNS FOUND: {sorted_turns} ===\n")

    # ---- HP / SP / MP curves ----
    print("=== STATE CURVES (deploy frame p1/p2 stats) ===")
    print(f"{'Turn':>4} {'P1_HP':>6} {'P1_SP':>6} {'P1_MP':>6} | {'P2_HP':>6} {'P2_SP':>6} {'P2_MP':>6}")
    for t in sorted_turns:
        d = turns[t]
        p1 = d['p1'] or []
        p2 = d['p2'] or []
        p1hp = p1[0] if len(p1)>0 else '?'
        p1sp = p1[1] if len(p1)>1 else '?'
        p1mp = p1[2] if len(p1)>2 else '?'
        p2hp = p2[0] if len(p2)>0 else '?'
        p2sp = p2[1] if len(p2)>1 else '?'
        p2mp = p2[2] if len(p2)>2 else '?'
        print(f"{t:>4} {p1hp:>6} {p1sp:>6} {p1mp:>6} | {p2hp:>6} {p2sp:>6} {p2mp:>6}")

    # ---- P2 (opponent) structure diffs at deploy frames ----
    print("\n=== OPPONENT (P2) STRUCTURE BUILDS ===")
    prev_walls = {}; prev_supports = {}; prev_turrets = {}

    def units_dict(ulist, idx):
        d = {}
        if ulist and idx < len(ulist):
            for u in ulist[idx]:
                c = (u[0], u[1])
                d[c] = u
        return d

    for t in sorted_turns:
        d = turns[t]
        p2u = d['p2u']
        if p2u is None:
            continue
        walls = units_dict(p2u, WALL)
        supports = units_dict(p2u, SUPPORT)
        turrets = units_dict(p2u, TURRET)
        upgrades_list = p2u[UPGRADE] if len(p2u) > UPGRADE else []

        new_walls = [c for c in walls if c not in prev_walls]
        new_supports = [c for c in supports if c not in prev_supports]
        new_turrets = [c for c in turrets if c not in prev_turrets]

        if new_walls or new_supports or new_turrets or upgrades_list:
            print(f"  T{t}: walls+{new_walls} turrets+{new_turrets} supports+{new_supports} upgrades={upgrades_list}")

        prev_walls = walls; prev_supports = supports; prev_turrets = turrets

    # Show full P2 layout at T0, T1, T2, T5
    for t in [0, 1, 2, 3, 4, 5]:
        if t not in turns: continue
        d = turns[t]
        p2u = d['p2u']
        if p2u is None: continue
        walls = [(u[0],u[1]) for u in (p2u[WALL] if len(p2u)>WALL else [])]
        turrets = [(u[0],u[1]) for u in (p2u[TURRET] if len(p2u)>TURRET else [])]
        supports = [(u[0],u[1]) for u in (p2u[SUPPORT] if len(p2u)>SUPPORT else [])]
        print(f"  [T{t} full] walls={walls} turrets={turrets} supports={supports}")

    # ---- Aegis (P1) structure builds ----
    print("\n=== AEGIS (P1) STRUCTURE BUILDS ===")
    prev_walls1 = {}; prev_turrets1 = {}; prev_supports1 = {}
    for t in sorted_turns:
        d = turns[t]
        p1u = d['p1u']
        if p1u is None: continue
        def units_dict1(ulist, idx):
            dd = {}
            if ulist and idx < len(ulist):
                for u in ulist[idx]:
                    c = (u[0], u[1])
                    dd[c] = u
            return dd
        walls1 = units_dict1(p1u, WALL)
        turrets1 = units_dict1(p1u, TURRET)
        supports1 = units_dict1(p1u, SUPPORT)
        upgrades1 = p1u[UPGRADE] if len(p1u) > UPGRADE else []
        new_walls1 = [c for c in walls1 if c not in prev_walls1]
        new_turrets1 = [c for c in turrets1 if c not in prev_turrets1]
        new_supports1 = [c for c in supports1 if c not in prev_supports1]
        if new_walls1 or new_turrets1 or new_supports1 or upgrades1:
            print(f"  T{t}: walls+{new_walls1} turrets+{new_turrets1} supports+{new_supports1} upgrades={upgrades1}")
        prev_walls1 = walls1; prev_turrets1 = turrets1; prev_supports1 = supports1

    # ---- Breach events ----
    print("\n=== BREACH EVENTS ===")
    # Re-scan all frames for breach events
    with open(REPLAY) as f:
        lines = f.readlines()

    # Breach event type: we need to figure out the event format
    # Check first few event structures
    print("  [Sample event structures from first frames:]")
    sample_count = 0
    for line in lines[1:20]:
        frame = json.loads(line.strip()) if line.strip() else {}
        evs = frame.get('events', [])
        for ev in evs[:2]:
            print(f"    {ev}")
            sample_count += 1
            if sample_count >= 5: break
        if sample_count >= 5: break

    breach_by_turn = collections.defaultdict(list)
    spawn_by_turn = collections.defaultdict(list)  # p2 spawns = aegis attacks on p2; p1 spawns = opponent attacks

    for line in lines[1:]:
        line = line.strip()
        if not line: continue
        frame = json.loads(line)
        ti = frame.get('turnInfo', [None, None, None])
        turn = ti[1]
        evs = frame.get('events', [])
        for ev in evs:
            if isinstance(ev, list):
                etype = ev[0]
                if etype == 5:  # breach
                    breach_by_turn[turn].append(ev)
                elif etype == 1:  # spawn
                    spawn_by_turn[turn].append(ev)
            elif isinstance(ev, dict):
                etype = ev.get('type')
                if etype == 'breach' or etype == 5:
                    breach_by_turn[turn].append(ev)
                elif etype == 'spawn' or etype == 1:
                    spawn_by_turn[turn].append(ev)

    print("\n  [Breach events by turn: (x,y,dmg,unitOwner)]")
    total_p1_breaches = 0  # p2's units breaching p1's side
    total_p2_breaches = 0  # p1's units breaching p2's side
    for t in sorted(breach_by_turn.keys()):
        for ev in breach_by_turn[t]:
            if isinstance(ev, list):
                # [type, x, y, dmg?, unitOwner?, ...]
                x,y = ev[1],ev[2]
                dmg = ev[3] if len(ev)>3 else '?'
                owner = ev[4] if len(ev)>4 else '?'
            else:
                x = ev.get('x', ev.get('location',[None,None])[0])
                y = ev.get('y', ev.get('location',[None,None])[1])
                dmg = ev.get('damage', '?')
                owner = ev.get('unitOwner','?')
            print(f"    T{t}: ({x},{y}) dmg={dmg} owner={owner}")
            if owner == 2:
                total_p1_breaches += 1
            elif owner == 1:
                total_p2_breaches += 1
    print(f"  Total p2-unit breaches (hits aegis): {total_p1_breaches}")
    print(f"  Total p1-unit breaches (hits opp): {total_p2_breaches}")

    # ---- Spawn events (waves) ----
    print("\n=== SPAWN EVENTS (mobile units) ===")
    # Determine unit types from config or assume: scout=3,demo=4,inter=5
    for t in sorted(spawn_by_turn.keys()):
        spawns = spawn_by_turn[t]
        p1_spawns = []
        p2_spawns = []
        for ev in spawns:
            if isinstance(ev, list):
                # [type, x, y, unitType, owner, ...]
                ux = ev[1]; uy = ev[2]
                utype = ev[3] if len(ev)>3 else '?'
                owner = ev[4] if len(ev)>4 else '?'
            else:
                ux = ev.get('x','?'); uy = ev.get('y','?')
                utype = ev.get('unitType','?')
                owner = ev.get('unitOwner','?')
            if owner == 1:
                p1_spawns.append((utype, ux, uy))
            elif owner == 2:
                p2_spawns.append((utype, ux, uy))

        def summarize_spawns(sp_list):
            counts = collections.Counter()
            locs = collections.defaultdict(list)
            for ut, x, y in sp_list:
                counts[ut] += 1
                locs[ut].append((x,y))
            parts = []
            unames = {3:'scout',4:'demo',5:'inter'}
            for ut, cnt in sorted(counts.items()):
                name = unames.get(ut, f'type{ut}')
                sample_locs = list(set(locs[ut]))[:3]
                parts.append(f"{cnt}x{name}@{sample_locs}")
            return ', '.join(parts)

        if p1_spawns or p2_spawns:
            print(f"  T{t}: P1(aegis)=[{summarize_spawns(p1_spawns)}] P2(opp)=[{summarize_spawns(p2_spawns)}]")

    # ---- Final state ----
    print("\n=== FINAL STATE ===")
    last_turn = max(sorted_turns)
    d = turns[last_turn]
    p1 = d['p1'] or []
    p2 = d['p2'] or []
    print(f"  Last turn: {last_turn}")
    print(f"  P1 (aegis): {p1}")
    print(f"  P2 (opp):   {p2}")

    # Time tracking
    print("\n=== TIME (p1/p2 ms per turn) ===")
    for t in sorted_turns:
        d = turns[t]
        p1 = d['p1'] or []
        p2 = d['p2'] or []
        p1t = p1[3] if len(p1)>3 else '?'
        p2t = p2[3] if len(p2)>3 else '?'
        if p1t != '?' or p2t != '?':
            print(f"  T{t}: p1_time={p1t}ms p2_time={p2t}ms")

if __name__ == '__main__':
    main()
