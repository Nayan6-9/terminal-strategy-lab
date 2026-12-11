#!/usr/bin/env python3
"""Print compact per-turn action diagnostics from a Terminal replay."""

from __future__ import annotations

import argparse
import collections
import json
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("replay", type=Path)
    parser.add_argument("--side", type=int, choices=(1, 2), default=1)
    args = parser.parse_args()

    turns = collections.defaultdict(lambda: {
        "spawn": collections.Counter(),
        "death": collections.Counter(),
        "breach": collections.Counter(),
        "self_destruct": collections.Counter(),
        "shield": collections.Counter(),
        "last": None,
    })
    with args.replay.open() as stream:
        for index, line in enumerate(stream):
            try:
                frame = json.loads(line)
            except (json.JSONDecodeError, TypeError):
                continue
            info = frame.get("turnInfo")
            if not info or len(info) < 2:
                continue
            turn = int(info[1])
            row = turns[turn]
            row["last"] = frame
            events = frame.get("events", {})
            for event in events.get("spawn", []):
                if len(event) >= 4:
                    row["spawn"][(int(event[3]), int(event[1]))] += 1
            for event in events.get("death", []):
                if len(event) >= 4:
                    row["death"][(int(event[3]), int(event[1]))] += 1
            for event in events.get("breach", []):
                if len(event) >= 5:
                    row["breach"][(int(event[4]), int(event[2]))] += 1
            for event in events.get("selfDestruct", []):
                if len(event) >= 6:
                    row["self_destruct"][(int(event[5]), int(event[3]))] += 1
            for event in events.get("shield", []):
                if len(event) >= 4:
                    try:
                        owner = int(event[3])
                        amount = float(event[2])
                    except (TypeError, ValueError):
                        continue
                    row["shield"][owner] += amount

    totals = {
        "spawn": collections.Counter(),
        "death": collections.Counter(),
        "breach": collections.Counter(),
        "self_destruct": collections.Counter(),
    }
    failed_scout_turns = []
    for turn in sorted(turns):
        row = turns[turn]
        frame = row["last"] or {}
        stats = frame.get(f"p{args.side}Stats", [None, None, None])
        units = frame.get(f"p{args.side}Units", [[] for _ in range(8)])
        stationary = [len(units[i]) if i < len(units) else 0 for i in range(3)]
        upgrades = len(units[7]) if len(units) > 7 else 0
        mobile_spawn = [row["spawn"].get((args.side, i), 0) for i in range(3, 6)]
        enemy = 3 - args.side
        enemy_spawn = [row["spawn"].get((enemy, i), 0) for i in range(3, 6)]
        mine_breaches = [row["breach"].get((args.side, i), 0) for i in range(3, 6)]
        enemy_breaches = [row["breach"].get((enemy, i), 0) for i in range(3, 6)]
        mine_deaths = [row["death"].get((args.side, i), 0) for i in range(3, 6)]
        self_destructs = [row["self_destruct"].get((args.side, i), 0)
                          for i in range(3, 6)]
        for name in totals:
            totals[name].update(row[name])
        if mobile_spawn[0] >= 4 and mine_breaches[0] == 0 and mine_deaths[0] >= mobile_spawn[0]:
            failed_scout_turns.append((turn, mobile_spawn[0]))
        if (any(mobile_spawn) or any(enemy_spawn) or any(mine_breaches)
                or any(enemy_breaches) or any(self_destructs) or turn % 6 == 0):
            print(
                f"t={turn:02d} hp={stats[0]} sp={stats[1]} mp={stats[2]} "
                f"struct={stationary} up_events={upgrades} "
                f"mine={mobile_spawn} enemy={enemy_spawn} "
                f"breach={mine_breaches}/{enemy_breaches} sd={self_destructs} "
                f"shield={row['shield'].get(args.side, 0.0):.1f} "
                f"deaths={mine_deaths}/"
                f"{[row['death'].get((enemy, i), 0) for i in range(3, 6)]}"
            )

    mine_total = lambda name: [totals[name].get((args.side, i), 0) for i in range(3, 6)]
    print(
        "summary "
        f"spawn={mine_total('spawn')} breach={mine_total('breach')} "
        f"death={mine_total('death')} self_destruct={mine_total('self_destruct')} "
        f"failed_scout_waves={failed_scout_turns}"
    )


if __name__ == "__main__":
    main()
