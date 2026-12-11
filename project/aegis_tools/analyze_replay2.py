#!/usr/bin/env python3
"""
Deep dive: check p1Units more carefully (aegis has no structures?),
check if aegis built anything at all, trace why HP dropped,
check upgrade/removal lists, p2 full structure progression.
"""
import json
from collections import defaultdict

REPLAY_PATH = "/Users/your-user/Downloads/replays/aegis_1/l/6-3-2026-13-31-7.replay"
STRUCT_IDX = {0: "Wall", 1: "Support", 2: "Turret"}
MOBILE_IDX = {3: "Scout", 4: "Demolisher", 5: "Interceptor"}
ALL_IDX = {0: "Wall", 1: "Support", 2: "Turret", 3: "Scout", 4: "Demolisher", 5: "Interceptor", 6: "Remove", 7: "Upgrade"}

deploy_frames = {}
turn_events = defaultdict(lambda: {"spawns": [], "breaches": [], "deaths": [], "selfd": []})
cur_turn = None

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
            continue  # skip config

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
            for sd in ev.get("selfDestruct", []):
                if len(sd) >= 2:
                    turn_events[cur_turn]["selfd"].append({"loc": tuple(sd[0]), "owner": sd[1] if len(sd) > 1 else "?"})

# === RAW P1 UNITS INSPECTION T0-T5 ===
print("=== P1 UNITS RAW at T0-T5 ===")
for t in range(0, 6):
    if t not in deploy_frames:
        print(f"T{t}: not found")
        continue
    p1u = deploy_frames[t]["p1Units"]
    print(f"T{t}: p1Units has {len(p1u)} lists")
    for i, lst in enumerate(p1u):
        name = ALL_IDX.get(i, f"idx{i}")
        if lst:
            print(f"  [{i}={name}]: {lst[:5]}{'...' if len(lst) > 5 else ''}")
        else:
            print(f"  [{i}={name}]: []")

# === P2 UNITS RAW at T0-T5 ===
print("\n=== P2 UNITS RAW at T0-T3 ===")
for t in range(0, 4):
    if t not in deploy_frames:
        continue
    p2u = deploy_frames[t]["p2Units"]
    print(f"T{t}: p2Units has {len(p2u)} lists")
    for i, lst in enumerate(p2u):
        name = ALL_IDX.get(i, f"idx{i}")
        if lst:
            print(f"  [{i}={name}]: {lst[:5]}{'...' if len(lst) > 5 else ''}")

# === BREACH EVENTS DETAIL ===
print("\n=== ALL BREACH EVENTS (detailed) ===")
for turn in sorted(turn_events.keys()):
    if turn_events[turn]["breaches"]:
        ev = turn_events[turn]
        print(f"T{turn} breaches:")
        # Group by owner
        for b in ev["breaches"]:
            print(f"  unit_owner={b['unit_owner']} breached at {b['loc']} damage={b['damage']}")

# === DEATH EVENTS FOR P2 STRUCTURES ===
print("\n=== STRUCTURE DEATHS (type 0,1,2 = wall/support/turret) ===")
for turn in sorted(turn_events.keys()):
    for d in turn_events[turn]["deaths"]:
        if d["type"] in (0, 1, 2):
            owner = "p1" if d["owner"] == 1 else "p2"
            name = ALL_IDX.get(d["type"], "?")
            print(f"T{turn}: {owner} {name} died at {d['loc']}")

# === AEGIS SPAWN EVENTS ===
print("\n=== ALL SPAWN EVENTS (p1 mobile) ===")
for turn in sorted(turn_events.keys()):
    p1_spawns = [s for s in turn_events[turn]["spawns"] if s["owner"] == 1 and s["type"] in MOBILE_IDX]
    if p1_spawns:
        print(f"T{turn}: {p1_spawns}")

print("\n=== ALL SPAWN EVENTS (p2 mobile) ===")
for turn in sorted(turn_events.keys()):
    p2_spawns = [s for s in turn_events[turn]["spawns"] if s["owner"] == 2 and s["type"] in MOBILE_IDX]
    if p2_spawns:
        by_type = defaultdict(list)
        for s in p2_spawns:
            by_type[MOBILE_IDX[s["type"]]].append(s["loc"])
        print(f"T{turn}: {dict(by_type)}")

# === P2 FULL STRUCTURE PROGRESSION ===
print("\n=== P2 FULL TURRET LIST AT T1 (before T2 SP=5) ===")
if 1 in deploy_frames:
    p2u = deploy_frames[1]["p2Units"]
    # turrets at idx 2
    if len(p2u) > 2:
        turrlist = p2u[2]
        print(f"  Turrets: {len(turrlist)} units")
        for u in sorted(turrlist, key=lambda x: x[0]):
            print(f"    ({u[0]},{u[1]}) hp={u[2]}")
    # upgraded at idx 7
    if len(p2u) > 7 and p2u[7]:
        print(f"  Upgraded: {p2u[7]}")
    # walls
    if len(p2u) > 0 and p2u[0]:
        print(f"  Walls: {p2u[0]}")
    # supports
    if len(p2u) > 1 and p2u[1]:
        print(f"  Supports: {p2u[1]}")

# === IDENTIFY WHAT AEGIS IS (check if it's completely passive) ===
print("\n=== AEGIS SP ACCUMULATION (does it ever drop from SP spend?) ===")
prev_sp = None
for turn in sorted(deploy_frames.keys()):
    p1s = deploy_frames[turn]["p1Stats"]
    sp = p1s[1] if len(p1s) > 1 else 0
    mp = round(p1s[2], 2) if len(p1s) > 2 else 0
    expected = (prev_sp + 5) if prev_sp is not None else None
    spent = (expected - sp) if expected is not None else 0
    flag = " <== SPENT SP" if spent > 0 else ""
    print(f"T{turn}: SP={sp} MP={mp} sp_delta={spent if expected else 'N/A'}{flag}")
    prev_sp = sp

# === CHECK P2 UPGRADE FLAGS MORE CAREFULLY ===
print("\n=== P2 UPGRADE FLAGS at T5 ===")
if 5 in deploy_frames:
    p2u = deploy_frames[5]["p2Units"]
    for i in range(len(p2u)):
        if p2u[i]:
            name = ALL_IDX.get(i, f"idx{i}")
            print(f"  idx{i} ({name}): {len(p2u[i])} units, first: {p2u[i][:2]}")

print("\n=== P2 STRUCTURES AT T21 (final) ===")
if 21 in deploy_frames:
    p2u = deploy_frames[21]["p2Units"]
    for idx, name in STRUCT_IDX.items():
        if idx < len(p2u) and p2u[idx]:
            for u in sorted(p2u[idx], key=lambda x: x[0]):
                print(f"  {name} @ ({u[0]},{u[1]}) hp={u[2]}")
    if len(p2u) > 7 and p2u[7]:
        print(f"  Upgraded markers: {p2u[7]}")
