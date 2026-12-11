#!/usr/bin/env python3
"""Analyze aegis win replay: 6-3-2026-13-32-9.replay
Aegis = player1 = bottom half. Extract schema fields.
"""
import json, sys

REPLAY = "/Users/your-user/Downloads/replays/aegis_1/w/6-3-2026-13-32-9.replay"

# Unit type indices in p1Units/p2Units lists
# [walls, supports, turrets, scouts, demolishers, interceptors, removals, upgrades]
WALLS=0; SUPPORTS=1; TURRETS=2; SCOUTS=3; DEMOLISHERS=4; INTERCEPTORS=5; REMOVALS=6; UPGRADES=7

def unit_set(units_by_type, tidx):
    """Return set of (x,y) for unit type index tidx."""
    if tidx >= len(units_by_type):
        return set()
    return set((u[0], u[1]) for u in units_by_type[tidx])

def main():
    breaches_p1 = []   # enemy breached aegis (p2 units breaching p1 side)
    breaches_p2 = []   # aegis breached enemy (p1 units breaching p2 side)

    # Track aegis (p1) aegis state per deploy frame
    aegis_states = []  # (turn, hp, sp, mp, time_ms)
    p2_states = []     # (turn, hp, sp, mp)

    # Track enemy builds: walls/supports/turrets at deploy frames
    # We'll record the full snapshot each deploy frame for diff
    p2_prev_walls = set()
    p2_prev_supports = set()
    p2_prev_turrets = set()
    p2_prev_upgrades = set()

    enemy_builds = {}  # turn -> {new_walls, new_supports, new_turrets, new_upgrades, removed_walls, etc}

    # Spawn events per turn (deploy frames have stateType=0)
    spawn_events = {}  # turn -> list of {type, x, y, owner}
    # breach events
    breach_events = []  # {turn, x, y, unitOwner, damage}

    # Aegis aegis structures at deploy frames: track turret upgrades
    p1_prev_turrets = set()
    p1_prev_walls = set()
    p1_prev_supports = set()
    p1_prev_upgrades = set()
    aegis_builds = {}

    current_turn = None
    current_state_type = None
    last_deploy_turn = None

    line_count = 0
    with open(REPLAY, 'r') as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            line_count += 1
            try:
                frame = json.loads(line)
            except:
                continue

            turn_info = frame.get('turnInfo')
            if not turn_info:
                continue

            state_type = turn_info[0]
            turn = turn_info[1]

            # Collect events from all frames
            events = frame.get('events', {})
            if events:
                # Spawn events
                spawns = events.get('spawn', [])
                for s in spawns:
                    # [x, y, hp, owner, unitType, id, ...] or similar
                    # From gamelib: spawn event fields vary; common: [x, y, owner, unitType, id]
                    # Let's check length and parse carefully
                    if len(s) >= 4:
                        if turn not in spawn_events:
                            spawn_events[turn] = []
                        spawn_events[turn].append(s)

                # Breach events: [x, y, damage, unitOwner, ...]
                breaches = events.get('breach', [])
                for b in breaches:
                    if len(b) >= 4:
                        breach_events.append({
                            'turn': turn,
                            'x': b[0],
                            'y': b[1],
                            'damage': b[2],
                            'unitOwner': b[3]
                        })

            # Only process deploy frames for state/build tracking
            if state_type != 0:
                continue

            # Deploy frame
            p1s = frame.get('p1Stats', [])
            p2s = frame.get('p2Stats', [])

            p1hp = p1s[0] if len(p1s) > 0 else None
            p1sp = p1s[1] if len(p1s) > 1 else None
            p1mp = p1s[2] if len(p1s) > 2 else None
            p1time = p1s[3] if len(p1s) > 3 else None

            p2hp = p2s[0] if len(p2s) > 0 else None
            p2sp = p2s[1] if len(p2s) > 1 else None
            p2mp = p2s[2] if len(p2s) > 2 else None

            aegis_states.append((turn, p1hp, p1sp, p1mp, p1time))
            p2_states.append((turn, p2hp, p2sp, p2mp))

            # P2 (enemy) builds diff
            p2_units = frame.get('p2Units', [])
            cur_walls = unit_set(p2_units, WALLS)
            cur_supports = unit_set(p2_units, SUPPORTS)
            cur_turrets = unit_set(p2_units, TURRETS)
            cur_upgrades = unit_set(p2_units, UPGRADES)

            new_walls = cur_walls - p2_prev_walls
            new_supports = cur_supports - p2_prev_supports
            new_turrets = cur_turrets - p2_prev_turrets
            new_upgrades = cur_upgrades - p2_prev_upgrades
            rem_walls = p2_prev_walls - cur_walls
            rem_turrets = p2_prev_turrets - cur_turrets

            if any([new_walls, new_supports, new_turrets, new_upgrades, rem_walls, rem_turrets]):
                enemy_builds[turn] = {
                    'new_walls': sorted(new_walls),
                    'new_supports': sorted(new_supports),
                    'new_turrets': sorted(new_turrets),
                    'new_upgrades': sorted(new_upgrades),
                    'rem_walls': sorted(rem_walls),
                    'rem_turrets': sorted(rem_turrets),
                    'total_walls': len(cur_walls),
                    'total_supports': len(cur_supports),
                    'total_turrets': len(cur_turrets),
                }

            p2_prev_walls = cur_walls
            p2_prev_supports = cur_supports
            p2_prev_turrets = cur_turrets
            p2_prev_upgrades = cur_upgrades

            # P1 (aegis) builds diff
            p1_units = frame.get('p1Units', [])
            a_walls = unit_set(p1_units, WALLS)
            a_supports = unit_set(p1_units, SUPPORTS)
            a_turrets = unit_set(p1_units, TURRETS)
            a_upgrades = unit_set(p1_units, UPGRADES)

            new_a_walls = a_walls - p1_prev_walls
            new_a_supports = a_supports - p1_prev_supports
            new_a_turrets = a_turrets - p1_prev_turrets
            new_a_upgrades = a_upgrades - p1_prev_upgrades

            if any([new_a_walls, new_a_supports, new_a_turrets, new_a_upgrades]):
                aegis_builds[turn] = {
                    'new_walls': sorted(new_a_walls),
                    'new_supports': sorted(new_a_supports),
                    'new_turrets': sorted(new_a_turrets),
                    'new_upgrades': sorted(new_a_upgrades),
                    'total_walls': len(a_walls),
                    'total_supports': len(a_supports),
                    'total_turrets': len(a_turrets),
                }

            p1_prev_walls = a_walls
            p1_prev_supports = a_supports
            p1_prev_turrets = a_turrets
            p1_prev_upgrades = a_upgrades

            last_deploy_turn = turn

    print(f"=== REPLAY SUMMARY: {line_count} frames, last deploy turn={last_deploy_turn} ===\n")

    print("=== FINAL STATS ===")
    if aegis_states:
        last = aegis_states[-1]
        print(f"Aegis (p1) final: turn={last[0]}, HP={last[1]}, SP={last[2]}, MP={last[3]}, time_ms={last[4]}")
    if p2_states:
        last2 = p2_states[-1]
        print(f"Enemy (p2) final: turn={last2[0]}, HP={last2[1]}, SP={last2[2]}, MP={last2[3]}")

    print("\n=== AEGIS HP CURVE (all deploy frames) ===")
    for t, hp, sp, mp, tm in aegis_states:
        print(f"  T{t}: HP={hp} SP={sp} MP={mp} time={tm}ms")

    print("\n=== ENEMY HP CURVE (all deploy frames) ===")
    for t, hp, sp, mp in p2_states:
        print(f"  T{t}: HP={hp} SP={sp} MP={mp}")

    print("\n=== ENEMY BUILDS BY TURN ===")
    for turn in sorted(enemy_builds.keys()):
        b = enemy_builds[turn]
        print(f"  T{turn}: +walls={b['new_walls']} +supports={b['new_supports']} +turrets={b['new_turrets']} +upgrades={b['new_upgrades']} -walls={b['rem_walls']} -turrets={b['rem_turrets']} | totals W={b['total_walls']} S={b['total_supports']} T={b['total_turrets']}")

    print("\n=== AEGIS BUILDS BY TURN ===")
    for turn in sorted(aegis_builds.keys()):
        b = aegis_builds[turn]
        print(f"  T{turn}: +walls={b['new_walls']} +supports={b['new_supports']} +turrets={b['new_turrets']} +upgrades={b['new_upgrades']} | totals W={b['total_walls']} S={b['total_supports']} T={b['total_turrets']}")

    print("\n=== BREACH EVENTS ===")
    # Group by turn
    breach_by_turn = {}
    for b in breach_events:
        t = b['turn']
        if t not in breach_by_turn:
            breach_by_turn[t] = []
        breach_by_turn[t].append(b)

    total_breach_p1 = 0  # p2 units breaching p1 (aegis takes damage)
    total_breach_p2 = 0  # p1 units breaching p2 (enemy takes damage)
    for t in sorted(breach_by_turn.keys()):
        for b in breach_by_turn[t]:
            owner = b['unitOwner']
            dmg = b['damage']
            # unitOwner=2 means p2 unit breached (so p1/aegis takes damage)
            # unitOwner=1 means p1/aegis unit breached (enemy takes damage)
            if owner == 2:
                total_breach_p1 += dmg
                side = "->AEGIS"
            else:
                total_breach_p2 += dmg
                side = "->ENEMY"
            print(f"  T{t}: {side} at ({b['x']},{b['y']}) dmg={dmg} (unitOwner={owner})")

    print(f"\nTotal breach damage AEGIS took: {total_breach_p1}")
    print(f"Total breach damage ENEMY took: {total_breach_p2}")

    print("\n=== SPAWN EVENTS (first few per turn) ===")
    for t in sorted(spawn_events.keys()):
        spawnlist = spawn_events[t]
        # show summary: count per unitType
        types = {}
        for s in spawnlist:
            # fields: depends on game version; try index 4 for unit type, 3 for owner
            # common format from replay: [x, y, hp, owner, unitType, id]
            if len(s) >= 5:
                owner = s[3]
                utype = s[4]
            elif len(s) >= 4:
                owner = s[3]
                utype = '?'
            else:
                owner = '?'
                utype = '?'
            key = (owner, utype)
            types[key] = types.get(key, 0) + 1
        print(f"  T{t}: {dict(sorted(types.items()))}")

    # Check if there's a winner field in any frame
    print("\n=== CHECKING ENDGAME ===")
    # Re-scan last few lines for endgame info
    lines_buf = []
    with open(REPLAY, 'r') as f:
        for line in f:
            lines_buf.append(line.strip())
            if len(lines_buf) > 20:
                lines_buf.pop(0)
    for line in lines_buf:
        if not line:
            continue
        try:
            frame = json.loads(line)
            if 'endStats' in frame or 'winner' in frame or frame.get('turnInfo', [None])[0] == 2:
                print(f"  Endgame frame: {json.dumps(frame)[:500]}")
        except:
            pass

    print("\nDone.")

if __name__ == '__main__':
    main()
