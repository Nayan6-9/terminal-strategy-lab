#!/usr/bin/env python3
"""Analyze a single ranked replay and print structured summary."""
import json, sys, collections

REPLAY = "/Users/your-user/Downloads/replays/aegis_1/l/6-3-2026-13-31-18.replay"

# Unit type indices: [walls=0, supports=1, turrets=2, scouts=3, demolishers=4, interceptors=5, removals=6, upgrades=7]
UNIT_NAMES = {0:"wall", 1:"support", 2:"turret", 3:"scout", 4:"demolisher", 5:"interceptor", 6:"removal", 7:"upgrade"}

def fmt_units(units_by_type):
    out = []
    for i, lst in enumerate(units_by_type):
        if lst:
            out.append(f"{UNIT_NAMES.get(i,str(i))}x{len(lst)}")
    return ", ".join(out) if out else "(none)"

def coord(u): return (u[0], u[1])

# Streaming parse
deploy_frames = []  # only stateType==0 frames
action_breaches = []  # breach events across all frames
action_spawns = []   # spawn events p2 (owner==2 means p2 spawned)

current_frame = None
frame_buf = []

def process_frame(frame):
    state = frame.get("turnInfo", [None])[0]
    turn = frame.get("turnInfo", [None, None])[1]

    if state == 0:  # deploy frame
        deploy_frames.append(frame)

    # collect breach events from all frames
    for ev in frame.get("events", {}).get("breach", []):
        # breach: [x, y, dmg, unitOwner, unitId]
        action_breaches.append((turn, ev))

    # collect spawn events
    for ev in frame.get("events", {}).get("spawn", []):
        # spawn: [x, y, unitType, unitOwner, unitId]
        action_spawns.append((turn, ev))

with open(REPLAY) as f:
    for lineno, line in enumerate(f):
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except Exception:
            continue
        if lineno == 0:
            # config line
            config = obj
            continue
        process_frame(obj)

print(f"=== REPLAY: {REPLAY.split('/')[-1]} ===")
print(f"Total deploy frames: {len(deploy_frames)}")
print(f"Total breach events: {len(action_breaches)}")
print(f"Total spawn events: {len(action_spawns)}")
print()

# --- Final stats ---
if deploy_frames:
    last = deploy_frames[-1]
    turn_last = last.get("turnInfo",[None,None])[1]
    p1 = last.get("p1Stats", [])
    p2 = last.get("p2Stats", [])
    print(f"FINAL TURN: {turn_last}")
    print(f"P1 (aegis) final stats: HP={p1[0] if p1 else '?'} SP={p1[1] if len(p1)>1 else '?'} MP={p1[2] if len(p1)>2 else '?'} time_ms={p1[3] if len(p1)>3 else '?'}")
    print(f"P2 (enemy) final stats: HP={p2[0] if p2 else '?'} SP={p2[1] if len(p2)>1 else '?'} MP={p2[2] if len(p2)>2 else '?'} time_ms={p2[3] if len(p2)>3 else '?'}")
    print()

# --- HP curve by turn ---
print("=== HP curve (deploy frames) ===")
for f in deploy_frames:
    t = f.get("turnInfo",[None,None])[1]
    p1 = f.get("p1Stats",[])
    p2 = f.get("p2Stats",[])
    p1hp = p1[0] if p1 else "?"
    p2hp = p2[0] if len(p2)>0 else "?"
    p1sp = p1[1] if len(p1)>1 else "?"
    p1mp = p1[2] if len(p1)>2 else "?"
    p2sp = p2[1] if len(p2)>1 else "?"
    p2mp = p2[2] if len(p2)>2 else "?"
    print(f"  T{t}: P1 HP={p1hp} SP={p1sp} MP={p1mp} | P2 HP={p2hp} SP={p2sp} MP={p2mp}")
print()

