#!/usr/bin/env python3
"""
Extract structured data from a C1 replay for schema output.
Streams line-by-line to avoid loading all frames at once.
Hard-coded to: /Users/your-user/Downloads/replays/aegis_1/l/6-3-2026-13-31-16.replay
aegis = player 1 = bottom half
"""
import json
from collections import defaultdict

REPLAY = "/Users/your-user/Downloads/replays/aegis_1/l/6-3-2026-13-31-16.replay"
AEGIS_PLAYER = 1  # aegis = p1

# Unit type indices
# 0=walls(FF), 1=supports(EF), 2=turrets(DF), 3=scouts(PI), 4=demolishers(EI), 5=interceptors(SI), 6=removals(RM), 7=upgrades(UP)
UNIT_NAMES = {0:"FF",1:"EF",2:"DF",3:"PI",4:"EI",5:"SI",6:"RM",7:"UP"}
MOBILE_IDX = {3,4,5}
STRUCT_IDX = {0,1,2}

# We'll build a turn-keyed dict: stream and aggregate
turns = {}  # turn_no -> dict

def get_or_init(tn):
    if tn not in turns:
        turns[tn] = {
            "deploy": None,
            "spawns": [],       # (loc, unit_type_name, owner)
            "breaches": [],     # (loc, unit_owner)
            "deaths": [],       # (loc, unit_type_name, owner)
        }
    return turns[tn]

with open(REPLAY) as f:
    cur_turn = None
    for raw in f:
        raw = raw.strip()
        if not raw:
            continue
        try:
            fr = json.loads(raw)
        except json.JSONDecodeError:
            continue
        ti = fr.get("turnInfo")
        if not ti:
            continue
        state_type, turn_no = ti[0], ti[1]
        if state_type == 0:  # deploy frame
            cur_turn = turn_no
            t = get_or_init(turn_no)
            t["deploy"] = fr
        elif state_type == 1:  # action frame
            if cur_turn is None:
                continue
            t = get_or_init(cur_turn)
            ev = fr.get("events", {})
            for s in ev.get("spawn", ()):
                if len(s) >= 4:
                    uname = UNIT_NAMES.get(s[1], "?")
                    t["spawns"].append((tuple(s[0]), uname, s[3]))
            for b in ev.get("breach", ()):
                # breach: [loc, hp, frame, id, unit_owner]
                if len(b) >= 5:
                    t["breaches"].append((tuple(b[0]), b[4]))
            for d in ev.get("death", ()):
                if len(d) >= 4:
                    uname = UNIT_NAMES.get(d[1], "?")
                    t["deaths"].append((tuple(d[0]), uname, d[3]))

print("=== TURN-BY-TURN STATS (aegis=p1) ===")
print(f"{'T':>3}  aegHP aegSP aegMP  oppHP oppSP oppMP  aegMob  oppMob  breaches")
for tn in sorted(turns):
    t = turns[tn]
    dep = t["deploy"]
    if dep is None:
        continue
    p1 = dep.get("p1Stats", [0,0,0,0])
    p2 = dep.get("p2Stats", [0,0,0,0])
    aeg_hp, aeg_sp, aeg_mp = p1[0], p1[1], p1[2]
    opp_hp, opp_sp, opp_mp = p2[0], p2[1], p2[2]

    aeg_mob = defaultdict(int)
    opp_mob = defaultdict(int)
    for loc, uname, owner in t["spawns"]:
        if uname in ("PI","EI","SI"):
            if owner == AEGIS_PLAYER:
                aeg_mob[uname] += 1
            else:
                opp_mob[uname] += 1

    def fmt(d): return ",".join(f"{k}:{v}" for k,v in sorted(d.items())) or "-"
    brs = []
    for loc, owner in t["breaches"]:
        who = "AEG" if owner == AEGIS_PLAYER else "OPP"
        brs.append(f"{who}@{loc}")

    print(f"{tn:>3}  {aeg_hp:>5} {aeg_sp:>5} {aeg_mp:>5}  {opp_hp:>5} {opp_sp:>5} {opp_mp:>5}  {fmt(aeg_mob):20s}  {fmt(opp_mob):20s}  {' '.join(brs)}")

print("\n=== OPP STRUCTURE BUILDS (p2Units) at deploy frames T0-T10 ===")
for tn in sorted(turns):
    if tn > 10:
        break
    t = turns[tn]
    dep = t["deploy"]
    if dep is None:
        continue
    p2u = dep.get("p2Units", [])
    struct_lines = []
    names = {0:"FF",1:"EF",2:"DF"}
    for idx, name in names.items():
        if idx < len(p2u):
            for u in p2u[idx]:
                struct_lines.append(f"{name}({u[0]},{u[1]})")
    upg_list = []
    if len(p2u) > 7:
        for u in p2u[7]:
            upg_list.append(f"({u[0]},{u[1]})")
    print(f"T{tn}: " + " ".join(struct_lines) + (f"  UPG:{','.join(upg_list)}" if upg_list else ""))

