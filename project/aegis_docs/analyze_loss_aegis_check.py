#!/usr/bin/env python3
"""
Check: did aegis ever build anything or send any mobile units?
Also verify breach event semantics definitively.
Also check what P1 units are on the field at all.
"""
import json, collections

REPLAY = "/Users/your-user/Downloads/replays/aegis_1/l/6-3-2026-13-31-13.replay"

WALLS=0; SUPPORTS=1; TURRETS=2; SCOUTS=3; DEMOLISHERS=4; INTERCEPTORS=5; REMOVALS=6; UPGRADES=7
unit_names = {0:'wall',1:'support',2:'turret',3:'scout',4:'demolisher',5:'interceptor',6:'removal',7:'upgrade'}

# Check all spawn events for owner=1 (p1=aegis)
p1_spawns = []
# Check all p1Units in all deploy frames
p1_unit_presence = {}

# Check all breach events - reconcile who loses HP
# breach: [[x,y], unit_owner, dmg, uid, field5]
# We know: field5=2 always, unit_owner=1 always, and P1 HP drops
# Interpretation: unit_owner=1 means P2's unit (player 2's unit index = 1 in 1-based indexing)
# OR owner=1 means owner is player 2 (since player indices might be 0-based: 0=p1, 1=p2)
# Actually in C1 gamelib, player 0 = p1 = aegis (bottom), player 1 = p2 (top)
# So unit_owner=1 = p2's unit, and player_damaged=2...
# Actually player_damaged might just be a flag: 1=this player's own territory, 2=enemy territory
# OR the breach tile: [13,0] and [14,0] are row 0 = p1's base (y=0 is bottom)
# So breaches at y=0 are at P1's edge -> P1 loses HP. unit_owner=1 = p2 (0-indexed). Makes sense.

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
        state_type, turn, _ = ti[0], ti[1], ti[2]

        if state_type == 0:
            p1u = frame.get('p1Units', [])
            any_unit = False
            summary = {}
            for i, ulist in enumerate(p1u):
                if ulist:
                    any_unit = True
                    summary[unit_names.get(i, f'type{i}')] = len(ulist)
            if any_unit:
                p1_unit_presence[turn] = summary

        if state_type == 1:
            for sp in frame.get('events', {}).get('spawn', []):
                if len(sp) >= 4:
                    xy, utype, uid, owner = sp[0], sp[1], sp[2], sp[3]
                    if owner == 0:  # p1 = aegis
                        p1_spawns.append({'turn': turn, 'type': unit_names.get(utype, f't{utype}'), 'xy': xy})

print("=== P1 (AEGIS) UNITS ON FIELD AT DEPLOY FRAMES ===")
if not p1_unit_presence:
    print("  NONE - aegis had no structures or units at any deploy frame")
else:
    for t in sorted(p1_unit_presence.keys()):
        print(f"  T{t}: {p1_unit_presence[t]}")

print("\n=== P1 (AEGIS) SPAWN EVENTS (owner=0) ===")
if not p1_spawns:
    print("  NONE - aegis never spawned any units")
else:
    for s in p1_spawns:
        print(f"  {s}")

# Also check spawn events with ALL owner values to understand encoding
print("\n=== ALL SPAWN EVENTS SAMPLE (first 30, all owners) ===")
count = 0
with open(REPLAY) as f:
    for lineno, raw in enumerate(f):
        raw = raw.strip()
        if not raw or count >= 30:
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
        state_type, turn, _ = ti[0], ti[1], ti[2]
        if state_type != 1:
            continue
        for sp in frame.get('events', {}).get('spawn', []):
            if count >= 30:
                break
            print(f"  T{turn}: {sp}")
            count += 1

print("\nDONE")
