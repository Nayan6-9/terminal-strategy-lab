"""Run an isolated SoG-MoE round-robin field into a caller-selected results directory.

Unlike ``engine/harness.py rr``, this keeps all generated artifacts under ``strat_zoo/results``
when invoked with its default output path.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "engine"))
from harness import run_match  # noqa: E402


DEFAULT_OPPONENTS = (
    "algos/baseline", "algos/starter", "algos/zoo/jpaulson_edge5",
    "algos/search_v8_l00_hard5",
)


def _run(task):
    opponent, side, game, workdir, config, timeout = task
    pair = ("strat_zoo/sog_moe2", opponent) if side == "p1" else (opponent, "strat_zoo/sog_moe2")
    result = run_match(*pair, workdir, config_path=Path(config), timeout=timeout)
    return {"opponent": opponent, "side": side, "game": game, **result}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="strat_zoo/results/sog_moe2_field")
    parser.add_argument("--games", type=int, default=3, help="games per player slot")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--timeout", type=int, default=120)
    parser.add_argument("--config", default="configs/competition.json")
    parser.add_argument("--opponent", action="append", dest="opponents")
    args = parser.parse_args()
    output = Path(args.output)
    opponents = args.opponents or DEFAULT_OPPONENTS
    tasks = []
    for opponent in opponents:
        slug = Path(opponent).name
        for game in range(max(1, args.games)):
            tasks.append((opponent, "p1", game, output / slug / f"p1_{game}", args.config, args.timeout))
            tasks.append((opponent, "p2", game, output / slug / f"p2_{game}", args.config, args.timeout))
    results = []
    with ProcessPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futures = [pool.submit(_run, task) for task in tasks]
        for future in as_completed(futures):
            result = future.result()
            results.append(result)
            print(json.dumps(result, sort_keys=True), flush=True)
    output.mkdir(parents=True, exist_ok=True)
    (output / "results.json").write_text(json.dumps(results, indent=2, sort_keys=True))
    print(json.dumps({"output": str(output), "matches": len(results)}, sort_keys=True))


if __name__ == "__main__":
    main()
