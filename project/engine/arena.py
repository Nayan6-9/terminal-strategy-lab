"""Arena: round-robin tournaments + Elo ladder across a set of algos.

Every ordered pair plays `games_per_side` games with each algo on each side (controls the
P1/P2 side bias we observed). Produces a win matrix, win rates, and an Elo ranking.

Local use is fine for small ladders (a few algos, few games). For big sweeps/ladders, emit the
pair list and offload to Slurm (engine/slurm.py).

CLI:
  python engine/arena.py algos/baseline algos/starter tools/scripted_algo --games 3 --workers 6
"""
from __future__ import annotations
import sys
import json
import argparse
import itertools
from pathlib import Path
from collections import defaultdict

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "engine"))
from harness import run_series, DEFAULT_CONFIG  # noqa: E402


def build_pairs(algos, games_per_side):
    """All ordered pairs (both sides), games_per_side each. Returns list of (a,b) dir paths."""
    pairs = []
    for a, b in itertools.combinations(algos, 2):
        for _ in range(games_per_side):
            pairs.append((a, b))
            pairs.append((b, a))
    return pairs


def elo(matches, ids, k=32, base=1500.0):
    """matches: list of (winner_id, loser_id). Returns dict id->rating."""
    r = {i: base for i in ids}
    for w, l in matches:
        ew = 1.0 / (1 + 10 ** ((r[l] - r[w]) / 400))
        r[w] += k * (1 - ew)
        r[l] += k * (0 - (1 - ew))
    return r


def run_arena(algos, games_per_side=3, workers=6, config_path=DEFAULT_CONFIG, run_name=None):
    algos = [str(Path(a)) for a in algos]
    ids = [Path(a).name for a in algos]
    if len(set(ids)) != len(ids):
        raise ValueError(f"algo dir names must be unique; got {ids}")
    pairs = build_pairs(algos, games_per_side)
    print(f"Arena: {len(ids)} algos, {len(pairs)} matches ({games_per_side}/side/pair), {workers} workers")
    results = run_series(pairs, run_name=run_name or "arena", workers=workers, config_path=config_path)

    wins = defaultdict(int); losses = defaultdict(int); errors = 0
    winmatrix = defaultdict(lambda: defaultdict(int))  # winmatrix[a][b] = a's wins vs b
    match_list = []
    for r in results:
        if not r.get("ok") or r.get("winner") is None:
            errors += 1
            continue
        p1, p2 = r["algo1"], r["algo2"]
        w = p1 if r["winner"] == 1 else p2
        l = p2 if r["winner"] == 1 else p1
        wins[w] += 1; losses[l] += 1
        winmatrix[w][l] += 1
        match_list.append((w, l))

    ratings = elo(match_list, ids)
    standings = []
    for i in ids:
        g = wins[i] + losses[i]
        wr = wins[i] / g if g else 0.0
        standings.append({"algo": i, "wins": wins[i], "losses": losses[i],
                          "winrate": round(wr, 3), "elo": round(ratings[i], 1)})
    standings.sort(key=lambda s: (-s["elo"], -s["winrate"]))

    print("\n=== STANDINGS ===")
    print(f"{'algo':<24}{'W':>4}{'L':>4}{'win%':>8}{'elo':>8}")
    for s in standings:
        print(f"{s['algo']:<24}{s['wins']:>4}{s['losses']:>4}{s['winrate']*100:>7.1f}%{s['elo']:>8.0f}")
    print(f"\nmatches with errors: {errors}")

    print("\n=== WIN MATRIX (row beats column, count) ===")
    hdr = "".join(f"{i[:8]:>9}" for i in ids)
    print(f"{'':<16}{hdr}")
    for a in ids:
        row = "".join(f"{winmatrix[a][b]:>9}" for b in ids)
        print(f"{a[:16]:<16}{row}")

    out = {"standings": standings, "errors": errors,
           "winmatrix": {a: dict(winmatrix[a]) for a in ids}}
    (ROOT / "results" / (run_name or "arena") / "standings.json").write_text(json.dumps(out, indent=2))
    return out


def cli():
    ap = argparse.ArgumentParser(description="Terminal arena / Elo ladder")
    ap.add_argument("algos", nargs="+", help="algo directories (unique names)")
    ap.add_argument("--games", type=int, default=3, help="games per side per pair")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--config", default=str(DEFAULT_CONFIG))
    ap.add_argument("--name", default="arena")
    args = ap.parse_args()
    run_arena(args.algos, games_per_side=args.games, workers=args.workers,
              config_path=Path(args.config), run_name=args.name)


if __name__ == "__main__":
    cli()
