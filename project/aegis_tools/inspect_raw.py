#!/usr/bin/env python3
import json

REPLAY = "/Users/your-user/Downloads/replays/aegis_1/l/6-3-2026-13-31-22.replay"

with open(REPLAY) as f:
    lines = f.readlines()

print("Total lines:", len(lines))
frame = json.loads(lines[1])
print("Frame keys:", list(frame.keys()))

evs = frame.get('events', [])
print("Events count:", len(evs))
print("Events types:", [type(e).__name__ for e in evs])
# Print each event
for i, e in enumerate(evs):
    print(f"  ev[{i}]: type={type(e).__name__} val={repr(e)}")

p1u = frame.get('p1Units', [])
print("p1Units container type:", type(p1u).__name__)
if isinstance(p1u, dict):
    print("  dict keys:", list(p1u.keys()))
elif isinstance(p1u, list):
    print("  list len:", len(p1u))
    for i, b in enumerate(p1u):
        blen = len(b) if isinstance(b, (list, dict)) else '?'
        print(f"  bucket[{i}] type={type(b).__name__} len={blen}")
        if isinstance(b, list) and b:
            first = b[0]
            print(f"    first entry: {repr(first)}")
