#!/usr/bin/env python3
"""
Second pass: parse spawn/breach events with correct format.
Sample spawn: [[25, 16], 0, '1', 2]
  -> [x,y], unit_type_idx, unit_id, owner
Sample breach: [[8,5], 1, 4, '56', 2]
  -> [x,y], owner_of_unit, dmg, unit_id, ?
"""
import json

REPLAY = "/Users/your-user/Downloads/replays/aegis_1/l/6-3-2026-13-31-14.replay"

UNIT_TYPES = ["walls", "supports", "turrets", "scouts", "demolishers", "interceptors", "removals", "upgrades"]

action_events = {}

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
        turn = turn_info[1]

        events = obj.get("events", {})
        breaches = events.get("breach", [])
        spawns = events.get("spawn", [])

        if breaches or spawns:
            if turn not in action_events:
                action_events[turn] = {"breach": [], "spawn": []}
            action_events[turn]["breach"].extend(breaches)
            action_events[turn]["spawn"].extend(spawns)

# Analyze spawn format
print("=== SPAWN FORMAT ANALYSIS ===")
for t, ev in sorted(action_events.items()):
    for sp in ev.get("spawn", [])[:2]:
        print(f"  T{t} spawn: {sp}")
    break

print("\n=== BREACH FORMAT ANALYSIS ===")
for t, ev in sorted(action_events.items()):
    for br in ev.get("breach", [])[:3]:
        print(f"  T{t} breach: {br}")
    break

# Parse with correct format:
# spawn: [[x,y], unit_type, id, owner]
# breach: [[x,y], owner, dmg, id, ?]

print("\n=== SPAWN WAVES BY TURN ===")
for t in sorted(action_events.keys()):
    ev = action_events[t]
    spawns = ev.get("spawn", [])
    if not spawns:
        continue

    p1_spawns = []
    p2_spawns = []
    for sp in spawns:
        if not sp or len(sp) < 4:
            continue
        xy = sp[0]
        utype = sp[1]
        uid = sp[2]
        owner = sp[3]
        entry = {"xy": xy, "type": utype, "id": uid}
        if owner == 1:
            p1_spawns.append(entry)
        elif owner == 2:
            p2_spawns.append(entry)

    def summarize(spawn_list):
        counts = {}
        locs = {}
        for s in spawn_list:
            ut = s["type"]
            uname = UNIT_TYPES[ut] if isinstance(ut, int) and ut < len(UNIT_TYPES) else str(ut)
            counts[uname] = counts.get(uname, 0) + 1
            if uname not in locs:
                locs[uname] = set()
            locs[uname].add(tuple(s["xy"]))
        return counts, {k: sorted(v) for k, v in locs.items()}

    p1c, p1l = summarize(p1_spawns)
    p2c, p2l = summarize(p2_spawns)
    if p1_spawns or p2_spawns:
        print(f"  T{t}: P1(aegis)={p1c} spawn_tiles={p1l} | P2(opp)={p2c} spawn_tiles={p2l}")

print("\n=== BREACH EVENTS (corrected) ===")
# breach: [[x,y], unit_owner, dmg, id, ?]
total_p1_to_p2 = 0
total_p2_to_p1 = 0

for t in sorted(action_events.keys()):
    ev = action_events[t]
    breaches = ev.get("breach", [])
    if not breaches:
        continue

    p1_units_breach = []  # p1 units breaching into p2 side
    p2_units_breach = []  # p2 units breaching into p1 side

    for br in breaches:
        if not br or len(br) < 3:
            continue
        xy = br[0]
        owner = br[1]
        dmg = br[2]
        uid = br[3] if len(br) > 3 else None
        entry = {"xy": xy, "dmg": dmg, "id": uid}
        if owner == 1:
            p1_units_breach.append(entry)
        elif owner == 2:
            p2_units_breach.append(entry)

    p1_dmg = sum(b["dmg"] for b in p1_units_breach)
    p2_dmg = sum(b["dmg"] for b in p2_units_breach)
    p1_locs = [b["xy"] for b in p1_units_breach]
    p2_locs = [b["xy"] for b in p2_units_breach]

    total_p1_to_p2 += p1_dmg
    total_p2_to_p1 += p2_dmg

    parts = []
    if p1_units_breach:
        parts.append(f"P1->P2: {len(p1_units_breach)} units, {p1_dmg} HP dmg, locs={p1_locs}")
    if p2_units_breach:
        parts.append(f"P2->P1: {len(p2_units_breach)} units, {p2_dmg} HP dmg, locs={p2_locs}")
    if parts:
        print(f"  T{t}: {' | '.join(parts)}")

print(f"\nTotal HP damage to P2 (aegis offense): {total_p1_to_p2}")
print(f"Total HP damage to P1/aegis (opponent offense): {total_p2_to_p1}")
print(f"Expected P1 HP loss: 30 - 4 = 26 (matches total_p2_to_p1={total_p2_to_p1}?)")

# Cross-check: 28+40+36+36 = 140, but HP went from 30->4 = 26 lost
# This suggests dmg field is per-unit raw, not HP damage
# HP damage = each breach = 1 HP per breach unit regardless of dmg
print("\n=== BREACH COUNT PER TURN (each unit = 1 HP lost) ===")
total_units_thru = 0
for t in sorted(action_events.keys()):
    ev = action_events[t]
    breaches = ev.get("breach", [])
    p2_units_breach = [br for br in breaches if len(br) >= 2 and br[1] == 2]
    if p2_units_breach:
        n = len(p2_units_breach)
        total_units_thru += n
        locs = list({tuple(br[0]) for br in p2_units_breach})
        print(f"  T{t}: {n} units breached aegis -> 1 HP each -> -{n} HP, via {locs}")

print(f"\nTotal units that breached aegis: {total_units_thru}")
print(f"Expected HP loss: 26 (30->4)")
print(f"Match: {'YES' if total_units_thru == 26 else 'NO - check if dmg field is unit HP dmg or scout=4dmg=1HP'}")

print("\nDone.")
