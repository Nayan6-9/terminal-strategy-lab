"""Extract BOTH sides' structures at a turn-start frame from any replay.

Generalizes extract_crunch.py: works for either seat, mirrors coordinates when
our seat is p2 so OUR side is always the bottom player (player 1) in lab coords.

Usage: python3 extract_board.py <replay> <turn> [p1|p2|auto] [out.json]
Writes JSON: {turn, our_structs, opp_structs, our_hp, opp_hp, our_mp}
struct rows: [x, y, 'FF'|'EF'|'DF', upgraded, hp]
"""
import json, sys, os

SCRATCH = os.environ.get(
    "LAB_SCRATCH",
    "/tmp/claude-1173801193/-csl-users-2028tdeng-Documents-TerminalAlgo2026/"
    "ec4ded7e-511e-4727-845c-0f8f9c4ec978/scratchpad")

replay = sys.argv[1]
TARGET = int(sys.argv[2])
seat_arg = sys.argv[3] if len(sys.argv) > 3 else "p1"
out_path = sys.argv[4] if len(sys.argv) > 4 else os.path.join(
    SCRATCH, "board_%s_t%d.json" % (os.path.basename(replay).split('.')[0], TARGET))

lines = [l for l in open(replay) if l.strip()]
frames = []
endstats = None
for l in lines:
    try:
        d = json.loads(l)
    except Exception:
        continue
    if 'endStats' in d:
        endstats = d['endStats']
    if 'p1Units' in d:
        frames.append(d)

if seat_arg == "auto":
    p1t = endstats['player1'].get('total_computation_time', 0) if endstats else 0
    p2t = endstats['player2'].get('total_computation_time', 0) if endstats else 0
    seat = 'p1' if p1t >= p2t else 'p2'
else:
    seat = seat_arg

ts = None
for f in frames:
    ti = f.get('turnInfo', [])
    if len(ti) >= 2 and ti[0] == 0 and int(ti[1]) == TARGET:
        ts = f
        break
assert ts, f"no turn-start frame at t={TARGET}"

MIRROR = (seat == 'p2')


def conv(x, y):
    return (27 - int(x), 27 - int(y)) if MIRROR else (int(x), int(y))


def side(f, key):
    pu = f[key]
    upg = {conv(e[0], e[1]) for e in pu[7]}
    out = []
    for arr, sh in ((pu[0], 'FF'), (pu[1], 'EF'), (pu[2], 'DF')):
        for e in arr:
            x, y = conv(e[0], e[1])
            out.append([x, y, sh, (x, y) in upg, float(e[2])])
    return out


ukey, okey = (seat + 'Units'), (('p2' if seat == 'p1' else 'p1') + 'Units')


def stat(f, key, idx, default=None):
    st = f.get(key)
    if isinstance(st, list) and len(st) > idx:
        return float(st[idx])
    return default


skey, okey_s = (seat + 'Stats'), (('p2' if seat == 'p1' else 'p1') + 'Stats')
out = {
    "turn": TARGET,
    "seat": seat,
    "mirrored": MIRROR,
    "our_structs": side(ts, ukey),
    "opp_structs": side(ts, okey),
    "our_hp": stat(ts, skey, 0, 30.0),
    "opp_hp": stat(ts, okey_s, 0, 30.0),
    "our_mp": stat(ts, skey, 2, 20.0),
}
json.dump(out, open(out_path, "w"))
print(f"wrote {out_path}: t{TARGET} seat={seat} mirrored={MIRROR} "
      f"our={len(out['our_structs'])} opp={len(out['opp_structs'])} "
      f"hp {out['our_hp']}/{out['opp_hp']} mp={out['our_mp']}")
