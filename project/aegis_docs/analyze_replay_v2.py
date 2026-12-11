#!/usr/bin/env python3
"""Analyze ranked loss replay: 6-3-2026-13-31-11.replay
Frame format (from debug):
  turnInfo = [stateType, turn, frameIdx, lineIdx]
  spawn event: [[x, y], unit_type_idx, id, owner(1=p1,2=p2)]
  breach event: [[x, y], owner, damage, id, ...]
  unit entries: [[x, y], hp, id, owner]  (in action frames)
"""
import json
from collections import defaultdict, Counter

REPLAY = "/Users/your-user/Downloads/replays/aegis_1/l/6-3-2026-13-31-11.replay"

# unit type indices in spawn events
TYPE_WALL = 0
TYPE_SUPPORT = 1
TYPE_TURRET = 2
TYPE_SCOUT = 3
TYPE_DEMOLISHER = 4
TYPE_INTERCEPTOR = 5
TYPE_REMOVAL = 6
TYPE_UPGRADE = 7

TYPE_NAMES = {0: 'wall', 1: 'support', 2: 'turret', 3: 'scout', 4: 'demolisher', 5: 'interceptor', 6: 'removal', 7: 'upgrade'}
MOBILE = {3, 4, 5}
STRUCTURE = {0, 1, 2}

