import json
from collections import Counter, defaultdict

path = "/Users/your-user/Downloads/6-2-2026-15-51-9.replay"

frames = []
with open(path) as f:
    for line in f:
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        frames.append(obj)

# Separate config frame(s) from turn frames
turn_frames = [fr for fr in frames if "turnInfo" in fr and "p1Stats" in fr]

# Final health from last frame that has stats
last = turn_frames[-1]
p1_final = last["p1Stats"][0]
p2_final = last["p2Stats"][0]

# Determine turns: max turn number in deploy frames
max_turn = 0
for fr in turn_frames:
    ti = fr["turnInfo"]
    max_turn = max(max_turn, ti[1])

# HP timeline: track p1 and p2 health at each frame
p1_hp_series = []
p2_hp_series = []
for fr in turn_frames:
    p1_hp_series.append(fr["p1Stats"][0])
    p2_hp_series.append(fr["p2Stats"][0])

p1_min = min(p1_hp_series)
p2_min = min(p2_hp_series)
p1_start = p1_hp_series[0]
p2_start = p2_hp_series[0]

# Determine winner (US) = final health > 0 and higher
print("=== HEALTH ===")
print(f"P1 final HP: {p1_final}, P2 final HP: {p2_final}")
print(f"P1 start HP: {p1_start}, P2 start HP: {p2_start}")
print(f"P1 min HP: {p1_min}, P2 min HP: {p2_min}")
print(f"Total turns (max turn number): {max_turn}")

# Winner
if p1_final > p2_final:
    us = 1
    them = 2
else:
    us = 2
    them = 1
print(f"US = P{us}, THEM = P{them}")

# ---- Aggregate spawns across all frames ----
# We must avoid double counting: each spawn event has a unique id.
# Collect unique spawn ids.
seen_spawn_ids = set()
# structures: unitType 0,1,2 ; mobile: 3,4,5
struct_types = {0, 1, 2}
mobile_types = {3, 4, 5}

# per player
mobile_count = defaultdict(Counter)   # player -> Counter(unitType)
struct_count = defaultdict(Counter)   # player -> Counter(unitType)
struct_ids_by_player = defaultdict(set)
mobile_ids_by_player = defaultdict(set)

for fr in turn_frames:
    ev = fr.get("events", {})
    for sp in ev.get("spawn", []):
        # [[x,y], unitType, id, player]
        pos, utype, uid, player = sp[0], sp[1], sp[2], sp[3]
        key = (uid, utype)
        if key in seen_spawn_ids:
            continue
        seen_spawn_ids.add(key)
        if utype in mobile_types:
            mobile_count[player][utype] += 1
            mobile_ids_by_player[player].add(uid)
        elif utype in struct_types:
            struct_count[player][utype] += 1
            struct_ids_by_player[player].add(uid)

type_name = {0: "wall", 1: "support", 2: "turret", 3: "scout", 4: "demo", 5: "interceptor"}

print("\n=== SPAWNS (unique by id) ===")
for player in (1, 2):
    print(f"\nPlayer {player}:")
    print("  Mobile:", {type_name[t]: c for t, c in sorted(mobile_count[player].items())})
    print("  Structures:", {type_name[t]: c for t, c in sorted(struct_count[player].items())})
    print("  Total structures placed:", sum(struct_count[player].values()))
    print("  Total mobile placed:", sum(mobile_count[player].values()))

# ---- Breaches ----
# breach: [[x,y], dmg, unitType, id, player]  player = OWNER of breaching mobile unit
# A P2-owned breach = damage to P1, and vice-versa
# Count unique breaches by id maybe? Breach events might repeat across frames. Use (id, x, y) uniqueness.
seen_breach = set()
breach_by_owner_tiles = defaultdict(Counter)  # owner -> Counter(tile)
breach_by_owner_count = defaultdict(int)

for fr in turn_frames:
    ev = fr.get("events", {})
    for br in ev.get("breach", []):
        pos, dmg, utype, uid, player = br[0], br[1], br[2], br[3], br[4]
        tile = (pos[0], pos[1])
        key = (uid, tile)
        if key in seen_breach:
            continue
        seen_breach.add(key)
        breach_by_owner_tiles[player][tile] += 1
        breach_by_owner_count[player] += 1

print("\n=== BREACHES (unique by id+tile) ===")
for owner in (1, 2):
    victim = 2 if owner == 1 else 1
    print(f"\nOwner P{owner} breaching (damages P{victim}): total={breach_by_owner_count[owner]}")
    for tile, cnt in sorted(breach_by_owner_tiles[owner].items()):
        print(f"   tile {list(tile)}: {cnt}")

# Map to us/them
we_breach_owner = us
they_breach_owner = them
print("\n=== SUMMARY (US vs THEM) ===")
print(f"US = P{us}")
print(f"WE breached THEM: count={breach_by_owner_count[we_breach_owner]}")
we_tiles = sorted(breach_by_owner_tiles[we_breach_owner].items())
print("  tiles:", [(list(t), c) for t, c in we_tiles])
print(f"THEY breached US: count={breach_by_owner_count[they_breach_owner]}")
they_tiles = sorted(breach_by_owner_tiles[they_breach_owner].items())
print("  tiles:", [(list(t), c) for t, c in they_tiles])

# Near-miss edge check for their breaches on us
edge_tiles = {(0,13),(27,13),(13,0),(14,0)}
near_miss = any(t in edge_tiles for t in breach_by_owner_tiles[they_breach_owner])
print(f"Near-miss edge (their breach on our edge corners/central tip): {near_miss}")

# HP min for us
our_hp_series = p1_hp_series if us == 1 else p2_hp_series
our_min = min(our_hp_series)
our_start = our_hp_series[0]
print(f"\nOUR HP start: {our_start}, OUR HP min: {our_min}, OUR final: {p1_final if us==1 else p2_final}")
print(f"Did we dip? {'YES by ' + str(our_start - our_min) if our_min < our_start else 'NO'}")

# structure/mobile totals for opponent
opp = them
print(f"\n=== OPPONENT (P{opp}) profile ===")
opp_mobile = mobile_count[opp]
print(f"scout={opp_mobile.get(3,0)} demo={opp_mobile.get(4,0)} intc={opp_mobile.get(5,0)}")
print(f"struct total={sum(struct_count[opp].values())}  (wall={struct_count[opp].get(0,0)} support={struct_count[opp].get(1,0)} turret={struct_count[opp].get(2,0)})")
