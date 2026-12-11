#!/usr/bin/env python3
"""Seat-balanced screen of many candidates against one fixed target bot."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine"))
from harness import run_series  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("target", type=Path)
    ap.add_argument("candidates", nargs="+", type=Path)
    ap.add_argument("--games", type=int, default=1, help="games per seat")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--config", type=Path, default=ROOT / "game-configs.json")
    ap.add_argument("--timeout", type=int, default=240)
    ap.add_argument("--name", required=True)
    args = ap.parse_args()

    target = args.target.resolve()
    candidates = [path.resolve() for path in args.candidates]
    if len({path.name for path in candidates}) != len(candidates):
        ap.error("candidate directory basenames must be unique")
    pairs = []
    for candidate in candidates:
        for _ in range(args.games):
            pairs.extend([(candidate, target), (target, candidate)])
    results = run_series(
        pairs,
        run_name=args.name,
        workers=args.workers,
        config_path=args.config.resolve(),
        timeout=args.timeout,
    )
    report = {path.name: {"wins": 0, "losses": 0, "errors": 0} for path in candidates}
    target_name = target.name
    for result in results:
        p1, p2 = result.get("algo1"), result.get("algo2")
        candidate = p2 if p1 == target_name else p1
        row = report.get(candidate)
        if row is None:
            continue
        if not result.get("ok") or result.get("winner") not in (1, 2):
            row["errors"] += 1
            continue
        winner = p1 if result["winner"] == 1 else p2
        row["wins" if winner == candidate else "losses"] += 1
    out = {
        "target": target_name,
        "config": str(args.config.resolve()),
        "games_per_seat": args.games,
        "candidates": report,
    }
    path = ROOT / "results" / args.name / "target_gate.json"
    path.write_text(json.dumps(out, indent=2) + "\n")
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
