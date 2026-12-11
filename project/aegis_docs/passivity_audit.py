#!/usr/bin/env python3
"""Passivity audit per schema:
   passive games = games with turns>=95 OR aegis dealing <5 HP damage
   OR aegis SP banked >3x income for 5+ turns
"""
import json
from collections import defaultdict

results = []
with open('/root/ladder_results.jsonl') as f:
    for line in f:
        line = line.strip()
        if line:
            results.append(json.loads(line))

print('=== Passivity Audit ===')
print()

# Check 1: turns >= 95
print('--- Check 1: turns >= 95 ---')
for r in results:
    if r['turns'] >= 95:
        print('  PASSIVE (>=95 turns): {} vs {}, turns={}'.format(r['p1_algo'], r['p2_algo'], r['turns']))
print('  (max turns in set: {})'.format(max(r['turns'] for r in results)))
print()

# Check 2: HP damage dealt by aegis
# HP damage = 30 - final_loser_health (when aegis wins), or 30 - p1/p2 health delta
# For aegis wins: enemy started at 30 HP, final enemy health = loser_health
# p1_health and p2_health are FINAL health values (can be negative = breach damage)
print('--- Check 2: aegis HP damage dealt (wins only) ---')
aegis_hp_damage = []
for r in results:
    p1 = r['p1_algo']
    p2 = r['p2_algo']
    w = r['winner']
    # aegis as p1, won
    if p1 == 'aegis' and w == 1:
        # enemy = p2, enemy final hp = p2_health (negative = more damage)
        hp_dealt = 30 - r['p2_health']
        aegis_hp_damage.append({'p1': p1, 'p2': p2, 'hp_dealt': hp_dealt, 'turns': r['turns']})
        if hp_dealt < 5:
            print('  PASSIVE (<5 HP dmg): aegis vs {}, hp_dealt={}, turns={}'.format(p2, hp_dealt, r['turns']))
    # aegis as p2, won
    elif p2 == 'aegis' and w == 2:
        hp_dealt = 30 - r['p1_health']
        aegis_hp_damage.append({'p1': p1, 'p2': p2, 'hp_dealt': hp_dealt, 'turns': r['turns']})
        if hp_dealt < 5:
            print('  PASSIVE (<5 HP dmg): {} vs aegis, hp_dealt={}, turns={}'.format(p1, hp_dealt, r['turns']))

if not any(d['hp_dealt'] < 5 for d in aegis_hp_damage):
    print('  OK: all aegis wins dealt >= 5 HP damage')
    min_hp = min(d['hp_dealt'] for d in aegis_hp_damage)
    print('  min HP dealt: {}'.format(min_hp))

print()
# Check 3: SP banking check (requires replay parsing — not available without replays)
# We note the turret_spam 94-turn games are borderline but < 95
# The SP banking check requires per-turn SP data from replays,
# which we don't have from the jsonl. Flag games near 95 turns for manual note.
print('--- Check 3: SP bank >3x income for 5+ turns (requires replay data) ---')
print('  NOTE: Per-turn SP data not available in results jsonl.')
print('  Longest games (potential passive candidates):')
sorted_results = sorted(results, key=lambda x: x['turns'], reverse=True)
for r in sorted_results[:5]:
    p1_is_aegis = r['p1_algo'] == 'aegis'
    p2_is_aegis = r['p2_algo'] == 'aegis'
    aegis_won = (p1_is_aegis and r['winner'] == 1) or (p2_is_aegis and r['winner'] == 2)
    print('  turns={}: {} vs {} -> aegis won:{}'.format(
        r['turns'], r['p1_algo'], r['p2_algo'], aegis_won))

print()
print('=== Mirror game details ===')
for r in results:
    if r['p1_algo'] == 'aegis' and r['p2_algo'] == 'aegis':
        print('  Mirror: winner={}, turns={}, p1_health={}, p2_health={}'.format(
            r['winner'], r['turns'], r['p1_health'], r['p2_health']))
