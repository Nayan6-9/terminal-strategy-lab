"""Match harness for C1 Terminal.

Runs the Java engine between two algos in an isolated working dir, staging the intended
game-configs.json (CRITICAL: without it the engine falls back to a DIFFERENT built-in default
config — startingHP 30, shielding Support, etc.), and parses the resulting replay.

Local use only for light/quick runs (a match ~5-8s). For scale (hundreds+), generate a Slurm
batch (see engine/slurm.py) and offload to the campus cluster — see ~/dev/compute.md.

CLI:
  python engine/harness.py run algos/baseline algos/starter
  python engine/harness.py rr algos/baseline algos/starter --games 4 --workers 4
"""
from __future__ import annotations
import os
import sys
import json
import time
import shutil
import argparse
import subprocess
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor, as_completed

ROOT = Path(__file__).resolve().parent.parent
def _find(name):
    # engine.jar/game-configs.json live at the repo root here; fall back to a nested StarterKit layout.
    for p in (ROOT / name, ROOT / "C1GamesStarterKit" / name):
        if p.exists():
            return p
    return ROOT / name
ENGINE_JAR = Path(os.environ.get("TERMINAL_ENGINE_JAR", _find("engine.jar")))
DEFAULT_CONFIG = Path(os.environ.get("TERMINAL_GAME_CONFIG", _find("game-configs.json")))
RESULTS = ROOT / "results"

sys.path.insert(0, str(ROOT / "engine"))
from replay import parse_replay  # noqa: E402


def _run_sh(algo_dir) -> str:
    p = Path(algo_dir).resolve()
    if p.name == "run.sh":
        return str(p)
    return str(p / "run.sh")


def run_match(algo1, algo2, workdir, config_path=DEFAULT_CONFIG, timeout=240,
              seed1=None, seed2=None, keep_replay=True):
    """Run a single match. Returns a structured result dict.

    workdir must be unique per concurrent match (replay + config are written there).
    """
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    # Stage the intended config so the engine does NOT use its baked-in default.
    shutil.copy(config_path, workdir / "game-configs.json")

    a1, a2 = _run_sh(algo1), _run_sh(algo2)
    env = dict(os.environ)
    # Our algos read TERMINAL_SEED for determinism; engine passes env to both, so we can only
    # set one global seed here. Per-side seeding is done inside the algo via player index if needed.
    if seed1 is not None:
        env["TERMINAL_SEED"] = str(seed1)

    cmd = ["java", "-jar", str(ENGINE_JAR), "work", a1, a2]
    t0 = time.time()
    out_path = workdir / "engine_out.log"
    err_path = workdir / "engine_err.log"
    timed_out = False
    with open(out_path, "w") as out, open(err_path, "w") as err:
        try:
            proc = subprocess.run(cmd, cwd=str(workdir), stdout=out, stderr=err,
                                  env=env, timeout=timeout)
            rc = proc.returncode
        except subprocess.TimeoutExpired:
            rc = -1
            timed_out = True
    wall = time.time() - t0

    # Locate replay
    replay_dir = workdir / "replays"
    replays = sorted(replay_dir.glob("*.replay"), key=lambda p: p.stat().st_mtime) if replay_dir.exists() else []
    result = {
        "algo1": str(Path(algo1).name), "algo2": str(Path(algo2).name),
        "workdir": str(workdir), "wall_s": round(wall, 2),
        "engine_rc": rc, "timed_out": timed_out,
    }
    if not replays:
        result.update({"ok": False, "error": "no replay produced",
                       "err_tail": _tail(err_path)})
        return result
    replay = replays[-1]
    parsed = parse_replay(replay)
    result.update({
        "ok": parsed.get("ok", False),
        "winner": parsed.get("winner"),
        "turns": parsed.get("turns"),
        "final_health": parsed.get("final_health"),
        "p1": parsed.get("p1"), "p2": parsed.get("p2"),
        "n_breaches": len(parsed.get("breaches", [])),
        "replay": str(replay) if keep_replay else None,
    })
    if not keep_replay:
        try:
            replay.unlink()
        except OSError:
            pass
    if result.get("winner") is None:
        result["err_tail"] = _tail(err_path)
    return result


def _tail(path, n=12):
    try:
        lines = Path(path).read_text(errors="replace").splitlines()
        return "\n".join(lines[-n:])
    except OSError:
        return ""


