#!/usr/bin/env python3
"""
Analyze ranked loss replay for aegis (player1/bottom).
Stream line by line, only keep deploy frames in memory one at a time.
"""
import json, sys

REPLAY = "/Users/your-user/Downloads/replays/aegis_1/l/6-3-2026-13-31-14.replay"

# Unit type indices: [walls=0, supports=1, turrets=2, scouts=3, demolishers=4, interceptors=5, removals=6, upgrades=7]
UNIT_TYPES = ["walls", "supports", "turrets", "scouts", "demolishers", "interceptors", "removals", "upgrades"]

def coords(unit_list):
    """Return set of (x,y) from unit list entries."""
    return {(u[0], u[1]) for u in unit_list} if unit_list else set()

def fmt_units(unit_list):
    if not unit_list:
        return []
    return [(u[0], u[1]) for u in unit_list]

# Collect data
deploy_frames = {}  # turn -> frame data (only deploy frames stateType==0)
action_events = {}  # turn -> list of relevant events (breach, spawn)

prev_p2_walls = set()
prev_p2_supports = set()
prev_p2_turrets = set()
prev_p2_upgrades = set()

# For aegis (p1) structure tracking
prev_p1_walls = set()
prev_p1_supports = set()
prev_p1_turrets = set()

with open(REPLAY) as f:
    for lineno, line in enumerate(f):
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except:
            continue

        if lineno == 0:
            # Config line
            config = obj
            continue

        turn_info = obj.get("turnInfo")
        if turn_info is None:
            continue

        state_type = turn_info[0]
        turn = turn_info[1]
        frame_idx = turn_info[2]

        # Collect breach and spawn events from ALL frames
        events = obj.get("events", {})
        breaches = events.get("breach", [])
        spawns = events.get("spawn", [])

        if breaches or spawns:
            if turn not in action_events:
                action_events[turn] = {"breach": [], "spawn": []}
            action_events[turn]["breach"].extend(breaches)
            action_events[turn]["spawn"].extend(spawns)

        # Only process deploy frames (stateType == 0) for structure analysis
        if state_type != 0:
            continue

        p1_stats = obj.get("p1Stats", [])
        p2_stats = obj.get("p2Stats", [])
        p1_units = obj.get("p1Units", [[], [], [], [], [], [], [], []])
        p2_units = obj.get("p2Units", [[], [], [], [], [], [], [], []])

        # Ensure lists are long enough
        while len(p1_units) < 8: p1_units.append([])
        while len(p2_units) < 8: p2_units.append([])

        # P2 structure diffs
        cur_p2_walls = coords(p2_units[0])
        cur_p2_supports = coords(p2_units[1])
        cur_p2_turrets = coords(p2_units[2])
        cur_p2_upgrades = coords(p2_units[7])

        new_p2_walls = cur_p2_walls - prev_p2_walls
        new_p2_supports = cur_p2_supports - prev_p2_supports
        new_p2_turrets = cur_p2_turrets - prev_p2_turrets
        new_p2_upgrades = cur_p2_upgrades - prev_p2_upgrades
        removed_p2_walls = prev_p2_walls - cur_p2_walls

        prev_p2_walls = cur_p2_walls
        prev_p2_supports = cur_p2_supports
        prev_p2_turrets = cur_p2_turrets
        prev_p2_upgrades = cur_p2_upgrades

        # P1 (aegis) structure diffs
        cur_p1_walls = coords(p1_units[0])
        cur_p1_supports = coords(p1_units[1])
        cur_p1_turrets = coords(p1_units[2])
        cur_p1_upgrades = coords(p1_units[7])

        new_p1_walls = cur_p1_walls - prev_p1_walls
        new_p1_supports = cur_p1_supports - prev_p1_supports
        new_p1_turrets = cur_p1_turrets - prev_p1_turrets

        prev_p1_walls = cur_p1_walls
        prev_p1_supports = cur_p1_supports
        prev_p1_turrets = cur_p1_turrets

        deploy_frames[turn] = {
            "p1_hp": p1_stats[0] if p1_stats else None,
            "p2_hp": p2_stats[0] if p2_stats else None,
            "p1_sp": p1_stats[1] if len(p1_stats) > 1 else None,
            "p2_sp": p2_stats[1] if len(p2_stats) > 1 else None,
            "p1_mp": p1_stats[2] if len(p1_stats) > 2 else None,
            "p2_mp": p2_stats[2] if len(p2_stats) > 2 else None,
            "p1_time": p1_stats[3] if len(p1_stats) > 3 else None,
            "p2_time": p2_stats[3] if len(p2_stats) > 3 else None,
            # P2 new structures this turn
            "p2_new_walls": sorted(new_p2_walls),
            "p2_new_supports": sorted(new_p2_supports),
            "p2_new_turrets": sorted(new_p2_turrets),
            "p2_new_upgrades": sorted(new_p2_upgrades),
            "p2_removed_walls": sorted(removed_p2_walls),
            # P1 new structures
            "p1_new_walls": sorted(new_p1_walls),
            "p1_new_supports": sorted(new_p1_supports),
            "p1_new_turrets": sorted(new_p1_turrets),
            "p1_new_upgrades": sorted(cur_p1_upgrades),
            # Total counts
            "p2_total_walls": len(cur_p2_walls),
            "p2_total_supports": len(cur_p2_supports),
            "p2_total_turrets": len(cur_p2_turrets),
            "p2_total_upgrades": len(cur_p2_upgrades),
            "p1_total_walls": len(cur_p1_walls),
            "p1_total_supports": len(cur_p1_supports),
            "p1_total_turrets": len(cur_p1_turrets),
        }

