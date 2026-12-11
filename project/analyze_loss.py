import json, sys
from collections import defaultdict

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

print("total frames:", len(frames))

# turnInfo = [phase, turn, ...]
# p1Stats/p2Stats = [health, SP, MP, ...]
# Determine final frame
last = frames[-1]
first = frames[0]
p1_final = last["p1Stats"]
p2_final = last["p2Stats"]
print("p1 final stats:", p1_final)
print("p2 final stats:", p2_final)
print("first turnInfo:", first["turnInfo"])
print("last turnInfo:", last["turnInfo"])

p1_hp = p1_final[0]
p2_hp = p2_final[0]
print("p1 final HP:", p1_hp, " p2 final HP:", p2_hp)

# Loser = whoever has lower HP (or hp<=0). Our bot lost.
if p1_hp < p2_hp:
    our_player = 1
elif p2_hp < p1_hp:
    our_player = 2
else:
    our_player = None
print("Our player (loser):", our_player)
