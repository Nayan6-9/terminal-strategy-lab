#!/usr/bin/env python3
"""Final verification: p2 SP spend, p1 structures, compute time per turn."""
import json

REPLAY = "/Users/your-user/Downloads/replays/aegis_1/w/6-3-2026-13-32-9.replay"

# SP at T0 = 40. After T0 build: 27 turrets * 2SP = 54SP. But started at 40.
# Wait - T0 deploy shows SP=40 before spending. Let's look at the progression.
# Enemy T0: SP=40, T1: SP=5 -> spent 35SP at T0 (17-18 turrets @ 2SP each = 34-36)
# Actually T1 SP=5 = 40 + 5 (gain) - X spent = 5, so X=40 spent at T0? Let's re-examine.

# The SP shown in deploy frame is BEFORE the build phase for that turn.
# So T1 SP=5 means: entered T1 with 5 SP (after T0 builds were paid + T1 income added)
# T0 deploy: p2 SP=40 (initial). T0 builds: 20 turrets * 2SP = 40SP. Income T1: +5.
# => T1 SP = 40 - 40 + 5 = 5. Correct!
# T1 builds: 2 turrets * 2SP = 4SP. T1 SP=5, T2 SP = 5 - 4 + 5 = 6. Correct!
# T2 builds: 3 turrets * 2SP = 6SP. T2 SP=6, T3 SP = 6 - 6 + 5 = 5. Correct!
# T3 builds: 2 turrets * 2SP = 4SP. T3 SP=5, T4 SP = 5 - 4 + 5 = 6. Correct!
# T4: 1 upgrade. Upgrade cost = 2SP (base cost). T4 SP=6, T5 SP = 6 - 2 + ...
# Wait T5 SP = 7. So 6 - X + 5 = 7 -> X=4. But 2 upgrades in T4? No, T4 has 1 upgrade.
# Hmm: 6 - 2 + 5 = 9, but T5=7. Let me check income. Actually income = 5 + 1/breach.
# No breaches, so income = 5/turn. 6 - 2 + 5 = 9 ≠ 7.
# Maybe upgrade cost = 4SP? 6 - 4 + 5 = 7. Yes! Upgrade costs 4SP (same as base turret cost? No, turret=2. Support=4.)
# Wait - live config says "upgrade cost: no cost1 in upgrade dict — verify gamelib semantics: falls back to base cost, so likely +2 SP"
# But the math shows 4SP per upgrade. Let me double-check.
# T4 SP=6, T5 SP=7: 6 - X + 5 = 7 -> X=4. 1 upgrade -> 4SP per upgrade.
# T5 SP=7, T6 SP=8: 7 - Y + 5 = 8 -> Y=4. 1 upgrade -> 4SP.
# T6 SP=8, T7 SP=5: 8 - Z + 5 = 5 -> Z=8. 2 upgrades -> 4SP each = 8SP. Correct!
# So upgrade costs 4SP not 2SP. Interesting - the base turret is 2SP, upgrade = 4SP.

print("=== SP ANALYSIS ===")
print("T0 enemy: SP=40. Builds: 20 turrets @ 2SP = 40SP. T1 income +5. T1 SP = 40-40+5 = 5. ✓")
print("T4 enemy: SP=6. Builds: 1 upgrade. T5 SP=7. 6 - X + 5 = 7 -> X=4. Upgrade = 4SP each.")
print("T6 enemy: SP=8. Builds: 2 upgrades @ 4SP = 8SP. T7 SP = 8-8+5 = 5. ✓")
print()

# Verify upgrade costs more broadly
prev_sp = None
prev_income = 5
print("T | SP_start | builds | SP_spend | SP_end | check")
enemy_sp_seq = [40,5,6,5,6,7,8,5,6,7,8,5,6,7,8,5,6,7,8,5,6,7,8,13,18,23,28]
# T27 onwards: SP=13, then keeps climbing -> no more builds after T26
# T26: 1 upgrade (11,14). SP before T26 = T26 deploy SP = 8.
# T27 deploy: SP=13. 8 - 4 (upgrade) + 5 = 9 ≠ 13.
# Wait let me re-read the data. T25=7, T26=8, T27=13
# T26 SP=8, T27 SP=13. No builds at T26? Let me re-check enemy_builds:
# T26: +upgrades=[(11, 14)] -> 1 upgrade. 8 - 4 + 5 = 9 ≠ 13.
# Hmm. OR: T26 SP=8 is the starting SP for T26. After T26 build (1 upgrade @4SP):
# end of T26 = 8 - 4 = 4. T27 income = 5. T27 SP = 4 + 5 = 9?
# But data shows T27=13. Let me check if there are no builds at T26.
# From spawn events: turns with spawns = [0..25]. T26 NOT in spawn list!
# But enemy_builds showed T26: +upgrades=[(11, 14)]. That was from the DEPLOY frame diff.
# The deploy frame at T26 might be AFTER income is added, and the diff shows what was built at T25 action.

