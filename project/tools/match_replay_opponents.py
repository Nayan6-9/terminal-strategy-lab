#!/usr/bin/env python3
"""Match anonymous replay winners to the nearest named local replay strategy.

The online playground strips algo names, but a strategy's submitted structures,
upgrades, and mobile launch locations form a useful behavioral fingerprint.  This
tool compares the winner of each anonymous replay with the non-CFR player in a
named local harness result set, keeping seats aligned so coordinates are directly
comparable.
"""

from __future__ import annotations

import argparse
import collections
import json
from pathlib import Path


def records(path: Path):
    with path.open(errors="replace") as stream:
        for line in stream:
            try:
                yield json.loads(line)
            except (json.JSONDecodeError, TypeError):
                continue


def submitted_turns(path: Path, seat: int, limit: int) -> dict[int, tuple]:
    turns = {}
    for frame in records(path):
        info = frame.get("turnInfo")
        if not info or int(info[0]) != 1:
            continue
        turn = int(info[1])
        if turn >= limit or turn in turns:
            continue
        units = frame.get(f"p{seat}Units", [[] for _ in range(8)])
        structures = frozenset(
            (kind, int(unit[0]), int(unit[1]))
            for kind in range(3)
            for unit in (units[kind] if kind < len(units) else [])
            if len(unit) >= 2
        )
        upgrades = frozenset(
            (int(unit[0]), int(unit[1]))
            for unit in (units[7] if len(units) > 7 else [])
            if len(unit) >= 2
        )
        mobiles = collections.Counter(
            (kind, int(unit[0]), int(unit[1]))
            for kind in range(3, 6)
            for unit in (units[kind] if kind < len(units) else [])
            if len(unit) >= 2
        )
        turns[turn] = structures, upgrades, mobiles
    return turns


def set_distance(left: frozenset, right: frozenset) -> float:
    union = len(left | right)
    return len(left ^ right) / max(1, union)


def counter_distance(left: collections.Counter, right: collections.Counter) -> float:
    keys = left.keys() | right.keys()
    delta = sum(abs(left[key] - right[key]) for key in keys)
    total = sum(max(left[key], right[key]) for key in keys)
    return delta / max(1, total)


def distance(left: dict[int, tuple], right: dict[int, tuple], limit: int) -> float:
    weighted = 0.0
    weights = 0.0
    for turn in range(limit):
        weight = 1.0 / (1.0 + 0.35 * turn)
        weights += weight
        if turn not in left or turn not in right:
            weighted += 3.0 * weight
            continue
        ls, lu, lm = left[turn]
        rs, ru, rm = right[turn]
        weighted += weight * (
            1.5 * set_distance(ls, rs)
            + 0.5 * set_distance(lu, ru)
            + counter_distance(lm, rm)
        )
    return weighted / max(weights, 1.0)


def end_stats(path: Path) -> dict:
    end = {}
    for frame in records(path):
        if "endStats" in frame:
            end = frame["endStats"]
    return end


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("online", type=Path)
    parser.add_argument("local_results", type=Path)
    parser.add_argument("--turns", type=int, default=4)
    parser.add_argument("--top", type=int, default=5)
    parser.add_argument("--our-name", default="cfr2_flood")
    args = parser.parse_args()

    local_rows = json.loads((args.local_results / "results.json").read_text())
    local = []
    for row in local_rows:
        if not row.get("ok") or not row.get("replay"):
            continue
        if row.get("algo1") == args.our_name:
            seat, name = 2, row.get("algo2")
        elif row.get("algo2") == args.our_name:
            seat, name = 1, row.get("algo1")
        else:
            continue
        replay = Path(row["replay"])
        if replay.exists():
            local.append((seat, name, replay, submitted_turns(replay, seat, args.turns)))

    for replay in sorted(args.online.glob("*.replay")):
        winner = int(end_stats(replay).get("winner", 0))
        if winner not in (1, 2):
            continue
        target = submitted_turns(replay, winner, args.turns)
        ranked = sorted(
            (distance(target, signature, args.turns), name, path)
            for seat, name, path, signature in local
            if seat == winner
        )
        print(f"{replay.name} winner-seat={winner}")
        for score, name, path in ranked[: args.top]:
            print(f"  {score:7.4f}  {name:28s}  {path.parent.parent.name}")


if __name__ == "__main__":
    main()
