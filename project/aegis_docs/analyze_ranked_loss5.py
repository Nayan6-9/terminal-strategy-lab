#!/usr/bin/env python3
"""
Fifth pass: verify MP banks, negative SP spend (breach bonus), game end turn.
Also confirm: aegis (p1) MP grew but was never spent.
"""
import json

REPLAY = "/Users/your-user/Downloads/replays/aegis_1/l/6-3-2026-13-31-14.replay"

deploy_stats = {}
last_action_frame = None

with open(REPLAY) as f:
    for lineno, line in enumerate(f):
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except:
            continue
        if lineno == 0:
            continue

        turn_info = obj.get("turnInfo")
        if turn_info is None:
            continue
        state_type = turn_info[0]
        turn = turn_info[1]

        if state_type == 0:
            p1_stats = obj.get("p1Stats", [])
            p2_stats = obj.get("p2Stats", [])
            deploy_stats[turn] = {
                "p1_hp": p1_stats[0] if p1_stats else None,
                "p1_sp": p1_stats[1] if len(p1_stats)>1 else None,
                "p1_mp": p1_stats[2] if len(p1_stats)>2 else None,
                "p1_time": p1_stats[3] if len(p1_stats)>3 else None,
                "p2_hp": p2_stats[0] if p2_stats else None,
                "p2_sp": p2_stats[1] if len(p2_stats)>1 else None,
                "p2_mp": p2_stats[2] if len(p2_stats)>2 else None,
                "p2_time": p2_stats[3] if len(p2_stats)>3 else None,
            }
        else:
            last_action_frame = {"turn": turn, "obj": obj}

turns = sorted(deploy_stats.keys())

# P1 MP analysis
print("=== P1 (AEGIS) MP BANK ANALYSIS ===")
print("MP income = 5 + floor(turn/10), decay=25% on savings")
print("MP never spent (zero mobile units deployed)")
print()
print(f"{'Turn':>4} | {'P1_MP':>8} | {'P2_MP':>8} | {'P1_HP':>6} | {'P2_HP':>6}")
print("-" * 50)
for t in turns:
    d = deploy_stats[t]
    print(f"{t:>4} | {str(d['p1_mp']):>8} | {str(d['p2_mp']):>8} | {str(d['p1_hp']):>6} | {str(d['p2_hp']):>6}")

# P2 MP usage
print("\n=== P2 MP USAGE ANALYSIS ===")
print("P2 deploys demolishers (2 MP each) at T4(7=14MP), T12(10=20MP), T18(9=18MP), T22(9=18MP)")
print()
prev_p2_mp = None
for t in turns:
    mp = deploy_stats[t]["p2_mp"]
    income_this_turn = 5 + (t // 10)  # ramp
    if prev_p2_mp is not None and mp is not None:
        # Expected: prev_mp * 0.75 + income = mp (if no spend)
        # or: prev_mp * 0.75 + income - spend = mp
        saved = prev_p2_mp * 0.75  # what was saved
        expected_no_spend = round(saved + income_this_turn, 2)
        spend = round(expected_no_spend - mp, 2)
        print(f"  T{t}: P2_MP={mp}, prev={prev_p2_mp}, income={income_this_turn}, saved*0.75={round(saved,2)}, est_spend={spend} (negative=gained??)")
    prev_p2_mp = mp

# Negative SP explains the breach mechanic: each enemy breach gives +1 SP (metalForBreach=1)
print("\n=== SP ANOMALY EXPLANATION (metalForBreach) ===")
print("Negative 'SP spend' values mean MORE SP was received than expected from base +5/turn.")
print("Cause: metalForBreach=1 -> +1 SP per unit that breaches P2's base.")
print("But wait - P1 (aegis) never breached P2. P2 breached P1.")
print("So P2 gets +SP from breaching P1!")
print()
print("Checking P2 SP anomaly turns:")
prev_p2_sp = None
for t in turns:
    sp = deploy_stats[t]["p2_sp"]
    if prev_p2_sp is not None and sp is not None:
        # Income each turn: base 5 + breach bonus
        # Simple: spent = prev_sp + 5 - sp (negative = gained extra)
        expected_income = 5
        net = round(prev_p2_sp + expected_income - sp, 1)
        if net < 0:
            print(f"  T{t}: P2_SP={sp}, prev={prev_p2_sp} -> GAIN of {-net} extra SP (breach bonus!)")
    prev_p2_sp = sp

# Confirm game end
print("\n=== GAME END ANALYSIS ===")
print(f"Last deploy frame: T{max(turns)}")
print(f"P1 HP at last deploy: {deploy_stats[max(turns)]['p1_hp']}")
print(f"P2 HP at last deploy: {deploy_stats[max(turns)]['p2_hp']}")
print(f"T22: P2 sends 9 demos from (3,17). Aegis has 4 HP. 9 breaches -> -9 HP -> game ends at 0.")
print(f"P2 wins by demolishing aegis's empty base.")

# SP: P2 gained extra SP at T5, T13, T19 from breaches
print("\n=== P2 BREACH BONUS SP RECONCILIATION ===")
print("T5 deploy: prev_sp=6.2+5=11.2, actual=13.8 -> +2.6 extra (breach bonus from T4 wave: 7 demos each=1HP breach?)")
print("Wait: metalForBreach gives SP to P2 when P2 units breach P1. Let's verify:")
print("  T4 wave: 7 P2 demolishers breach P1 base -> P2 gets 7*1=7 SP bonus?")
print("  T5 deploy P2_SP=13.8, prev T4=6.2 -> received 13.8-6.2=7.6 extra above base 5 -> breach bonus ~2.6 (not 7)")
print("  This might be partial: each breach=1 metalForBreach but income structure differs")
print()
breach_turns = {4: 7, 12: 10, 18: 9, 22: 9}
for wave_t, n_breach in breach_turns.items():
    bonus_turn = wave_t + 1
    if bonus_turn in turns and wave_t in turns:
        prev_sp = deploy_stats[wave_t]["p2_sp"]
        next_sp = deploy_stats[bonus_turn]["p2_sp"] if bonus_turn in turns else None
        if next_sp is not None:
            net = round(next_sp - prev_sp - 5, 2)
            print(f"  Wave T{wave_t} ({n_breach} breaches): P2_SP went {prev_sp}->{next_sp}, net change above +5 income = {net}")

print("\nDone.")