# Now print the analysis
print("=" * 70)
print("REPLAY ANALYSIS: 6-3-2026-13-31-14.replay (aegis=p1=bottom)")
print("=" * 70)

turns = sorted(deploy_frames.keys())
print(f"\nTotal turns with deploy frames: {len(turns)}")
print(f"Turns range: {min(turns)} - {max(turns)}")

# HP / SP / MP curve
print("\n--- STATE CURVES (deploy frames) ---")
print(f"{'Turn':>4} | {'P1HP':>5} {'P2HP':>5} | {'P1SP':>6} {'P2SP':>6} | {'P1MP':>5} {'P2MP':>5} | {'P1ms':>6} {'P2ms':>6}")
print("-" * 75)
for t in turns:
    d = deploy_frames[t]
    print(f"{t:>4} | {str(d['p1_hp']):>5} {str(d['p2_hp']):>5} | {str(d['p1_sp']):>6} {str(d['p2_sp']):>6} | {str(d['p1_mp']):>5} {str(d['p2_mp']):>5} | {str(d['p1_time']):>6} {str(d['p2_time']):>6}")

# P2 (opponent) structure builds
print("\n--- OPPONENT (P2) STRUCTURE BUILDS ---")
for t in turns[:10]:  # First 10 turns for opening
    d = deploy_frames[t]
    built = []
    if d["p2_new_walls"]: built.append(f"walls={d['p2_new_walls']}")
    if d["p2_new_supports"]: built.append(f"supports={d['p2_new_supports']}")
    if d["p2_new_turrets"]: built.append(f"turrets={d['p2_new_turrets']}")
    if d["p2_new_upgrades"]: built.append(f"upgrades={d['p2_new_upgrades']}")
    if d["p2_removed_walls"]: built.append(f"REMOVED_walls={d['p2_removed_walls']}")
    if built:
        print(f"  T{t}: {'; '.join(built)}")

print("\n--- OPPONENT (P2) ALL BUILDS ---")
for t in turns:
    d = deploy_frames[t]
    built = []
    if d["p2_new_walls"]: built.append(f"walls={d['p2_new_walls']}")
    if d["p2_new_supports"]: built.append(f"supports={d['p2_new_supports']}")
    if d["p2_new_turrets"]: built.append(f"turrets={d['p2_new_turrets']}")
    if d["p2_new_upgrades"]: built.append(f"upgrades={d['p2_new_upgrades']}")
    if d["p2_removed_walls"]: built.append(f"REMOVED_walls={d['p2_removed_walls']}")
    if built:
        print(f"  T{t}: {'; '.join(built)} | totals: W={d['p2_total_walls']} S={d['p2_total_supports']} T={d['p2_total_turrets']} U={d['p2_total_upgrades']}")

