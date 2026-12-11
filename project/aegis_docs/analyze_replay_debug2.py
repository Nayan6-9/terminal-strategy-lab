#!/usr/bin/env python3
"""Debug: inspect unit list format in action frames."""
import json

REPLAY = "/Users/your-user/Downloads/replays/aegis_1/l/6-3-2026-13-31-11.replay"

with open(REPLAY) as f:
    lines = f.readlines()

# Find first action frame with p2Units populated
for i, line in enumerate(lines[1:], 1):
    frame = json.loads(line.strip())
    ti = frame.get('turnInfo', [])
    if ti and ti[0] == 1:
        p2u = frame.get('p2Units', [])
        if p2u and any(len(u) > 0 if isinstance(u, list) else False for u in p2u):
            print(f"Line {i}, turnInfo={ti}")
            print(f"p2Units type: {type(p2u)}")
            print(f"len(p2u): {len(p2u)}")
            for idx, unit_type_list in enumerate(p2u):
                if unit_type_list:
                    print(f"  p2u[{idx}] ({['wall','support','turret','scout','demo','intercept','removal','upgrade'][idx] if idx < 8 else idx}): first 3 = {unit_type_list[:3]}")
            # Also check p1Units
            p1u = frame.get('p1Units', [])
            for idx, unit_type_list in enumerate(p1u):
                if unit_type_list:
                    print(f"  p1u[{idx}]: first 3 = {unit_type_list[:3]}")
            break

# Find a frame with walls
print("\n=== LOOKING FOR FRAMES WITH WALL UNITS ===")
for i, line in enumerate(lines[1:], 1):
    frame = json.loads(line.strip())
    ti = frame.get('turnInfo', [])
    if ti and ti[0] == 1:
        p2u = frame.get('p2Units', [])
        if p2u and len(p2u) > 0 and p2u[0]:  # walls
            print(f"Line {i}, turnInfo={ti}")
            print(f"p2u[0] (walls) sample: {p2u[0][:5]}")
            break

# Check spawn format more carefully
print("\n=== SPAWN FORMAT ===")
for i, line in enumerate(lines[1:6], 1):
    frame = json.loads(line.strip())
    events = frame.get('events', {})
    if events.get('spawn'):
        print(f"Line {i}: spawns = {events['spawn'][:5]}")