print("\n=== AEGIS STRUCTURE BUILDS (p1Units) at deploy frames T0-T10 ===")
for tn in sorted(turns):
    if tn > 10:
        break
    t = turns[tn]
    dep = t["deploy"]
    if dep is None:
        continue
    p1u = dep.get("p1Units", [])
    struct_lines = []
    names = {0:"FF",1:"EF",2:"DF"}
    for idx, name in names.items():
        if idx < len(p1u):
            for u in p1u[idx]:
                struct_lines.append(f"{name}({u[0]},{u[1]})")
    upg_list = []
    if len(p1u) > 7:
        for u in p1u[7]:
            upg_list.append(f"({u[0]},{u[1]})")
    print(f"T{tn}: " + " ".join(struct_lines) + (f"  UPG:{','.join(upg_list)}" if upg_list else ""))

print("\n=== AEGIS STRUCTURE BUILDS (p1Units) at deploy frames T11-T20 ===")
for tn in sorted(turns):
    if tn < 11 or tn > 20:
        continue
    t = turns[tn]
    dep = t["deploy"]
    if dep is None:
        continue
    p1u = dep.get("p1Units", [])
    struct_lines = []
    names = {0:"FF",1:"EF",2:"DF"}
    for idx, name in names.items():
        if idx < len(p1u):
            for u in p1u[idx]:
                struct_lines.append(f"{name}({u[0]},{u[1]})")
    upg_list = []
    if len(p1u) > 7:
        for u in p1u[7]:
            upg_list.append(f"({u[0]},{u[1]})")
    print(f"T{tn}: " + " ".join(struct_lines) + (f"  UPG:{','.join(upg_list)}" if upg_list else ""))

print("\n=== OPP ATTACK WAVES (all turns with p2 mobile spawns) ===")
for tn in sorted(turns):
    t = turns[tn]
    opp_mob = defaultdict(list)
    for loc, uname, owner in t["spawns"]:
        if uname in ("PI","EI","SI") and owner != AEGIS_PLAYER:
            opp_mob[uname].append(loc)
    if opp_mob:
        parts = []
        for uname in ("PI","EI","SI"):
            if uname in opp_mob:
                locs = sorted(set(opp_mob[uname]))
                parts.append(f"{uname}x{len(opp_mob[uname])} from {locs}")
        dep = t["deploy"]
        p2sp = dep["p2Stats"][1] if dep else "?"
        print(f"T{tn}: {'; '.join(parts)}  (p2SP_before={p2sp})")

print("\n=== AEGIS ATTACK WAVES (all turns with p1 mobile spawns) ===")
for tn in sorted(turns):
    t = turns[tn]
    aeg_mob = defaultdict(list)
    for loc, uname, owner in t["spawns"]:
        if uname in ("PI","EI","SI") and owner == AEGIS_PLAYER:
            aeg_mob[uname].append(loc)
    if aeg_mob:
        parts = []
        for uname in ("PI","EI","SI"):
            if uname in aeg_mob:
                locs = sorted(set(aeg_mob[uname]))
                parts.append(f"{uname}x{len(aeg_mob[uname])} from {locs}")
        dep = t["deploy"]
        p1sp = dep["p1Stats"][1] if dep else "?"
        print(f"T{tn}: {'; '.join(parts)}  (p1SP_before={p1sp})")

print("\n=== ALL BREACH EVENTS (location, owner, turn) ===")
for tn in sorted(turns):
    t = turns[tn]
    for loc, owner in t["breaches"]:
        who = "AEG" if owner == AEGIS_PLAYER else "OPP"
        print(f"T{tn}: breach by {who} at {loc}")

print("\n=== FINAL STATE (last deploy frame) ===")
last_t = max(turns.keys())
dep = turns[last_t]["deploy"]
if dep:
    p1 = dep.get("p1Stats", [])
    p2 = dep.get("p2Stats", [])
    print(f"Last turn: {last_t}")
    print(f"p1Stats (aegis): {p1}")
    print(f"p2Stats (opp):   {p2}")

print("\n=== TIME TRACKING (time_ms in p1Stats/p2Stats) at T0,T5,T10,T15,T20 ===")
for tn in [0,5,10,15,20]:
    if tn not in turns:
        continue
    dep = turns[tn]["deploy"]
    if dep is None:
        continue
    p1 = dep.get("p1Stats", [])
    p2 = dep.get("p2Stats", [])
    t1 = p1[3] if len(p1) > 3 else "?"
    t2 = p2[3] if len(p2) > 3 else "?"
    print(f"T{tn}: aegis_time={t1}ms  opp_time={t2}ms")

print("\n=== AEGIS UPGRADE tracking at all turns ===")
for tn in sorted(turns):
    t = turns[tn]
    dep = t["deploy"]
    if dep is None:
        continue
    p1u = dep.get("p1Units", [])
    upg_list = []
    if len(p1u) > 7:
        for u in p1u[7]:
            upg_list.append(f"({u[0]},{u[1]})")
    if upg_list:
        print(f"T{tn}: aegis upgrades: {','.join(upg_list)}")

print("\n=== OPP UPGRADE tracking at all turns ===")
for tn in sorted(turns):
    t = turns[tn]
    dep = t["deploy"]
    if dep is None:
        continue
    p2u = dep.get("p2Units", [])
    upg_list = []
    if len(p2u) > 7:
        for u in p2u[7]:
            upg_list.append(f"({u[0]},{u[1]})")
    if upg_list:
        print(f"T{tn}: opp upgrades: {','.join(upg_list)}")