def _match_worker(args):
    a1, a2, wd, cfg, timeout = args
    try:
        return run_match(a1, a2, wd, config_path=cfg, timeout=timeout, keep_replay=True)
    except Exception as e:  # never let one match kill the pool
        return {"ok": False, "error": f"{type(e).__name__}: {e}", "algo1": str(a1), "algo2": str(a2)}


def run_series(pairs, run_name=None, workers=4, config_path=DEFAULT_CONFIG, timeout=240):
    """Run many matches in parallel (LOCAL, light use). pairs = list of (algo1, algo2).

    Returns list of result dicts. Each match gets an isolated workdir under results/<run_name>/.
    """
    # Seconds-only names collided when independent zoo series started in
    # parallel, interleaving match folders and overwriting results.json.
    run_name = run_name or (
        f"run-{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}-{time.time_ns() % 1_000_000:06d}"
    )
    base = RESULTS / run_name
    base.mkdir(parents=True, exist_ok=True)
    tasks = []
    for i, (a1, a2) in enumerate(pairs):
        wd = base / f"m{i:04d}_{Path(a1).name}_vs_{Path(a2).name}"
        tasks.append((a1, a2, wd, config_path, timeout))

    results = []
    with ProcessPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(_match_worker, t): t for t in tasks}
        for fut in as_completed(futs):
            r = fut.result()
            results.append(r)
            w = r.get("winner")
            tag = "OK" if r.get("ok") else "FAIL"
            print(f"[{tag}] {r.get('algo1')} vs {r.get('algo2')}: winner=P{w} "
                  f"turns={r.get('turns')} hp={r.get('final_health')} ({r.get('wall_s')}s)",
                  flush=True)
    (base / "results.json").write_text(json.dumps(results, indent=2))
    return results


def summarize(results, name_a, name_b):
    """Win/loss summary for a two-algo series where algo1 alternates sides.

    We track wins by ALGO NAME not player slot; caller must record which side each algo was on.
    Here we assume pairs were built as (a,b) or (b,a); winner is P1/P2 within that match.
    """
    stats = {name_a: 0, name_b: 0, "draws": 0, "errors": 0}
    for r in results:
        if not r.get("ok") or r.get("winner") is None:
            stats["errors"] += 1
            continue
        p1_name, p2_name = r["algo1"], r["algo2"]
        winner_name = p1_name if r["winner"] == 1 else p2_name
        if winner_name in stats:
            stats[winner_name] += 1
        else:
            stats.setdefault(winner_name, 0)
            stats[winner_name] += 1
    return stats


def cli():
    ap = argparse.ArgumentParser(description="Terminal match harness")
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="run a single match")
    r.add_argument("algo1"); r.add_argument("algo2")
    r.add_argument("--config", default=str(DEFAULT_CONFIG))
    r.add_argument("--timeout", type=int, default=240)
    r.add_argument("--name", default=None)

    rr = sub.add_parser("rr", help="run N matches both-sides between two algos")
    rr.add_argument("algo1"); rr.add_argument("algo2")
    rr.add_argument("--games", type=int, default=4, help="games per side (total = 2*games)")
    rr.add_argument("--workers", type=int, default=4)
    rr.add_argument("--config", default=str(DEFAULT_CONFIG))
    rr.add_argument("--timeout", type=int, default=240)
    rr.add_argument("--name", default=None,
                    help="result directory name (default is collision-safe unique name)")

    args = ap.parse_args()
    if args.cmd == "run":
        wd = RESULTS / (args.name or (
            f"single-{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}-{time.time_ns() % 1_000_000:06d}"
        ))
        res = run_match(args.algo1, args.algo2, wd, config_path=Path(args.config), timeout=args.timeout)
        print(json.dumps(res, indent=2))
    elif args.cmd == "rr":
        a, b = args.algo1, args.algo2
        pairs = []
        for _ in range(args.games):
            pairs.append((a, b))  # a as P1
            pairs.append((b, a))  # a as P2
        results = run_series(
            pairs, run_name=args.name, workers=args.workers,
            config_path=Path(args.config), timeout=args.timeout
        )
        na, nb = Path(a).name, Path(b).name
        print("\n=== SUMMARY (wins by algo name) ===")
        print(json.dumps(summarize(results, na, nb), indent=2))


if __name__ == "__main__":
    cli()
