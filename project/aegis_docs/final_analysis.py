#!/usr/bin/env python3
"""
Produce final aggregate table from:
- results.jsonl (main run, pairs 8-37 valid; pairs 0-7 are stale infra failures)
- rerun_results.jsonl (clean reruns for pairs 0-7: python-algo x6 + balanced x2)

The valid pairs from results.jsonl:
  pair 8: aegis vs balanced winner=1 (infra_retries=1 but final result good)
  pairs 9-11: balanced vs aegis winner=2 (infra_retries=1 but good)
  pairs 12-14: aegis vs shield_rush winner=1 (infra_retries=1 but good)
  pairs 15-17: shield_rush vs aegis winner=2 (infra_retries=1 but good)
  pairs 18-23: maze_demo matches - all good
  pairs 24-29: meta_rush matches - all good
  pairs 30-35: meta_fortress matches - all good
  pairs 36-37: aegis mirrors - draws

Pairs 0-7 are replaced by rerun_results.jsonl.
"""
import json
from collections import defaultdict

# Load main results, excluding pairs 0-7
main_results = []
with open('/root/terminal/results.jsonl') as f:
    for line in f:
        line = line.strip()
        if not line:
            continue
        r = json.loads(line)
        pi = r.get('_pair_index', 99)
        if pi >= 8:  # skip stale pairs 0-7
            main_results.append(r)

# Load rerun results
rerun_results = []
with open('/root/terminal/rerun_results.jsonl') as f:
    for line in f:
        line = line.strip()
        if not line:
            continue
        rerun_results.append(json.loads(line))

all_results = rerun_results + main_results
print(f"Total clean results: {len(all_results)} ({len(rerun_results)} reruns + {len(main_results)} main)")
print()

# Aggregate
algos_ordered = ['aegis', 'balanced', 'maze_demo', 'meta_fortress', 'meta_rush', 'python-algo', 'shield_rush']

matchup_wins = defaultdict(int)
matchup_total = defaultdict(int)
matchup_margin_sum = defaultdict(float)
matchup_turns_sum = defaultdict(float)

crashes = 0
for r in all_results:
    p1 = r['p1_algo']
    p2 = r['p2_algo']
    w = r['winner']
    t = r['turns']
    p1h = r['p1_health']
    p2h = r['p2_health']
    if r.get('crashed'):
        crashes += 1

    matchup_total[(p1, p2)] += 1
    matchup_total[(p2, p1)] += 1

    if w == 1:
        matchup_wins[(p1, p2)] += 1
        matchup_margin_sum[(p1, p2)] += p1h - p2h
        matchup_turns_sum[(p1, p2)] += t
    elif w == 2:
        matchup_wins[(p2, p1)] += 1
        matchup_margin_sum[(p2, p1)] += p2h - p1h
        matchup_turns_sum[(p2, p1)] += t

# Build totals
total_wins = defaultdict(int)
total_played = defaultdict(int)
total_margin_sum = defaultdict(float)
total_turns_sum = defaultdict(float)

for (row, col), w in matchup_wins.items():
    total_wins[row] += w
    total_margin_sum[row] += matchup_margin_sum[(row, col)]
    total_turns_sum[row] += matchup_turns_sum[(row, col)]

for (row, col), t in matchup_total.items():
    if row != col:
        total_played[row] += t // 2

# Print table
col_w = 14
header = f"{'Algo':<{col_w}}"
for a in algos_ordered:
    header += f"  {a[:col_w]:>{col_w}}"
header += f"  {'Total W':>8}  {'Played':>6}  {'AvgMargin':>10}  {'AvgTurns':>9}"

sep = "-" * len(header)
print(sep)
print(header)
print(sep)

for row_algo in algos_ordered:
    row = f"{row_algo:<{col_w}}"
    for col_algo in algos_ordered:
        if row_algo == col_algo:
            row += f"  {'—':>{col_w}}"
        else:
            w = matchup_wins.get((row_algo, col_algo), 0)
            t = matchup_total.get((row_algo, col_algo), 0)
            cell = f"{w}/{t}"
            row += f"  {cell:>{col_w}}"
    tw = total_wins[row_algo]
    tp = total_played[row_algo]
    avg_margin = (total_margin_sum[row_algo] / tw) if tw > 0 else 0.0
    avg_turns = (total_turns_sum[row_algo] / tw) if tw > 0 else 0.0
    print(f"{row}  {tw:>8}  {tp:>6}  {avg_margin:>10.2f}  {avg_turns:>9.1f}")

print(sep)
print()

# Passivity check
print("=== Passivity check ===")
passive = []
for r in all_results:
    p1 = r['p1_algo']
    p2 = r['p2_algo']
    turns = r['turns']
    p1h = r['p1_health']
    p2h = r['p2_health']
    w = r['winner']

    if turns >= 95:
        passive.append(f"LONG GAME: {p1} vs {p2} turns={turns} winner={w}")

    if 'aegis' in (p1, p2):
        if p1 == 'aegis':
            aegis_dmg = 30.0 - p2h if p2h < 30 else 0.0
        else:
            aegis_dmg = 30.0 - p1h if p1h < 30 else 0.0

        if aegis_dmg < 5:
            passive.append(f"LOW DAMAGE: {p1} vs {p2} turns={turns} p1hp={p1h} p2hp={p2h} aegis_dmg={aegis_dmg} winner={w}")

if passive:
    for p in passive:
        print(" ", p)
else:
    print("  None")

print()
print("=== Aegis losses ===")
losses = []
for r in all_results:
    p1 = r['p1_algo']
    p2 = r['p2_algo']
    w = r['winner']
    if (p1 == 'aegis' and w == 2) or (p2 == 'aegis' and w == 1):
        opp = p2 if p1 == 'aegis' else p1
        losses.append(f"{p1} vs {p2} winner={w} turns={r['turns']} p1hp={r['p1_health']} p2hp={r['p2_health']}")

if losses:
    for l in losses:
        print(" ", l)
else:
    print("  None")

print()
print(f"Total crashes: {crashes}")
print()

# Mirror games
print("=== Mirrors ===")
for r in all_results:
    if r['p1_algo'] == r['p2_algo']:
        print(f"  {r['p1_algo']} vs {r['p2_algo']} winner={r['winner']} turns={r['turns']} p1hp={r['p1_health']} p2hp={r['p2_health']}")