# --- Enemy structure layout (p2Units at deploy frames) ---
print("=== P2 (enemy) structure snapshots at deploy frames ===")
prev_p2_walls = set()
prev_p2_supports = set()
prev_p2_turrets = set()
for f in deploy_frames:
    t = f.get("turnInfo",[None,None])[1]
    p2u = f.get("p2Units", [[], [], [], [], [], [], [], []])
    if len(p2u) < 8:
        p2u = p2u + [[] for _ in range(8 - len(p2u))]

    walls_now = {(u[0],u[1]): u[2] for u in p2u[0]}
    supports_now = {(u[0],u[1]): u[2] for u in p2u[1]}
    turrets_now = {(u[0],u[1]): u[2] for u in p2u[2]}
    upgrades_now = {(u[0],u[1]) for u in p2u[7]} if p2u[7] else set()

    new_walls = set(walls_now.keys()) - prev_p2_walls
    new_supports = set(supports_now.keys()) - prev_p2_supports
    new_turrets = set(turrets_now.keys()) - prev_p2_turrets

    summary = []
    if new_walls: summary.append(f"NEW walls: {sorted(new_walls)}")
    if new_supports: summary.append(f"NEW supports: {sorted(new_supports)}")
    if new_turrets: summary.append(f"NEW turrets: {sorted(new_turrets)}")
    if upgrades_now: summary.append(f"upgrades: {sorted(upgrades_now)}")

    print(f"  T{t}: walls={len(walls_now)} supports={len(supports_now)} turrets={len(turrets_now)} | {'; '.join(summary)}")

    prev_p2_walls = set(walls_now.keys())
    prev_p2_supports = set(supports_now.keys())
    prev_p2_turrets = set(turrets_now.keys())
print()

# --- Aegis (p1Units) structure layout ---
print("=== P1 (aegis) structure snapshots at deploy frames ===")
prev_p1_walls = set()
prev_p1_supports = set()
prev_p1_turrets = set()
for f in deploy_frames:
    t = f.get("turnInfo",[None,None])[1]
    p1u = f.get("p1Units", [[], [], [], [], [], [], [], []])
    if len(p1u) < 8:
        p1u = p1u + [[] for _ in range(8 - len(p1u))]

    walls_now = {(u[0],u[1]): u[2] for u in p1u[0]}
    supports_now = {(u[0],u[1]): u[2] for u in p1u[1]}
    turrets_now = {(u[0],u[1]): u[2] for u in p1u[2]}
    upgrades_now = {(u[0],u[1]) for u in p1u[7]} if p1u[7] else set()
    removals_now = [(u[0],u[1]) for u in p1u[6]] if p1u[6] else []

    new_walls = set(walls_now.keys()) - prev_p1_walls
    new_supports = set(supports_now.keys()) - prev_p1_supports
    new_turrets = set(turrets_now.keys()) - prev_p1_turrets

    summary = []
    if new_walls: summary.append(f"NEW walls: {sorted(new_walls)}")
    if new_supports: summary.append(f"NEW supports: {sorted(new_supports)}")
    if new_turrets: summary.append(f"NEW turrets: {sorted(new_turrets)}")
    if upgrades_now: summary.append(f"upgrades: {sorted(upgrades_now)}")
    if removals_now: summary.append(f"removals: {removals_now}")

    print(f"  T{t}: walls={len(walls_now)} supports={len(supports_now)} turrets={len(turrets_now)} | {'; '.join(summary)}")

    prev_p1_walls = set(walls_now.keys())
    prev_p1_supports = set(supports_now.keys())
    prev_p1_turrets = set(turrets_now.keys())
print()

# --- Breach events ---
print("=== Breach events (all) ===")
p1_breaches = []  # enemy units breach aegis (unitOwner=2 means p2 unit breached p1 base)
p2_breaches = []  # aegis units breach enemy (unitOwner=1)

for turn, ev in action_breaches:
    x, y = ev[0], ev[1]
    dmg = ev[2]
    owner = ev[3] if len(ev) > 3 else "?"
    uid = ev[4] if len(ev) > 4 else "?"
    if owner == 1:
        p2_breaches.append((turn, x, y, dmg))
        print(f"  AEGIS BREACH -> enemy: T{turn} at ({x},{y}) dmg={dmg}")
    elif owner == 2:
        p1_breaches.append((turn, x, y, dmg))
        print(f"  ENEMY BREACH -> aegis: T{turn} at ({x},{y}) dmg={dmg}")
    else:
        print(f"  BREACH T{turn} at ({x},{y}) dmg={dmg} owner={owner}")
