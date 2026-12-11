#!/usr/bin/env python3
"""
Verify player mapping for breach events.
HP dropped each turn for P1:
T0->T1: 30->27 = -3 HP (but note T1 is start of T1, after T0 actions)
Actually deploy frame at T1 shows HP AFTER T0 combat.
T0: 30 -> T1: 27 = -3 HP lost in T0 combat
T1: 27 -> T2: 22 = -5 HP
T2: 22 -> T3: 18 = -4 HP
T3: 18 -> T4: 14 = -4 HP
T4: 14 -> T5: 10 = -4 HP
T5: 10 -> T6:  6 = -4 HP
T6:  6 -> T7:  2 = -4 HP

Breach events per turn (player_damaged=2 field):
T0: dmg=13, T1: dmg=25, T2: dmg=19, ...

But damage to HP is 1:1 per breach unit.
Let's check: demolisher does 6 dmg per hit and has 5 HP.
When a demo reaches the edge, it delivers breach damage = its remaining HP? No.
Actually breach = unit reaches enemy base = 1 HP damage per unit.

So breaches_to_p1 should count breach events where unit_owner=2 (enemy).
The player_damaged field in our data was 2 everywhere... meaning either:
- player_damaged=2 means player index 2 = player 2 = p2 = enemy took damage (but that makes no sense with p1 HP dropping)
- OR the breach format is different

Let me re-examine: breach: [[x,y], unit_owner, damage_to_hp, unit_id, player_taking_damage]
But player_taking_damage=2 while P1's HP drops. This is confusing.

Let's check: maybe owner/player indexing is 1-based but inverted (1=attacker's player base = p2, 2=defender = p1)
OR maybe player_damaged is the PLAYER WHOSE UNIT breached (not who lost HP).

If player_damaged = owner of the breaching unit:
- p2's units breach -> player_damaged=2 -> p1 loses HP
That would explain it! breaches with player_damaged=2 -> P1 loses HP.
"""
import json, collections

REPLAY = "/Users/your-user/Downloads/replays/aegis_1/l/6-3-2026-13-31-13.replay"

# Count breach events per turn by player_damaged field value
# and correlate with HP changes
breaches_by_pd = collections.defaultdict(lambda: collections.defaultdict(float))  # turn -> pd_val -> total_dmg
breach_details = []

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
            if len(br) >= 5:
                xy, unit_owner, dmg, uid, pd = br[0], br[1], br[2], br[3], br[4]
                breaches_by_pd[turn][pd] += dmg

print("=== BREACH DMG PER TURN BY player_damaged FIELD ===")
print("(P1 HP drops: T0->T1=-3, T1->T2=-5, T2->T3=-4, T3->T4=-4, T4->T5=-4 etc)")
hp_drops = {0:3, 1:5, 2:4, 3:4, 4:4, 5:4, 6:4, 7:4}  # approximate
for t in sorted(breaches_by_pd.keys()):
    print(f"  T{t}: pd_values={dict(breaches_by_pd[t])}, p1_hp_drop_next_turn={hp_drops.get(t,'?')}")

# Also look at unit_owner vs player_damaged
print("\n=== FIRST FEW BREACHES FULL DETAIL ===")
count = 0
with open(REPLAY) as f:
    for lineno, raw in enumerate(f):
        raw = raw.strip()
        if not raw or count >= 20:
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
            print(f"  T{turn}: {br}")
            count += 1
            if count >= 20:
                break

print("\nDONE")
