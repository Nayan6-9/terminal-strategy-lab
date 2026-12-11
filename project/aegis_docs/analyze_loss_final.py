#!/usr/bin/env python3
"""
Final corrected analysis. Breach format: [[x,y], unit_owner, damage, unit_id, player_damaged_idx]
Spawn format: [[x,y], unit_type_idx, unit_id, owner]
"""
import json, collections

REPLAY = "/Users/your-user/Downloads/replays/aegis_1/l/6-3-2026-13-31-13.replay"

WALLS=0; SUPPORTS=1; TURRETS=2; SCOUTS=3; DEMOLISHERS=4; INTERCEPTORS=5; REMOVALS=6; UPGRADES=7
unit_type_names = {0:'wall', 1:'support', 2:'turret', 3:'scout', 4:'demolisher', 5:'interceptor', 6:'removal', 7:'upgrade'}

# Deploy frame data
p1_hp = {}; p2_hp = {}
p1_sp = {}; p2_sp = {}
p1_mp = {}; p2_mp = {}
p1_time = {}; p2_time = {}

# Breach tracking
# breach format: [[x,y], unit_owner, dmg, unit_id, player_damaged]
# player_damaged: 1=p1, 2=p2  (player whose base took damage)
breaches_to_p1 = []  # enemy's units breached aegis's base
breaches_to_p2 = []

# Spawn tracking - all turns
# spawn format: [[x,y], unit_type_idx, unit_id, owner]
# Actually from sample: [[x,y], unit_type_idx, unit_id, owner] where owner seems to be 2=p2
# Let's re-examine: sample was [[11,23], 1, '1', 2]
# [x,y]=position, type=1=support(structure), id='1', owner=2=p2
# For mobile units: type 3=scout, 4=demolisher, 5=interceptor

p1_mobile_spawns = collections.defaultdict(list)  # turn -> list of (type_name, x, y)
p2_mobile_spawns = collections.defaultdict(list)

# P2 structure snapshots at deploy frames
p2_snaps = {}  # turn -> {walls, supports, turrets, upgrades}

# Aegis structure snapshots
p1_snaps = {}