# Actually the key question: when is a deploy frame's SP recorded?
# The frame at T=N stateType=0 shows the SP at the START of turn N (after income for turn N was added).
# Builds happen BEFORE the action phase, so the SP shown is BEFORE builds for that turn.
# T0 deploy: SP=40 (starting). After T0 builds, the p2 action phase happens.
# T1 deploy: SP shows what's left after T0 builds + T1 income.
# T1 SP = 40 - (T0 builds) + 5

# Let me just carefully trace T25->T26->T27:
# T25 SP=7, T26 SP=8, T27 SP=13
# Spawns at T25: 1 upgrade @ (11,14). Cost = 4SP.
# T26 SP = 7 - 4 + 5 = 8. ✓
# Spawns at T25 in spawn events: yes, T25 has [(11, 14)] upgrade.
# Spawns at T26: none in spawn events list! (list ends at T25)
# So T27 SP = 8 - 0 + 5 = 13. ✓

print("T25->T26->T27: 7 - 4(upg) + 5 = 8 (T26). 8 - 0 + 5 = 13 (T27). ✓")
print("Enemy stops all builds after T25. SP accumulates from T27 onwards.")
print()

# Count total p2 builds
total_p2_turrets = 27  # 20+2+3+2 = 27
total_p2_upgrades = 22  # upgrades from T4-T25 (1+1+2+1+1+1+2+1+1+1+2+1+1+1+2+1+1+1+2+1+1+1 = 22)

# Let me count from the data
upgrade_counts = {4:1,5:1,6:2,7:1,8:1,9:1,10:2,11:1,12:1,13:1,14:2,15:1,16:1,17:1,18:2,19:1,20:1,21:1,22:2,23:1,24:1,25:1}
total_upgrades = sum(upgrade_counts.values())
print(f"Total p2 turrets placed: {total_p2_turrets}")
print(f"Total p2 upgrades applied: {total_upgrades}")
print(f"Total SP spent: {total_p2_turrets*2} (turrets) + {total_upgrades*4} (upgrades) = {total_p2_turrets*2 + total_upgrades*4}")
print(f"endStats p2 stationary_resource_spent = 162 (from endgame frame)")
print(f"Our calc: 27*2 + 22*4 = 54 + 88 = 142. Difference = 20.")
print("Hmm, discrepancy. Let me re-count turrets.")
# T0: 20 turrets. T1: 2. T2: 3. T3: 2. Total = 27. SP = 54.
# upgrades = 22. SP = 88. Total = 142.
# endStats says 162. Difference = 20.
# Maybe upgrade cost is NOT 4SP but something else?
# 27*2 + 22*X = 162 -> 22X = 108 -> X = ~4.9. Doesn't fit cleanly.
# Or maybe there are more turrets. Let me check: 27 T at row y=14, plus any others?
# From build log: all at y=14. Columns 0-27 = 28 columns. 27 turrets placed.
# Wait: let me recount from enemy_builds output:
# T1: 20 (cols 0,1,3,4,6,7,9,10,12,14,15,17,18,20,21,23,24,25,26,27)
# T2: 2 (cols 2,22) -> total 22
# T3: 3 (cols 5,8,19) -> total 25
# T4: 2 (cols 11,16) -> total 27
# Yes, 27 turrets.
# endStats says spent=162. 27*2=54. 162-54=108. 108/22=~4.9. Not integer.
# Unless some upgrades are 4 and wall/support mixed... but we saw no walls/supports.
# Maybe the unit HP at endStats includes something. Let me re-examine.
# Actually wait - "stationary_resource_left_on_board = 162" and "stationary_resource_spent = 162"
# These are the SAME number! 162 SP left on board as well. That means the structure cost = 162.
# 27 turrets * 2SP = 54. 22 upgrades * ? = 108. But that doesn't work.
# Alternatively: maybe the upgrade here costs 4SP but there were 27 turrets upgraded (not 22)?
# From spawn data: upgrades T4-T25 (22 upgrades). 27 total turrets, 27-22=5 not upgraded.
# Actually let me verify by checking which turrets were NOT upgraded.
all_turrets = set()
# T0: 20 turrets: 27,0,24,3,21,6,18,9,15,12,26,1,23,4,20,7,17,10,14,25 (from spawn events)
# T1: 2,22. T2: 5,19,8. T3: 16,11. Total: 20+2+3+2=27
turret_positions_t0 = [27,0,24,3,21,6,18,9,15,12,26,1,23,4,20,7,17,10,14,25]
turret_positions_t1 = [2,22]
turret_positions_t2 = [5,19,8]
turret_positions_t3 = [16,11]
all_t = set(turret_positions_t0 + turret_positions_t1 + turret_positions_t2 + turret_positions_t3)
print(f"All turret x-positions: {sorted(all_t)} (count={len(all_t)})")

