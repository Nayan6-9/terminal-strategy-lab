#!/usr/bin/env python3
import json

REPLAY = "/Users/your-user/Downloads/replays/aegis_1/l/6-3-2026-13-31-22.replay"

with open(REPLAY) as f:
    lines = f.readlines()

print("Total lines:", len(lines))

# Events are a dict in the schema frame; real event frames use integer keys?
# Let's check frame 2 events more carefully
frame2 = json.loads(lines[1])
evs2 = frame2.get('events', {})
print("Line 2 events type:", type(evs2).__name__)
if isinstance(evs2, dict):
    print("events keys:", list(evs2.keys()))

# Check line 3
frame3 = json.loads(lines[2])
print("\nLine 3:")
print("  turnInfo:", frame3.get('turnInfo'))
print("  p1Stats:", frame3.get('p1Stats'))
evs3 = frame3.get('events', {})
print("  events type:", type(evs3).__name__)
if isinstance(evs3, dict):
    print("  events keys:", list(evs3.keys()))
    for k, v in list(evs3.items()):
        print(f"    [{k}]: {repr(v)}")

# Check p1Units
p1u3 = frame3.get('p1Units', {})
print("  p1Units type:", type(p1u3).__name__)
if isinstance(p1u3, dict):
    print("  p1Units keys:", list(p1u3.keys()))

# Scan for first deploy frame (stateType==0) with actual data
for i, line in enumerate(lines[2:], start=2):
    frame = json.loads(line)
    ti = frame.get('turnInfo', [])
    if isinstance(ti, list) and len(ti) >= 1 and ti[0] == 0:
        print(f"\nDeploy frame at line {i+1}: turnInfo={ti}")
        print("  p1Stats:", frame.get('p1Stats'))
        p2u = frame.get('p2Units', {})
        print("  p2Units type:", type(p2u).__name__)
        if isinstance(p2u, dict):
            print("  p2Units keys (first 5):", list(p2u.keys())[:5])
            for k in list(p2u.keys())[:3]:
                print(f"    [{k}]:", repr(p2u[k]))
        elif isinstance(p2u, list):
            for j, b in enumerate(p2u):
                if isinstance(b, list) and b:
                    print(f"  p2Units bucket[{j}] first:", repr(b[0]))
        break
