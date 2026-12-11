import json
from collections import defaultdict, Counter

path = "/Users/your-user/Downloads/6-2-2026-17-19-57.replay"

frames = []
with open(path) as f:
    for line in f:
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except Exception:
            continue
        if "turnInfo" in obj:
            frames.append(obj)

OUR = 2   # P2 = us, the loser
OPP = 1   # P1 = opponent (winner)

UNIT = {0:"wall",1:"support",2:"turret",3:"scout",4:"demo",5:"interceptor"}

def unmirror(x, y):
    # our plan coords: if we're P2, spawn coords are given in the raw board;
    # to get plan tiles (our side reference) mirror 180: (27-x,27-y)
    return (27 - x, 27 - y)

# ---- HP timeline per turn ----
# turnInfo=[phase,turn,...]; phase 0 = deploy start of turn.
hp_timeline = []
seen_turns = {}
for fr in frames:
    phase, turn = fr["turnInfo"][0], fr["turnInfo"][1]
    our_hp = fr["p2Stats"][0]
    opp_hp = fr["p1Stats"][0]
    our_mp = fr["p2Stats"][2]
    opp_mp = fr["p1Stats"][2]
    # record last frame we see for each (turn) to get end-of-turn state
    seen_turns[turn] = (our_hp, opp_hp, our_mp, opp_mp, phase)

for t in sorted(seen_turns):
    our_hp, opp_hp, our_mp, opp_mp, phase = seen_turns[t]
    hp_timeline.append((t, our_hp, opp_hp))

print("=== HP TIMELINE (turn, our_hp, opp_hp) ===")
for t, oh, ph in hp_timeline:
    print(f"  turn {t:2d}: us={oh:6.1f}  opp={ph:6.1f}")

# ---- BREACH events: opponent scoring on us ----
# breach=[[x,y],dmg,unitType,id,player]; player = owner of breaching mobile
# opp breach (player==OPP==1) = damage to us
opp_breaches = []   # tiles opponent scored on us (raw + unmirrored)
our_breaches = []   # tiles we scored on them
for fr in frames:
    turn = fr["turnInfo"][1]
    ev = fr.get("events", {})
    for b in ev.get("breach", []):
        coords, dmg, utype, uid, player = b[0], b[1], b[2], b[3], b[4]
        if player == OPP:
            opp_breaches.append((turn, tuple(coords), dmg, utype))
        elif player == OUR:
            our_breaches.append((turn, tuple(coords), dmg, utype))

# Deduplicate breach events (frames repeat within a turn/action phase)
# breach events fire per-frame while unit sits on edge? Usually one breach per scoring.
# Use set of (turn, coords, utype, id) to be safe -> but id not stored above; re-extract with id
opp_breach_unique = set()
our_breach_unique = set()
opp_breach_list = []
our_breach_list = []
for fr in frames:
    turn = fr["turnInfo"][1]
    ev = fr.get("events", {})
    for b in ev.get("breach", []):
        coords, dmg, utype, uid, player = b[0], b[1], b[2], b[3], b[4]
        key = (uid, tuple(coords), player)
        if player == OPP:
            if key not in opp_breach_unique:
                opp_breach_unique.add(key)
                opp_breach_list.append((turn, tuple(coords), dmg, utype, uid))
        elif player == OUR:
            if key not in our_breach_unique:
                our_breach_unique.add(key)
                our_breach_list.append((turn, tuple(coords), dmg, utype, uid))

print("\n=== OPPONENT BREACHES ON US (they scored) ===")
print("count (unique by unit-id+tile):", len(opp_breach_list))
tile_counter = Counter()
tile_unit = defaultdict(Counter)
for turn, coords, dmg, utype, uid in opp_breach_list:
    um = unmirror(*coords)
    tile_counter[um] += 1
    tile_unit[um][UNIT.get(utype, utype)] += 1
    print(f"  turn {turn:2d}: raw{coords} -> plan{um}  dmg={dmg} unit={UNIT.get(utype,utype)} id={uid}")

print("\n  BREACH TILE SUMMARY (un-mirrored plan tiles, count, units):")
for tile, cnt in tile_counter.most_common():
    print(f"    plan {tile}: {cnt}x  units={dict(tile_unit[tile])}")

print("\n=== WE SCORED ON THEM (our breaches) ===")
print("count:", len(our_breach_list))
we_scored_total = len(our_breach_list)
for turn, coords, dmg, utype, uid in our_breach_list[:30]:
    print(f"  turn {turn:2d}: raw{coords} dmg={dmg} unit={UNIT.get(utype,utype)}")

# ---- Opponent mobile spawns: totals + wave schedule ----
# spawn=[[x,y],unitType,id,player]
# mobile = 3 scout,4 demo,5 interceptor
opp_mobile_by_turn = defaultdict(Counter)
opp_struct_by_turn = defaultdict(Counter)
our_mobile_by_turn = defaultdict(Counter)
for fr in frames:
    turn = fr["turnInfo"][1]
    ev = fr.get("events", {})
    for s in ev.get("spawn", []):
        coords, utype, uid, player = s[0], s[1], s[2], s[3]
        if player == OPP:
            if utype in (3,4,5):
                opp_mobile_by_turn[turn][UNIT[utype]] += 1
            elif utype in (0,1,2):
                opp_struct_by_turn[turn][UNIT[utype]] += 1
            # utype 6/7 = upgrade/remove markers, skip
        elif player == OUR:
            if utype in (3,4,5):
                our_mobile_by_turn[turn][UNIT[utype]] += 1

print("\n=== OPPONENT MOBILE WAVE SCHEDULE (per turn) ===")
opp_mobile_total = Counter()
for t in sorted(opp_mobile_by_turn):
    c = opp_mobile_by_turn[t]
    for k,v in c.items():
        opp_mobile_total[k]+=v
    total = sum(c.values())
    print(f"  turn {t:2d}: total={total:3d}  {dict(c)}")
print("  OPP MOBILE TOTALS:", dict(opp_mobile_total))

# biggest single wave
biggest = 0
biggest_turn = None
for t in opp_mobile_by_turn:
    tot = sum(opp_mobile_by_turn[t].values())
    if tot > biggest:
        biggest = tot
        biggest_turn = t
print(f"  BIGGEST WAVE: turn {biggest_turn} with {biggest} mobile units")

# ---- Opp structure count (cumulative placed, and final on-board estimate) ----
opp_struct_total = Counter()
for t in opp_struct_by_turn:
    for k,v in opp_struct_by_turn[t].items():
        opp_struct_total[k]+=v
print("\n=== OPPONENT STRUCTURES PLACED (cumulative spawns) ===")
print("  ", dict(opp_struct_total), " total:", sum(opp_struct_total.values()))

# ---- Final board struct count for opponent from last frame p1Units ----
last = frames[-1]
def count_units_frame(fr, player_key):
    # p1Units / p2Units arrays: [walls, supports, turrets, scouts?, ...] structure varies
    key = "p1Units" if player_key==1 else "p2Units"
    u = fr.get(key)
    return u

print("\n=== last frame unit arrays present? ===")
print("keys:", [k for k in last.keys()])

# Summary numbers
print("\n=== SUMMARY ===")
print("Final HP us:", frames[-1]["p2Stats"][0])
print("We scored on them total:", we_scored_total, "(0 = seamless)")
print("Opp mobile totals:", dict(opp_mobile_total))
print("Biggest enemy wave:", biggest, "at turn", biggest_turn)
print("Opp structs placed cumulative:", sum(opp_struct_total.values()))
