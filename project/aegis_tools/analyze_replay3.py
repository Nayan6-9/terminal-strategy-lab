#!/usr/bin/env python3
"""
Check remaining questions:
1. Does p2 have walls or supports AT ALL at any point?
2. What exactly is p2's attack range at T5 (upgraded turrets)?
3. Did aegis crash / timeout? Check p1 time_ms more carefully.
4. Trace T0 wave: aegis has 0 defenses, 5 scouts walked through at T0. How?
5. Confirm upgraded turret upgrade info from config.
"""
import json
from collections import defaultdict

REPLAY_PATH = "/Users/your-user/Downloads/replays/aegis_1/l/6-3-2026-13-31-7.replay"
STRUCT_IDX = {0: "Wall", 1: "Support", 2: "Turret"}
MOBILE_IDX = {3: "Scout", 4: "Demolisher", 5: "Interceptor"}
ALL_IDX = {0: "Wall", 1: "Support", 2: "Turret", 3: "Scout", 4: "Demolisher", 5: "Interceptor", 6: "Remove", 7: "Upgrade"}

deploy_frames = {}
turn_events = defaultdict(lambda: {"spawns": [], "breaches": [], "deaths": [], "selfd": [], "attacks": []})
cur_turn = None
config_data = None

with open(REPLAY_PATH, "r") as f:
    for lineno, line in enumerate(f):
        line = line.strip()
        if not line:
            continue
        try:
            frame = json.loads(line)
        except json.JSONDecodeError:
            continue

        if lineno == 0:
            config_data = frame
            continue

        ti = frame.get("turnInfo")
        if not ti:
            continue
        state_type = ti[0]
        turn_no = ti[1]

        if state_type == 0:
            cur_turn = turn_no
            deploy_frames[turn_no] = {
                "p1Stats": frame.get("p1Stats", []),
                "p2Stats": frame.get("p2Stats", []),
                "p1Units": frame.get("p1Units", []),
                "p2Units": frame.get("p2Units", []),
            }
        elif state_type == 1 and cur_turn is not None:
            ev = frame.get("events", {})
            for s in ev.get("spawn", []):
                if len(s) >= 4:
                    turn_events[cur_turn]["spawns"].append({"loc": tuple(s[0]), "type": s[1], "owner": s[3]})
            for b in ev.get("breach", []):
                if len(b) >= 5:
                    turn_events[cur_turn]["breaches"].append({"loc": tuple(b[0]), "damage": b[1], "unit_owner": b[4]})
            for d in ev.get("death", []):
                if len(d) >= 4:
                    turn_events[cur_turn]["deaths"].append({"loc": tuple(d[0]), "type": d[1], "owner": d[3]})
            for a in ev.get("attack", []):
                if len(a) >= 4:
                    turn_events[cur_turn]["attacks"].append({"attacker_loc": tuple(a[0]), "target_loc": tuple(a[1]), "damage": a[2], "attacker_owner": a[3]})

# === CONFIG: turret upgrade info ===
print("=== TURRET CONFIG ===")
if config_data and "unitInformation" in config_data:
    ui = config_data["unitInformation"]
    if len(ui) > 2:
        turret = ui[2]
        print(f"Turret base: cost1={turret.get('cost1')} hp={turret.get('startHealth')} range={turret.get('attackRange')} dmg={turret.get('attackDamageWalker')}")
        upg = turret.get("upgrade", {})
        print(f"Turret upg:  cost1={upg.get('cost1')} range={upg.get('attackRange')} dmg={upg.get('attackDamageWalker')}")

# === TIME_MS per turn ===
print("\n=== P1 TIME_MS PER TURN (detect crash/timeout) ===")
for turn in sorted(deploy_frames.keys()):
    p1s = deploy_frames[turn]["p1Stats"]
    p2s = deploy_frames[turn]["p2Stats"]
    t1 = p1s[3] if len(p1s) > 3 else "?"
    t2 = p2s[3] if len(p2s) > 3 else "?"
    flag = " <== TIMEOUT?" if isinstance(t1, (int, float)) and t1 > 5000 else ""
    print(f"T{turn}: p1_time={t1}ms p2_time={t2}ms{flag}")

