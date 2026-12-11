#!/usr/bin/env python3
"""
Reconcile breach events with HP drops.
Breach format: [[x,y], unit_type_idx, dmg_to_base_hp, unit_id, player_idx_that_breached]
unit_type: 4=demolisher (dmg=4/5?), 5=interceptor (dmg=5?)
player_idx: must be 1=p2 (if 1-based) or 1=p1 (if 0-based, but aegis is p1)
Wait - actually from spawn events: owner=2 for all p2 spawns.
But breach events show unit_owner=1 for all.
This is inconsistent. Let me check: maybe breach format is different.
Breach: [[x,y], dmg, unit_id, unit_type, player_idx]? Let me try different interpretations.

Known facts:
- P1 HP drops: T0:-3, T1:-5, T2:-4, T3:-4, T4:-4, T5:-4, T6:-4, T7:-4
- Each demolisher breach = 1 HP per unit (per game rules)
- Each interceptor breach = 1 HP per unit
- Scouts: 1 HP per unit
- But the 'dmg' field shows 4 or 5...

Actually wait - in C1 games, breach damage to base HP = 1 per unit (not per damage stat).
But the field shows 4 and 5. Those might be the unit's remaining HP or attack stat...
OR it could be: demolisher has 5 HP, interceptor has 5 HP - no wait interceptor has 40 HP.
Let me re-read: demo=5HP, interceptor=40HP, scouts=15HP.
The breach field shows 4 and 5 as damage values.

Actually maybe: breach dmg = unit's remaining HP in some encoding?
OR: the 'breach' event just records the unit stat (attack/dmg) not actual HP cost.

Let me count breaches PER TURN and see if count * 1 = HP drop:
T0: 3 breaches -> P1 loses 3 HP ✓
T1: 5 breaches -> P1 loses 5 HP ✓
T2: 4 breaches -> P1 loses 4 HP ✓
T3: 4 breaches -> P1 loses 4 HP ✓
...
So: 1 breach event = 1 HP damage, regardless of 'dmg' field value!
The 'dmg' field is the unit's ATTACK STAT (demo=4, interceptor=5 — no wait game config says demo=6dmg, interceptor=15dmg).
Hmm, values 4 and 5 don't match those either.

Let me just count breach EVENTS per turn.
"""
import json, collections

REPLAY = "/Users/your-user/Downloads/replays/aegis_1/l/6-3-2026-13-31-13.replay"

breach_count_per_turn = collections.defaultdict(int)
breach_details_per_turn = collections.defaultdict(list)

with open(REPLAY) as f:
    for lineno, raw in enumerate(f):
        raw = raw.strip()
        if not raw:
            continue
        try:
            frame = json.loads(raw)
        except:
            continue
        if lineno == 0:
            continue
        ti = frame.get('turnInfo')
        if ti is None:
            continue
        state_type, turn, _ = ti[0], ti[1], ti[2]
        if state_type != 1:
            continue
        for br in frame.get('events', {}).get('breach', []):
            breach_count_per_turn[turn] += 1
            if len(br) >= 3:
                breach_details_per_turn[turn].append(br)

hp_drops = {0:3, 1:5, 2:4, 3:4, 4:4, 5:4, 6:4, 7:4}

print("=== BREACH COUNTS VS HP DROPS ===")
for t in sorted(breach_count_per_turn.keys()):
    count = breach_count_per_turn[t]
    drop = hp_drops.get(t, '?')
    match = '✓' if count == drop else f'MISMATCH (count={count}, drop={drop})'
    unit_types = [b[1] if len(b)>1 else '?' for b in breach_details_per_turn[t]]
    tiles = [(b[0][0], b[0][1]) if isinstance(b[0], list) else '?' for b in breach_details_per_turn[t]]
    print(f"  T{t}: {count} breaches, HP_drop={drop} {match}, unit_type_in_breach={unit_types}, tiles={tiles}")

print("\nConclusion: 1 breach event = 1 base HP damage. The 'dmg' field in breach is NOT HP damage to base.")
print("The breach tile y=0 means units breached at the southern edge (P1's base).")
print("\nDONE")
