#!/usr/bin/env python3
"""Independent widened-gate runner.

Runs a challenger algo vs the canonical 15-bot widened gate, both sides,
in a single worker pool. Reports per-opponent W/L for the challenger and
crash/timeout (error) counts, plus the final X/15.

Usage:
  python3 tools/run_gate.py <challenger_path> [--games 1] [--workers 4] \
      [--config configs/competition.json] [--out results/gate_<tag>.json]
"""
import argparse, json, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine"))
from harness import run_series  # noqa: E402

GATE = [
    "accel_def", "demen_lam_new4", "dwei_zeta_v10", "ericxin_horizon3",
    "jpaulson_border", "jpaulson_edge5", "jpaulson_main", "lostkids_2l",
    "midwest_funnel", "mymg70_pinkvenom", "owenz_sakura_v4",
    "pangdx_funnel_midwest", "simon_5_5", "snorkeldink_v3_3", "spf51_v7",
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("challenger")
    ap.add_argument("--games", type=int, default=1, help="games per side per opponent")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--config", default=str(ROOT / "configs/competition.json"))
    ap.add_argument("--timeout", type=int, default=180)
    ap.add_argument("--zoo", default=str(ROOT / "zoo"))
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    chal = str(Path(args.challenger).resolve())
    chal_name = Path(chal).name
    zoo = Path(args.zoo)
    missing = [name for name in GATE if not (zoo / name / "run.sh").is_file()]
    if missing:
        ap.error("External opponent code is intentionally excluded from this public snapshot. "
                 "Supply your own authorized collection with --zoo. Missing: " + ", ".join(missing))

    # Build all pairs across all opponents into one pool; tag each pair by opponent.
    pairs, tags = [], []
    for opp in GATE:
        opp_path = str((zoo / opp).resolve())
        for _ in range(args.games):
            pairs.append((chal, opp_path)); tags.append(opp)   # challenger P1
            pairs.append((opp_path, chal)); tags.append(opp)   # challenger P2

    t0 = time.time()
    results = run_series(pairs, workers=args.workers,
                         config_path=Path(args.config), timeout=args.timeout)
    dt = time.time() - t0

    # Aggregate per opponent. IMPORTANT: run_series returns results in COMPLETION order
    # (as_completed), NOT input order — so we must attribute each result by its OWN algo names,
    # never by a positional tag (that mislabels/miscounts under parallel workers).
    per = {opp: {"W": 0, "L": 0, "err": 0} for opp in GATE}
    for r in results:
        p1, p2 = Path(r["algo1"]).name, Path(r["algo2"]).name
        opp = p2 if p1 == chal_name else p1          # the non-challenger side = the opponent
        rec = per.get(opp)
        if rec is None:                               # defensive: unknown opponent name
            continue
        if not r.get("ok") or r.get("winner") is None:
            rec["err"] += 1
            continue
        winner = p1 if r["winner"] == 1 else p2
        if winner == chal_name:
            rec["W"] += 1
        else:
            rec["L"] += 1

    wins = sum(1 for opp in GATE if per[opp]["W"] > per[opp]["L"] and per[opp]["err"] == 0)
    total_err = sum(per[opp]["err"] for opp in GATE)

    print(f"\n=== GATE: {chal_name} vs {len(GATE)}-bot widened field "
          f"(games/side={args.games}, {len(pairs)} matches, {dt:.0f}s) ===")
    print(f"{'opponent':24} {'W-L':>7}  {'err':>3}  verdict")
    for opp in GATE:
        r = per[opp]
        v = "WIN " if (r["W"] > r["L"] and r["err"] == 0) else ("LOSS" if r["L"] > r["W"] else "tie ")
        flag = "  <CRASH/TO>" if r["err"] else ""
        print(f"{opp:24} {r['W']}-{r['L']:<5} {r['err']:>3}  {v}{flag}")
    print(f"\nSCORE: {wins}/{len(GATE)} beaten   |   crashes/timeouts total: {total_err}")

    if args.out:
        outp = Path(args.out)
        outp.parent.mkdir(parents=True, exist_ok=True)
        outp.write_text(json.dumps(
            {"challenger": chal_name, "score": wins, "n": len(GATE),
             "errors": total_err, "per_opponent": per, "seconds": dt}, indent=2))
        print(f"wrote {outp}")


if __name__ == "__main__":
    main()
