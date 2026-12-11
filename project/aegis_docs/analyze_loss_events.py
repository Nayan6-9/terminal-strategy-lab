#!/usr/bin/env python3
"""
Probe event structures and find where HP drops come from.
Also check spawn events more carefully.
"""
import json, collections

REPLAY = "/Users/your-user/Downloads/replays/aegis_1/l/6-3-2026-13-31-13.replay"

WALLS=0; SUPPORTS=1; TURRETS=2; SCOUTS=3; DEMOLISHERS=4; INTERCEPTORS=5; REMOVALS=6; UPGRADES=7

# Sample first 5 action frames in each turn, print event keys and sample breach/spawn entries
seen_event_keys = set()
breach_samples = []
spawn_samples = []
selfdes_samples = []
damage_samples = []

# Track HP per turn (from ALL frames, not just deploy)
# Also look for HP changes in action frames
hp_by_frame = {}

turn_action_frames = collections.defaultdict(list)

with open(REPLAY) as f:
    for lineno, raw in enumerate(f):
        raw = raw.strip()
        if not raw:
            continue
        try:
            frame = json.loads(raw)
        except:
            continue
        if lineno == 0:
            continue

        ti = frame.get('turnInfo')
        if ti is None:
            continue
        state_type, turn, frame_idx = ti[0], ti[1], ti[2]

        p1s = frame.get('p1Stats', [])
        p2s = frame.get('p2Stats', [])
        hp1 = p1s[0] if len(p1s) > 0 else None
        hp2 = p2s[0] if len(p2s) > 0 else None

        events = frame.get('events', {})
        for k in events:
            seen_event_keys.add(k)

        breach = events.get('breach', [])
        for b in breach[:3]:
            breach_samples.append({'turn': turn, 'frame': frame_idx, 'data': b, 'hp1': hp1, 'hp2': hp2})

        spawn = events.get('spawn', [])
        for s in spawn[:3]:
            spawn_samples.append({'turn': turn, 'frame': frame_idx, 'data': s})

        sd = events.get('selfDestruct', [])
        for s in sd[:2]:
            selfdes_samples.append({'turn': turn, 'frame': frame_idx, 'data': s, 'hp1': hp1, 'hp2': hp2})

        damage = events.get('damage', [])
        for d in damage[:2]:
            damage_samples.append({'turn': turn, 'frame': frame_idx, 'data': d})

        if state_type == 1 and turn <= 2:
            turn_action_frames[turn].append({
                'frame': frame_idx,
                'hp1': hp1, 'hp2': hp2,
                'breach_count': len(breach),
                'spawn_count': len(spawn),
                'sd_count': len(sd),
                'events_keys': list(events.keys())
            })

print("=== EVENT KEYS SEEN ===")
print(seen_event_keys)

print("\n=== BREACH SAMPLES ===")
for s in breach_samples[:15]:
    print(s)

print("\n=== SPAWN SAMPLES ===")
for s in spawn_samples[:15]:
    print(s)

print("\n=== SELF-DESTRUCT SAMPLES ===")
for s in selfdes_samples[:15]:
    print(s)

print("\n=== DAMAGE SAMPLES ===")
for s in damage_samples[:10]:
    print(s)

print("\n=== TURN 0-2 ACTION FRAMES HP TRACE ===")
for turn in sorted(turn_action_frames.keys()):
    frames = turn_action_frames[turn]
    print(f"\n  Turn {turn}:")
    for f in frames[:20]:
        print(f"    {f}")

print("\nDONE")