with open(REPLAY) as f:
    for lineno, raw in enumerate(f):
        raw = raw.strip()
        if not raw:
            continue
        try:
            frame = json.loads(raw)
        except:
            continue
        if lineno == 0:
            continue

        ti = frame.get('turnInfo')
        if ti is None:
            continue
        state_type, turn, frame_idx = ti[0], ti[1], ti[2]

        p1s = frame.get('p1Stats', [])
        p2s = frame.get('p2Stats', [])

        if state_type == 0:  # deploy frame
            if len(p1s) >= 4:
                p1_hp[turn] = p1s[0]; p1_sp[turn] = p1s[1]; p1_mp[turn] = p1s[2]; p1_time[turn] = p1s[3]
            elif len(p1s) >= 3:
                p1_hp[turn] = p1s[0]; p1_sp[turn] = p1s[1]; p1_mp[turn] = p1s[2]
            if len(p2s) >= 4:
                p2_hp[turn] = p2s[0]; p2_sp[turn] = p2s[1]; p2_mp[turn] = p2s[2]; p2_time[turn] = p2s[3]
            elif len(p2s) >= 3:
                p2_hp[turn] = p2s[0]; p2_sp[turn] = p2s[1]; p2_mp[turn] = p2s[2]

            p2u = frame.get('p2Units', [])
            snap = {'walls': set(), 'supports': set(), 'turrets': set(), 'upgrades': set()}
            if len(p2u) > WALLS:
                for u in p2u[WALLS]: snap['walls'].add((u[0], u[1]))
            if len(p2u) > SUPPORTS:
                for u in p2u[SUPPORTS]: snap['supports'].add((u[0], u[1]))
            if len(p2u) > TURRETS:
                for u in p2u[TURRETS]: snap['turrets'].add((u[0], u[1]))
            if len(p2u) > UPGRADES:
                for u in p2u[UPGRADES]: snap['upgrades'].add((u[0], u[1]))
            p2_snaps[turn] = snap

            p1u = frame.get('p1Units', [])
            snap1 = {'walls': set(), 'supports': set(), 'turrets': set(), 'upgrades': set()}
            if len(p1u) > WALLS:
                for u in p1u[WALLS]: snap1['walls'].add((u[0], u[1]))
            if len(p1u) > SUPPORTS:
                for u in p1u[SUPPORTS]: snap1['supports'].add((u[0], u[1]))
            if len(p1u) > TURRETS:
                for u in p1u[TURRETS]: snap1['turrets'].add((u[0], u[1]))
            if len(p1u) > UPGRADES:
                for u in p1u[UPGRADES]: snap1['upgrades'].add((u[0], u[1]))
            p1_snaps[turn] = snap1

        elif state_type == 1:  # action frame
            events = frame.get('events', {})

            # Breach: [[x,y], unit_owner, dmg, unit_id, player_damaged]
            for br in events.get('breach', []):
                if len(br) < 5:
                    continue
                xy, unit_owner, dmg, unit_id, player_damaged = br[0], br[1], br[2], br[3], br[4]
                if player_damaged == 1:  # damage to p1 (aegis)
                    breaches_to_p1.append({'turn': turn, 'x': xy[0], 'y': xy[1], 'dmg': dmg, 'unit_owner': unit_owner})
                elif player_damaged == 2:
                    breaches_to_p2.append({'turn': turn, 'x': xy[0], 'y': xy[1], 'dmg': dmg, 'unit_owner': unit_owner})

            # Spawn: [[x,y], unit_type, unit_id, owner]
            for sp in events.get('spawn', []):
                if len(sp) < 4:
                    continue
                xy, utype, uid, owner = sp[0], sp[1], sp[2], sp[3]
                if utype in (SCOUTS, DEMOLISHERS, INTERCEPTORS):
                    name = unit_type_names[utype]
                    if owner == 2:
                        p2_mobile_spawns[turn].append((name, xy[0], xy[1]))
                    elif owner == 1:
                        p1_mobile_spawns[turn].append((name, xy[0], xy[1]))

# ===== REPORT =====

print("=== HP / RESOURCE CURVE AT DEPLOY FRAMES ===")
for t in sorted(p1_hp.keys()):
    print(f"T{t:2d}: P1_HP={p1_hp[t]:5.1f} P2_HP={p2_hp.get(t,'?'):5.1f} | P1_SP={p1_sp.get(t,'?'):5.1f} P2_SP={p2_sp.get(t,'?'):5.1f} | P1_MP={p1_mp.get(t,'?'):4.1f} P2_MP={p2_mp.get(t,'?'):4.1f}")

print(f"\n=== GAME END ===")
last = max(p1_hp.keys())
print(f"Final turn: {last}")
print(f"P1(aegis) HP: {p1_hp[last]}")
print(f"P2 HP: {p2_hp.get(last, '?')}")

print(f"\n=== AEGIS STRUCTURE AT START (T0 deploy) ===")
if 0 in p1_snaps:
    s = p1_snaps[0]
    print(f"  Walls: {sorted(s['walls'])}")
    print(f"  Turrets: {sorted(s['turrets'])}")
    print(f"  Supports: {sorted(s['supports'])}")

print(f"\n=== AEGIS STRUCTURE CHANGES EACH TURN ===")
prev = None
for t in sorted(p1_snaps.keys()):
    s = p1_snaps[t]
    if prev is None:
        prev = s
        print(f"  T{t} init: walls={len(s['walls'])}, turrets={len(s['turrets'])}, supports={len(s['supports'])}")
        continue
    nw = sorted(s['walls'] - prev['walls'])
    nt = sorted(s['turrets'] - prev['turrets'])
    ns = sorted(s['supports'] - prev['supports'])
    nu = sorted(s['upgrades'] - prev['upgrades'])
    rw = sorted(prev['walls'] - s['walls'])
    rt = sorted(prev['turrets'] - s['turrets'])
    if nw or nt or ns or nu or rw or rt:
        print(f"  T{t}: +walls={nw}, +turrets={nt}, +supports={ns}, +upgrades={nu}, -walls={rw}, -turrets={rt}")
    prev = s

