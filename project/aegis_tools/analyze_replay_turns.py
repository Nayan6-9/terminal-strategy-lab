#!/usr/bin/env python3
"""Turn-by-turn replay analyzer for the aegis diagnosis.

Parses a C1 replay (JSON-lines). For each turn (deploy phase, stateType 0) prints
both players' HP/SP/MP. Aggregates per-turn: spawns (who/what/where), breaches
(tile+owner), structure builds/deaths. Also prints aegis's actual builds turns 0-6
and a running tally of who is attacking.

Usage: python3 analyze_replay_turns.py <replay> <aegis_player:1|2>
"""
import json
import sys
from collections import defaultdict

# unit type index -> shorthand (protocol-fixed)
IDX2SH = {0: "FF", 1: "EF", 2: "DF", 3: "PI", 4: "EI", 5: "SI", 6: "RM", 7: "UP"}
MOBILE = {"PI", "EI", "SI"}
STRUCT = {"FF", "EF", "DF"}


def main():
    path = sys.argv[1]
    aegis = int(sys.argv[2])  # 1 or 2 -> which player index aegis is
    frames = []
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                frames.append(json.loads(line))
            except json.JSONDecodeError:
                continue

    # Group action frames by turn; deploy frame (stateType 0) marks turn start.
    # We'll accumulate events across all action frames within each turn.
    turns = {}  # turn_no -> {deploy: frame, events: aggregated}
    cur_turn = None
    for fr in frames:
        ti = fr.get("turnInfo")
        if not ti:
            continue
        st = ti[0]
        tn = ti[1]
        if st == 0:  # deploy phase snapshot
            cur_turn = tn
            turns.setdefault(tn, {"deploy": fr, "spawns": [], "breaches": [],
                                  "deaths": [], "sd": []})
            turns[tn]["deploy"] = fr
        elif st == 1:  # action frame
            if cur_turn is None:
                continue
            t = turns.setdefault(cur_turn, {"deploy": None, "spawns": [],
                                            "breaches": [], "deaths": [], "sd": []})
            ev = fr.get("events", {})
            for s in ev.get("spawn", ()):
                # [loc, type_idx, id, owner]
                if len(s) >= 4:
                    t["spawns"].append((tuple(s[0]), IDX2SH.get(s[1], "?"), s[3]))
            for b in ev.get("breach", ()):
                if len(b) >= 5:
                    t["breaches"].append((tuple(b[0]), b[4]))
            for d in ev.get("death", ()):
                if len(d) >= 4:
                    t["deaths"].append((tuple(d[0]), IDX2SH.get(d[1], "?"), d[3]))
            for sd in ev.get("selfDestruct", ()):
                # [loc, ...]
                t["sd"].append(tuple(sd[0]) if sd else None)

    opp = 2 if aegis == 1 else 1
    print(f"=== aegis is player {aegis}; opponent is player {opp} ===\n")
    hdr = f"{'T':>3} | {'aegHP':>5} {'aegSP':>5} {'aegMP':>5} | {'oppHP':>5} {'oppSP':>5} {'oppMP':>5} | aeg_spawns / opp_spawns | breaches"
    print(hdr)
    print("-" * len(hdr))

    aegis_total_spawn = defaultdict(int)
    opp_total_spawn = defaultdict(int)
    aegis_breaches = 0
    opp_breaches = 0

    for tn in sorted(turns):
        t = turns[tn]
        dep = t["deploy"]
        if dep is None:
            continue
        p1 = dep.get("p1Stats", [0, 0, 0])
        p2 = dep.get("p2Stats", [0, 0, 0])
        # stats: [health, SP, MP, time]
        if aegis == 1:
            aeg, opps = p1, p2
        else:
            aeg, opps = p2, p1
        aeg_hp, aeg_sp, aeg_mp = aeg[0], aeg[1], aeg[2]
        opp_hp, opp_sp, opp_mp = opps[0], opps[1], opps[2]

        # tally spawns by owner this turn (mobile only for the "attacking" view)
        aeg_sp_str = defaultdict(int)
        opp_sp_str = defaultdict(int)
        for loc, sh, owner in t["spawns"]:
            if sh not in MOBILE:
                continue
            if owner == aegis:
                aeg_sp_str[sh] += 1
                aegis_total_spawn[sh] += 1
            else:
                opp_sp_str[sh] += 1
                opp_total_spawn[sh] += 1
        # breaches
        br_str = []
        for loc, owner in t["breaches"]:
            who = "AEG" if owner == aegis else "OPP"
            if owner == aegis:
                aegis_breaches += 1
            else:
                opp_breaches += 1
            br_str.append(f"{who}@{loc}")

        def fmt(d):
            return ",".join(f"{k}x{v}" for k, v in sorted(d.items())) or "-"

        aeg_locs = sorted(set(loc for loc, sh, o in t["spawns"] if o == aegis and sh in MOBILE))
        opp_locs = sorted(set(loc for loc, sh, o in t["spawns"] if o == opp and sh in MOBILE))
        aeg_loc_str = ("@" + str(aeg_locs[0])) if aeg_locs else ""
        opp_loc_str = ("@" + str(opp_locs[0])) if opp_locs else ""

        print(f"{tn:>3} | {aeg_hp:>5} {aeg_sp:>5} {aeg_mp:>5} | {opp_hp:>5} {opp_sp:>5} {opp_mp:>5} | "
              f"aeg:{fmt(aeg_sp_str)}{aeg_loc_str} / opp:{fmt(opp_sp_str)}{opp_loc_str} | {' '.join(br_str)}")

    print("\n=== TOTALS ===")
    print(f"aegis mobile spawned: {dict(aegis_total_spawn)}  breaches BY aegis: {aegis_breaches}")
    print(f"opp   mobile spawned: {dict(opp_total_spawn)}  breaches BY opp:   {opp_breaches}")

    # aegis structure builds turns 0-6 (from deploy-phase board diff)
    print("\n=== aegis STRUCTURES present on board by turn (0-8) ===")
    for tn in range(0, 9):
        if tn not in turns or turns[tn]["deploy"] is None:
            continue
        dep = turns[tn]["deploy"]
        # board layout in p1Units / p2Units:
        # [FF_list, EF_list, DF_list, ...] each entry [x,y,hp,id]; upgraded units in
        # indices 7,8,9? Use the standard: units[0..2]=FF,EF,DF ; [6]=upgrade markers
        units = dep.get("p1Units") if aegis == 1 else dep.get("p2Units")
        if not units:
            continue
        struct = []
        names = ["FF", "EF", "DF"]
        for i, name in enumerate(names):
            for u in units[i]:
                struct.append(f"{name}{u[0], u[1]}")
        # upgrades often in units[6] as [x,y,...] or via a flag; also check len(u)
        upg = []
        if len(units) > 6 and isinstance(units[6], list):
            for u in units[6]:
                upg.append((u[0], u[1]))
        print(f"T{tn}: " + " ".join(struct) + (f"  UPG:{upg}" if upg else ""))


if __name__ == "__main__":
    main()
