#!/usr/bin/env python3
"""Verify opponent SP spend and count total scout spawns."""
import json, collections

REPLAY = "/Users/your-user/Downloads/replays/aegis_1/l/6-3-2026-13-31-22.replay"
WALL=0; SUPPORT=1; TURRET=2; SCOUT=3; DEMO=4; INTER=5; REMOVAL=6; UPGRADE=7

with open(REPLAY) as f:
    lines = [l.strip() for l in f if l.strip()]

# Count all spawned scouts per turn for opp (p2)
spawn_by_turn = collections.defaultdict(lambda: {'p1':[], 'p2':[]})
for line in lines[1:]:
    frame = json.loads(line)
    ti = frame.get('turnInfo', [])
    turn = ti[1] if len(ti)>1 else None
    evs = frame.get('events', {})
    if isinstance(evs, dict):
        for ev in evs.get('spawn', []):
            owner = ev[3]
            utype = ev[1]
            if utype in (SCOUT, DEMO, INTER):
                if owner == 2:
                    spawn_by_turn[turn]['p2'].append(ev)
                else:
                    spawn_by_turn[turn]['p1'].append(ev)

print("Opp scout counts per turn (MP cost: scouts=1MP each):")
total_p2_scouts = 0
for t in sorted(spawn_by_turn.keys()):
    cnt = len(spawn_by_turn[t]['p2'])
    p1cnt = len(spawn_by_turn[t]['p1'])
    if cnt or p1cnt:
        print(f"  T{t}: opp={cnt} scouts, aegis={p1cnt} units")
        total_p2_scouts += cnt
print(f"Total opp scouts spawned: {total_p2_scouts}")

# T1 opp had 8.8 MP, sent 8 scouts = cost 8 MP, leftover ~0.8, then decays by 25% + 5 gained
# Let's verify the MP flow:
# Start T1 deploy: p2 MP=8.8
# Opp sends 8 scouts at T1 = costs 8 MP -> leftover 0.8 -> decays 25% = 0.6 -> +5 gained = 5.6 at T2
# T2 deploy shows p2 MP=5.6 -> CHECKS OUT

# SP spend:
# T1: p2 went from 40 to 21 = spent 19 SP
# Structures at T1: 12 walls + 6 turrets = 12*1 + 6*2 = 24 SP total
# But they only went from 40 to 21 = 19 SP spent?
# Wait - they also gained +5 SP at turn start -> 40+5=45, spent 24 = 21. YES that makes sense!
print("\nSP spend verification for T1:")
print("  P2 starts T0 with 40 SP")
print("  At T1 deploy: gains +5 = 45 SP")
print("  Spent: 12 walls (12 SP) + 6 turrets (12 SP) = 24 SP")
print("  45 - 24 = 21 SP -> matches p2Stats T1 = 21 SP. VERIFIED.")

print("\nSP spend verification for T2:")
print("  P2 at T1 = 21 SP")
print("  Gains +5 = 26 SP")
print("  Spent: 9 new walls (9) + 6 new turrets (12) = 21 SP")
print("  26 - 21 = 5... but T2 shows 13. Let me recount.")
print("  Actually diff at T2: walls went from 12 to 21 = +9 new walls; turrets went from 6 to 12 = +6 new turrets")
print("  9 + 12 = 21 SP. 21+5=26 - 21 = 5... but actual is 13.")
print("  Hmm. Let me check if diff calculation was wrong.")

# Let me recount properly using raw p2Units at T1 and T2
deploy_frames = {}
for line in lines[1:]:
    frame = json.loads(line)
    ti = frame.get('turnInfo', [])
    if ti[0] == 0:
        deploy_frames[ti[1]] = frame

def get_counts(t, bucket_idx):
    p2u = deploy_frames[t].get('p2Units', [])
    if p2u and bucket_idx < len(p2u):
        return len(p2u[bucket_idx])
    return 0

for t in range(7):
    nw = get_counts(t, WALL)
    nt = get_counts(t, TURRET)
    ns = get_counts(t, SUPPORT)
    p2sp = round(deploy_frames[t].get('p2Stats',[])[1], 2) if t in deploy_frames else '?'
    print(f"  T{t}: walls={nw} turrets={nt} supports={ns} | p2SP={p2sp}")

print("\nNote: T2 STRUCTURE DIFF vs T1:")
print(f"  walls: T1={get_counts(1,WALL)} -> T2={get_counts(2,WALL)} = +{get_counts(2,WALL)-get_counts(1,WALL)}")
print(f"  turrets: T1={get_counts(1,TURRET)} -> T2={get_counts(2,TURRET)} = +{get_counts(2,TURRET)-get_counts(1,TURRET)}")
dw = get_counts(2,WALL) - get_counts(1,WALL)
dt = get_counts(2,TURRET) - get_counts(1,TURRET)
print(f"  SP cost: {dw}*1 + {dt}*2 = {dw + dt*2}")
print(f"  P2 SP: 21 + 5 (gain) = 26, spent {dw + dt*2}, leftover = {26 - (dw + dt*2)}")
print(f"  Actual P2 SP at T2: {round(deploy_frames[2].get('p2Stats',[])[1],2)}")
