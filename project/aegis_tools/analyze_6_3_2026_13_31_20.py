#!/usr/bin/env python3
"""
Bounded replay analyzer for 6-3-2026-13-31-20.replay
Streams line-by-line, <30s CPU, stdlib only.
"""
import json, sys, collections

REPLAY = "/Users/your-user/Downloads/replays/aegis_1/l/6-3-2026-13-31-20.replay"

# Unit type indices in p1Units/p2Units lists
WALLS=0; SUPPORTS=1; TURRETS=2; SCOUTS=3; DEMOLS=4; INTERCEPTS=5; REMOVALS=6; UPGRADES=7

def unit_key(u):
    return (u[0], u[1])  # x, y

def parse_units(unit_lists):
    """Return dict of {(x,y): (type_idx, hp)} from unit_lists."""
    out = {}
    for tidx, units in enumerate(unit_lists):
        for u in units:
            out[(u[0], u[1])] = (tidx, u[2])
    return out

def format_tile(x, y):
    return f"[{x},{y}]"

# Accumulators
deploy_frames = []       # list of (turn, p1stats, p2stats, p1units, p2units)
action_frames_breaches = []  # list of (turn, breach_events)
spawn_events = []        # (turn, owner, utype, x, y)
all_breach_events = []   # (turn, x, y, owner, dmg)

prev_p2_struct = {}  # track p2 structure changes between deploy frames

lines_read = 0

with open(REPLAY) as f:
    for lineno, raw in enumerate(f, 1):
        raw = raw.strip()
        if not raw:
            continue
        try:
            frame = json.loads(raw)
        except json.JSONDecodeError:
            continue
        lines_read += 1

        ti = frame.get("turnInfo")
        if ti is None:
            continue

        state_type = ti[0]
        turn = ti[1]

        # Collect stats from any frame for deploy frames
        if state_type == 0:  # deploy frame
            p1s = frame.get("p1Stats", [])
            p2s = frame.get("p2Stats", [])
            p1u = frame.get("p1Units", [[] for _ in range(8)])
            p2u = frame.get("p2Units", [[] for _ in range(8)])
            deploy_frames.append((turn, p1s, p2s, p1u, p2u))

        # Collect events from all frames
        events = frame.get("events", {})

        # Spawn events
        for ev in events.get("spawn", []):
            # [x, y, hp, id, owner, utype] - check structure
            if len(ev) >= 6:
                owner = ev[4]
                utype = ev[5]
                x, y = ev[0], ev[1]
                spawn_events.append((turn, owner, utype, x, y))

        # Breach events: [x, y, dmg, unitId, owner, ?, ?]
        for ev in events.get("breach", []):
            if len(ev) >= 5:
                x, y = ev[0], ev[1]
                dmg = ev[2]
                owner = ev[4]
                all_breach_events.append((turn, x, y, owner, dmg))

print(f"=== Lines read: {lines_read} ===")
print(f"Deploy frames: {len(deploy_frames)}")
print()

# --- HP / SP / MP curves at deploy frames ---
print("=== STATE CURVES (deploy frames) ===")
print(f"{'Turn':>4}  {'P1HP':>5} {'P1SP':>5} {'P1MP':>5} {'P1ms':>7}  |  {'P2HP':>5} {'P2SP':>5} {'P2MP':>5} {'P2ms':>7}")
for turn, p1s, p2s, p1u, p2u in deploy_frames:
    p1hp = p1s[0] if len(p1s)>0 else '?'
    p1sp = p1s[1] if len(p1s)>1 else '?'
    p1mp = p1s[2] if len(p1s)>2 else '?'
    p1ms = p1s[3] if len(p1s)>3 else '?'
    p2hp = p2s[0] if len(p2s)>0 else '?'
    p2sp = p2s[1] if len(p2s)>1 else '?'
    p2mp = p2s[2] if len(p2s)>2 else '?'
    p2ms = p2s[3] if len(p2s)>3 else '?'
    print(f"{turn:>4}  {p1hp:>5} {p1sp:>5} {p1mp:>5} {p1ms:>7}  |  {p2hp:>5} {p2sp:>5} {p2mp:>5} {p2ms:>7}")

print()

# --- P2 structure layout at T0, T1, T2, T5 ---
TYPE_NAMES = {WALLS:'wall', SUPPORTS:'sup', TURRETS:'tur', SCOUTS:'scout',
              DEMOLS:'demo', INTERCEPTS:'intc', REMOVALS:'rem', UPGRADES:'upg'}