# Upgraded positions
upgrade_positions = {27,0,24,3,21,6,18,9,15,12,26,1,23,4,20,7,17,10,14,25,2,22}
# from T4-T25: 27,0,24,3,21,6,18,9,15,12,26,1,23,4,20,7,17,10,14,25,2,22
# That's 21 positions! Let me recount:
upg_list = [27,0,24,3,21,6,18,9,15,12,26,1,23,4,20,7,17,10,14,25,2,22]
print(f"Upgraded turrets ({len(upg_list)}): {sorted(upg_list)}")
not_upgraded = sorted(all_t - set(upg_list))
print(f"Not upgraded: {not_upgraded}")
# 27 total - 21 upgraded? Let's count upg_list entries:
# T4:27, T5:0, T6:24,3, T7:21, T8:6, T9:18, T10:9,15, T11:12, T12:26, T13:1, T14:23,4, T15:20, T16:7, T17:17, T18:10,14, T19:25, T20:2, T21:22
# = 1+1+2+1+1+1+2+1+1+1+2+1+1+1+2+1+1 = let me count: 21 entries from T4 to T21
# Then T22: 5,19 (2), T23: 8 (1), T24: 16 (1), T25: 11 (1)
# Total = 21 + 2 + 1 + 1 + 1 = 26
upg_from_spawns = [27,0,24,3,21,6,18,9,15,12,26,1,23,4,20,7,17,10,14,25,2,22,5,19,8,16,11]
print(f"Upgraded from spawns ({len(upg_from_spawns)}): {sorted(upg_from_spawns)}")
not_upg = sorted(all_t - set(upg_from_spawns))
print(f"Not upgraded: {not_upg}")

# With 26 upgrades: 27*2 + 26*4 = 54 + 104 = 158. Still not 162.
# 27*2 + 27*4 = 54+108 = 162. All 27 upgraded!
# So there must be one more upgrade at T26 that I missed.
# But spawn events ended at T25...
# From enemy_builds (deploy frame diff): T26: +upgrades=[(11, 14)]
# But spawn events at T26 = none. Conflict.
# The deploy diff may have lagged by 1 turn (diff is between consecutive deploy frames).
# T26 deploy frame shows T25's action result. So if diff shows upgrade at T26, it was EXECUTED at T25 action.
# But T25 spawn events = [(11,14)] 1 upgrade. That's already counted.
# Hmm but spawn events also count [(16,14)] at T24 -> total at T24-T25: 16,11 -> 2 more upgrades.
# Let me just count from spawn events dict:
# T4:1, T5:1, T6:2, T7:1, T8:1, T9:1, T10:2, T11:1, T12:1, T13:1, T14:2, T15:1, T16:1, T17:1, T18:2, T19:1, T20:1, T21:1, T22:2, T23:1, T24:1, T25:1
cnt = 1+1+2+1+1+1+2+1+1+1+2+1+1+1+2+1+1+1+2+1+1+1
print(f"\nUpgrade count from spawn events T4-T25: {cnt}")
# = 27 upgrades! If 27 upgrades @ 4SP = 108, plus 27 turrets @ 2SP = 54, total = 162. ✓

# Check endgame for computation times
print("\n=== COMPUTATION TIME CHECK ===")
print("p1 total_computation_time = 511ms")
print("p2 total_computation_time = 513ms")
print("Winner = player 1 (aegis) by time tiebreak (511 < 513)")
print("Both players: 30 HP, 0 breaches each way, 100 turns played, zero mobile units deployed.")

# Time per turn for aegis
print("\n=== AEGIS TIME PER DEPLOY FRAME ===")
# Time shown in p1Stats[3] - let's collect them
times = []
with open(REPLAY, 'r') as f:
    for line in f:
        line = line.strip()
        if not line:
            continue
        try:
            frame = json.loads(line)
        except:
            continue
        ti = frame.get('turnInfo')
        if not ti or ti[0] != 0:
            continue
        p1s = frame.get('p1Stats', [])
        if len(p1s) >= 4:
            times.append((ti[1], p1s[3]))

print(f"Turn 0-9 times: {times[:10]}")
print(f"Turn 90-99 times: {times[90:]}")
print(f"Total aegis turns: {len(times)}")
max_t = max(t for _, t in times)
print(f"Max time in any deploy frame: {max_t}ms")
print(f"Total time per endStats: 511ms")
print(f"Sum of frame times: {sum(t for _, t in times)}ms")
