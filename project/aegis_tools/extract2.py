#!/usr/bin/env python3
"""Second pass: check aegis MP bank, p1Units contents, time_ms from all frames."""
import json
from collections import defaultdict

REPLAY = "/Users/your-user/Downloads/replays/aegis_1/l/6-3-2026-13-31-16.replay"

turns = {}
with open(REPLAY) as f:
    cur_turn = None
    for raw in f:
        raw = raw.strip()
        if not raw:
            continue
        try:
            fr = json.loads(raw)
        except:
            continue
        ti = fr.get("turnInfo")
        if not ti:
            continue
        st, tn = ti[0], ti[1]
        if st == 0:
            cur_turn = tn
            turns.setdefault(tn, {})["deploy"] = fr
        elif st == 1:
            turns.setdefault(tn, {}).setdefault("actions", []).append(fr)

print("=== Deploy frames only - full p1Stats and p2Stats ===")
for tn in sorted(turns):
    t = turns[tn]
    dep = t.get("deploy")
    if not dep:
        continue
    p1 = dep.get("p1Stats", [])
    p2 = dep.get("p2Stats", [])
    print(f"T{tn}: p1={p1}  p2={p2}")

print("\n=== p1Units at each deploy frame (all turns) ===")
for tn in sorted(turns):
    t = turns[tn]
    dep = t.get("deploy")
    if not dep:
        continue
    p1u = dep.get("p1Units", [])
    if not p1u:
        print(f"T{tn}: p1Units EMPTY")
        continue
    # Count structures
    ff = len(p1u[0]) if len(p1u) > 0 else 0
    ef = len(p1u[1]) if len(p1u) > 1 else 0
    df = len(p1u[2]) if len(p1u) > 2 else 0
    upg = len(p1u[7]) if len(p1u) > 7 else 0
    print(f"T{tn}: FF={ff} EF={ef} DF={df} UPG={upg}")
    # Print all structure coords
    names = {0:"FF",1:"EF",2:"DF"}
    for idx, name in names.items():
        if idx < len(p1u):
            for u in p1u[idx]:
                print(f"  {name} at ({u[0]},{u[1]}) hp={u[2]}")

print("\n=== p2Units at each deploy frame (all turns) ===")
for tn in sorted(turns):
    t = turns[tn]
    dep = t.get("deploy")
    if not dep:
        continue
    p2u = dep.get("p2Units", [])
    if not p2u:
        print(f"T{tn}: p2Units EMPTY")
        continue
    ff = len(p2u[0]) if len(p2u) > 0 else 0
    ef = len(p2u[1]) if len(p2u) > 1 else 0
    df = len(p2u[2]) if len(p2u) > 2 else 0
    upg = len(p2u[7]) if len(p2u) > 7 else 0
    print(f"T{tn}: FF={ff} EF={ef} DF={df} UPG={upg}")

print("\n=== Check raw p1Stats structure (first deploy frame) ===")
t0 = turns.get(0, {}).get("deploy")
if t0:
    print("p1Stats raw:", t0.get("p1Stats"))
    print("p2Stats raw:", t0.get("p2Stats"))
    print("turnInfo:", t0.get("turnInfo"))

print("\n=== MP bank over time (aegis p1) ===")
for tn in sorted(turns):
    dep = turns[tn].get("deploy")
    if not dep:
        continue
    p1 = dep.get("p1Stats", [])
    # [HP, SP, MP, time_ms]
    mp = p1[2] if len(p1) > 2 else "?"
    print(f"T{tn}: aegis MP={mp}")

print("\n=== Check if there are any non-deploy, non-action frames ===")
all_state_types = set()
with open(REPLAY) as f:
    for raw in f:
        raw = raw.strip()
        if not raw:
            continue
        try:
            fr = json.loads(raw)
        except:
            continue
        ti = fr.get("turnInfo")
        if ti:
            all_state_types.add(ti[0])
print("State types seen:", all_state_types)

print("\n=== Spawn events per turn (aegis p1 perspective) ===")
UNIT_NAMES = {0:"FF",1:"EF",2:"DF",3:"PI",4:"EI",5:"SI",6:"RM",7:"UP"}
for tn in sorted(turns):
    t = turns[tn]
    actions = t.get("actions", [])
    spawns_this_turn = []
    for fr in actions:
        ev = fr.get("events", {})
        for s in ev.get("spawn", ()):
            if len(s) >= 4:
                spawns_this_turn.append((tuple(s[0]), UNIT_NAMES.get(s[1],"?"), s[3]))
    # Separate structs vs mobiles
    aeg_structs = [(l,n) for l,n,o in spawns_this_turn if o==1 and n in ("FF","EF","DF")]
    aeg_mobiles = [(l,n) for l,n,o in spawns_this_turn if o==1 and n in ("PI","EI","SI")]
    opp_structs = [(l,n) for l,n,o in spawns_this_turn if o==2 and n in ("FF","EF","DF")]
    opp_mobiles = [(l,n) for l,n,o in spawns_this_turn if o==2 and n in ("PI","EI","SI")]
    if aeg_structs or aeg_mobiles or opp_structs or opp_mobiles:
        print(f"T{tn}: aeg_struct={aeg_structs} aeg_mob={aeg_mobiles} opp_struct={opp_structs} opp_mob={len(opp_mobiles)}")
