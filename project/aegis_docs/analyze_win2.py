#!/usr/bin/env python3
"""Deeper analysis: check event structures, stateTypes, and p1 units."""
import json

REPLAY = "/Users/your-user/Downloads/replays/aegis_1/w/6-3-2026-13-32-9.replay"

# Sample first few frames to understand structure
frames_by_type = {}
state_type_counts = {}
sample_events = {}
first_spawn_raw = None
first_breach_raw = None

line_count = 0
with open(REPLAY, 'r') as f:
    for line in f:
        line = line.strip()
        if not line:
            continue
        line_count += 1
        try:
            frame = json.loads(line)
        except:
            continue

        turn_info = frame.get('turnInfo')
        if not turn_info:
            # Check if it's config line
            if line_count == 1:
                print("CONFIG LINE keys:", list(frame.keys())[:20])
            continue

        st = turn_info[0]
        turn = turn_info[1]
        state_type_counts[st] = state_type_counts.get(st, 0) + 1

        events = frame.get('events', {})
        if events:
            for etype, elist in events.items():
                if elist and etype not in sample_events:
                    sample_events[etype] = {'turn': turn, 'st': st, 'sample': elist[:3]}

            if 'spawn' in events and events['spawn'] and first_spawn_raw is None:
                first_spawn_raw = {'turn': turn, 'st': st, 'data': events['spawn'][:5]}
            if 'breach' in events and events['breach'] and first_breach_raw is None:
                first_breach_raw = {'turn': turn, 'st': st, 'data': events['breach'][:5]}

        # Sample p1Units at T0, T1
        if st == 0 and turn <= 2:
            p1u = frame.get('p1Units', [])
            print(f"\n--- T{turn} st=0 p1Units ---")
            for i, utype in enumerate(p1u):
                if utype:
                    print(f"  idx={i}: {utype[:5]}")
            p2u = frame.get('p2Units', [])
            print(f"--- T{turn} st=0 p2Units ---")
            for i, utype in enumerate(p2u):
                if utype:
                    print(f"  idx={i}: {utype[:5]}")

print(f"\nTotal lines: {line_count}")
print(f"State type counts: {state_type_counts}")
print(f"\nSample events by type:")
for etype, info in sorted(sample_events.items()):
    print(f"  {etype} (T{info['turn']} st={info['st']}): {info['sample']}")

print(f"\nFirst spawn raw: {first_spawn_raw}")
print(f"First breach raw: {first_breach_raw}")

# Now scan ALL frames counting breach/spawn events properly
print("\n\n=== FULL SCAN: all stateTypes for spawn/breach ===")
breach_total = []
spawn_by_turn = {}
all_turns_with_events = set()

with open(REPLAY, 'r') as f:
    for line in f:
        line = line.strip()
        if not line:
            continue
        try:
            frame = json.loads(line)
        except:
            continue
        turn_info = frame.get('turnInfo')
        if not turn_info:
            continue
        st = turn_info[0]
        turn = turn_info[1]
        events = frame.get('events', {})
        if not events:
            continue
        all_turns_with_events.add(turn)
        for etype in events:
            if events[etype]:
                pass  # just note they exist

        breaches = events.get('breach', [])
        for b in breaches:
            breach_total.append({'turn': turn, 'st': st, 'data': b})

        spawns = events.get('spawn', [])
        for s in spawns:
            if turn not in spawn_by_turn:
                spawn_by_turn[turn] = []
            spawn_by_turn[turn].append({'st': st, 'data': s})

print(f"Turns with any events: {sorted(all_turns_with_events)[:30]}")
print(f"Total breach events: {len(breach_total)}")
for b in breach_total[:20]:
    print(f"  T{b['turn']} st={b['st']}: {b['data']}")

print(f"\nSpawn events found in {len(spawn_by_turn)} turns")
for t in sorted(spawn_by_turn.keys())[:10]:
    print(f"  T{t}: {spawn_by_turn[t][:3]}")

# Check if p1Units ever has scouts/demolishers/interceptors
print("\n\n=== P1 MOBILE UNITS CHECK ===")
p1_mobiles_seen = []
with open(REPLAY, 'r') as f:
    for line in f:
        line = line.strip()
        if not line:
            continue
        try:
            frame = json.loads(line)
        except:
            continue
        turn_info = frame.get('turnInfo')
        if not turn_info:
            continue
        st = turn_info[0]
        turn = turn_info[1]
        p1u = frame.get('p1Units', [])
        # indices 3=scouts, 4=demolishers, 5=interceptors
        for midx in [3, 4, 5]:
            if midx < len(p1u) and p1u[midx]:
                p1_mobiles_seen.append({'turn': turn, 'st': st, 'idx': midx, 'units': p1u[midx][:3], 'count': len(p1u[midx])})

if p1_mobiles_seen:
    print("P1 mobile units found:")
    for m in p1_mobiles_seen[:20]:
        print(f"  T{m['turn']} st={m['st']} idx={m['idx']} count={m['count']}: {m['units']}")
else:
    print("No p1 mobile units found in any frame.")

# Check p2 mobile units
print("\n=== P2 MOBILE UNITS CHECK ===")
p2_mobiles_seen = []
with open(REPLAY, 'r') as f:
    for line in f:
        line = line.strip()
        if not line:
            continue
        try:
            frame = json.loads(line)
        except:
            continue
        turn_info = frame.get('turnInfo')
        if not turn_info:
            continue
        st = turn_info[0]
        turn = turn_info[1]
        p2u = frame.get('p2Units', [])
        for midx in [3, 4, 5]:
            if midx < len(p2u) and p2u[midx]:
                p2_mobiles_seen.append({'turn': turn, 'st': st, 'idx': midx, 'units': p2u[midx][:3], 'count': len(p2u[midx])})

if p2_mobiles_seen:
    print("P2 mobile units found:")
    for m in p2_mobiles_seen[:20]:
        print(f"  T{m['turn']} st={m['st']} idx={m['idx']} count={m['count']}: {m['units']}")
else:
    print("No p2 mobile units found in any frame.")

print("\nDone.")
