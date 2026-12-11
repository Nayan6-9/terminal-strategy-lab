#!/usr/bin/env python3
"""
Bounded replay analyzer for structured output.
Streams line-by-line; only accumulates deploy-frame snapshots + aggregated events.
Hard-coded path; designed for <30s CPU / 60s wall.

Event formats (from inspection):
  spawn:  [[x,y], unit_type_int, unit_id_str, owner_int]
  breach: [[x,y], unit_type_int, unit_hp_remaining, unit_id_str, owner_int]
  death:  [[x,y], unit_type_int, unit_id_str, owner_int, is_structure_bool]
"""
import json
from collections import defaultdict

REPLAY_PATH = "/Users/your-user/Downloads/replays/aegis_1/l/6-3-2026-13-31-10.replay"

TYPE_NAMES = ["wall", "support", "turret", "scout", "demolisher", "interceptor", "removal", "upgrade"]

def parse():
    deploy_frames = {}
    event_log = defaultdict(lambda: {"breaches": [], "spawns_p1": [], "spawns_p2": [], "deaths": []})
    cur_turn = None

    with open(REPLAY_PATH) as f:
        for raw in f:
            raw = raw.strip()
            if not raw:
                continue
            try:
                frame = json.loads(raw)
            except Exception:
                continue

            ti = frame.get("turnInfo")
            if not ti:
                continue

            st, tn = ti[0], ti[1]

            if st == 0:
                cur_turn = tn
                deploy_frames[tn] = frame

            if st == 1 and cur_turn is not None:
                events = frame.get("events", {})

                # breach: [[x,y], unit_type, hp_left, unit_id, owner_idx]
                for b in events.get("breach", []):
                    xy = b[0]
                    owner = b[4]
                    dmg = 1  # each breach event = one unit reaching the edge (1 HP damage to opponent)
                    event_log[cur_turn]["breaches"].append({
                        "x": xy[0], "y": xy[1], "owner": owner, "unit_type": b[1]
                    })

                # spawn: [[x,y], unit_type, unit_id, owner_idx]
                for s in events.get("spawn", []):
                    xy = s[0]
                    utype = s[1]
                    owner = s[3]
                    entry = {"x": xy[0], "y": xy[1], "type": utype}
                    if owner == 1:
                        event_log[cur_turn]["spawns_p1"].append(entry)
                    else:
                        event_log[cur_turn]["spawns_p2"].append(entry)

                # death: [[x,y], unit_type, unit_id, owner_idx, is_struct]
                for d in events.get("death", []):
                    event_log[cur_turn]["deaths"].append({
                        "x": d[0][0], "y": d[0][1], "type": d[1], "owner": d[3], "is_struct": d[4]
                    })

    return deploy_frames, event_log

def get_structures(frame, player):
    """player='p1' or 'p2'; returns list of (type_name, x, y, hp)"""
    structs = []
    units = frame.get(f"{player}Units", [])
    if not units:
        return structs
    for type_idx in [0, 1, 2]:
        bucket = units[type_idx] if type_idx < len(units) else []
        for u in bucket:
            structs.append((TYPE_NAMES[type_idx], u[0], u[1], u[2]))
    return structs

def diff_structures(prev_frame, curr_frame, player):
    if prev_frame is None:
        return get_structures(curr_frame, player)
    prev_set = set((t, x, y) for t, x, y, hp in get_structures(prev_frame, player))
    curr_structs = get_structures(curr_frame, player)
    return [(t, x, y, hp) for t, x, y, hp in curr_structs if (t, x, y) not in prev_set]

