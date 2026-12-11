"""Self-play pipeline — round-robin an agent pool across configs, produce a leaderboard, keep replays.

Reuses the existing eval stack (engine/harness, arena, nash_eval): this is orchestration + aggregation
across the CONFIG DISTRIBUTION, plus it retains every replay for `extract.py` to turn into training data.

Usage (light: run on the cluster for large pools — see pipelines/rl/ + ~/dev/compute.md):
  python3 pipelines/selfplay/selfplay.py \
      --agents algos/baseline algos/search_v8_l00_hard5 algos/zoo/jpaulson_edge5 \
      --configs configs/competition.json configs/pc_defense.json \
      --games 2 --workers 8 --out results/selfplay_run
"""
from __future__ import annotations
import os, sys, json, argparse, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "engine"))
from harness import run_series  # noqa: E402
from arena import build_pairs, elo  # noqa: E402
try:
    from nash_eval import nash_skill, winrate_matrix  # noqa: E402
except Exception:
    nash_skill = winrate_matrix = None


def _name(p):
    return Path(p).name


def run(agents, configs, games, workers, out_dir, timeout=400):
    out = ROOT / out_dir
    out.mkdir(parents=True, exist_ok=True)
    ids = [_name(a) for a in agents]
    assert len(set(ids)) == len(ids), "agent dir names must be unique"
    pairs = build_pairs(agents, games)  # all ordered pairs, both sides
    t0 = time.time()

    per_config = {}          # cfg_name -> {"elo": {...}, "winmat": {...}, "matches": [...]}
    global_matches = []      # raw match dicts (basename ids) across all configs, for cross-config Nash
    for cfg in configs:
        cname = Path(cfg).stem
        run_name = f"{out_dir.split('/')[-1]}_{cname}"
        # run_series keeps a .replay per match under results/<run_name>/m*/replays/
        results = run_series(pairs, run_name=run_name, workers=workers,
                             config_path=str(ROOT / cfg), timeout=timeout)
        matches = []
        for r in results:
            if not r.get("ok"):
                continue
            a, b = _name(r["algo1"]), _name(r["algo2"])
            w = r.get("winner")
            win_id = a if w == 1 else (b if w == 2 else None)
            matches.append((a, b, win_id))
            global_matches.append({"algo1": a, "algo2": b, "winner": w, "ok": True})
        elo_pairs = [(wid, (b if wid == a else a)) for (a, b, wid) in matches if wid]
        ratings = elo(elo_pairs, ids)
        # win matrix + per-agent win%
        wins = {i: 0 for i in ids}; played = {i: 0 for i in ids}
        for a, b, wid in matches:
            for x in (a, b):
                played[x] += 1
            if wid:
                wins[wid] += 1
        winrate = {i: (wins[i] / played[i] if played[i] else 0.0) for i in ids}
        per_config[cname] = {
            "elo": {i: round(ratings.get(i, 1500.0), 1) for i in ids},
            "winrate": {i: round(winrate[i], 3) for i in ids},
            "n_matches": len(matches),
            "replays_dir": f"results/{run_name}",
        }
        print(f"[{cname}] {len(matches)} matches | "
              + " ".join(f"{i}={winrate[i]:.0%}" for i in sorted(ids, key=lambda i: -winrate[i])), flush=True)

    # cross-config Nash skill (fairer than win% for a non-transitive field)
    nash = {}
    if nash_skill is not None and global_matches:
        try:
            nagents, W = winrate_matrix([global_matches])
            p, skill, _ = nash_skill(nagents, W)
            nash = {a: round(skill[i], 4) for i, a in enumerate(nagents)}
            nash["_nash_mixture"] = {a: round(p[i], 3) for i, a in enumerate(nagents)}
        except Exception as e:
            nash = {"error": str(e)}

    summary = {
        "agents": ids, "configs": [Path(c).stem for c in configs],
        "games_per_side": games, "total_matches": len(global_matches),
        "elapsed_s": round(time.time() - t0, 1),
        "per_config": per_config,
        "nash_skill": nash,
    }
    (out / "leaderboard.json").write_text(json.dumps(summary, indent=2))
    print("\n=== leaderboard.json written ===")
    print(json.dumps(summary, indent=2))
    print(f"\nReplays kept under results/*_<config>/ — run extract.py on them for training data.")
    return summary


def main():
    ap = argparse.ArgumentParser(description="Terminal self-play pipeline")
    ap.add_argument("--agents", nargs="+", required=True, help="algo dirs (unique names)")
    ap.add_argument("--configs", nargs="+", default=["configs/competition.json"])
    ap.add_argument("--games", type=int, default=2, help="games per side per pair")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--timeout", type=int, default=400)
    ap.add_argument("--out", default="results/selfplay_run")
    a = ap.parse_args()
    print(f"self-play: {len(a.agents)} agents x {len(a.configs)} configs, {a.games} games/side, "
          f"{a.workers} workers", flush=True)
    run(a.agents, a.configs, a.games, a.workers, a.out, a.timeout)


if __name__ == "__main__":
    main()
