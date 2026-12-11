#!/usr/bin/env python3
"""
Bounded replay analyzer for structured output.
Streams line by line, deploy frames only for state; action frames only for events.
Hard-coded path, <30s, stdlib only.
"""
import json, sys, collections

REPLAY = "/Users/your-user/Downloads/replays/aegis_1/l/6-3-2026-13-31-13.replay"

# Unit type indices
WALLS=0; SUPPORTS=1; TURRETS=2; SCOUTS=3; DEMOLISHERS=4; INTERCEPTORS=5; REMOVALS=6; UPGRADES=7

def coord(u): return (u[0], u[1])
def hp(u): return u[2]

# State tracking
p1_hp_curve = {}   # turn -> HP
p2_hp_curve = {}
p1_sp_curve = {}
p2_sp_curve = {}
p1_mp_curve = {}
p2_mp_curve = {}
p1_time_curve = {}
p2_time_curve = {}

# Enemy structure snapshots at deploy frames
p2_deploy_snapshots = {}   # turn -> {walls, supports, turrets, upgrades}

# Breach events
breaches_p1 = []   # enemy breaches our side (p2 units breach p1 = damage to p1)
breaches_p2 = []   # our side breaches enemy

# Spawn events (p2 units = enemy attacks)
p2_spawns = collections.defaultdict(list)  # turn -> list of (type_name, x, y)

# Aegis attack spawns
p1_spawns = collections.defaultdict(list)

unit_type_names = {SCOUTS:'scout', DEMOLISHERS:'demolisher', INTERCEPTORS:'interceptor',
                   WALLS:'wall', SUPPORTS:'support', TURRETS:'turret'}

current_turn = None
current_state_type = None

with open(REPLAY) as f:
    for lineno, raw in enumerate(f):
        raw = raw.strip()
        if not raw:
            continue
        try:
            frame = json.loads(raw)
        except:
            continue

        # Config line (first line, no turnInfo)
        if lineno == 0:
            continue

        ti = frame.get('turnInfo')
        if ti is None:
            continue

        state_type, turn, frame_idx = ti[0], ti[1], ti[2]
        current_turn = turn
        current_state_type = state_type

        # --- Deploy frame (state_type == 0) ---
        if state_type == 0:
            p1s = frame.get('p1Stats', [])
            p2s = frame.get('p2Stats', [])
            if len(p1s) >= 3:
                p1_hp_curve[turn] = p1s[0]
                p1_sp_curve[turn] = p1s[1]
                p1_mp_curve[turn] = p1s[2]
            if len(p2s) >= 3:
                p2_hp_curve[turn] = p2s[0]
                p2_sp_curve[turn] = p2s[1]
                p2_mp_curve[turn] = p2s[2]
            # Time (index 3 if present)
            if len(p1s) >= 4:
                p1_time_curve[turn] = p1s[3]
            if len(p2s) >= 4:
                p2_time_curve[turn] = p2s[3]

            p2u = frame.get('p2Units', [])
            snap = {'walls': set(), 'supports': set(), 'turrets': set(), 'upgrades': set()}
            if len(p2u) > WALLS:
                for u in p2u[WALLS]: snap['walls'].add(coord(u))
            if len(p2u) > SUPPORTS:
                for u in p2u[SUPPORTS]: snap['supports'].add(coord(u))
            if len(p2u) > TURRETS:
                for u in p2u[TURRETS]: snap['turrets'].add(coord(u))
            if len(p2u) > UPGRADES:
                for u in p2u[UPGRADES]: snap['upgrades'].add(coord(u))
            p2_deploy_snapshots[turn] = snap

        # --- Action frame (state_type == 1) ---
        elif state_type == 1:
            events = frame.get('events', {})

            # Spawn events
            spawns = events.get('spawn', [])
            for sp in spawns:
                # sp format: [x, y, owner, unit_type_idx, id, ...]
                if len(sp) < 4:
                    continue
                x, y, owner, utype = sp[0], sp[1], sp[2], sp[3]
                name = unit_type_names.get(utype, f'type{utype}')
                if owner == 2 and utype in (SCOUTS, DEMOLISHERS, INTERCEPTORS):
                    p2_spawns[turn].append((name, x, y))
                elif owner == 1 and utype in (SCOUTS, DEMOLISHERS, INTERCEPTORS):
                    p1_spawns[turn].append((name, x, y))

            # Breach events
            breach_evts = events.get('breach', [])
            for br in breach_evts:
                # format: [x, y, damage, unit_owner, ...]
                if len(br) < 4:
                    continue
                x, y, dmg, unit_owner = br[0], br[1], br[2], br[3]
                if unit_owner == 2:  # p2's unit breached -> damages p1
                    breaches_p1.append({'turn': turn, 'x': x, 'y': y, 'dmg': dmg})
                elif unit_owner == 1:
                    breaches_p2.append({'turn': turn, 'x': x, 'y': y, 'dmg': dmg})

# === Analysis ===