def main():
    deploy_frames, event_log = parse()
    turns = sorted(deploy_frames.keys())

    print(f"=== REPLAY: {REPLAY_PATH.split('/')[-1]} ===")
    print(f"Total turns: {len(turns)}, range: {min(turns)}-{max(turns)}")
    print()

    last_turn = max(turns)
    last_frame = deploy_frames[last_turn]
    p1_final = last_frame.get("p1Stats", [])
    p2_final = last_frame.get("p2Stats", [])
    print(f"=== FINAL STATS (turn {last_turn}) ===")
    print(f"  P1(aegis): HP={p1_final[0] if p1_final else '?'}  SP={p1_final[1] if len(p1_final)>1 else '?'}  MP={p1_final[2] if len(p1_final)>2 else '?'}  time_ms={p1_final[3] if len(p1_final)>3 else '?'}")
    print(f"  P2(opp):   HP={p2_final[0] if p2_final else '?'}  SP={p2_final[1] if len(p2_final)>1 else '?'}  MP={p2_final[2] if len(p2_final)>2 else '?'}  time_ms={p2_final[3] if len(p2_final)>3 else '?'}")
    print()

    # HP / resource curve
    print("=== HP / SP / MP CURVE ===")
    print(f"{'Turn':>4}  {'P1HP':>5}  {'P2HP':>5}  {'P1SP':>7}  {'P1MP':>7}  {'P2SP':>7}  {'P2MP':>7}")
    for tn in turns:
        fr = deploy_frames[tn]
        p1 = fr.get("p1Stats", [])
        p2 = fr.get("p2Stats", [])
        hp1 = p1[0] if p1 else '-'
        hp2 = p2[0] if p2 else '-'
        sp1 = f"{p1[1]:.1f}" if len(p1)>1 else '-'
        mp1 = f"{p1[2]:.1f}" if len(p1)>2 else '-'
        sp2 = f"{p2[1]:.1f}" if len(p2)>1 else '-'
        mp2 = f"{p2[2]:.1f}" if len(p2)>2 else '-'
        print(f"{tn:>4}  {str(hp1):>5}  {str(hp2):>5}  {sp1:>7}  {mp1:>7}  {sp2:>7}  {mp2:>7}")
    print()

    # Breach summary
    print("=== ALL BREACH EVENTS ===")
    total_p2_breaches = 0  # p2-owned units breaching into p1 territory (hurt p1)
    total_p1_breaches = 0  # p1-owned units breaching into p2 territory (hurt p2)
    breach_turns_p2 = []
    for tn in sorted(event_log.keys()):
        bs = event_log[tn]["breaches"]
        if bs:
            p2_bs = [b for b in bs if b["owner"] == 2]
            p1_bs = [b for b in bs if b["owner"] == 1]
            total_p2_breaches += len(p2_bs)
            total_p1_breaches += len(p1_bs)
            if p2_bs or p1_bs:
                p2_tiles = list(set((b["x"],b["y"]) for b in p2_bs))
                p1_tiles = list(set((b["x"],b["y"]) for b in p1_bs))
                print(f"  Turn {tn}: p2->p1 breaches={len(p2_bs)} at {p2_tiles}  p1->p2 breaches={len(p1_bs)} at {p1_tiles}")
                if p2_bs:
                    breach_turns_p2.append(tn)
    print(f"  Total p2 units that breached aegis: {total_p2_breaches} (= HP lost by aegis)")
    print(f"  Total p1 units that breached opp:   {total_p1_breaches}")
    print(f"  Turns aegis was breached: {breach_turns_p2}")
    print()

    # P2 opening builds T0-T7
    print("=== P2 OPENING STRUCTURE BUILDS (T0-T7) ===")
    prev_frame = None
    for tn in [t for t in turns if t <= 7]:
        fr = deploy_frames[tn]
        new_structs = diff_structures(prev_frame, fr, "p2")
        prev_frame = fr
        if new_structs:
            print(f"  T{tn} new: {new_structs}")
        p2u = fr.get("p2Units", [])
        ups = p2u[7] if len(p2u) > 7 else []
        rms = p2u[6] if len(p2u) > 6 else []
        if ups:
            print(f"    T{tn} p2 upgrades: {ups[:20]}")
        if rms:
            print(f"    T{tn} p2 removals: {rms[:10]}")
    print()

    # Full p2 structure snapshot at key turns
    for target_t in [0, 1, 2, 5]:
        if target_t in deploy_frames:
            structs = get_structures(deploy_frames[target_t], "p2")
            print(f"=== P2 STRUCTURES at T{target_t} ({len(structs)} structs) ===")
            for s in structs:
                print(f"  {s}")
            print()

    # P2 attack waves
    print("=== P2 ATTACK WAVES ===")
    for tn in sorted(event_log.keys()):
        sp2 = event_log[tn]["spawns_p2"]
        scouts = [s for s in sp2 if s["type"] == 3]
        demols = [s for s in sp2 if s["type"] == 4]
        ints   = [s for s in sp2 if s["type"] == 5]
        if scouts or demols or ints:
            st_s = sorted(set((s["x"],s["y"]) for s in scouts))
            st_d = sorted(set((s["x"],s["y"]) for s in demols))
            st_i = sorted(set((s["x"],s["y"]) for s in ints))
            print(f"  Turn {tn}: scouts={len(scouts)}{' at '+str(st_s) if scouts else ''}  demols={len(demols)}{' at '+str(st_d) if demols else ''}  ints={len(ints)}{' at '+str(st_i) if ints else ''}")
    print()

    # P1 (aegis) attack waves
    print("=== AEGIS (P1) ATTACK WAVES ===")
    for tn in sorted(event_log.keys()):
        sp1 = event_log[tn]["spawns_p1"]
        scouts = [s for s in sp1 if s["type"] == 3]
        demols = [s for s in sp1 if s["type"] == 4]
        ints   = [s for s in sp1 if s["type"] == 5]
        if scouts or demols or ints:
            st_s = sorted(set((s["x"],s["y"]) for s in scouts))
            st_d = sorted(set((s["x"],s["y"]) for s in demols))
            st_i = sorted(set((s["x"],s["y"]) for s in ints))
            print(f"  Turn {tn}: scouts={len(scouts)}{' at '+str(st_s) if scouts else ''}  demols={len(demols)}{' at '+str(st_d) if demols else ''}  ints={len(ints)}{' at '+str(st_i) if ints else ''}")
    print()

    # Aegis SP/MP spend inferred from curve
    print("=== AEGIS SP/MP SPEND (inferred from delta) ===")
    prev_sp, prev_mp = None, None
    prev_tn = None
    for tn in turns:
        p1 = deploy_frames[tn].get("p1Stats", [])
        if not p1: continue
        sp = p1[1]; mp = p1[2]
        if prev_sp is not None:
            delta_sp = sp - prev_sp
            delta_mp = mp - prev_mp
            # crude income estimate: +5 SP/turn; mp: +5+ramp, ~25% decay
            income_sp_approx = 5
            spent_sp = income_sp_approx - delta_sp
            print(f"  T{tn}: SP={sp:.1f} Δ{delta_sp:+.1f} spent~{spent_sp:.1f}  MP={mp:.1f} Δ{delta_mp:+.1f}")
        else:
            print(f"  T{tn}: SP={sp:.1f} [start]  MP={mp:.1f} [start]")
        prev_sp, prev_mp, prev_tn = sp, mp, tn
    print()

    # Aegis structures at key turns
    for target_t in [0, 1, 2, 5]:
        if target_t in deploy_frames:
            structs = get_structures(deploy_frames[target_t], "p1")
            p1u = deploy_frames[target_t].get("p1Units", [])
            ups = p1u[7] if len(p1u) > 7 else []
            print(f"=== AEGIS (P1) STRUCTURES at T{target_t} ({len(structs)} structs) ===")
            for s in structs:
                print(f"  {s}")
            if ups:
                print(f"  Upgrades: {ups[:20]}")
            print()

    # Aegis all upgrades over game
    print("=== AEGIS UPGRADE EVENTS (p1Units[7] appearing over turns) ===")
    prev_ups = set()
    for tn in turns:
        p1u = deploy_frames[tn].get("p1Units", [])
        ups = p1u[7] if len(p1u) > 7 else []
        ups_set = set((u[0], u[1]) for u in ups)
        new_ups = ups_set - prev_ups
        if new_ups:
            print(f"  T{tn} new upgrades at: {sorted(new_ups)}")
        prev_ups = ups_set
    print()

    # Final aegis structures
    if last_turn in deploy_frames:
        structs = get_structures(deploy_frames[last_turn], "p1")
        print(f"=== AEGIS STRUCTURES at T{last_turn} (final, {len(structs)}) ===")
        for s in structs[:40]:
            print(f"  {s}")
        print()

    # Aegis time per turn
    print("=== AEGIS TIME_MS PER TURN ===")
    max_t = 0
    max_tn = 0
    for tn in turns:
        p1 = deploy_frames[tn].get("p1Stats", [])
        t_ms = p1[3] if len(p1) > 3 else 0
        if t_ms and t_ms > max_t:
            max_t = t_ms
            max_tn = tn
        print(f"  T{tn}: {t_ms} ms")
    print(f"  Max: {max_t} ms at T{max_tn}")
    print()

if __name__ == "__main__":
    main()
