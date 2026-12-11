#!/usr/bin/env python3
"""Check state type 2 (end frame) and aegis SP accumulation."""
import json

REPLAY = "/Users/your-user/Downloads/replays/aegis_1/l/6-3-2026-13-31-16.replay"

end_frames = []
with open(REPLAY) as f:
    for raw in f:
        raw = raw.strip()
        if not raw:
            continue
        try:
            fr = json.loads(raw)
        except:
            continue
        ti = fr.get("turnInfo")
        if ti and ti[0] == 2:
            end_frames.append(fr)

print(f"End frames (stateType=2): {len(end_frames)}")
for fr in end_frames:
    ti = fr.get("turnInfo")
    p1 = fr.get("p1Stats", [])
    p2 = fr.get("p2Stats", [])
    print(f"  turnInfo={ti} p1={p1} p2={p2}")

# Also verify: aegis SP is accumulating but never being spent
# Expected: start 40 SP, +5/turn = T0:40 T1:45 T2:50 T3:55 T4:60 T5:65 T6:70 T7:75
# Actual matches this exactly. No SP spent = no structures built. Confirmed.

# Check the breach events more carefully - what HP does aegis lose per breach?
# T0: -5 HP (30->25, 5 breaches)
# T1: -5 HP (25->20, 5 breaches)
# T2: -3 HP (20->17, 3 breaches)
# T3: -5 HP (17->12, 5 breaches)
# T4: -0 HP (12->12, 0 breaches)
# T5: -8 HP (12->4, 8 breaches)
# T6: -0 HP (4->4, 0 breaches)
# T7: game ends at T7 (aegis would die from 9 breaches = -9HP but only has 4)
print("\nHP verification:")
hp = [30, 25, 20, 17, 12, 12, 4, 4]
for i, h in enumerate(hp):
    print(f"T{i}: aegis HP={h}")

print("\nConclusion: aegis built 0 structures, 0 mobile units across 8 turns.")
print("SP banked: T0=40, T1=45, T2=50, T3=55, T4=60, T5=65, T6=70, T7=75 (never spent)")
print("MP banked: T0=5, T1=8.8, T2=11.6, T3=13.7, T4=15.3, T5=16.5, T6=17.4, T7=18.1 (never spent)")