print("=== HP CURVE (deploy frames) ===")
turns_sorted = sorted(p1_hp_curve.keys())
for t in turns_sorted:
    print(f"  T{t}: P1(aegis)={p1_hp_curve[t]:.1f} P2={p2_hp_curve.get(t,'?'):.1f} | SP p1={p1_sp_curve.get(t,'?'):.1f} p2={p2_sp_curve.get(t,'?'):.1f} | MP p1={p1_mp_curve.get(t,'?'):.1f} p2={p2_mp_curve.get(t,'?'):.1f}")

print("\n=== FINAL STATE ===")
last_turn = max(p1_hp_curve.keys()) if p1_hp_curve else 0
print(f"  Last deploy turn: {last_turn}")
print(f"  P1 final HP: {p1_hp_curve.get(last_turn,'?')}")
print(f"  P2 final HP: {p2_hp_curve.get(last_turn,'?')}")
print(f"  Total turns: {last_turn}")

print("\n=== P1 TIME (ms cumulative per turn) ===")
for t in sorted(p1_time_curve.keys()):
    print(f"  T{t}: p1={p1_time_curve[t]:.0f}ms p2={p2_time_curve.get(t,'?')}ms")

print("\n=== ENEMY (P2) BREACHES against P1 ===")
total_breach_dmg_p1 = 0
by_turn_p1 = collections.defaultdict(list)
for b in breaches_p1:
    by_turn_p1[b['turn']].append(b)
    total_breach_dmg_p1 += b['dmg']
for t in sorted(by_turn_p1.keys()):
    entries = by_turn_p1[t]
    total = sum(e['dmg'] for e in entries)
    tiles = [(e['x'], e['y']) for e in entries]
    print(f"  T{t}: {len(entries)} breach(es), dmg={total:.1f}, tiles={tiles}")
print(f"  TOTAL breach damage to P1: {total_breach_dmg_p1:.1f}")

print("\n=== P1 (AEGIS) BREACHES against P2 ===")
total_breach_dmg_p2 = 0
by_turn_p2 = collections.defaultdict(list)
for b in breaches_p2:
    by_turn_p2[b['turn']].append(b)
    total_breach_dmg_p2 += b['dmg']
for t in sorted(by_turn_p2.keys()):
    entries = by_turn_p2[t]
    total = sum(e['dmg'] for e in entries)
    tiles = [(e['x'], e['y']) for e in entries]
    print(f"  T{t}: {len(entries)} breach(es), dmg={total:.1f}, tiles={tiles}")
print(f"  TOTAL breach damage to P2: {total_breach_dmg_p2:.1f}")

print("\n=== ENEMY (P2) ATTACK WAVES ===")
for t in sorted(p2_spawns.keys()):
    units = p2_spawns[t]
    counts = collections.Counter(u[0] for u in units)
    tiles = list(set((u[1], u[2]) for u in units))
    print(f"  T{t}: {dict(counts)}, spawn tiles={tiles}")

print("\n=== AEGIS (P1) ATTACK WAVES ===")
for t in sorted(p1_spawns.keys()):
    units = p1_spawns[t]
    counts = collections.Counter(u[0] for u in units)
    tiles = list(set((u[1], u[2]) for u in units))
    print(f"  T{t}: {dict(counts)}, spawn tiles={tiles}")

print("\n=== ENEMY STRUCTURE LAYOUT (key turns) ===")
key_turns = [t for t in sorted(p2_deploy_snapshots.keys()) if t <= 5]
key_turns += [t for t in sorted(p2_deploy_snapshots.keys()) if 6 <= t <= 20 and t % 5 == 0]
key_turns += [t for t in sorted(p2_deploy_snapshots.keys()) if t > 20 and t % 10 == 0]
key_turns = sorted(set(key_turns))
for t in key_turns:
    s = p2_deploy_snapshots[t]
    print(f"  T{t}: walls={sorted(s['walls'])}, turrets={sorted(s['turrets'])}, supports={sorted(s['supports'])}, upgrades={sorted(s['upgrades'])}")

print("\n=== P2 STRUCTURE CHANGES (new buildings each turn) ===")
prev_snap = None
for t in sorted(p2_deploy_snapshots.keys()):
    s = p2_deploy_snapshots[t]
    if prev_snap is None:
        prev_snap = s
        print(f"  T{t} (init): walls={len(s['walls'])}, turrets={len(s['turrets'])}, supports={len(s['supports'])}")
        continue
    new_walls = s['walls'] - prev_snap['walls']
    new_turrets = s['turrets'] - prev_snap['turrets']
    new_supports = s['supports'] - prev_snap['supports']
    new_upgrades = s['upgrades'] - prev_snap['upgrades']
    removed_walls = prev_snap['walls'] - s['walls']
    if new_walls or new_turrets or new_supports or new_upgrades or removed_walls:
        print(f"  T{t}: +walls={sorted(new_walls)}, +turrets={sorted(new_turrets)}, +supports={sorted(new_supports)}, +upgrades={sorted(new_upgrades)}, -walls={sorted(removed_walls)}")
    prev_snap = s

print("\nDONE")
