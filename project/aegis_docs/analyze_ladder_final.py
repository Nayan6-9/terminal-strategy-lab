#!/usr/bin/env python3
import json
from collections import defaultdict

results = []
with open('/root/ladder_results.jsonl') as f:
    for line in f:
        line = line.strip()
        if line:
            results.append(json.loads(line))

print('Total results: {}'.format(len(results)))
print()

opponents = ['python-algo', 'balanced', 'shield_rush', 'meta_rush', 'meta_fortress', 'turret_spam', 'aegis']
stats = defaultdict(lambda: {'w': 0, 'l': 0, 'games': []})

for r in results:
    p1 = r['p1_algo']
    p2 = r['p2_algo']
    w = r['winner']
    turns = r['turns']
    crashed = r.get('crashed', False)
    p1_is_aegis = (p1 == 'aegis')
    p2_is_aegis = (p2 == 'aegis')
    if p1_is_aegis and p2_is_aegis:
        opp = 'aegis'
    elif p1_is_aegis:
        opp = p2
    elif p2_is_aegis:
        opp = p1
    else:
        continue
    aegis_won = (p1_is_aegis and w == 1) or (p2_is_aegis and w == 2)
    stats[opp]['games'].append({'w': aegis_won, 'turns': turns, 'p1': p1, 'p2': p2, 'winner': w, 'crashed': crashed})
    if aegis_won:
        stats[opp]['w'] += 1
    else:
        stats[opp]['l'] += 1

print('{:<22} {:>4}  {:>4}  {:>6}'.format('Matchup', 'W', 'L', 'Total'))
print('-' * 45)
total_w = 0
total_l = 0
for opp in opponents:
    s = stats[opp]
    w = s['w']
    l = s['l']
    total_w += w
    total_l += l
    print('{:<22} {:>4}  {:>4}  {:>6}'.format(opp, w, l, w+l))

print('-' * 45)
print('{:<22} {:>4}  {:>4}  {:>6}'.format('TOTAL', total_w, total_l, total_w+total_l))
print()

print('=== LOSSES (aegis lost) ===')
losses = []
for opp in opponents:
    for g in stats[opp]['games']:
        if not g['w']:
            losses.append(g)
            print('  {} vs {} -> winner:{}, turns:{}, crashed:{}'.format(
                g['p1'], g['p2'], g['winner'], g['turns'], g['crashed']))
if not losses:
    print('  (none)')

print()
print('=== CRASHES ===')
crash_count = 0
for r in results:
    if r.get('crashed'):
        crash_count += 1
        print('  {} vs {} crashed'.format(r['p1_algo'], r['p2_algo']))
print('  Total crashes: {}'.format(crash_count))

print()
print('=== PASSIVITY CHECK: turns >= 95 ===')
long_games = []
for r in results:
    if r['turns'] >= 95:
        long_games.append(r)
        print('  {} vs {} turns={}'.format(r['p1_algo'], r['p2_algo'], r['turns']))
if not long_games:
    print('  (none >= 95 turns)')

print()
print('=== ALL GAME TURNS ===')
for r in sorted(results, key=lambda x: x['turns'], reverse=True):
    p1 = r['p1_algo']
    p2 = r['p2_algo']
    print('  turns={} {} vs {} -> winner:{}'.format(r['turns'], p1, p2, r['winner']))