print()

print(f"Total enemy breaches into aegis: {len(p1_breaches)}, total dmg={sum(d for _,_,_,d in p1_breaches)}")
print(f"Total aegis breaches into enemy: {len(p2_breaches)}, total dmg={sum(d for _,_,_,d in p2_breaches)}")
print()

# --- Spawns by turn (p2 attacks) ---
print("=== P2 attack waves (spawn events, owner=2) ===")
p2_waves = collections.defaultdict(lambda: collections.defaultdict(list))
for turn, ev in action_spawns:
    x, y = ev[0], ev[1]
    utype = ev[2]
    owner = ev[3] if len(ev) > 3 else "?"
    if owner == 2:
        p2_waves[turn][utype].append((x, y))

for turn in sorted(p2_waves.keys()):
    units = p2_waves[turn]
    parts = []
    for utype in sorted(units.keys()):
        name = UNIT_NAMES.get(utype, str(utype))
        coords = units[utype]
        spawn_xs = sorted(set(x for x,y in coords))
        parts.append(f"{name}x{len(coords)} from x={spawn_xs}")
    print(f"  T{turn}: {'; '.join(parts)}")
print()

# --- Aegis (p1) attacks ---
print("=== P1 (aegis) attack waves (spawn events, owner=1) ===")
p1_waves = collections.defaultdict(lambda: collections.defaultdict(list))
for turn, ev in action_spawns:
    x, y = ev[0], ev[1]
    utype = ev[2]
    owner = ev[3] if len(ev) > 3 else "?"
    if owner == 1:
        p1_waves[turn][utype].append((x, y))

for turn in sorted(p1_waves.keys()):
    units = p1_waves[turn]
    parts = []
    for utype in sorted(units.keys()):
        name = UNIT_NAMES.get(utype, str(utype))
        coords = units[utype]
        spawn_xs = sorted(set(x for x,y in coords))
        parts.append(f"{name}x{len(coords)} from x={spawn_xs}")
    print(f"  T{turn}: {'; '.join(parts)}")
print()

# --- Aegis aegis behavior: look at p1 supports at deploy frames ---
print("=== Aegis support (aegis) snapshots ===")
for f in deploy_frames:
    t = f.get("turnInfo",[None,None])[1]
    p1u = f.get("p1Units", [[], [], [], [], [], [], [], []])
    if len(p1u) < 8: p1u = p1u + [[] for _ in range(8-len(p1u))]
    supports = [(u[0], u[1], u[2]) for u in p1u[1]]
    upgrades = {(u[0],u[1]) for u in p1u[7]} if p1u[7] else set()
    if supports:
        supp_strs = [f"({x},{y}) hp={hp}{' UPG' if (x,y) in upgrades else ''}" for x,y,hp in supports]
        print(f"  T{t}: supports={supp_strs}")
    else:
        print(f"  T{t}: no supports")
print()

# --- Turret snapshots for aegis ---
print("=== Aegis turret snapshots ===")
for f in deploy_frames:
    t = f.get("turnInfo",[None,None])[1]
    p1u = f.get("p1Units", [[], [], [], [], [], [], [], []])
    if len(p1u) < 8: p1u = p1u + [[] for _ in range(8-len(p1u))]
    turrets = [(u[0], u[1], u[2]) for u in p1u[2]]
    upgrades = {(u[0],u[1]) for u in p1u[7]} if p1u[7] else set()
    if turrets:
        t_strs = [f"({x},{y}) hp={hp}{' UPG' if (x,y) in upgrades else ''}" for x,y,hp in turrets]
        print(f"  T{t}: turrets={t_strs}")
print()

# --- MP bank tracking (from p1Stats) ---
print("=== Aegis MP bank at deploy frames ===")
for f in deploy_frames:
    t = f.get("turnInfo",[None,None])[1]
    p1 = f.get("p1Stats",[])
    p1mp = p1[2] if len(p1)>2 else "?"
    print(f"  T{t}: MP={p1mp}")
print()

print("=== DONE ===")