def describe_structs(p2u, label):
    print(f"  [{label}] P2 structures:")
    for tidx in [WALLS, SUPPORTS, TURRETS]:
        units = p2u[tidx] if tidx < len(p2u) else []
        if units:
            coords = [format_tile(u[0], u[1]) for u in units]
            print(f"    {TYPE_NAMES[tidx]}({len(units)}): {' '.join(coords[:30])}")
    upgs = p2u[UPGRADES] if UPGRADES < len(p2u) else []
    if upgs:
        coords = [format_tile(u[0], u[1]) for u in upgs]
        print(f"    upgraded({len(upgs)}): {' '.join(coords[:30])}")

print("=== P2 OPENING LAYOUT ===")
deploy_by_turn = {t: (p1s, p2s, p1u, p2u) for t, p1s, p2s, p1u, p2u in deploy_frames}
for t in [0, 1, 2, 3, 4, 5]:
    if t in deploy_by_turn:
        _, _, _, p2u = deploy_by_turn[t]
        describe_structs(p2u, f"T{t}")

print()

# --- P2 structure changes (new placements) between turns ---
print("=== P2 STRUCTURE CHANGES (new vs prev deploy frame) ===")
prev_p2_coords = {}
for turn, p1s, p2s, p1u, p2u in deploy_frames:
    curr = {}
    for tidx in [WALLS, SUPPORTS, TURRETS]:
        for u in (p2u[tidx] if tidx < len(p2u) else []):
            curr[(u[0], u[1])] = tidx
    new_this_turn = {k: v for k, v in curr.items() if k not in prev_p2_coords}
    removed = {k: v for k, v in prev_p2_coords.items() if k not in curr}
    # Also track upgrades
    upg_this = set((u[0], u[1]) for u in (p2u[UPGRADES] if UPGRADES < len(p2u) else []))
    prev_upg = prev_p2_coords.get('__upg__', set())
    new_upg = upg_this - prev_upg
    if new_this_turn or removed or new_upg:
        parts = []
        if new_this_turn:
            by_type = collections.defaultdict(list)
            for (x,y), tidx in new_this_turn.items():
                by_type[tidx].append(f"[{x},{y}]")
            for tidx, tiles in sorted(by_type.items()):
                parts.append(f"+{TYPE_NAMES[tidx]}:{','.join(tiles)}")
        if removed:
            by_type = collections.defaultdict(list)
            for k, tidx in removed.items():
                if k == '__upg__':
                    continue
                x, y = k
                by_type[tidx].append(f"[{x},{y}]")
            for tidx, tiles in sorted(by_type.items()):
                parts.append(f"-{TYPE_NAMES[tidx]}:{','.join(tiles)}")
        if new_upg:
            parts.append(f"+upg:{','.join(f'[{x},{y}]' for x,y in new_upg)}")
        print(f"  T{turn}: {' | '.join(parts)}")
    curr['__upg__'] = upg_this
    prev_p2_coords = curr

print()

# --- P1 Aegis structure changes ---
print("=== P1 (AEGIS) STRUCTURE CHANGES ===")
prev_p1_coords = {}
for turn, p1s, p2s, p1u, p2u in deploy_frames:
    curr = {}
    for tidx in [WALLS, SUPPORTS, TURRETS]:
        for u in (p1u[tidx] if tidx < len(p1u) else []):
            curr[(u[0], u[1])] = tidx
    new_this_turn = {k: v for k, v in curr.items() if k not in prev_p1_coords}
    removed = {k: v for k, v in prev_p1_coords.items() if k not in curr}
    upg_this = set((u[0], u[1]) for u in (p1u[UPGRADES] if UPGRADES < len(p1u) else []))
    prev_upg = prev_p1_coords.get('__upg__', set())
    new_upg = upg_this - prev_upg
    if new_this_turn or removed or new_upg:
        parts = []
        if new_this_turn:
            by_type = collections.defaultdict(list)
            for (x,y), tidx in new_this_turn.items():
                by_type[tidx].append(f"[{x},{y}]")
            for tidx, tiles in sorted(by_type.items()):
                parts.append(f"+{TYPE_NAMES[tidx]}:{','.join(tiles)}")
        if removed:
            by_type = collections.defaultdict(list)
            for k, tidx in removed.items():
                if k == '__upg__':
                    continue
                x, y = k
                by_type[tidx].append(f"[{x},{y}]")
            for tidx, tiles in sorted(by_type.items()):
                parts.append(f"-{TYPE_NAMES[tidx]}:{','.join(tiles)}")
        if new_upg:
            parts.append(f"+upg:{','.join(f'[{x},{y}]' for x,y in new_upg)}")
        print(f"  T{turn}: {' | '.join(parts)}")
    curr['__upg__'] = upg_this
    prev_p1_coords = curr

print()

# --- Spawn events: P2 attacks (owner=2 mobile units) ---
print("=== P2 ATTACK WAVES (spawn events, owner=2) ===")
MOBILE_TYPES = {3: 'scout', 4: 'demo', 5: 'intc'}
p2_waves = collections.defaultdict(lambda: collections.defaultdict(list))
for turn, owner, utype, x, y in spawn_events:
    if owner == 2 and utype in MOBILE_TYPES:
        p2_waves[turn][utype].append((x, y))
