#!/usr/bin/env python3
import json

with open('/root/ladder_results.jsonl') as f:
    results = [json.loads(l) for l in f if l.strip()]

AEGIS = 'aegis'
for r in results:
    p1, p2 = r['p1_algo'], r['p2_algo']
    if p1 == AEGIS:
        opp = p2
        aegis_hp = r['p1_health']
        opp_hp = r['p2_health']
        side = 1
    elif p2 == AEGIS:
        opp = p1
        aegis_hp = r['p2_health']
        opp_hp = r['p1_health']
        side = 2
    else:
        continue
    damage_to_opp = 30.0 - opp_hp
    turns = r['turns']
    passive_reasons = []
    if turns >= 95:
        passive_reasons.append('turns=%d>=95' % turns)
    if damage_to_opp < 5:
        passive_reasons.append('dmg_dealt=%.0f<5' % damage_to_opp)
    if r['winner'] == side:
        outcome = 'AEGIS_WIN'
    elif r['winner'] == 0:
        outcome = 'DRAW'
    else:
        outcome = 'AEGIS_LOSS'
    idx = r.get('_pair_index', '?')
    if passive_reasons:
        label = ' | '.join(passive_reasons)
        print('PASSIVE | vs %s (aegis=p%d) | %s | %s | idx=%s' % (opp, side, label, outcome, idx))
    if outcome == 'AEGIS_LOSS':
        print('LOSS | vs %s (aegis=p%d) | turns=%d | aegis_hp=%.0f | idx=%s' % (opp, side, turns, aegis_hp, idx))
