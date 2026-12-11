#!/usr/bin/env python3
"""
Third pass: figure out breach semantics.
breach: [[x,y], owner_field, dmg, id, field5]
P1 HP drops at T4(7HP), T12(10HP), T18(9HP) -> T13 shows HP=13 (from 23), T19 shows HP=4 (from 13) -- wait
Actually from state curves:
  T4 deploy: P1HP=23 (was 30 at T3) -> 7 HP lost
  T12 deploy: P1HP=13 (was 23 at T11) -> 10 HP lost
  T18 -> T19 deploy: P1HP=4 (was 13 at T18) -> 9 HP lost
So breaches happen DURING turns 4->5 action, 12->13 action, 18->19 action.

The breach event owner field: sample shows owner=1 for breaches at [8,5].
[8,5] is in the lower half (y<13) -> that's P1's territory! Wait, no.
In Terminal: P1 is bottom (y=0-13), P2 is top (y=14-27).
[8,5] has y=5 -> P1's side -> P2's units breaching into P1's side.
But the owner field says 1...

Let me check: maybe owner field means "which player's base was breached" or
"which player's units did the breach".

Let me look at specific breach events more carefully and check the unit ID
to cross-reference with spawn events.
"""
import json

REPLAY = "/Users/your-user/Downloads/replays/aegis_1/l/6-3-2026-13-31-14.replay"
UNIT_TYPES = ["walls", "supports", "turrets", "scouts", "demolishers", "interceptors", "removals", "upgrades"]

action_events = {}
deploy_frames = {}

with open(REPLAY) as f:
    for lineno, line in enumerate(f):
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except:
            continue
        if lineno == 0:
            continue

        turn_info = obj.get("turnInfo")
        if turn_info is None:
            continue
        state_type = turn_info[0]
        turn = turn_info[1]

        events = obj.get("events", {})
        breaches = events.get("breach", [])
        spawns = events.get("spawn", [])
        deaths = events.get("death", [])

        if breaches or spawns or deaths:
            if turn not in action_events:
                action_events[turn] = {"breach": [], "spawn": [], "death": []}
            action_events[turn]["breach"].extend(breaches)
            action_events[turn]["spawn"].extend(spawns)
            action_events[turn]["death"].extend(deaths)

        if state_type == 0:
            p1_stats = obj.get("p1Stats", [])
            deploy_frames[turn] = {
                "p1_hp": p1_stats[0] if p1_stats else None,
            }

# P1 side = y 0-13, P2 side = y 14-27
print("=== BREACH DETAIL ANALYSIS ===")
print("Note: P1(aegis)=bottom(y<=13), P2=top(y>=14)")
print()

for t in sorted(action_events.keys()):
    ev = action_events[t]
    breaches = ev.get("breach", [])
    if not breaches:
        continue

    print(f"T{t} breaches ({len(breaches)} events):")
    # Show all unique breach coords and their owner fields
    by_owner = {}
    for br in breaches:
        xy = br[0]
        owner = br[1]
        dmg = br[2]
        uid = br[3] if len(br) > 3 else None
        extra = br[4] if len(br) > 4 else None
        side = "P1_territory" if xy[1] <= 13 else "P2_territory"
        key = (tuple(xy), owner, side)
        if key not in by_owner:
            by_owner[key] = {"count": 0, "dmg": 0, "ids": []}
        by_owner[key]["count"] += 1
        by_owner[key]["dmg"] += dmg
        by_owner[key]["ids"].append(uid)

    for (xy, owner, side), info in sorted(by_owner.items()):
        print(f"  xy={list(xy)} owner={owner} side={side} count={info['count']} total_dmg={info['dmg']}")

print()