for turn in sorted(p2_waves.keys()):
    wave = p2_waves[turn]
    parts = []
    for utype, positions in sorted(wave.items()):
        # Find unique spawn tiles
        spawn_tiles = list(set(positions))
        parts.append(f"{MOBILE_TYPES[utype]}x{len(positions)} from {[format_tile(x,y) for x,y in spawn_tiles[:5]]}")
    print(f"  T{turn}: {' | '.join(parts)}")

print()

# --- P1 attacks ---
print("=== P1 (AEGIS) ATTACK WAVES (spawn events, owner=1) ===")
p1_waves = collections.defaultdict(lambda: collections.defaultdict(list))
for turn, owner, utype, x, y in spawn_events:
    if owner == 1 and utype in MOBILE_TYPES:
        p1_waves[turn][utype].append((x, y))
for turn in sorted(p1_waves.keys()):
    wave = p1_waves[turn]
    parts = []
    for utype, positions in sorted(wave.items()):
        spawn_tiles = list(set(positions))
        parts.append(f"{MOBILE_TYPES[utype]}x{len(positions)} from {[format_tile(x,y) for x,y in spawn_tiles[:5]]}")
    print(f"  T{turn}: {' | '.join(parts)}")

print()

# --- Breach events ---
print("=== BREACH EVENTS ===")
# owner=1 means p1 unit breached (hit p2 base) -> good for p1 / bad for p2
# owner=2 means p2 unit breached (hit p1 base) -> bad for p1
print("P2->P1 breaches (p2 units hitting aegis base, owner=2):")
p2_breach_by_turn = collections.defaultdict(list)
for turn, x, y, owner, dmg in all_breach_events:
    if owner == 2:
        p2_breach_by_turn[turn].append((x, y, dmg))
total_p2_breach_dmg = 0
for turn in sorted(p2_breach_by_turn.keys()):
    evs = p2_breach_by_turn[turn]
    total_dmg = sum(e[2] for e in evs)
    total_p2_breach_dmg += total_dmg
    tiles = [format_tile(e[0], e[1]) for e in evs]
    print(f"  T{turn}: {len(evs)} breaches at {tiles} dmg={total_dmg}")
print(f"  TOTAL P2 breach damage: {total_p2_breach_dmg}")

print()
print("P1->P2 breaches (aegis units hitting enemy base, owner=1):")
p1_breach_by_turn = collections.defaultdict(list)
for turn, x, y, owner, dmg in all_breach_events:
    if owner == 1:
        p1_breach_by_turn[turn].append((x, y, dmg))
total_p1_breach_dmg = 0
for turn in sorted(p1_breach_by_turn.keys()):
    evs = p1_breach_by_turn[turn]
    total_dmg = sum(e[2] for e in evs)
    total_p1_breach_dmg += total_dmg
    tiles = [format_tile(e[0], e[1]) for e in evs]
    print(f"  T{turn}: {len(evs)} breaches at {tiles} dmg={total_dmg}")
print(f"  TOTAL P1 breach damage: {total_p1_breach_dmg}")

print()

# --- Timing analysis ---
print("=== MAX COMPUTE TIME (deploy frames) ===")
max_p1_ms = 0
max_p1_turn = -1
max_p2_ms = 0
max_p2_turn = -1
for turn, p1s, p2s, p1u, p2u in deploy_frames:
    p1ms = p1s[3] if len(p1s)>3 else 0
    p2ms = p2s[3] if len(p2s)>3 else 0
    if isinstance(p1ms, (int, float)) and p1ms > max_p1_ms:
        max_p1_ms = p1ms
        max_p1_turn = turn
    if isinstance(p2ms, (int, float)) and p2ms > max_p2_ms:
        max_p2_ms = p2ms
        max_p2_turn = turn
print(f"  P1 (aegis) max ms: {max_p1_ms} at T{max_p1_turn}")
print(f"  P2 max ms: {max_p2_ms} at T{max_p2_turn}")

print()

# --- Final state ---
if deploy_frames:
    last_turn, p1s, p2s, p1u, p2u = deploy_frames[-1]
    print(f"=== FINAL STATE (T{last_turn}) ===")
    print(f"  P1 HP={p1s[0] if p1s else '?'} SP={p1s[1] if len(p1s)>1 else '?'} MP={p1s[2] if len(p1s)>2 else '?'}")
    print(f"  P2 HP={p2s[0] if p2s else '?'} SP={p2s[1] if len(p2s)>1 else '?'} MP={p2s[2] if len(p2s)>2 else '?'}")

print()
print("=== DONE ===")
