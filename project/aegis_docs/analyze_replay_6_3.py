#!/usr/bin/env python3
"""Analyze ranked loss replay: 6-3-2026-13-31-11.replay (aegis = player1 = bottom half)."""
import json
import sys
from collections import defaultdict

REPLAY = "/Users/your-user/Downloads/replays/aegis_1/l/6-3-2026-13-31-11.replay"

# Unit type indices in p1Units/p2Units lists
IDX_WALLS = 0
IDX_SUPPORTS = 1
IDX_TURRETS = 2
IDX_SCOUTS = 3
IDX_DEMOLISHERS = 4
IDX_INTERCEPTORS = 5
IDX_REMOVALS = 6
IDX_UPGRADES = 7

def parse_unit_list(units_list, idx):
    """Return list of [x, y, hp, id] for unit type idx."""
    if units_list and idx < len(units_list):
        return units_list[idx] or []
    return []

def unit_set(units_list, idx):
    """Return set of (x, y) for unit type idx."""
    return {(u[0], u[1]) for u in parse_unit_list(units_list, idx)}

def count_units(units_list, idx):
    return len(parse_unit_list(units_list, idx))

def main():
    deploy_frames = []  # list of (turn, p1stats, p2stats, p1units, p2units)
    breaches = []       # list of (turn, x, y, unit_owner, damage)
    all_events_by_turn = defaultdict(list)

    with open(REPLAY) as f:
        lines = f.readlines()

    # Line 1 is config
    config = json.loads(lines[0])
    print("=== CONFIG SNIPPET ===")
    # Show key fields
    for k in ['startingHP', 'startingMP', 'startingSP', 'bitGrowthRate', 'coresPerRound',
              'metalForBreach', 'turnIntervalForBitSchedule', 'unitInformation']:
        if k in config:
            v = config[k]
            if k == 'unitInformation':
                print(f"  {k}: {json.dumps(v)[:300]}")
            else:
                print(f"  {k}: {v}")

    spawn_events_by_turn = defaultdict(list)  # turn -> list of {type, owner, x, y}
    breach_events_by_turn = defaultdict(list)  # turn -> list of {x, y, owner, damage}

    # Parse all frames
    prev_p2_walls = set()
    prev_p2_supports = set()
    prev_p2_turrets = set()
    prev_p2_upgrades = set()

    p2_build_log = []  # (turn, action, type, x, y)
    turn_stats = {}  # turn -> {p1hp, p2hp, p1sp, p2sp, p1mp, p2mp, p1time, p2time}

    last_deploy_turn = -1

    for line in lines[1:]:
        line = line.strip()
        if not line:
            continue
        try:
            frame = json.loads(line)
        except:
            continue

        ti = frame.get('turnInfo', [])
        if not ti or len(ti) < 2:
            continue
        state_type = ti[0]
        turn = ti[1]

        # Collect events
        events = frame.get('events', {})
        spawns = events.get('spawn', [])
        for sp in spawns:
            # sp format: [x, y, hp, max_hp, owner(1-based), unit_type_idx, id, ...]
            if len(sp) >= 6:
                spawn_events_by_turn[turn].append({
                    'x': sp[0], 'y': sp[1], 'owner': sp[4], 'type': sp[5]
                })
        breaches_ev = events.get('breach', [])
        for br in breaches_ev:
            # br format: [x, y, damage, unit_owner, ...]
            if len(br) >= 4:
                breach_events_by_turn[turn].append({
                    'x': br[0], 'y': br[1], 'damage': br[2], 'owner': br[3]
                })

        if state_type != 0:
            continue

        # Deploy frame
        p1s = frame.get('p1Stats', [30, 40, 5, 0])
        p2s = frame.get('p2Stats', [30, 40, 5, 0])
        p1u = frame.get('p1Units', [])
        p2u = frame.get('p2Units', [])

        p1hp = p1s[0] if len(p1s) > 0 else '?'
        p2hp = p2s[0] if len(p2s) > 0 else '?'
        p1sp = p1s[1] if len(p1s) > 1 else '?'
        p2sp = p2s[1] if len(p2s) > 1 else '?'
        p1mp = p1s[2] if len(p1s) > 2 else '?'
        p2mp = p2s[2] if len(p2s) > 2 else '?'
        p1time = p1s[3] if len(p1s) > 3 else 0
        p2time = p2s[3] if len(p2s) > 3 else 0

        turn_stats[turn] = dict(p1hp=p1hp, p2hp=p2hp, p1sp=p1sp, p2sp=p2sp,
                                 p1mp=p1mp, p2mp=p2mp, p1time=p1time, p2time=p2time)

        # Track p2 build changes
        cur_p2_walls = unit_set(p2u, IDX_WALLS)
        cur_p2_supports = unit_set(p2u, IDX_SUPPORTS)
        cur_p2_turrets = unit_set(p2u, IDX_TURRETS)
        cur_p2_upgrades_raw = parse_unit_list(p2u, IDX_UPGRADES)
        cur_p2_upgrades = {(u[0], u[1]) for u in cur_p2_upgrades_raw}

        if turn > 0:
            for pos in cur_p2_walls - prev_p2_walls:
                p2_build_log.append((turn, 'BUILD_WALL', pos[0], pos[1]))
            for pos in prev_p2_walls - cur_p2_walls:
                p2_build_log.append((turn, 'REMOVE_WALL', pos[0], pos[1]))
            for pos in cur_p2_turrets - prev_p2_turrets:
                p2_build_log.append((turn, 'BUILD_TURRET', pos[0], pos[1]))
            for pos in prev_p2_turrets - cur_p2_turrets:
                p2_build_log.append((turn, 'REMOVE_TURRET', pos[0], pos[1]))
            for pos in cur_p2_supports - prev_p2_supports:
                p2_build_log.append((turn, 'BUILD_SUPPORT', pos[0], pos[1]))
            for pos in cur_p2_upgrades - prev_p2_upgrades:
                p2_build_log.append((turn, 'UPGRADE', pos[0], pos[1]))

        prev_p2_walls = cur_p2_walls
        prev_p2_supports = cur_p2_supports
        prev_p2_turrets = cur_p2_turrets
        prev_p2_upgrades = cur_p2_upgrades

        deploy_frames.append((turn, p1hp, p2hp, p1sp, p2sp, p1mp, p2mp, p1time, p2time,
                               count_units(p2u, IDX_WALLS), count_units(p2u, IDX_TURRETS),
                               count_units(p2u, IDX_SUPPORTS)))
        last_deploy_turn = turn

    # === REPORT ===
    print("\n=== DEPLOY FRAME STATS (turn, p1hp, p2hp, p1sp, p2sp, p1mp, p2mp) ===")
    for row in deploy_frames:
        t, p1hp, p2hp, p1sp, p2sp, p1mp, p2mp, p1t, p2t, nw, nt, ns = row
        print(f"  T{t:3d}: P1={p1hp:5.1f}HP {p1sp:5.1f}SP {p1mp:5.1f}MP  "
              f"P2={p2hp:5.1f}HP {p2sp:5.1f}SP {p2mp:5.1f}MP  "
              f"P2_struct=W{nw}/T{nt}/S{ns}")

    print("\n=== P2 BUILD LOG ===")
    for t, action, x, y in sorted(p2_build_log):
        print(f"  T{t:3d}: {action} @ ({x},{y})")

    print("\n=== SPAWN EVENTS BY TURN (mobile units only) ===")
    for turn in sorted(spawn_events_by_turn.keys()):
        events_t = spawn_events_by_turn[turn]
        # Filter mobile units: scouts=3, demolishers=4, interceptors=5
        mobile = [e for e in events_t if e['type'] in (3, 4, 5)]
        type_names = {3: 'scout', 4: 'demolisher', 5: 'interceptor'}
        if mobile:
            # Group by owner
            p1_units = [e for e in mobile if e['owner'] == 1]
            p2_units = [e for e in mobile if e['owner'] == 2]
            def summarize(units):
                from collections import Counter
                c = Counter(e['type'] for e in units)
                xs = set((e['x'], e['y']) for e in units)
                return ', '.join(f"{cnt}x{type_names[t]}" for t, cnt in sorted(c.items())) + \
                       f" @ {sorted(xs)[:5]}"
            if p1_units:
                print(f"  T{turn:3d} P1(aegis): {summarize(p1_units)}")
            if p2_units:
                print(f"  T{turn:3d} P2(enemy): {summarize(p2_units)}")

    print("\n=== BREACH EVENTS BY TURN ===")
    total_p1_breaches = 0  # enemy units breach our edge (owner=2)
    total_p2_breaches = 0  # our units breach their edge (owner=1)
    for turn in sorted(breach_events_by_turn.keys()):
        for br in breach_events_by_turn[turn]:
            owner = br['owner']
            dmg = br['damage']
            x, y = br['x'], br['y']
            label = "P2_unit_breaches_P1" if owner == 2 else "P1_unit_breaches_P2"
            print(f"  T{turn:3d}: {label} @ ({x},{y}) dmg={dmg}")
            if owner == 2:
                total_p1_breaches += 1
            else:
                total_p2_breaches += 1

    print(f"\n  Total breaches: P1_side(enemy_scored)={total_p1_breaches}, P2_side(aegis_scored)={total_p2_breaches}")

    # Final stats
    if deploy_frames:
        last = deploy_frames[-1]
        print(f"\n=== FINAL STATE (T{last[0]}) ===")
        print(f"  P1(aegis): {last[1]:.1f} HP, {last[3]:.1f} SP, {last[5]:.1f} MP, time_acc={last[7]:.0f}ms")
        print(f"  P2(enemy): {last[2]:.1f} HP, {last[4]:.1f} SP, {last[6]:.1f} MP, time_acc={last[8]:.0f}ms")

    print("\n=== AEGIS (P1) UNIT DEPLOYMENTS SUMMARY ===")
    for turn in sorted(spawn_events_by_turn.keys()):
        events_t = spawn_events_by_turn[turn]
        p1_mobile = [e for e in events_t if e['type'] in (3, 4, 5) and e['owner'] == 1]
        if p1_mobile:
            from collections import Counter
            type_names = {3: 'scout', 4: 'demo', 5: 'intercept'}
            c = Counter(e['type'] for e in p1_mobile)
            spawns_xy = sorted(set((e['x'], e['y']) for e in p1_mobile))
            print(f"  T{turn}: " + ', '.join(f"{cnt}x{type_names[t]}" for t, cnt in sorted(c.items())) + f" from {spawns_xy}")

if __name__ == '__main__':
    main()