def main():
    with open(REPLAY) as f:
        lines = f.readlines()

    config = json.loads(lines[0])

    # --- Stats per turn from deploy frames ---
    # Deploy frames have p1Stats/p2Stats but empty p1Units/p2Units
    # Action frames have populated p1Units/p2Units and events

    turn_deploy_stats = {}  # turn -> {p1hp, p2hp, p1sp, p2sp, p1mp, p2mp, p1time, p2time}

    # Track structures from action frames at the START of each turn (frame frameIdx=0)
    # We'll track p2 structures at first action frame of each turn
    p2_struct_by_turn = {}  # turn -> {walls: set, supports: set, turrets: set, upgrades: set}
    p1_struct_by_turn = {}

    spawn_by_turn = defaultdict(list)  # turn -> list of {type, owner, x, y}
    breach_by_turn = defaultdict(list)  # turn -> list of {x, y, owner, damage}

    # Also grab stats from action frames to get actual HP
    action_stats_by_turn = {}  # turn -> {p1hp, p2hp, p1sp, p2sp, p1mp, p2mp}

    for line in lines[1:]:
        line = line.strip()
        if not line:
            continue
        frame = json.loads(line)
        ti = frame.get('turnInfo', [])
        if not ti or len(ti) < 2:
            continue
        state_type = ti[0]
        turn = ti[1]
        frame_idx = ti[2] if len(ti) > 2 else -1

        p1s = frame.get('p1Stats', [])
        p2s = frame.get('p2Stats', [])
        p1hp = p1s[0] if p1s else None
        p2hp = p2s[0] if p2s else None
        p1sp = p1s[1] if len(p1s) > 1 else None
        p2sp = p2s[1] if len(p2s) > 1 else None
        p1mp = p1s[2] if len(p1s) > 2 else None
        p2mp = p2s[2] if len(p2s) > 2 else None
        p1time = p1s[3] if len(p1s) > 3 else 0
        p2time = p2s[3] if len(p2s) > 3 else 0

        if state_type == 0:
            # Deploy frame
            turn_deploy_stats[turn] = dict(
                p1hp=p1hp, p2hp=p2hp, p1sp=p1sp, p2sp=p2sp,
                p1mp=p1mp, p2mp=p2mp, p1time=p1time, p2time=p2time
            )

        if state_type == 1:
            # Action frame - collect stats and units
            if turn not in action_stats_by_turn:
                action_stats_by_turn[turn] = dict(
                    p1hp=p1hp, p2hp=p2hp, p1sp=p1sp, p2sp=p2sp,
                    p1mp=p1mp, p2mp=p2mp, p1time=p1time, p2time=p2time
                )

            # Parse unit lists (only meaningful in action frames)
            p2u = frame.get('p2Units', [])
            p1u = frame.get('p1Units', [])

            def get_struct_positions(ulist, type_idx):
                # unit entry format: [x, y, hp, id]
                if type_idx < len(ulist) and ulist[type_idx]:
                    return {(u[0], u[1]) for u in ulist[type_idx]}
                return set()

            if turn not in p2_struct_by_turn and p2u:
                walls = get_struct_positions(p2u, TYPE_WALL)
                supports = get_struct_positions(p2u, TYPE_SUPPORT)
                turrets = get_struct_positions(p2u, TYPE_TURRET)
                upgrades = get_struct_positions(p2u, TYPE_UPGRADE)
                if walls or supports or turrets or upgrades:
                    p2_struct_by_turn[turn] = dict(walls=walls, supports=supports,
                                                    turrets=turrets, upgrades=upgrades)
            if turn not in p1_struct_by_turn and p1u:
                walls = get_struct_positions(p1u, TYPE_WALL)
                supports = get_struct_positions(p1u, TYPE_SUPPORT)
                turrets = get_struct_positions(p1u, TYPE_TURRET)
                upgrades = get_struct_positions(p1u, TYPE_UPGRADE)
                if walls or supports or turrets or upgrades:
                    p1_struct_by_turn[turn] = dict(walls=walls, supports=supports,
                                                    turrets=turrets, upgrades=upgrades)

            events = frame.get('events', {})

            # Spawn events: [[x,y], type, id, owner]
            for sp in events.get('spawn', []):
                pos = sp[0]
                utype = sp[1]
                owner = sp[3]
                spawn_by_turn[turn].append({'x': pos[0], 'y': pos[1], 'type': utype, 'owner': owner})

            # Breach events: [[x,y], owner, damage, id, ...]
            for br in events.get('breach', []):
                pos = br[0]
                owner = br[1]
                damage = br[2]
                breach_by_turn[turn].append({'x': pos[0], 'y': pos[1], 'owner': owner, 'damage': damage})

    # === REPORT ===
    all_turns = sorted(set(list(turn_deploy_stats.keys()) + list(action_stats_by_turn.keys())))

    print("=== TURN-BY-TURN STATE (HP/SP/MP at start of turn = deploy frame) ===")
    for t in sorted(turn_deploy_stats.keys()):
        s = turn_deploy_stats[t]
        print(f"  T{t:3d}: P1={s['p1hp']:5.1f}HP {s['p1sp']:5.1f}SP {s['p1mp']:5.1f}MP | "
              f"P2={s['p2hp']:5.1f}HP {s['p2sp']:5.1f}SP {s['p2mp']:5.1f}MP | "
              f"time P1={s['p1time']:.0f}ms P2={s['p2time']:.0f}ms")

    print("\n=== P2 STRUCTURE LAYOUT (first action frame per turn) ===")
    prev_walls = set()
    prev_turrets = set()
    prev_supports = set()
    prev_upgrades = set()
    for t in sorted(p2_struct_by_turn.keys()):
        s = p2_struct_by_turn[t]
        walls = s['walls']
        turrets = s['turrets']
        supports = s['supports']
        upgrades = s['upgrades']
        new_walls = walls - prev_walls
        rem_walls = prev_walls - walls
        new_turrets = turrets - prev_turrets
        rem_turrets = prev_turrets - turrets
        new_supports = supports - prev_supports
        rem_supports = prev_supports - supports
        new_upgrades = upgrades - prev_upgrades
        changes = []
        for pos in sorted(new_walls): changes.append(f"+W{pos}")
        for pos in sorted(rem_walls): changes.append(f"-W{pos}")
        for pos in sorted(new_turrets): changes.append(f"+T{pos}")
        for pos in sorted(rem_turrets): changes.append(f"-T{pos}")
        for pos in sorted(new_supports): changes.append(f"+S{pos}")
        for pos in sorted(rem_supports): changes.append(f"-S{pos}")
        for pos in sorted(new_upgrades): changes.append(f"+U{pos}")
        print(f"  T{t:3d}: total W={len(walls)} T={len(turrets)} S={len(supports)} U={len(upgrades)} | "
              f"changes: {', '.join(changes) if changes else '(none)'}")
        prev_walls = walls
        prev_turrets = turrets
        prev_supports = supports
        prev_upgrades = upgrades

    print("\n=== P1 (AEGIS) STRUCTURE LAYOUT (first action frame per turn) ===")
    prev_walls = set()
    prev_turrets = set()
    prev_supports = set()
    prev_upgrades = set()
    for t in sorted(p1_struct_by_turn.keys()):
        s = p1_struct_by_turn[t]
        walls = s['walls']
        turrets = s['turrets']
        supports = s['supports']
        upgrades = s['upgrades']
        new_walls = walls - prev_walls
        rem_walls = prev_walls - walls
        new_turrets = turrets - prev_turrets
        rem_turrets = prev_turrets - turrets
        new_supports = supports - prev_supports
        rem_supports = prev_supports - supports
        new_upgrades = upgrades - prev_upgrades
        changes = []
        for pos in sorted(new_walls): changes.append(f"+W{pos}")
        for pos in sorted(rem_walls): changes.append(f"-W{pos}")
        for pos in sorted(new_turrets): changes.append(f"+T{pos}")
        for pos in sorted(rem_turrets): changes.append(f"-T{pos}")
        for pos in sorted(new_supports): changes.append(f"+S{pos}")
        for pos in sorted(rem_supports): changes.append(f"-S{pos}")
        for pos in sorted(new_upgrades): changes.append(f"+U{pos}")
        print(f"  T{t:3d}: total W={len(walls)} T={len(turrets)} S={len(supports)} U={len(upgrades)} | "
              f"changes: {', '.join(changes) if changes else '(none)'}")
        prev_walls = walls
        prev_turrets = turrets
        prev_supports = supports
        prev_upgrades = upgrades

    print("\n=== SPAWN EVENTS (mobile units, by turn) ===")
    for t in sorted(spawn_by_turn.keys()):
        events = spawn_by_turn[t]
        mobile = [e for e in events if e['type'] in MOBILE]
        if not mobile:
            continue
        p1 = [e for e in mobile if e['owner'] == 1]
        p2 = [e for e in mobile if e['owner'] == 2]
        def summarize(units):
            c = Counter(e['type'] for e in units)
            spawntiles = sorted(set((e['x'], e['y']) for e in units))
            return ', '.join(f"{cnt}x{TYPE_NAMES[tt]}" for tt, cnt in sorted(c.items())) + f" tiles={spawntiles[:6]}"
        if p1:
            print(f"  T{t:3d} P1(aegis): {summarize(p1)}")
        if p2:
            print(f"  T{t:3d} P2(enemy): {summarize(p2)}")

    print("\n=== BREACH EVENTS ===")
    total_enemy_scored = 0  # enemy units (owner=2) breach P1's edge
    total_aegis_scored = 0  # aegis units (owner=1) breach P2's edge
    enemy_breach_tiles = Counter()
    aegis_breach_tiles = Counter()
    for t in sorted(breach_by_turn.keys()):
        for br in breach_by_turn[t]:
            owner = br['owner']
            dmg = br['damage']
            pos = (br['x'], br['y'])
            if owner == 2:
                total_enemy_scored += 1
                enemy_breach_tiles[pos] += 1
                print(f"  T{t:3d}: ENEMY breaches P1 @ {pos} dmg={dmg}")
            else:
                total_aegis_scored += 1
                aegis_breach_tiles[pos] += 1
                print(f"  T{t:3d}: AEGIS breaches P2 @ {pos} dmg={dmg}")

    print(f"\n  Summary: enemy_scored={total_enemy_scored} breaches, aegis_scored={total_aegis_scored} breaches")
    if enemy_breach_tiles:
        print(f"  Enemy breach tiles: {dict(enemy_breach_tiles)}")
    if aegis_breach_tiles:
        print(f"  Aegis breach tiles: {dict(aegis_breach_tiles)}")

    # Final HP computation
    print("\n=== DAMAGE TIMELINE (HP changes between turns) ===")
    hp_list = [(t, s['p1hp'], s['p2hp']) for t, s in sorted(turn_deploy_stats.items())]
    for i in range(1, len(hp_list)):
        t0, p1hp0, p2hp0 = hp_list[i-1]
        t1, p1hp1, p2hp1 = hp_list[i]
        d1 = p1hp1 - p1hp0
        d2 = p2hp1 - p2hp0
        if d1 != 0 or d2 != 0:
            print(f"  T{t0}->T{t1}: P1 {p1hp0:.0f}→{p1hp1:.0f} ({d1:+.0f})  P2 {p2hp0:.0f}→{p2hp1:.0f} ({d2:+.0f})")

    # Aegis mobile unit count per turn
    print("\n=== AEGIS MP USAGE PER TURN ===")
    for t in sorted(spawn_by_turn.keys()):
        events = spawn_by_turn[t]
        p1_mobile = [e for e in events if e['type'] in MOBILE and e['owner'] == 1]
        if not p1_mobile:
            continue
        cost = {3: 1, 4: 2, 5: 1}
        total_mp = sum(cost.get(e['type'], 0) for e in p1_mobile)
        c = Counter(e['type'] for e in p1_mobile)
        mp_start = turn_deploy_stats.get(t, {}).get('p1mp', '?')
        print(f"  T{t:3d}: MP_at_deploy={mp_start:.2f}, spent≈{total_mp} MP: " +
              ', '.join(f"{cnt}x{TYPE_NAMES[tt]}" for tt, cnt in sorted(c.items())))

    print("\n=== ENEMY MP USAGE PER TURN ===")
    for t in sorted(spawn_by_turn.keys()):
        events = spawn_by_turn[t]
        p2_mobile = [e for e in events if e['type'] in MOBILE and e['owner'] == 2]
        if not p2_mobile:
            continue
        cost = {3: 1, 4: 2, 5: 1}
        total_mp = sum(cost.get(e['type'], 0) for e in p2_mobile)
        c = Counter(e['type'] for e in p2_mobile)
        mp_start = turn_deploy_stats.get(t, {}).get('p2mp', '?')
        print(f"  T{t:3d}: MP_at_deploy={mp_start:.2f}, spent≈{total_mp} MP: " +
              ', '.join(f"{cnt}x{TYPE_NAMES[tt]}" for tt, cnt in sorted(c.items())))

    # Check: structure spawn events
    print("\n=== STRUCTURE SPAWN EVENTS (P2 structures placed) ===")
    for t in sorted(spawn_by_turn.keys()):
        events = spawn_by_turn[t]
        structs = [e for e in events if e['type'] in STRUCTURE and e['owner'] == 2]
        if structs:
            c = Counter(e['type'] for e in structs)
            positions = sorted(set((e['x'], e['y']) for e in structs))
            print(f"  T{t:3d}: " + ', '.join(f"{cnt}x{TYPE_NAMES[tt]}" for tt, cnt in sorted(c.items())) + f" @ {positions[:10]}")

    print("\n=== P2 STRUCTURE SPAWN EVENTS (all) sorted by turn ===")
    for t in sorted(spawn_by_turn.keys()):
        events = spawn_by_turn[t]
        structs = [e for e in events if e['type'] in STRUCTURE and e['owner'] == 2]
        upgrades = [e for e in events if e['type'] == TYPE_UPGRADE and e['owner'] == 2]
        removals = [e for e in events if e['type'] == TYPE_REMOVAL and e['owner'] == 2]
        if structs or upgrades or removals:
            for e in structs:
                print(f"  T{t:3d}: +{TYPE_NAMES[e['type']]} @ ({e['x']},{e['y']})")
            for e in upgrades:
                print(f"  T{t:3d}: UPGRADE @ ({e['x']},{e['y']})")
            for e in removals:
                print(f"  T{t:3d}: REMOVE @ ({e['x']},{e['y']})")

if __name__ == '__main__':
    main()
