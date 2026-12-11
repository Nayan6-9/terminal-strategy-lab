#!/usr/bin/env python3
"""Verify breach ownership semantics + check if aegis spawned anything."""
import json
from collections import defaultdict, Counter

REPLAY = "/Users/your-user/Downloads/replays/aegis_1/l/6-3-2026-13-31-11.replay"

with open(REPLAY) as f:
    lines = f.readlines()

# Find turn 3 action frames and inspect everything
print("=== TURN 3 ACTION FRAMES - ALL EVENTS ===")
for i, line in enumerate(lines[1:], 1):
    frame = json.loads(line.strip())
    ti = frame.get('turnInfo', [])
    if ti and ti[1] == 3 and ti[0] == 1:
        events = frame.get('events', {})
        if events.get('breach'):
            print(f"Line {i}, turnInfo={ti}")
            for br in events['breach'][:5]:
                print(f"  breach: {br}")
        if events.get('spawn'):
            print(f"Line {i} spawns: {events['spawn'][:5]}")

# Check HP transitions around T3
print("\n=== STATS AROUND T3 ===")
for i, line in enumerate(lines[1:], 1):
    frame = json.loads(line.strip())
    ti = frame.get('turnInfo', [])
    if ti and ti[1] in (2, 3, 4) and ti[0] in (0, 1):
        p1s = frame.get('p1Stats', [])
        p2s = frame.get('p2Stats', [])
        print(f"Line {i} ti={ti}: P1HP={p1s[0] if p1s else '?'} P2HP={p2s[0] if p2s else '?'}")

# Inspect the death events to understand who died
print("\n=== DEATH EVENTS T3 ===")
for i, line in enumerate(lines[1:], 1):
    frame = json.loads(line.strip())
    ti = frame.get('turnInfo', [])
    if ti and ti[1] == 3:
        events = frame.get('events', {})
        if events.get('death'):
            for d in events['death'][:10]:
                print(f"  death: {d}")
            break

# Look for ALL spawn events across all turns
print("\n=== ALL SPAWN EVENTS (owner=1, P1/aegis) ===")
found = False
for i, line in enumerate(lines[1:], 1):
    frame = json.loads(line.strip())
    ti = frame.get('turnInfo', [])
    if ti and ti[0] == 1:
        events = frame.get('events', {})
        for sp in events.get('spawn', []):
            owner = sp[3]
            if owner == 1:
                print(f"  T{ti[1]} line{i}: spawn {sp}")
                found = True
if not found:
    print("  (none)")

# Check which HP is decreasing relative to breach owner
# Breach owner=1 -> unit belonging to player 1 (aegis/bottom)
# If aegis units breach the top edge (y=13), they score against p2
# But p1hp decreased from 30->17 after T3, not p2hp
# Let me check: maybe breach owner means "player who LOST HP" (the defender)
print("\n=== BREACH EVENT FULL STRUCTURE (T3) ===")
for i, line in enumerate(lines[1:], 1):
    frame = json.loads(line.strip())
    ti = frame.get('turnInfo', [])
    if ti and ti[1] == 3 and ti[0] == 1:
        events = frame.get('events', {})
        if events.get('breach'):
            print(f"First breach event: {events['breach'][0]}")
            # [[x,y], owner, damage, id, ...]
            # Check all events
            owners = set(b[1] for b in events['breach'])
            print(f"Unique owners in breach events: {owners}")
            positions = set(tuple(b[0]) for b in events['breach'])
            print(f"Unique positions: {positions}")
            break

# Also what's the unit type in spawn events at T3?
print("\n=== SPAWN EVENTS T3 ===")
for i, line in enumerate(lines[1:], 1):
    frame = json.loads(line.strip())
    ti = frame.get('turnInfo', [])
    if ti and ti[1] == 3 and ti[0] == 1:
        events = frame.get('events', {})
        if events.get('spawn'):
            print(f"Line {i}: {events['spawn'][:5]}")
            break

print("\n=== SPAWN EVENTS T7 ===")
for i, line in enumerate(lines[1:], 1):
    frame = json.loads(line.strip())
    ti = frame.get('turnInfo', [])
    if ti and ti[1] == 7 and ti[0] == 1:
        events = frame.get('events', {})
        if events.get('spawn'):
            print(f"Line {i}: {events['spawn'][:5]}")
            break

# Check p1Stats at the exact breach frame
print("\n=== P1STATS AT BREACH FRAMES ===")
for i, line in enumerate(lines[1:], 1):
    frame = json.loads(line.strip())
    ti = frame.get('turnInfo', [])
    if ti and ti[0] == 1 and ti[1] in (3, 7, 11):
        events = frame.get('events', {})
        if events.get('breach'):
            p1s = frame.get('p1Stats', [])
            p2s = frame.get('p2Stats', [])
            print(f"T{ti[1]} breach frame: P1HP={p1s[0]:.1f} P2HP={p2s[0]:.1f}")
            break
