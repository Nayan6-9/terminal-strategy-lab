#!/usr/bin/env python3
"""Generate rerun pairs for pairs 0-7 (python-algo x6 and balanced x2) that had stale results."""
import json

BASE = "/root/terminal"
AEGIS = f"{BASE}/aegis"

# Pairs 0-7 from the original live_pairs.json
# 0,1,2: aegis vs python-algo
# 3,4,5: python-algo vs aegis
# 6,7: aegis vs balanced (2 of 3)

pairs = []

# python-algo: 3 as p1, 3 as p2
python_algo = f"{BASE}/C1GamesStarterKit/python-algo"
for _ in range(3):
    pairs.append([AEGIS, python_algo])
for _ in range(3):
    pairs.append([python_algo, AEGIS])

# balanced: only 2 failed (pairs 6 and 7 = aegis vs balanced x2)
# pair 8 (the 3rd aegis vs balanced) was in infra_retries=1 and worked
balanced = f"{BASE}/aegis_spar/balanced"
for _ in range(2):
    pairs.append([AEGIS, balanced])

print(f"Total rerun pairs: {len(pairs)}")
with open("/root/terminal/rerun_pairs.json", "w") as f:
    json.dump(pairs, f, indent=2)
print("Written to /root/terminal/rerun_pairs.json")
