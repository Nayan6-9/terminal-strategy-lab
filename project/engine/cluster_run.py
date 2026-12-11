"""Cluster-side batch match driver. Runs on the campus cluster inside one Slurm allocation.

Reads a jobspec JSON, expands it into individual matches, runs them across a process pool sized
to the allocated cores (ONE big multi-core job — consolidate, don't fragment), and writes
results.json + a standings summary. Uses only stdlib + the local harness (no internet needed).

jobspec.json:
{
  "config": "configs/special.json",   # path relative to project root
  "matches": [ {"algo1": "algos/baseline", "algo2": "algos/starter", "n": 20}, ... ]
}

Usage on cluster:
  python3 engine/cluster_run.py jobspec.json --workers $SLURM_CPUS_PER_TASK --out results/cluster_run
"""
from __future__ import annotations
import sys
import json
import time
import argparse
from pathlib import Path
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "engine"))
from harness import run_match  # noqa: E402


def _worker(task):
    a1, a2, wd, cfg, timeout = task
    try:
        return run_match(a1, a2, wd, config_path=Path(cfg), timeout=timeout, keep_replay=False)
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}", "algo1": a1, "algo2": a2}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("jobspec")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--out", default="results/cluster_run")
    ap.add_argument("--timeout", type=int, default=240)
    args = ap.parse_args()

    spec = json.loads(Path(args.jobspec).read_text())
    cfg = str(ROOT / spec.get("config", "configs/special.json"))
    out = ROOT / args.out
    out.mkdir(parents=True, exist_ok=True)

    tasks = []
    idx = 0
    for m in spec["matches"]:
        a1 = str(ROOT / m["algo1"]); a2 = str(ROOT / m["algo2"])
        for _ in range(m.get("n", 1)):
            wd = out / f"m{idx:05d}_{Path(a1).name}_vs_{Path(a2).name}"
            tasks.append((a1, a2, str(wd), cfg, args.timeout))
            idx += 1

    print(f"cluster_run: {len(tasks)} matches, {args.workers} workers, config={cfg}", flush=True)
    t0 = time.time()
    results = []
    done = 0
    with ProcessPoolExecutor(max_workers=args.workers) as ex:
        futs = [ex.submit(_worker, t) for t in tasks]
        for fut in as_completed(futs):
            results.append(fut.result())
            done += 1
            if done % 25 == 0 or done == len(tasks):
                print(f"  {done}/{len(tasks)} done ({time.time()-t0:.0f}s)", flush=True)

    # standings
    wins = defaultdict(int); losses = defaultdict(int); errors = 0
    for r in results:
        if not r.get("ok") or r.get("winner") is None:
            errors += 1; continue
        p1, p2 = r["algo1"], r["algo2"]
        w = p1 if r["winner"] == 1 else p2
        l = p2 if r["winner"] == 1 else p1
        wins[w] += 1; losses[l] += 1
    standings = sorted(
        ({"algo": a, "wins": wins[a], "losses": losses[a],
          "winrate": round(wins[a] / max(1, wins[a] + losses[a]), 3)}
         for a in set(list(wins) + list(losses))),
        key=lambda s: -s["winrate"])

    summary = {"n_matches": len(tasks), "errors": errors, "elapsed_s": round(time.time() - t0, 1),
               "standings": standings}
    (out / "results.json").write_text(json.dumps(results, indent=2))
    (out / "summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2), flush=True)
    print(f"wrote {out}/results.json and summary.json", flush=True)


if __name__ == "__main__":
    main()