# === DID P2 EVER HAVE WALLS OR SUPPORTS? ===
print("\n=== P2 WALLS/SUPPORTS CHECK (all turns) ===")
for turn in sorted(deploy_frames.keys()):
    p2u = deploy_frames[turn]["p2Units"]
    walls = p2u[0] if len(p2u) > 0 else []
    supports = p2u[1] if len(p2u) > 1 else []
    if walls or supports:
        print(f"T{turn}: walls={len(walls)} supports={len(supports)}")
print("(if nothing printed: no walls or supports ever)")

# === P2 FULL STRUCTURE LIST OVER TURNS ===
print("\n=== P2 FULL STRUCTURE PROGRESSION (turret count + upgraded count) ===")
for turn in sorted(deploy_frames.keys()):
    p2u = deploy_frames[turn]["p2Units"]
    turrets = p2u[2] if len(p2u) > 2 else []
    upgraded = p2u[7] if len(p2u) > 7 else []
    p2s = deploy_frames[turn]["p2Stats"]
    sp = p2s[1] if len(p2s) > 1 else "?"
    mp = round(p2s[2], 2) if len(p2s) > 2 else "?"
    print(f"T{turn}: turrets={len(turrets)} upgraded={len(upgraded)} SP={sp} MP={mp}")

# === ATTACKS BY P2 TURRETS AT T0: what did they fire at? ===
print("\n=== ATTACK EVENTS T0 (first 20) ===")
for a in turn_events[0]["attacks"][:20]:
    print(f"  {a}")

# === ATTACK EVENTS T4 ===
print("\n=== ATTACK EVENTS T4 (first 20) ===")
for a in turn_events[4]["attacks"][:20]:
    print(f"  {a}")

# === SPAWN DETAIL T0 ===
print("\n=== SPAWN EVENTS T0 ===")
for s in turn_events[0]["spawns"]:
    print(f"  {s}")

# === WHAT HAPPENS AT T5 -> P1 LOSES 13 MORE HP? ===
# T4 p1HP=25, T5 p1HP=12 => 13 more damage
# T4 wave: 13 scouts, all breached at (27,13) -> 13 breach events
# T5 deploy shows p1HP=12 (so T4 action dropped it to 12)
print("\n=== VERIFY T4 BREACH COUNT ===")
t4_p1_breaches = [b for b in turn_events[4]["breaches"] if b["unit_owner"] == 2]
print(f"T4: {len(t4_p1_breaches)} breaches on p1 (at {set(b['loc'] for b in t4_p1_breaches)})")
t0_p1_breaches = [b for b in turn_events[0]["breaches"] if b["unit_owner"] == 2]
print(f"T0: {len(t0_p1_breaches)} breaches on p1 (at {set(b['loc'] for b in t0_p1_breaches)})")

# === T21 details: 23 scouts + 2 interceptors -> p1 already at 12 HP ===
print("\n=== T21 BREACH DETAIL ===")
t21_p1_breaches = [b for b in turn_events[21]["breaches"] if b["unit_owner"] == 2]
print(f"T21: {len(t21_p1_breaches)} breaches on p1 at {set(b['loc'] for b in t21_p1_breaches)}")
# But T22 deploy doesn't exist? Check final state...
print(f"Final turn in deploy_frames: {max(deploy_frames.keys())}")
print(f"T21 p1HP after: {deploy_frames[21]['p1Stats'][0] if 21 in deploy_frames else 'N/A'}")
# HP doesn't drop below 12 meaning 23 breaches in T21 didn't finish the job?
# T21 p1HP=12 is what's SHOWN at T21 DEPLOY START (before T21 action resolves)
# If 23 breaches hit -> 30-12=18... wait 30HP start. Actually p1 was at 12 before T21
# 12 - 23 = should be dead but turns ended. Check p1HP at T22 if it exists.
if 22 in deploy_frames:
    print(f"T22 p1HP: {deploy_frames[22]['p1Stats'][0]}")
else:
    print("No T22 deploy frame (game ended after T21)")

# Last stats carefully
last = max(deploy_frames.keys())
p1s = deploy_frames[last]["p1Stats"]
p2s = deploy_frames[last]["p2Stats"]
print(f"\nAbsolute final deploy frame T{last}: p1={p1s} p2={p2s}")
