#!/usr/bin/env python3
"""Final analysis: check action frames (st=1) for mobile spawns and all event types.
   Also check the endgame frame (st=2) for winner info.
   Spawn format: [[x,y], unitTypeInt, id, owner]
   unit types: 0=wall, 1=support, 2=turret, 3=scout, 4=demolisher, 5=interceptor
   Unit type 7 = upgrade event (not a new unit type - it's the upgrade action)
"""
import json

REPLAY = "/Users/your-user/Downloads/replays/aegis_1/w/6-3-2026-13-32-9.replay"

# Unit type name map
UTYPE = {0:'wall', 1:'support', 2:'turret', 3:'scout', 4:'demolisher', 5:'interceptor', 6:'removal', 7:'upgrade'}

def parse_spawn(s):
    """Parse spawn event: [[x,y], unitType, id, owner]"""
    if not isinstance(s, list) or len(s) < 4:
        return None
    pos = s[0]
    utype = s[1]
    uid = s[2]
    owner = s[3]
    if isinstance(pos, list) and len(pos) >= 2:
        x, y = pos[0], pos[1]
    else:
        return None
    return {'x': x, 'y': y, 'utype': utype, 'uname': UTYPE.get(utype, f'?{utype}'), 'id': uid, 'owner': owner}

# Collect all spawn events grouped by turn
spawns_by_turn = {}  # turn -> list of parsed spawns
all_event_types = set()
breach_events = []
endgame_frame = None
action_frame_events = {}  # sample of st=1 events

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

        if st == 2:
            endgame_frame = frame
            continue

        events = frame.get('events', {})
        if not events:
            continue

        all_event_types.update(events.keys())

        # Collect spawns
        for s in events.get('spawn', []):
            parsed = parse_spawn(s)
            if parsed:
                if turn not in spawns_by_turn:
                    spawns_by_turn[turn] = []
                spawns_by_turn[turn].append(parsed)

        # Collect breaches
        for b in events.get('breach', []):
            breach_events.append({'turn': turn, 'st': st, 'raw': b})

        # Sample action frame events
        if st == 1 and turn not in action_frame_events:
            action_frame_events[turn] = {k: v[:2] for k, v in events.items() if v}

print(f"All event types seen: {sorted(all_event_types)}")
print(f"\nBreaches: {len(breach_events)}")
for b in breach_events:
    print(f"  {b}")

print(f"\nEndgame frame:")
if endgame_frame:
    ef = endgame_frame.copy()
    # Truncate large lists
    for key in ['p1Units', 'p2Units']:
        if key in ef:
            ef[key] = "..."
    print(json.dumps(ef, indent=2)[:2000])

print(f"\n=== ALL SPAWN EVENTS BY TURN ===")
print(f"Turns with spawns: {sorted(spawns_by_turn.keys())}")
for turn in sorted(spawns_by_turn.keys()):
    by_type = {}
    for s in spawns_by_turn[turn]:
        key = (s['owner'], s['uname'])
        if key not in by_type:
            by_type[key] = []
        by_type[key].append((s['x'], s['y']))
    print(f"  T{turn}: ", end="")
    for (owner, uname), coords in sorted(by_type.items()):
        print(f"p{owner} {uname}x{len(coords)} @ {coords[:5]}", end="; ")
    print()

print(f"\n=== SAMPLE ACTION FRAME EVENTS ===")
for t in sorted(action_frame_events.keys())[:5]:
    print(f"  T{t} st=1 events: {list(action_frame_events[t].keys())}")
    for etype, samples in action_frame_events[t].items():
        print(f"    {etype}: {samples}")

print("\nDone.")
