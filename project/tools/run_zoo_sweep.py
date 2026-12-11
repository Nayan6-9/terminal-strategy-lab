#!/usr/bin/env python3
"""Seat-balanced sweep of a challenger against every bot under zoo/.

Produces a compact machine-readable summary (per-opponent W/L/E, turns,
final health for both seats) suitable for margin comparison between
checkpoints.

Usage:
  python3 tools/run_zoo_sweep.py <challenger_path> [--workers 8] \
      [--config game-configs.json] [--timeout 900] [--out results/sweep.json]
"""
import argparse, json, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine"))
from harness import run_series  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("challenger")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--config", default=str(ROOT / "game-configs.json"))
    ap.add_argument("--timeout", type=int, default=900)
    ap.add_argument("--zoo", default=str(ROOT / "zoo"))
    ap.add_argument("--name", default="zoo-sweep")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    chal = str(Path(args.challenger).resolve())
    chal_name = Path(chal).name
    zoo = Path(args.zoo)
    opponents = sorted(p.name for p in zoo.iterdir() if p.is_dir())

    pairs, tags = [], []
    for opp in opponents:
        opp_path = str((zoo / opp).resolve())
        pairs.append((chal, opp_path)); tags.append(opp)   # challenger P1
        pairs.append((opp_path, chal)); tags.append(opp)   # challenger P2

    t0 = time.time()
    results = run_series(pairs, run_name=args.name, workers=args.workers,
                         config_path=Path(args.config), timeout=args.timeout)

    summary = {}
    for rec in results:
        p1 = Path(rec["algo1"]).name if rec.get("algo1") else ""
        opp = rec["algo2"] if p1 == chal_name else rec["algo1"]
        opp = Path(opp).name
        seat = 1 if p1 == chal_name else 2
        entry = summary.setdefault(opp, {"wins": 0, "losses": 0, "errors": 0,
                                         "seats": {}})
        health = rec.get("final_health") or [None, None]
        ours = health[seat - 1]
        theirs = health[2 - seat]
        rec_summary = {"turns": rec.get("turns"), "our_health": ours,
                       "opp_health": theirs, "timed_out": rec.get("timed_out")}
        entry["seats"][f"p{seat}"] = rec_summary
        if rec.get("timed_out") or rec.get("winner") is None:
            entry["errors"] += 1
        elif rec.get("winner") == seat:
            entry["wins"] += 1
        else:
            entry["losses"] += 1

    wins = sum(e["wins"] for e in summary.values())
    losses = sum(e["losses"] for e in summary.values())
    errors = sum(e["errors"] for e in summary.values())
    payload = {
        "challenger": chal_name,
        "config": str(Path(args.config).resolve()),
        "opponents": len(opponents),
        "record": {"wins": wins, "losses": losses, "errors": errors},
        "elapsed_s": round(time.time() - t0, 1),
        "per_opponent": summary,
    }
    out = args.out or f"results/{args.name}.json"
    Path(out).write_text(json.dumps(payload, indent=2, sort_keys=True))
    print(json.dumps(payload["record"]))
    for opp in sorted(summary):
        e = summary[opp]
        print(f"{opp}: W{e['wins']} L{e['losses']} E{e['errors']}")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
