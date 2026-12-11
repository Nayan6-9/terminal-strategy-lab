"""Extract a real mew crunch scenario from a p4-mew replay for the geometry lab."""
import json, glob, sys

path = glob.glob("results/p4-mew/m0000_cfr2_flood_vs_dwei_mew1/replays/*.replay")[0]
lines = [l for l in open(path) if l.strip()]
frames = []
for l in lines:
    try:
        d = json.loads(l)
    except Exception:
        continue
    if 'p1Units' in d:
        frames.append(d)

TARGET = int(sys.argv[1]) if len(sys.argv) > 1 else 18

# turn-start frame (turnInfo[0]==0) at TARGET: structures snapshot
ts = None
for f in frames:
    ti = f.get('turnInfo', [])
    if len(ti) >= 2 and ti[0] == 0 and ti[1] == TARGET:
        ts = f
        break
assert ts, f"no turn-start frame at t={TARGET}"

# mew = p2. structures: [walls, supports, turrets, scouts, demos, int, removes, upgrades]
p2 = ts['p2Units']
upg = {(int(x), int(y)) for x, y, *_ in p2[7]}
mew_structs = []  # (x,y,type_shorthand,upgraded,hp)
for arr, sh in ((p2[0], 'FF'), (p2[1], 'EF'), (p2[2], 'DF')):
    for e in arr:
        x, y, hp = int(e[0]), int(e[1]), float(e[2])
        mew_structs.append([x, y, sh, (x, y) in upg, hp])

# our structs at TARGET (for reference / baseline layout)
p1 = ts['p1Units']
upg1 = {(int(x), int(y)) for x, y, *_ in p1[7]}
our_structs = []
for arr, sh in ((p1[0], 'FF'), (p1[1], 'EF'), (p1[2], 'DF')):
    for e in arr:
        x, y, hp = int(e[0]), int(e[1]), float(e[2])
        our_structs.append([x, y, sh, (x, y) in upg1, hp])

# crunch wave spawn tiles: first action frame at TARGET with p2 scouts -> their positions
wave = None
for f in frames:
    ti = f.get('turnInfo', [])
    if len(ti) >= 2 and ti[1] == TARGET and ti[0] != 0:
        sc = f['p2Units'][3]
        if sc:
            wave = [(int(e[0]), int(e[1]), float(e[2])) for e in sc]
            break

# hp / resources: turnInfo stats or p*Stats
# health for p1/p2 usually in frame['p1Stats']/[0] etc. Fallback: read from turnInfo.
def health(f, key):
    st = f.get(key)
    if isinstance(st, list) and st:
        return float(st[0])
    return None

our_hp = health(ts, 'p1Stats')
mew_hp = health(ts, 'p2Stats')

out = {
    "turn": TARGET,
    "mew_structs": mew_structs,
    "our_structs": our_structs,
    "wave_spawns": wave,
    "our_hp": our_hp, "mew_hp": mew_hp,
}
json.dump(out, open("/tmp/claude-1173801193/-csl-users-2028tdeng-Documents-TerminalAlgo2026/b69c6130-2033-462a-a0f1-bebecf7b8a5f/scratchpad/crunch_%d.json" % TARGET, "w"))
print("turn", TARGET, "mew_structs", len(mew_structs),
      "our_structs", len(our_structs),
      "wave", (len(wave) if wave else None),
      "our_hp", our_hp, "mew_hp", mew_hp)
if wave:
    xs = sorted(set((x, y) for x, y, _ in wave))
    print("wave spawn tiles:", xs[:12])