print(f"\n=== ENEMY (P2) WAVES ===")
for t in sorted(p2_mobile_spawns.keys()):
    units = p2_mobile_spawns[t]
    counts = collections.Counter(u[0] for u in units)
    spawn_tiles = sorted(set((u[1], u[2]) for u in units))
    print(f"  T{t}: {dict(counts)}, tiles={spawn_tiles}")

print(f"\n=== AEGIS (P1) WAVES ===")
for t in sorted(p1_mobile_spawns.keys()):
    units = p1_mobile_spawns[t]
    counts = collections.Counter(u[0] for u in units)
    spawn_tiles = sorted(set((u[1], u[2]) for u in units))
    print(f"  T{t}: {dict(counts)}, tiles={spawn_tiles}")

print(f"\n=== BREACHES TO P1 (aegis base damaged) ===")
by_turn = collections.defaultdict(list)
for b in breaches_to_p1:
    by_turn[b['turn']].append(b)
total_p1 = sum(b['dmg'] for b in breaches_to_p1)
for t in sorted(by_turn.keys()):
    bs = by_turn[t]
    dmg = sum(b['dmg'] for b in bs)
    tiles = sorted(set((b['x'], b['y']) for b in bs))
    print(f"  T{t}: {len(bs)} breach(es), total_dmg={dmg:.1f}, tiles={tiles}")
print(f"  TOTAL breach damage to P1: {total_p1:.1f}")

print(f"\n=== BREACHES TO P2 ===")
by_turn2 = collections.defaultdict(list)
for b in breaches_to_p2:
    by_turn2[b['turn']].append(b)
total_p2 = sum(b['dmg'] for b in breaches_to_p2)
for t in sorted(by_turn2.keys()):
    bs = by_turn2[t]
    dmg = sum(b['dmg'] for b in bs)
    tiles = sorted(set((b['x'], b['y']) for b in bs))
    print(f"  T{t}: {len(bs)} breach(es), total_dmg={dmg:.1f}, tiles={tiles}")
print(f"  TOTAL breach damage to P2: {total_p2:.1f}")

print(f"\n=== P2 STRUCTURE LAYOUT KEY TURNS ===")
key_t = sorted(p2_snaps.keys())
for t in key_t:
    s = p2_snaps[t]
    print(f"  T{t}: walls={sorted(s['walls'])}, turrets={sorted(s['turrets'])}, supports={sorted(s['supports'])}, upgrades={sorted(s['upgrades'])}")

print(f"\n=== P2 STRUCTURE CHANGES ===")
prev2 = None
for t in sorted(p2_snaps.keys()):
    s = p2_snaps[t]
    if prev2 is None:
        prev2 = s
        print(f"  T{t} init: walls={len(s['walls'])}, turrets={len(s['turrets'])}, supports={len(s['supports'])}")
        continue
    nw = sorted(s['walls'] - prev2['walls'])
    nt = sorted(s['turrets'] - prev2['turrets'])
    ns = sorted(s['supports'] - prev2['supports'])
    nu = sorted(s['upgrades'] - prev2['upgrades'])
    rw = sorted(prev2['walls'] - s['walls'])
    if nw or nt or ns or nu or rw:
        print(f"  T{t}: +walls={nw}, +turrets={nt}, +supports={ns}, +upgrades={nu}, -walls={rw}")
    prev2 = s

# How many scouts/demos were in each wave
print(f"\n=== WAVE DETAIL COUNT BREAKDOWN ===")
print("P2 waves by turn and type:")
for t in sorted(p2_mobile_spawns.keys()):
    units = p2_mobile_spawns[t]
    scouts = [(u[1], u[2]) for u in units if u[0]=='scout']
    demos = [(u[1], u[2]) for u in units if u[0]=='demolisher']
    inters = [(u[1], u[2]) for u in units if u[0]=='interceptor']
    print(f"  T{t}: scouts={len(scouts)} @ {sorted(set(scouts))}, demos={len(demos)} @ {sorted(set(demos))}, interceptors={len(inters)} @ {sorted(set(inters))}")

print("\nDONE")
