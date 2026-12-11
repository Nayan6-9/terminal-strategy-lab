#!/usr/bin/env python3
"""
Targeted analysis of a single ranked replay for schema output.
Streams line-by-line, only loads deploy frames into memory, rest streamed.
Hard-coded path for this analysis run.
"""
import json
import sys
from collections import defaultdict

REPLAY_PATH = "/Users/your-user/Downloads/replays/aegis_1/l/6-3-2026-13-31-7.replay"

# unit type indices per C1 protocol
UNIT_NAMES = {0: "Wall", 1: "Support", 2: "Turret", 3: "Scout", 4: "Demolisher", 5: "Interceptor", 6: "Remove", 7: "Upgrade"}
STRUCT_IDX = {0: "Wall", 1: "Support", 2: "Turret"}
MOBILE_IDX = {3: "Scout", 4: "Demolisher", 5: "Interceptor"}

def fmt_coord(c):
    return f"[{c[0]},{c[1]}]"

def main():
    # Streaming parse: collect deploy frames and accumulate events per turn
    # We only keep deploy-frame data per turn (small), and aggregate events on the fly

    deploy_frames = {}  # turn -> deploy frame snapshot (p1/p2 stats + units)
    turn_events = defaultdict(lambda: {"spawns": [], "breaches": [], "deaths": [], "attacks": []})

    cur_turn = None
    config = None

    with open(REPLAY_PATH, "r") as f:
        for lineno, line in enumerate(f):
            line = line.strip()
            if not line:
                continue
            try:
                frame = json.loads(line)
            except json.JSONDecodeError:
                continue

            # Line 1 = config
            if lineno == 0:
                config = frame
                continue

            ti = frame.get("turnInfo")
            if not ti:
                continue

            state_type = ti[0]
            turn_no = ti[1]

            if state_type == 0:  # deploy frame
                cur_turn = turn_no
                deploy_frames[turn_no] = {
                    "p1Stats": frame.get("p1Stats", []),
                    "p2Stats": frame.get("p2Stats", []),
                    "p1Units": frame.get("p1Units", []),
                    "p2Units": frame.get("p2Units", []),
                }
            elif state_type == 1:  # action frame
                if cur_turn is None:
                    continue
                ev = frame.get("events", {})

                for s in ev.get("spawn", []):
                    # [loc, type_idx, id, owner]
                    if len(s) >= 4:
                        turn_events[cur_turn]["spawns"].append({
                            "loc": tuple(s[0]),
                            "type": s[1],
                            "owner": s[3]
                        })

                for b in ev.get("breach", []):
                    # [loc, damage, unit_type, unit_id, unit_owner]
                    if len(b) >= 5:
                        turn_events[cur_turn]["breaches"].append({
                            "loc": tuple(b[0]),
                            "damage": b[1],
                            "unit_owner": b[4]
                        })

                for d in ev.get("death", []):
                    if len(d) >= 4:
                        turn_events[cur_turn]["deaths"].append({
                            "loc": tuple(d[0]),
                            "type": d[1],
                            "owner": d[3]
                        })

    print("=== CONFIG ===")
    if config:
        print(json.dumps(config, indent=2)[:2000])

    print("\n=== TURN-BY-TURN SUMMARY (deploy-frame stats) ===")
    print(f"{'T':>3} | {'p1HP':>5} {'p1SP':>5} {'p1MP':>6} | {'p2HP':>5} {'p2SP':>5} {'p2MP':>6} | p2 waves -> breaches on p1 | p1 waves -> breaches on p2")

    total_p1_breaches = 0
    total_p2_breaches = 0
    p2_wave_details = []
    p1_wave_details = []

    for turn in sorted(deploy_frames.keys()):
        df = deploy_frames[turn]
        p1s = df["p1Stats"]
        p2s = df["p2Stats"]

        p1hp = p1s[0] if len(p1s) > 0 else "?"
        p1sp = p1s[1] if len(p1s) > 1 else "?"
        p1mp = round(p1s[2], 2) if len(p1s) > 2 else "?"
        p2hp = p2s[0] if len(p2s) > 0 else "?"
        p2sp = p2s[1] if len(p2s) > 1 else "?"
        p2mp = round(p2s[2], 2) if len(p2s) > 2 else "?"

        ev = turn_events[turn]

        # Spawns by player
        p1_mobile = defaultdict(int)
        p1_spawn_locs = set()
        p2_mobile = defaultdict(int)
        p2_spawn_locs = set()
        for sp in ev["spawns"]:
            t_idx = sp["type"]
            if t_idx in MOBILE_IDX:
                if sp["owner"] == 1:
                    p1_mobile[MOBILE_IDX[t_idx]] += 1
                    p1_spawn_locs.add(sp["loc"])
                else:
                    p2_mobile[MOBILE_IDX[t_idx]] += 1
                    p2_spawn_locs.add(sp["loc"])

        # Breaches
        p1_breach_locs = []
        p2_breach_locs = []
        for b in ev["breaches"]:
            if b["unit_owner"] == 2:  # p2 unit breached p1's side
                p1_breach_locs.append(b["loc"])
                total_p1_breaches += 1
            else:  # p1 unit breached p2's side
                p2_breach_locs.append(b["loc"])
                total_p2_breaches += 1

        p2_wave_str = ""
        if p2_mobile:
            parts = [f"{v}x{k}" for k, v in p2_mobile.items()]
            locs = sorted(p2_spawn_locs)
            p2_wave_str = f"{'|'.join(parts)} from {locs}"
            if p1_breach_locs:
                p2_wave_str += f" -> BREACH@{sorted(set(p1_breach_locs))}"

        p1_wave_str = ""
        if p1_mobile:
            parts = [f"{v}x{k}" for k, v in p1_mobile.items()]
            locs = sorted(p1_spawn_locs)
            p1_wave_str = f"{'|'.join(parts)} from {locs}"
            if p2_breach_locs:
                p1_wave_str += f" -> breach@{sorted(set(p2_breach_locs))}"

        if p2_wave_str or p1_wave_str or p1_breach_locs or p2_breach_locs:
            print(f"{turn:>3} | {p1hp:>5} {p1sp:>5} {p1mp:>6} | {p2hp:>5} {p2sp:>5} {p2mp:>6} | p2: {p2_wave_str} | p1: {p1_wave_str}")

        if p2_mobile:
            p2_wave_details.append((turn, dict(p2_mobile), sorted(p2_spawn_locs), sorted(set(p1_breach_locs))))
        if p1_mobile:
            p1_wave_details.append((turn, dict(p1_mobile), sorted(p1_spawn_locs), sorted(set(p2_breach_locs))))

    print(f"\nTOTAL p1 breaches suffered: {total_p1_breaches}")
    print(f"TOTAL p2 breaches suffered: {total_p2_breaches}")

    # === AEGIS (p1) DEFENSE BUILDS: turns 0-5 ===
    print("\n=== P1 (AEGIS) STRUCTURE BUILDS T0-T6 ===")
    prev_structs = {}
    for turn in range(0, 10):
        if turn not in deploy_frames:
            continue
        df = deploy_frames[turn]
        p1u = df["p1Units"]
        if not p1u:
            continue
        curr_structs = {}
        # walls=0, supports=1, turrets=2
        for idx, name in STRUCT_IDX.items():
            if idx < len(p1u):
                for u in p1u[idx]:
                    key = (u[0], u[1])
                    curr_structs[key] = (name, u[2])  # (type, hp)

        # upgrades: check index 7 if present (some replays put upgraded unit list there)
        upgraded_locs = set()
        if len(p1u) > 7 and isinstance(p1u[7], list):
            for u in p1u[7]:
                upgraded_locs.add((u[0], u[1]))

        new_builds = {k: v for k, v in curr_structs.items() if k not in prev_structs}
        removed = {k: v for k, v in prev_structs.items() if k not in curr_structs}

        p1s = df["p1Stats"]
        sp = p1s[1] if len(p1s) > 1 else "?"
        mp = round(p1s[2], 2) if len(p1s) > 2 else "?"

        print(f"T{turn} [SP={sp} MP={mp}]:")
        if new_builds:
            for loc, (typ, hp) in sorted(new_builds.items()):
                upg_flag = " [UPG]" if loc in upgraded_locs else ""
                print(f"  +{typ} @ {loc}{upg_flag}")
        if removed:
            for loc, (typ, hp) in sorted(removed.items()):
                print(f"  -{typ} @ {loc} (REMOVED/DIED)")
        if not new_builds and not removed:
            print("  (no change)")

        prev_structs = curr_structs

    # === P2 (OPPONENT) STRUCTURE BUILDS: turns 0-5 ===
    print("\n=== P2 (OPPONENT) STRUCTURE BUILDS T0-T5 ===")
    prev_structs2 = {}
    for turn in range(0, 8):
        if turn not in deploy_frames:
            continue
        df = deploy_frames[turn]
        p2u = df["p2Units"]
        if not p2u:
            continue
        curr_structs2 = {}
        for idx, name in STRUCT_IDX.items():
            if idx < len(p2u):
                for u in p2u[idx]:
                    key = (u[0], u[1])
                    curr_structs2[key] = (name, u[2])

        upgraded_locs2 = set()
        if len(p2u) > 7 and isinstance(p2u[7], list):
            for u in p2u[7]:
                upgraded_locs2.add((u[0], u[1]))

        new_builds2 = {k: v for k, v in curr_structs2.items() if k not in prev_structs2}
        p2s = df["p2Stats"]
        sp2 = p2s[1] if len(p2s) > 1 else "?"
        mp2 = round(p2s[2], 2) if len(p2s) > 2 else "?"

        print(f"T{turn} [SP={sp2} MP={mp2}]:")
        if new_builds2:
            for loc, (typ, hp) in sorted(new_builds2.items()):
                upg_flag = " [UPG]" if loc in upgraded_locs2 else ""
                print(f"  +{typ} @ {loc}{upg_flag}")
        if not new_builds2:
            print("  (no change)")

        prev_structs2 = curr_structs2

    # === AEGIS STRUCTURE STATE AT T5 ===
    print("\n=== P1 (AEGIS) FULL STRUCTURE STATE AT T5 ===")
    if 5 in deploy_frames:
        df5 = deploy_frames[5]
        p1u = df5["p1Units"]
        upgraded_locs = set()
        if len(p1u) > 7 and isinstance(p1u[7], list):
            for u in p1u[7]:
                upgraded_locs.add((u[0], u[1]))
        for idx, name in STRUCT_IDX.items():
            if idx < len(p1u):
                for u in p1u[idx]:
                    loc = (u[0], u[1])
                    upg = " [UPG]" if loc in upgraded_locs else ""
                    print(f"  {name} @ {loc}{upg} hp={u[2]}")

    # === P2 FULL STRUCTURE STATE AT T5 ===
    print("\n=== P2 (OPPONENT) FULL STRUCTURE STATE AT T5 ===")
    if 5 in deploy_frames:
        df5 = deploy_frames[5]
        p2u = df5["p2Units"]
        upgraded_locs2 = set()
        if len(p2u) > 7 and isinstance(p2u[7], list):
            for u in p2u[7]:
                upgraded_locs2.add((u[0], u[1]))
        for idx, name in STRUCT_IDX.items():
            if idx < len(p2u):
                for u in p2u[idx]:
                    loc = (u[0], u[1])
                    upg = " [UPG]" if loc in upgraded_locs2 else ""
                    print(f"  {name} @ {loc}{upg} hp={u[2]}")

    # === FINAL STATE ===
    if deploy_frames:
        last_turn = max(deploy_frames.keys())
        print(f"\n=== FINAL STATE (T{last_turn}) ===")
        df = deploy_frames[last_turn]
        p1s = df["p1Stats"]
        p2s = df["p2Stats"]
        print(f"P1 (aegis): HP={p1s[0]} SP={p1s[1]} MP={round(p1s[2],2)} time_ms={p1s[3] if len(p1s)>3 else '?'}")
        print(f"P2 (opp):   HP={p2s[0]} SP={p2s[1]} MP={round(p2s[2],2)} time_ms={p2s[3] if len(p2s)>3 else '?'}")

    # === ALL TURNS HP CURVE ===
    print("\n=== HP CURVE (all turns) ===")
    for turn in sorted(deploy_frames.keys()):
        df = deploy_frames[turn]
        p1s = df["p1Stats"]
        p2s = df["p2Stats"]
        print(f"T{turn}: p1={p1s[0]}HP p2={p2s[0]}HP")

    # === P2 WAVE DETAILS (all waves) ===
    print("\n=== ALL P2 WAVES (enemy attacks) ===")
    for turn, units, locs, breaches in p2_wave_details:
        df = deploy_frames.get(turn, {})
        p1s = df.get("p1Stats", [])
        hp_before = p1s[0] if p1s else "?"
        print(f"T{turn}: {units} from {locs} | p1HP_before={hp_before} | breaches_on_p1={breaches}")

    # === AEGIS WAVE DETAILS ===
    print("\n=== ALL P1/AEGIS WAVES (aegis attacks) ===")
    for turn, units, locs, breaches in p1_wave_details:
        df = deploy_frames.get(turn, {})
        p2s = df.get("p2Stats", [])
        hp_before = p2s[0] if p2s else "?"
        print(f"T{turn}: {units} from {locs} | p2HP_before={hp_before} | breaches_on_p2={breaches}")

    # === AEGIS SP/MP BANK OVER TIME ===
    print("\n=== SP + MP BANK (deploy frames, every turn) ===")
    for turn in sorted(deploy_frames.keys()):
        df = deploy_frames[turn]
        p1s = df["p1Stats"]
        sp = p1s[1] if len(p1s) > 1 else "?"
        mp = round(p1s[2], 2) if len(p1s) > 2 else "?"
        print(f"T{turn}: SP={sp} MP={mp}")

if __name__ == "__main__":
    main()
