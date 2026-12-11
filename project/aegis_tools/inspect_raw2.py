#!/usr/bin/env python3
import json

REPLAY = "/Users/your-user/Downloads/replays/aegis_1/l/6-3-2026-13-31-22.replay"

with open(REPLAY) as f:
    lines = f.readlines()

print("Total lines:", len(lines))

# Line 1 = config, line 2 = event schema frame, rest = data
# Let's check lines 2-10
for i in range(1, 12):
    frame = json.loads(lines[i])
    ti = frame.get('turnInfo', [])
    evs = frame.get('events', [])
    p1s = frame.get('p1Stats', [])
    print(f"Line {i+1}: turnInfo={ti} p1Stats={p1s} events_count={len(evs)}")
    if evs and not isinstance(evs[0], str):
        print(f"  events sample: {evs[:2]}")

print()
# Find a frame with actual events data
for i in range(1, len(lines)):
    frame = json.loads(lines[i])
    evs = frame.get('events', [])
    if evs and not isinstance(evs[0], str) and len(evs) > 0:
        print(f"First non-schema event frame at line {i+1}:")
        print(f"  turnInfo: {frame.get('turnInfo')}")
        print(f"  events count: {len(evs)}")
        for ev in evs[:5]:
            print(f"    ev: {repr(ev)}")
        break

# Check p1Units in a frame with data
for i in range(1, len(lines)):
    frame = json.loads(lines[i])
    p1u = frame.get('p1Units', [])
    if p1u and any(len(b) > 0 for b in p1u if isinstance(b, list)):
        print(f"\nFirst frame with p1Units data at line {i+1}:")
        print(f"  turnInfo: {frame.get('turnInfo')}")
        for j, b in enumerate(p1u):
            if isinstance(b, list) and b:
                print(f"  bucket[{j}] first: {repr(b[0])}")
        break
