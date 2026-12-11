#!/usr/bin/env python3
"""Analyze results.jsonl for the evaluation ladder."""
import json
from collections import defaultdict

results = []
with open('/root/terminal/results.jsonl') as f:
    for line in f:
        line = line.strip()
        if line:
            results.append(json.loads(line))

print(f"Total results: {len(results)}")
print()

# Sort by pair index
sorted_results = sorted(results, key=lambda x: x.get('_pair_index', 99))
for r in sorted_results:
    pi = r.get('_pair_index', '?')
    p1 = r['p1_algo']
    p2 = r['p2_algo']
    w = r['winner']
    t = r['turns']
    p1h = r['p1_health']
    p2h = r['p2_health']
    cr = r.get('crashed', False)
    ir = r.get('_infra_retries', 0)
    print(f"pair={pi:>2} {p1} vs {p2} winner={w} turns={t} p1hp={p1h} p2hp={p2h} crashed={cr} infra_retries={ir}")

print()
print("=== Aggregate summary ===")
matchup = defaultdict(lambda: {'w1':0,'w2':0,'draw':0,'total':0,'turns_sum':0,'margin_sum':0.0})
aegis_won = 0
aegis_lost = 0
aegis_draw = 0
crashes = 0

for r in results:
    p1 = r['p1_algo']
    p2 = r['p2_algo']
    w = r['winner']
    turns = r['turns']
    p1h = r['p1_health']
    p2h = r['p2_health']
    cr = r.get('crashed', False)

    if cr:
        crashes += 1

    key = (p1, p2)
    matchup[key]['total'] += 1
    if w == 1:
        matchup[key]['w1'] += 1
    elif w == 2:
        matchup[key]['w2'] += 1
    else:
        matchup[key]['draw'] += 1

    # aegis perspective
    if 'aegis' in (p1, p2) and p1 != p2:
        if (p1 == 'aegis' and w == 1) or (p2 == 'aegis' and w == 2):
            aegis_won += 1
        elif (p1 == 'aegis' and w == 2) or (p2 == 'aegis' and w == 1):
            aegis_lost += 1
        else:
            aegis_draw += 1

print(f"\nAegis vs non-mirror: W={aegis_won} L={aegis_lost} D={aegis_draw}")
print(f"Crashes: {crashes}")

print()
print("Per matchup:")
for k in sorted(matchup.keys()):
    v = matchup[k]
    print(f"  {k[0]} vs {k[1]}: W1={v['w1']} W2={v['w2']} Draw={v['draw']} Total={v['total']}")

print()
print("=== Passivity check (turns>=95 or aegis damage dealt <5) ===")
passive = []
for r in results:
    p1 = r['p1_algo']
    p2 = r['p2_algo']
    turns = r['turns']
    p1h = r['p1_health']
    p2h = r['p2_health']
    w = r['winner']

    if turns >= 95:
        passive.append(f"LONG GAME: {p1} vs {p2} turns={turns} winner={w}")

    # Check if aegis dealt <5 HP damage total
    # If aegis is p1, opponent starts at 30hp. Damage dealt = 30 - max(p2h, 0) if aegis won
    # or 30 - p2h if aegis caused damage
    if 'aegis' in (p1, p2):
        if p1 == 'aegis':
            # p2 starts at 30, aegis dealt damage = 30 - p2h (if p2h < 30)
            aegis_dmg = 30.0 - p2h if p2h < 30 else 0.0
        else:  # aegis is p2
            # p1 starts at 30, aegis dealt damage = 30 - p1h (if p1h < 30)
            aegis_dmg = 30.0 - p1h if p1h < 30 else 0.0

        if aegis_dmg < 5:
            passive.append(f"LOW DAMAGE: {p1} vs {p2} turns={turns} p1hp={p1h} p2hp={p2h} aegis_dmg={aegis_dmg} winner={w}")

if passive:
    for p in passive:
        print(" ", p)
else:
    print("  None")

print()
print("=== Aegis losses (rerun candidates) ===")
losses = []
for r in results:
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
