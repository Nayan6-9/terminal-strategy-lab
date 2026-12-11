#!/usr/bin/env python3
"""Check breach event format and location semantics."""
import json, collections

REPLAY = "/Users/your-user/Downloads/replays/aegis_1/l/6-3-2026-13-31-22.replay"

with open(REPLAY) as f:
    lines = [l.strip() for l in f if l.strip()]

# Print all breach events verbatim
print("=== ALL BREACH EVENTS (verbatim) ===")
for line in lines[1:]:
    frame = json.loads(line)
    ti = frame.get('turnInfo', [])
    turn = ti[1] if len(ti) > 1 else '?'
    evs = frame.get('events', {})
    if isinstance(evs, dict):
        for ev in evs.get('breach', []):
            print(f"  T{turn}: {ev}")

# Print spawn events verbatim for T1
print("\n=== SPAWN EVENTS T1 (first 5) ===")
for line in lines[1:]:
    frame = json.loads(line)
    ti = frame.get('turnInfo', [])
    turn = ti[1] if len(ti) > 1 else '?'
    if turn == 1:
        evs = frame.get('events', {})
        if isinstance(evs, dict):
            spawns = evs.get('spawn', [])
            for ev in spawns[:5]:
                print(f"  T1 spawn: {ev}")

# Check death events for context
print("\n=== DEATH EVENTS ===")
for line in lines[1:]:
    frame = json.loads(line)
    ti = frame.get('turnInfo', [])
    turn = ti[1] if len(ti) > 1 else '?'
    evs = frame.get('events', {})
    if isinstance(evs, dict):
        for ev in evs.get('death', []):
            print(f"  T{turn}: {ev}")

# What are the unit IDs in p1Units/p2Units at T1?
print("\n=== UNIT IDs in T1 deploy frame ===")
for line in lines[1:]:
    frame = json.loads(line)
    ti = frame.get('turnInfo', [])
    if isinstance(ti, list) and len(ti) >= 2 and ti[0] == 0 and ti[1] == 1:
        p2u = frame.get('p2Units', [])
        print("P2 turrets:", [(u[0],u[1],u[3]) for u in (p2u[2] if len(p2u)>2 else [])])
        print("P2 walls:", [(u[0],u[1],u[3]) for u in (p2u[0] if len(p2u)>0 else [])])
        p1u = frame.get('p1Units', [])
        print("P1 scouts (bucket 3):", [(u[0],u[1],u[3]) for u in (p1u[3] if len(p1u)>3 else [])])
        break

# The breaches are at (20,6) and (19,5) - these are AEGIS's half (y <= 13 = bottom).
# y=6 is in p1's (aegis) territory. So opp units are breaching aegis.
# But owner=34,35,... these look like unit IDs not player IDs.
# Let's check the schema frame to understand field ordering.
print("\n=== CONFIG/SCHEMA FRAME (line 1) ===")
frame0 = json.loads(lines[1])
print("turnInfo:", frame0.get('turnInfo'))
print("Events (schema):", list(frame0.get('events', {}).keys()))
# What's in events dict - the values are the field schemas?
schema_evs = frame0.get('events', {})
for k, v in schema_evs.items():
    print(f"  schema event '{k}': {v}")
