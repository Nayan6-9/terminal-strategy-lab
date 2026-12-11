#!/usr/bin/env python3
"""Clarify breach semantics and get complete picture."""
import json
from collections import defaultdict, Counter

REPLAY = "/Users/your-user/Downloads/replays/aegis_1/l/6-3-2026-13-31-11.replay"

with open(REPLAY) as f:
    lines = f.readlines()

# The breach format appears to be: [[x,y], playerIndex(0-based?), damage, unitId, unitOwner(1-based)]
# OR: [[x,y], unitType, damage, unitId, unitOwner]
# Let's check by correlating with HP loss

# At T3: 13 scout spawns from T3 all go through -> breach at (27,13)
# P1HP: 30->17 (loss of 13)
# Each scout does 2 dmg base + 1 metalForBreach = 3 dmg per breach event
# 13 breach events × 3 dmg / (3 per event) = 13 HP = correct!
# So damage field IS the HP damage per breach event (=1 HP? No, it shows 3)
# Wait: 13 breaches × 3 damage = 39, but P1 only lost 13 HP
# Actually: scouts do 2 dmg/attack but when breaching, metalForBreach=1 means 1 extra SP to attacker
# The breach event damage might be the unit's attack damage, not HP damage dealt
# HP lost = number of units that breach × 1 (each breaching unit = 1 HP loss)
# Confirmed: 13 scouts breached = 13 HP lost

# Let's look at where the scouts spawned from
print("=== T3 ALL EVENTS SUMMARY ===")
for i, line in enumerate(lines[1:], 1):
    frame = json.loads(line.strip())
    ti = frame.get('turnInfo', [])
    if ti and ti[1] == 3 and ti[0] == 1 and ti[2] == 0:
        # First action frame of T3
        p2u = frame.get('p2Units', [])
        events = frame.get('events', {})
        print(f"First action frame T3: spawns={len(events.get('spawn',[]))}")
        spawns = events.get('spawn', [])
        print(f"Spawn sample: {spawns[:5]}")
        # Unit types: 0=wall, 1=support, 2=turret, 3=scout, 4=demo, 5=intercept
        mobile_spawns = [s for s in spawns if s[1] in (3,4,5)]
        print(f"Mobile spawns: {len(mobile_spawns)}")
        for s in mobile_spawns[:5]:
            print(f"  pos={s[0]}, type={s[1]}, owner={s[3]}")
        break

print("\n=== BREACH DAMAGE SEMANTICS ===")
# Check if breach damage=3 means 3 HP removed from player
# P1HP at T3 breach frame = 17
# P1HP at T3 pre-breach = 30
# 13 breaches × 1 HP = 13 HP lost -> matches (30-13=17)
# OR 13 breaches × ? → we need to check
# Looking at T7: 13 breaches at (0,13), P1 HP 17->4 = 13 HP lost
# Same: 13 × 1 = 13. So each breach = 1 HP lost, 'damage' field is something else (unit dmg value)
print("Each breach event = 1 HP lost to the player whose side is breached")
print("T3: 13 breaches at (27,13) = 13 HP lost from P1 [30->17]")
print("T7: 13 breaches at (0,13) = 13 HP lost from P1 [17->4]")
print("Breach position (27,13): right side of P1's edge (row 13)")
print("Breach position (0,13): left side of P1's edge")
print("Both are P1's edge -> enemy scouts all breached P1's side")
print()
print("What 'owner' field in breach means:")
br = [[27, 13], 1, 3, '89', 2]
print(f"  breach = {br}")
print(f"  field[1]=1: could be 0-indexed player (player 0? but aegis=P1=1-indexed...")
print(f"  field[4]=2: unit owner = 2 = enemy (P2)")
print(f"  Conclusion: field[1] is NOT reliable for determining who lost HP")
print(f"  The scoring player is the UNIT OWNER (field[4])")
print(f"  Since unitOwner=2, P2's units scored -> P1 lost HP")

print("\n=== DETERMINING BREACH OWNERSHIP ===")
# The 'owner' in my breach variable was field[1], which is 1 (not unit owner)
# field[4] or the last element is the unit owner
# Let me re-check all breach events
breach_events_corrected = defaultdict(list)
for i, line in enumerate(lines[1:], 1):
    frame = json.loads(line.strip())
    ti = frame.get('turnInfo', [])
    if ti and ti[0] == 1:
        events = frame.get('events', {})
        for br in events.get('breach', []):
            pos = tuple(br[0])
            # br = [[x,y], ?, damage, unitId, unitOwner]
            unit_owner = br[4] if len(br) > 4 else br[1]
            damage = br[2]
            turn = ti[1]
            breach_events_corrected[turn].append({'pos': pos, 'unit_owner': unit_owner, 'damage': damage})

print("Breach events with corrected unit_owner (field[4]):")
for turn in sorted(breach_events_corrected.keys()):
    owners = Counter(b['unit_owner'] for b in breach_events_corrected[turn])
    positions = Counter(b['pos'] for b in breach_events_corrected[turn])
    print(f"  T{turn}: unit_owners={dict(owners)}, positions={dict(positions)}")

print("\n=== SUMMARY: WHO SCORED BREACHES ===")
# unit_owner=2 means enemy units -> scores against P1
# unit_owner=1 means aegis units -> scores against P2
p1_breach_count = 0  # aegis units breached (scored against P2)
p2_breach_count = 0  # enemy units breached (scored against P1)
for turn, events in breach_events_corrected.items():
    for b in events:
        if b['unit_owner'] == 2:
            p2_breach_count += 1
        else:
            p1_breach_count += 1
print(f"Enemy scored {p2_breach_count} breaches against P1 (aegis lost HP)")
print(f"Aegis scored {p1_breach_count} breaches against P2")

print("\n=== P2 SCOUT SPAWN TILES BY TURN ===")
for i, line in enumerate(lines[1:], 1):
    frame = json.loads(line.strip())
    ti = frame.get('turnInfo', [])
    if ti and ti[0] == 1:
        turn = ti[1]
        events = frame.get('events', {})
        spawns = events.get('spawn', [])
        p2_scouts = [s for s in spawns if s[1] == 3 and s[3] == 2]
        if p2_scouts:
            positions = Counter(tuple(s[0]) for s in p2_scouts)
            print(f"  T{turn}: {len(p2_scouts)} scouts from {dict(positions)}")

print("\n=== AEGIS SP SPENDING CHECK ===")
# Aegis never placed any structures
# Check SP values to see if SP was accumulating
for line in lines[1:]:
    frame = json.loads(line.strip())
    ti = frame.get('turnInfo', [])
    if ti and ti[0] == 0:
        p1s = frame.get('p1Stats', [])
        p1sp = p1s[1] if len(p1s) > 1 else '?'
        p1mp = p1s[2] if len(p1s) > 2 else '?'
        turn = ti[1]
        print(f"  T{turn}: P1_SP={p1sp:.1f} P1_MP={p1mp:.1f}")
