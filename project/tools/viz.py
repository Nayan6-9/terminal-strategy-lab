"""ASCII board visualizer for Terminal replays / frames.

Renders the 28x28 diamond at a chosen turn (deploy frame), with our units UPPERCASE and enemy
units lowercase. Also prints per-turn health and a breach summary. Handy for eyeballing what an
algo actually builds, and later for visually sanity-checking the simulator.

  python tools/viz.py <replay.replay> --turn 5
  python tools/viz.py <replay.replay> --breaches
  python tools/viz.py <replay.replay> --last          # final board
"""
from __future__ import annotations
import sys
import json
import argparse
from pathlib import Path

UNIT_ORDER = ["FF", "EF", "DF", "PI", "EI", "SI", "RM", "UP"]
# our (p1) glyphs uppercase, enemy (p2) lowercase
GLYPH = {"FF": "W", "EF": "S", "DF": "T", "PI": "P", "EI": "E", "SI": "I"}


def in_bounds(x, y, size=28):
    half = size // 2
    if y < half:
        rs = y + 1
    else:
        rs = size - y
    sx = half - rs
    ex = sx + 2 * rs - 1
    return sx <= x <= ex


def frames(replay_path):
    first = True
    with open(replay_path) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            d = json.loads(line)
            if first and "unitInformation" in d:
                first = False
                continue
            first = False
            yield d


def frame_for_turn(replay_path, turn, last=False):
    chosen = None
    for fr in frames(replay_path):
        ti = fr.get("turnInfo", [])
        if len(ti) < 2:
            continue
        if last:
            chosen = fr
        elif int(ti[0]) == 0 and int(ti[1]) == turn:
            return fr
    return chosen


def render(frame, size=28):
    grid = {}
    for pk, upper in (("p1Units", True), ("p2Units", False)):
        for i, group in enumerate(frame.get(pk, [])):
            sh = UNIT_ORDER[i]
            if sh not in GLYPH:
                continue
            g = GLYPH[sh] if upper else GLYPH[sh].lower()
            for u in group:
                grid[(u[0], u[1])] = g
    lines = []
    for y in range(size - 1, -1, -1):
        row = []
        for x in range(size):
            if (x, y) in grid:
                row.append(grid[(x, y)])
            elif in_bounds(x, y, size):
                row.append("." if y < size // 2 else ",")  # . = our half, , = enemy half
            else:
                row.append(" ")
        lines.append(f"{y:2d} " + "".join(row))
    header = "   " + "".join(str(x % 10) for x in range(size))
    ti = frame.get("turnInfo", [])
    p1 = frame.get("p1Stats", []); p2 = frame.get("p2Stats", [])
    meta = (f"turn={ti[1] if len(ti) > 1 else '?'}  "
            f"US hp={p1[0] if p1 else '?'} SP={p1[1] if len(p1) > 1 else '?'} MP={p1[2] if len(p1) > 2 else '?'}  |  "
            f"ENEMY hp={p2[0] if p2 else '?'} SP={p2[1] if len(p2) > 1 else '?'} MP={p2[2] if len(p2) > 2 else '?'}")
    return meta + "\n" + header + "\n" + "\n".join(lines) + "\n" + header + \
        "\n(UPPER=us W/S/T/P/E/I  lower=enemy  . our half  , enemy half)"


def breach_summary(replay_path):
    us, them = {}, {}
    for fr in frames(replay_path):
        ti = fr.get("turnInfo", [])
        turn = ti[1] if len(ti) > 1 else None
        for b in fr.get("events", {}).get("breach", []):
            loc = tuple(b[0]) if b else None
            owner = b[4] if len(b) > 4 else None
            if loc is None:
                continue
            (us if owner == 1 else them)[loc] = (us if owner == 1 else them).get(loc, 0) + 1
    print("=== BREACHES (our scores) by location ===")
    for loc, c in sorted(us.items(), key=lambda kv: -kv[1]):
        print(f"  {loc}: {c}")
    print("=== SCORED ON US by location ===")
    for loc, c in sorted(them.items(), key=lambda kv: -kv[1]):
        print(f"  {loc}: {c}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("replay")
    ap.add_argument("--turn", type=int, default=None)
    ap.add_argument("--last", action="store_true")
    ap.add_argument("--breaches", action="store_true")
    args = ap.parse_args()
    if args.breaches:
        breach_summary(args.replay)
        return
    turn = args.turn if args.turn is not None else 0
    fr = frame_for_turn(args.replay, turn, last=args.last)
    if fr is None:
        print(f"no frame for turn {turn}")
        return
    print(render(fr))


if __name__ == "__main__":
    main()
