#!/usr/bin/env python3
"""Debug: inspect raw frame structures."""
import json

REPLAY = "/Users/your-user/Downloads/replays/aegis_1/l/6-3-2026-13-31-11.replay"

with open(REPLAY) as f:
    lines = f.readlines()

config = json.loads(lines[0])
print("=== CONFIG keys ===")
print(list(config.keys()))

# Show first few lines
print("\n=== FIRST 5 FRAMES ===")
for line in lines[1:6]:
    frame = json.loads(line.strip())
    ti = frame.get('turnInfo', [])
    print(f"\nturnInfo={ti}")
    print(f"  keys: {list(frame.keys())}")
    events = frame.get('events', {})
    print(f"  event keys: {list(events.keys())}")
    if 'spawn' in events and events['spawn']:
        print(f"  spawn[0]: {events['spawn'][0]}")
    if 'breach' in events and events['breach']:
        print(f"  breach[0]: {events['breach'][0]}")
    p2u = frame.get('p2Units', [])
    print(f"  p2Units lengths: {[len(u) if u else 0 for u in p2u]}")
    p1u = frame.get('p1Units', [])
    print(f"  p1Units lengths: {[len(u) if u else 0 for u in p1u]}")

# Find first frame with spawn events
print("\n=== FIRST FRAME WITH SPAWN EVENTS ===")
for i, line in enumerate(lines[1:], 1):
    frame = json.loads(line.strip())
    events = frame.get('events', {})
    if events.get('spawn'):
        ti = frame.get('turnInfo', [])
        print(f"Line {i}, turnInfo={ti}")
        print(f"spawn[0]: {events['spawn'][0]}")
        if len(events['spawn']) > 1:
            print(f"spawn[1]: {events['spawn'][1]}")
        break

# Find first frame with breach events
print("\n=== FIRST FRAME WITH BREACH EVENTS ===")
for i, line in enumerate(lines[1:], 1):
    frame = json.loads(line.strip())
    events = frame.get('events', {})
    if events.get('breach'):
        ti = frame.get('turnInfo', [])
        print(f"Line {i}, turnInfo={ti}")
        for br in events['breach'][:3]:
            print(f"  breach: {br}")
        break

# Find deploy frames with actual p2 units
print("\n=== FIRST DEPLOY FRAME WITH P2 UNITS ===")
for i, line in enumerate(lines[1:], 1):
    frame = json.loads(line.strip())
    ti = frame.get('turnInfo', [])
    if ti and ti[0] == 0:  # deploy frame
        p2u = frame.get('p2Units', [])
        has_units = any(len(u) > 0 for u in p2u if u)
        if has_units:
            print(f"Line {i}, turnInfo={ti}")
            print(f"p2Units[0] (walls): {p2u[0][:3] if p2u[0] else []}")
            print(f"p2Units[1] (supports): {p2u[1][:3] if p2u[1] else []}")
            print(f"p2Units[2] (turrets): {p2u[2][:3] if p2u[2] else []}")
            print(f"p2Units[7] (upgrades): {p2u[7][:3] if len(p2u)>7 and p2u[7] else []}")
            break

# Show all deploy frames
print("\n=== ALL DEPLOY FRAMES ===")
for i, line in enumerate(lines[1:], 1):
    frame = json.loads(line.strip())
    ti = frame.get('turnInfo', [])
    if ti and ti[0] == 0:
        print(f"Line {i}: {ti}")

# Show action frame sample
print("\n=== ACTION FRAME SAMPLE (stateType=1) ===")
for i, line in enumerate(lines[1:], 1):
    frame = json.loads(line.strip())
    ti = frame.get('turnInfo', [])
    if ti and ti[0] == 1:
        print(f"Line {i}, turnInfo={ti}")
        print(f"keys: {list(frame.keys())}")
        break