# Cross-check: which turns had P2 demolishers spawned?
print("=== P2 DEMOLISHER SPAWN TURNS ===")
for t in sorted(action_events.keys()):
    ev = action_events[t]
    spawns = ev.get("spawn", [])
    dem_spawns = []
    for sp in spawns:
        if len(sp) >= 4 and sp[1] == 4 and sp[3] == 2:  # unit_type=4=demolishers, owner=2
            dem_spawns.append(sp)
    if dem_spawns:
        print(f"  T{t}: {len(dem_spawns)} demolishers spawned by P2, e.g. {dem_spawns[:2]}")

# Also check spawn owner field more carefully
print("\n=== P1 (AEGIS) MOBILE UNIT SPAWNS ===")
for t in sorted(action_events.keys()):
    ev = action_events[t]
    spawns = ev.get("spawn", [])
    p1_mobile = []
    for sp in spawns:
        if len(sp) >= 4 and sp[3] == 1 and sp[1] in [3, 4, 5]:  # scouts/demo/interceptors by p1
            p1_mobile.append(sp)
    if p1_mobile:
        print(f"  T{t}: {len(p1_mobile)} mobile units by P1: {p1_mobile[:3]}")

if not any(True for t in sorted(action_events.keys()) for sp in action_events[t].get("spawn",[]) if len(sp)>=4 and sp[3]==1 and sp[1] in [3,4,5]):
    print("  (none found - P1/aegis never sent mobile units)")

# Look at HP curve carefully
print("\n=== HP CURVE ===")
turns = sorted(deploy_frames.keys())
prev_hp = 30
for t in turns:
    hp = deploy_frames[t]["p1_hp"]
    diff = (hp - prev_hp) if hp is not None and prev_hp is not None else 0
    marker = f"  <-- LOST {-diff} HP" if diff < 0 else ""
    print(f"  T{t}: P1_HP={hp}{marker}")
    prev_hp = hp

# The breach owner=1 with y=5 (P1 territory) means:
# Those are P2's demolishers that breached THROUGH P1's defense.
# The "owner" field here likely refers to the PLAYER WHOSE BASE WAS HIT,
# or it's the unit owner. Since demo owner=2 but breach shows 1...
# Actually wait: maybe in this replay breach[1] = which_player_takes_damage?
# breach at [8,5] (P1 side y=5): P1 takes damage -> breach[1]=1. That fits!

print("\n=== CONCLUSION: breach[1]=player_who_takes_damage ===")
print("Breaches at T4,T12,T18,T22 all show owner=1 (P1=aegis takes damage)")
print("All breach locations are in P1 territory (y<=13)")
print("These are P2's demolishers punching through aegis's defense")

# Now let's figure out the demolisher spawns for P2 at these turns
print("\n=== P2 DEMO WAVES DETAILED ===")
for t in [4, 12, 18, 22]:
    ev = action_events.get(t, {})
    spawns = ev.get("spawn", [])
    dem_p2 = [sp for sp in spawns if len(sp)>=4 and sp[1]==4 and sp[3]==2]
    if dem_p2:
        xy_set = {tuple(sp[0]) for sp in dem_p2}
        print(f"  T{t}: {len(dem_p2)} P2 demolishers from {sorted(xy_set)}")
    else:
        print(f"  T{t}: no P2 demos found in spawns (may be prev turns action)")

# Check the turns BEFORE breach turns for demolisher spawns
print("\n=== CHECKING DEMO SPAWN TURNS (look for deploy prior to breach) ===")
# Breaches at action frames of turns 4,12,18,22 mean deployed at those turns
# but let's look at ALL turns with P2 demolishers
for t in sorted(action_events.keys()):
    ev = action_events[t]
    spawns = ev.get("spawn", [])
    dem_p2 = [sp for sp in spawns if len(sp)>=4 and sp[1]==4 and sp[3]==2]
    if dem_p2:
        xy_set = {tuple(sp[0]) for sp in dem_p2}
        print(f"  T{t}: {len(dem_p2)} P2 demolishers from {sorted(xy_set)}")

print("\nDone.")
