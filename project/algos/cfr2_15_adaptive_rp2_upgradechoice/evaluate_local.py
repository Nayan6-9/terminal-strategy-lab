"""Reproducible local round-robin evaluator for the one-step scenario selector.

It intentionally redirects harness artifacts under ``strat_zoo/results`` so evaluation
does not write beside the shared engine or opponent implementations.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from engine import harness  # noqa: E402


OPPONENTS = [
    "algos/baseline",
    "algos/starter",
    "algos/zoo/jpaulson_edge5",
    "algos/search_v8_l00_hard5",
]


def _timing_summary(log_root: Path):
    timings = []
    for log in log_root.rglob("engine_out.log"):
        timings.extend(int(x) for x in re.findall(r"\[scenario-selector\].*?dt=(\d+)ms", log.read_text(errors="replace")))
    if not timings:
        return {"n_turns": 0, "p50_ms": None, "p99_ms": None, "max_ms": None}
    timings.sort()
    p50_rank = max(0, math.ceil(0.50 * len(timings)) - 1)
    rank = max(0, math.ceil(0.99 * len(timings)) - 1)
    return {"n_turns": len(timings), "p50_ms": timings[p50_rank],
            "p99_ms": timings[rank], "max_ms": timings[-1]}


def _summarize(results):
    out = {}
    for opponent in OPPONENTS:
        name = Path(opponent).name
        games = [r for r in results if name in (r.get("algo1"), r.get("algo2"))]
        wins = sum(1 for r in games if r.get("ok") and r.get("winner") is not None
                   and ((r["winner"] == 1 and r["algo1"] == "cfr2")
                        or (r["winner"] == 2 and r["algo2"] == "cfr2")))
        failures = sum(1 for r in games if not r.get("ok") or r.get("winner") is None)
        out[name] = {"wins": wins, "games": len(games),
                     "win_pct": round(100.0 * wins / len(games), 1) if games else 0.0,
                     "failures": failures}
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--games", type=int, default=3, help="per side, per opponent")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--run-name", required=True)
    parser.add_argument("--params", default="oracle/params.json")
    parser.add_argument("--opponents", nargs="*", default=None,
                        help="optional opponent directory basenames, for bounded local batches")
    args = parser.parse_args()
    os.environ["TERMINAL_PARAMS"] = str((Path(__file__).parent / args.params).resolve())
    out_root = ROOT / "strat_zoo" / "results" / args.run_name
    harness.RESULTS = out_root
    opponents = OPPONENTS
    if args.opponents:
        wanted = set(args.opponents)
        opponents = [opponent for opponent in OPPONENTS if Path(opponent).name in wanted]
        if not opponents:
            raise SystemExit("no requested opponent is in the scenario-selector evaluation suite")
    pairs = []
    for opponent in opponents:
        for _ in range(max(1, args.games)):
            pairs.extend([("strat_zoo/cfr2", opponent), (opponent, "strat_zoo/cfr2")])
    results = harness.run_series(pairs, run_name="matches", workers=max(1, args.workers),
                                 config_path=ROOT / "configs" / "special.json", timeout=600)
    summary = {"by_opponent": _summarize(results),
               "timing": _timing_summary(out_root / "matches"),
               "total_failures": sum(1 for r in results if not r.get("ok") or r.get("winner") is None),
               "params": os.environ["TERMINAL_PARAMS"]}
    (out_root / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
