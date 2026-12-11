import json, sys
from collections import Counter

path = "/Users/your-user/Downloads/6-2-2026-17-38-34.replay"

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
        if isinstance(obj, dict) and "turnInfo" in obj:
            frames.append(obj)

# turnInfo = [phase, turn, ...]; phase 0 = deploy frame
deploy_frames = [fr for fr in frames if fr["turnInfo"][0] == 0]

# Sort deploy frames by turn number
deploy_frames.sort(key=lambda fr: fr["turnInfo"][1])

# p1Stats/p2Stats = [health, SP, MP, ...]
def stat(fr, p, idx):
    return fr[p][idx]

# Determine final health from LAST frame overall
last = frames[-1]
p1_final_h = last["p1Stats"][0]
p2_final_h = last["p2Stats"][0]

# Our side = loser (health lower / <=0)
if p1_final_h <= p2_final_h:
    us, them = "p1", "p2"
else:
    us, them = "p2", "p1"
us_stats = us + "Stats"
them_stats = them + "Stats"

# player index for events: p1 -> player 1, p2 -> player 2
us_player = 1 if us == "p1" else 2
them_player = 1 if them == "p2" else 2  # opponent
them_player = 2 if us_player == 1 else 1

num_turns = len(deploy_frames)

# SP / MP timelines at each deploy frame
our_sp = [round(fr[us_stats][1], 1) for fr in deploy_frames]
opp_sp = [round(fr[them_stats][1], 1) for fr in deploy_frames]
our_mp = [round(fr[us_stats][2], 1) for fr in deploy_frames]
opp_mp = [round(fr[them_stats][2], 1) for fr in deploy_frames]
our_h  = [round(fr[us_stats][0], 1) for fr in deploy_frames]
opp_h  = [round(fr[them_stats][0], 1) for fr in deploy_frames]

our_max_sp = max(our_sp) if our_sp else 0
opp_max_sp = max(opp_sp) if opp_sp else 0

last10 = min(10, num_turns)
our_sp_last10 = our_sp[-last10:]
opp_sp_last10 = opp_sp[-last10:]
our_mp_last10 = our_mp[-last10:]
opp_mp_last10 = opp_mp[-last10:]

# HP drops: turn -> hp loss
hp_drops = []
prev = our_h[0] if our_h else 30
for i, fr in enumerate(deploy_frames):
    h = our_h[i]
    if h < prev - 1e-9:
        hp_drops.append((fr["turnInfo"][1], round(prev - h, 1)))
    prev = h

# Structures built over whole game: count spawns of walls/turrets/supports per player
# unitType 0 wall, 1 support, 2 turret
our_turrets = our_walls = our_supports = 0
opp_turrets = opp_walls = opp_supports = 0
# breach tiles opponent scored on us: breach player = owner of breaching mobile == opponent
breach_tiles = Counter()

for fr in frames:
    ev = fr.get("events", {})
    for sp in ev.get("spawn", []):
        # [[x,y], unitType, id, player]
        coord, utype, uid, player = sp[0], sp[1], sp[2], sp[3]
        if player == us_player:
            if utype == 0: our_walls += 1
            elif utype == 1: our_supports += 1
            elif utype == 2: our_turrets += 1
        elif player == them_player:
            if utype == 0: opp_walls += 1
            elif utype == 1: opp_supports += 1
            elif utype == 2: opp_turrets += 1
    for br in ev.get("breach", []):
        # [[x,y], dmg, unitType, id, player] player = owner of breaching mobile
        coord, dmg, utype, uid, player = br[0], br[1], br[2], br[3], br[4]
        if player == them_player:
            breach_tiles[tuple(coord)] += 1

# SP hoard confirmed: held >=30 SP unspent while being breached
# Check if in any turn where we lost HP, our SP >= 30
breach_turns = set(t for t, _ in hp_drops)
hoard_confirmed = False
for i, fr in enumerate(deploy_frames):
    t = fr["turnInfo"][1]
    if our_sp[i] >= 30:
        hoard_confirmed = True
        break

print("=== SIDE ===")
print("p1 final health:", p1_final_h, "p2 final health:", p2_final_h)
print("OUR side:", us, "(player", us_player, ")  THEM:", them, "(player", them_player, ")")
print("num deploy turns:", num_turns)
print()
print("=== HEALTH ===")
print("final us:", our_h[-1] if our_h else None, "final them:", opp_h[-1] if opp_h else None)
print("last frame us:", last[us_stats][0], "them:", last[them_stats][0])
print()
print("=== SP ===")
print("OUR max SP:", our_max_sp)
print("OUR SP last10:", our_sp_last10)
print("OPP max SP:", opp_max_sp)
print("OPP SP last10:", opp_sp_last10)
print("full our SP:", our_sp)
print("full opp SP:", opp_sp)
print()
print("=== MP ===")
print("OUR MP last10:", our_mp_last10)
print("OPP MP last10:", opp_mp_last10)
print("full our MP:", our_mp)
print()
print("=== STRUCTURES (whole game spawns) ===")
print("OUR  turrets:", our_turrets, "walls:", our_walls, "supports:", our_supports)
print("OPP  turrets:", opp_turrets, "walls:", opp_walls, "supports:", opp_supports)
print()
print("=== BREACHES (opp scored on us) ===")
for tile, c in sorted(breach_tiles.items(), key=lambda kv: -kv[1]):
    print(f"  {tile}: {c}")
print("total breaches:", sum(breach_tiles.values()))
print()
print("=== HP DROPS (turn: loss) ===")
for t, loss in hp_drops:
    print(f"  turn {t}: -{loss}")
print()
print("=== HP TIMELINE ===")
for i, fr in enumerate(deploy_frames):
    print(f"  turn {fr['turnInfo'][1]}: us={our_h[i]} them={opp_h[i]}")
print()
print("hoard_confirmed (>=30 SP any turn):", hoard_confirmed)

# also check hoard specifically during breach turns
hoard_during_breach = False
for i, fr in enumerate(deploy_frames):
    t = fr["turnInfo"][1]
    if t in breach_turns and our_sp[i] >= 30:
        hoard_during_breach = True
print("hoard_during_breach (>=30 SP on a turn we got breached):", hoard_during_breach)
print("last turn number:", deploy_frames[-1]["turnInfo"][1] if deploy_frames else None)