# Aegis builds
print("\n--- AEGIS (P1) STRUCTURE BUILDS ---")
for t in turns:
    d = deploy_frames[t]
    built = []
    if d["p1_new_walls"]: built.append(f"walls={d['p1_new_walls']}")
    if d["p1_new_supports"]: built.append(f"supports={d['p1_new_supports']}")
    if d["p1_new_turrets"]: built.append(f"turrets={d['p1_new_turrets']}")
    if built:
        print(f"  T{t}: {'; '.join(built)} | totals: W={d['p1_total_walls']} S={d['p1_total_supports']} T={d['p1_total_turrets']}")

# Waves (spawns by turn)
print("\n--- SPAWN EVENTS BY TURN ---")
# unit type from spawn event: check format
sample_spawn = None
for t, ev in sorted(action_events.items()):
    for sp in ev.get("spawn", []):
        sample_spawn = sp
        break
    if sample_spawn:
        break
if sample_spawn:
    print(f"  Sample spawn entry: {sample_spawn}")

print()
for t in sorted(action_events.keys()):
    ev = action_events[t]
    spawns = ev.get("spawn", [])
    if not spawns:
        continue
    # spawns: [x, y, unit_type, hp, id, owner, ?, ?] -- check format
    p1_spawns = [s for s in spawns if len(s) > 5 and s[5] == 1]
    p2_spawns = [s for s in spawns if len(s) > 5 and s[5] == 2]

    def count_type(spawn_list):
        counts = {}
        locs = {}
        for s in spawn_list:
            ut = s[2] if len(s) > 2 else "?"
            uname = UNIT_TYPES[ut] if isinstance(ut, int) and ut < len(UNIT_TYPES) else str(ut)
            counts[uname] = counts.get(uname, 0) + 1
            if uname not in locs:
                locs[uname] = []
            locs[uname].append((s[0], s[1]))
        return counts, locs

    p1c, p1l = count_type(p1_spawns)
    p2c, p2l = count_type(p2_spawns)

    if p1_spawns or p2_spawns:
        print(f"  T{t}: P1={p1c} at {p1l} | P2={p2c} at {p2l}")

# Breach events
print("\n--- BREACH EVENTS ---")
total_p1_breach = 0
total_p2_breach = 0
for t in sorted(action_events.keys()):
    ev = action_events[t]
    breaches = ev.get("breach", [])
    if not breaches:
        continue
    # breach: [x, y, dmg, unit_id, owner?, ...]
    p1_breach = [b for b in breaches if len(b) > 4 and b[4] == 1]
    p2_breach = [b for b in breaches if len(b) > 4 and b[4] == 2]
    # Also try owner at index 5
    if not p1_breach and not p2_breach:
        p1_breach = [b for b in breaches if len(b) > 5 and b[5] == 1]
        p2_breach = [b for b in breaches if len(b) > 5 and b[5] == 2]

    if p1_breach or p2_breach:
        p1_dmg = sum(b[2] for b in p1_breach if len(b) > 2)
        p2_dmg = sum(b[2] for b in p2_breach if len(b) > 2)
        p1_locs = [(b[0], b[1]) for b in p1_breach]
        p2_locs = [(b[0], b[1]) for b in p2_breach]
        total_p1_breach += p1_dmg
        total_p2_breach += p2_dmg
        print(f"  T{t}: P1_units_breached(hit_p2)={len(p1_breach)} dmg={p1_dmg} at {p1_locs} | P2_units_breached(hit_p1)={len(p2_breach)} dmg={p2_dmg} at {p2_locs}")

print(f"\nTotal breach damage TO P2 (from P1 scouts): {total_p1_breach}")
print(f"Total breach damage TO P1 (from P2 units): {total_p2_breach}")

# Raw sample of first breach event for format check
print("\n--- BREACH EVENT FORMAT SAMPLE ---")
for t, ev in sorted(action_events.items()):
    breaches = ev.get("breach", [])
    if breaches:
        print(f"  T{t} sample breach: {breaches[:3]}")
        break

# Final state
if turns:
    last = deploy_frames[max(turns)]
    print(f"\n--- FINAL STATE (T{max(turns)}) ---")
    print(f"  P1 (aegis) HP: {last['p1_hp']}")
    print(f"  P2 (opponent) HP: {last['p2_hp']}")
    print(f"  P1 time: {last['p1_time']}ms, P2 time: {last['p2_time']}ms")

print("\nDone.")
