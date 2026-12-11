#!/usr/bin/env python3
"""
gen_ladder_pairs.py — Generate ladder pairs for AEGIS vs N opponents.

Ladder: aegis vs each of [C1GamesStarterKit/python-algo, aegis_spar/balanced,
  aegis_spar/shield_rush, aegis_spar/meta_rush, aegis_spar/meta_fortress,
  aegis_spar/turret_spam]
  x3 per side + 2 mirrors = (6 opponents × 6 games) + 2 mirrors = 38 matches.

Outputs pairs.json (list of [algo1_dir, algo2_dir] absolute paths).
"""

import json
import os
import sys

BASE = "/root/terminal"
AEGIS = os.path.join(BASE, "aegis")
OPPONENTS = [
    os.path.join(BASE, "C1GamesStarterKit", "python-algo"),
    os.path.join(BASE, "aegis_spar", "balanced"),
    os.path.join(BASE, "aegis_spar", "shield_rush"),
    os.path.join(BASE, "aegis_spar", "meta_rush"),
    os.path.join(BASE, "aegis_spar", "meta_fortress"),
    os.path.join(BASE, "aegis_spar", "turret_spam"),
]

pairs = []

for opp in OPPONENTS:
    # 3 as p1
    for _ in range(3):
        pairs.append([AEGIS, opp])
    # 3 as p2
    for _ in range(3):
        pairs.append([opp, AEGIS])

# 2 mirrors
pairs.append([AEGIS, AEGIS])
pairs.append([AEGIS, AEGIS])

print(f"Total pairs: {len(pairs)}", file=sys.stderr)
with open("/root/ladder_pairs.json", "w") as f:
    json.dump(pairs, f, indent=2)
print("Written to /root/ladder_pairs.json", file=sys.stderr)
