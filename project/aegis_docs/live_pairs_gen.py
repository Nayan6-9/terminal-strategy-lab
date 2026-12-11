#!/usr/bin/env python3
"""Generate live_pairs.json for the evaluation ladder."""
import json

BASE = "/root/terminal"
AEGIS = f"{BASE}/aegis"

opponents = [
    f"{BASE}/C1GamesStarterKit/python-algo",
    f"{BASE}/aegis_spar/balanced",
    f"{BASE}/aegis_spar/shield_rush",
    f"{BASE}/aegis_spar/maze_demo",
    f"{BASE}/aegis_spar/meta_rush",
    f"{BASE}/aegis_spar/meta_fortress",
]

pairs = []

# aegis vs each opponent x3 per side = 6 matches per opponent = 36 total
for opp in opponents:
    for _ in range(3):
        pairs.append([AEGIS, opp])   # aegis as p1
    for _ in range(3):
        pairs.append([opp, AEGIS])   # aegis as p2

# +2 aegis mirrors
for _ in range(2):
    pairs.append([AEGIS, AEGIS])

print(f"Total pairs: {len(pairs)}")
assert len(pairs) == 38, f"Expected 38, got {len(pairs)}"

with open("/root/terminal/live_pairs.json", "w") as f:
    json.dump(pairs, f, indent=2)
print("Written to /root/terminal/live_pairs.json")
