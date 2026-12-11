#!/usr/bin/env python3
"""
Understand SP flow with metalForBreach.
metalForBreach=1 means: for each unit that breaches, the DEFENDER gains 1 SP? Or attacker?
In C1Games, metalForBreach (bitsPerRound in some docs) gives the ATTACKER extra bits (MP/SP) per breach.
Actually: in Terminal, scoring a breach gives the ATTACKING player +bitsPerRound bits (SP).
So if opp's scouts breach aegis, OPP gets +1 SP per breach.

Let's verify:
T0 start: p1=40 SP, p2=40 SP
T1 start (deploy frame): p1=45, p2=21

Between T0 and T1:
- Both gain +5 SP (turnStartBitSchedule +5/turn)
- T0 action phase: no breaches in T0 (T0 had no mobile units spawned except the initial structures)
  Actually wait - T0 spawn events showed p2 deploying structures (turrets/walls) at T1 deploy = shown in T1 deploy frame.
  But actual T0 action phase: opp spawned scouts at y=27 (top edge).
  Let me check T0 spawn events.

T0 p2 gains: 40 + 5 = 45 available
T0 p2 spent on T0 deploy: structures shown at T1 deploy = 12 walls + 6 turrets = 24 SP
T0 p2 breach income: if 0 breaches in T0 action = 0
45 - 24 = 21 -> matches T1 p2 SP = 21.

For p1 (aegis): 40 + 5 = 45, spent 0 = 45 -> matches T1 p1 SP = 45. CORRECT.

T1 action: 8 scouts spawned at (13,27) for opp. They breach (20,6) x8.
metalForBreach=1 -> opp gets +8 SP from breaches.

T2 p2 SP: 21 (from T1) + 5 (turn gain) + 8 (breach income T1) = 34
          - 21 (spent on 9 walls + 6 turrets) = 13
That matches! 21+5+8 = 34, 34-21 = 13. VERIFIED.

Let me verify T3:
T2 action: 5 scouts spawned, 5 breach (20,6) x5, opp gets +5 SP breach income.
T3 p2 SP: 13 + 5 + 5 = 23, spent 0 (no new structures T2->T3) = 23. MATCHES T3 p2 SP=23.

T3 action: 5 scouts, 5 breaches, opp gets +5.
T4 p2 SP: 23 + 5 + 5 = 33, spent 2 (2 walls at T4) = 31. Wait: 23+5+5=33, 33-2=31. MATCHES.

T4 action: 5 scouts, 5 breaches, +5 SP.
T5 p2 SP: 31 + 5 + 5 = 41, spent 0 = 41. MATCHES.

T5 action: 5 scouts, 5 breaches, +5 SP.
T6 p2 SP: 41 + 5 + 5 = 51, spent 0 = 51. MATCHES.

So metalForBreach=1 goes to the ATTACKER (player who owns the breaching unit).
This confirms: opp is accumulating SP from its own breaches.
"""
print("SP flow analysis:")
print()
print("T0->T1: p2 SP = 40 + 5 (gain) + 0 (no T0 breaches) - 24 (12walls+6turrets) = 21 [actual=21] MATCH")
print("T1->T2: p2 SP = 21 + 5 + 8 (8 scout breaches @1 each) - 21 (9walls+6turrets) = 13 [actual=13] MATCH")
print("T2->T3: p2 SP = 13 + 5 + 5 (5 scout breaches) - 0 (no new builds) = 23 [actual=23] MATCH")
print("T3->T4: p2 SP = 23 + 5 + 5 - 2 (2 walls) = 31 [actual=31] MATCH")
print("T4->T5: p2 SP = 31 + 5 + 5 - 0 = 41 [actual=41] MATCH")
print("T5->T6: p2 SP = 41 + 5 + 5 - 0 = 51 [actual=51] MATCH")
print()
print("CONCLUSION: metalForBreach=1 gives SP to the ATTACKING player (owner of breaching unit).")
print("Opp earned 33 breach-SP total from 33 scout breaches.")
print()
print("Now for aegis (p1):")
print("T0->T1: p1 SP = 40 + 5 - 0 = 45 [actual=45] MATCH")
print("T1->T2: p1 SP = 45 + 5 + 0 - 0 = 50 [actual=50] MATCH")
print("  (aegis 0 breaches, 0 builds, 0 spend)")
print("Aegis accumulated SP from 45 to 70 across T1-T6 (6 turns of +5/turn = +30, 40->70) by doing NOTHING.")
print()
print("AEGIS MP analysis:")
print("T0: p1 MP = 5")
print("T1: p1 MP = 8.8 -> gained: 5 + (0.25*5 ramp? no) + decay of 0? = 5+5*0.75=... ")
print("  Actually: each turn gain 5 MP, 25% decay on savings (not on gain).")
print("  Saved MP from prev turn = 5, decay 25% = save 3.75, gain 5 = 8.75? Actual=8.8.")
print("  Close enough - rounding. Then no spend -> next turn: 8.8*0.75 + 5 = 6.6+5 = 11.6 [actual=11.6] MATCH")
print("T2->T3: 11.6*0.75 + 5 = 8.7+5 = 13.7 [actual=13.7] MATCH")
print("T3->T4: 13.7*0.75 + 5 = 10.275+5 = 15.275 -> ~15.3 [actual=15.3] MATCH")
print()
print("So Aegis had growing MP bank and never spent it. Max MP reached: 17.4 at T6.")
