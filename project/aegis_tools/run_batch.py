#!/usr/bin/env python3
"""
run_batch.py — Run multiple Terminal engine matches in parallel using a multiprocessing pool.

Designed to run on a big-CPU Linux box (vast.ai), NOT on the local Mac.

Usage:
    python3 run_batch.py pairs.json [--jobs N] [--timeout 900] [--results results.jsonl]

pairs.json format:
    [
        ["/abs/path/to/algo1", "/abs/path/to/algo2"],
        ["/abs/path/to/algo1", "/abs/path/to/algo3"],
        ...
    ]

Output:
    - results.jsonl  (one JSON line per match, appended incrementally)
    - Per-ordered-pairing W/L lines printed as results arrive.
    - Aggregate win-table (with mean health margin and mean turns) printed when all matches complete.
"""

import argparse
import json
import multiprocessing
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections import defaultdict

# --------------------------------------------------------------------------- #
#  Locate run_match.py next to this script                                    #
# --------------------------------------------------------------------------- #

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
RUN_MATCH_PY = os.path.join(SCRIPT_DIR, "run_match.py")

# Batch PID prefix so workdirs are identifiable and non-colliding across runs
_BATCH_PID = os.getpid()


# --------------------------------------------------------------------------- #
#  Worker: runs one match via subprocess call to run_match.py                 #
# --------------------------------------------------------------------------- #

# How many extra times to re-run a match that failed for an INFRASTRUCTURE reason
# (engine failed to launch / produced no replay under parallel load) rather than a real
# in-game crash. A genuine algo crash still produces a replay and is NOT retried.
_INFRA_RETRIES = 2


def _is_infra_failure(data: dict) -> bool:
    """True if this result looks like an engine-launch / no-replay transient (duration ~0
    and no replay), NOT a real in-game outcome. Real crashes still write a replay."""
    if not data.get("crashed"):
        return False
    if data.get("replay_path"):
        return False
    err = str(data.get("error", ""))
    return ("No replay file found" in err
            or "Failed to start engine" in err
            or err in ("no output", ""))


def _run_one(args: tuple) -> dict:
    """
    Worker function for the multiprocessing pool.
    args = (index, algo1_dir, algo2_dir, timeout_s)
    Returns the parsed result dict (same schema as run_match.py JSON output).

    Creates an isolated workdir /tmp/tmatch_<batchpid>_<idx> per match to prevent
    parallel workers from grabbing each other's replay files.  The workdir is
    cleaned up in a finally block after the result is parsed.

    Retries up to _INFRA_RETRIES times on an INFRASTRUCTURE transient (engine launch /
    no-replay under heavy parallel load) so a 12-way batch is not flaked by JVM startup
    contention. A genuine in-game crash (which produces a replay) is returned as-is.
    """
    idx, algo1_dir, algo2_dir, timeout_s = args

    data = _run_one_attempt(idx, algo1_dir, algo2_dir, timeout_s)
    attempt = 0
    while _is_infra_failure(data) and attempt < _INFRA_RETRIES:
        attempt += 1
        time.sleep(1.0 * attempt)  # small backoff to let the launch storm subside
        data = _run_one_attempt(idx, algo1_dir, algo2_dir, timeout_s)
    if attempt:
        data["_infra_retries"] = attempt

    data["_pair_index"] = idx
    return data


def _run_one_attempt(idx, algo1_dir, algo2_dir, timeout_s) -> dict:
    """One match attempt (no retry). Same schema as run_match.py JSON output."""
    workdir = f"/tmp/tmatch_{_BATCH_PID}_{idx}_{time.time_ns()}"
    os.makedirs(workdir, exist_ok=True)

    cmd = [
        sys.executable,
        RUN_MATCH_PY,
        algo1_dir,
        algo2_dir,
        "--timeout", str(timeout_s),
        "--workdir", workdir,
    ]

    data: dict
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            # Extra wall-clock margin on top of the match timeout so the worker
            # subprocess itself can do its cleanup before we give up on it.
            timeout=timeout_s + 60,
        )
        stdout = result.stdout.strip()
        if stdout:
            data = json.loads(stdout)
        else:
            data = {
                "winner": 0,
                "turns": 0,
                "p1_health": 0.0,
                "p2_health": 0.0,
                "p1_algo": os.path.basename(algo1_dir.rstrip("/")),
                "p2_algo": os.path.basename(algo2_dir.rstrip("/")),
                "replay_path": "",
                "duration_s": 0.0,
                "crashed": True,
                "error": result.stderr.strip()[-500:] if result.stderr else "no output",
            }
    except subprocess.TimeoutExpired:
        data = {
            "winner": 0,
            "turns": 0,
            "p1_health": 0.0,
            "p2_health": 0.0,
            "p1_algo": os.path.basename(algo1_dir.rstrip("/")),
            "p2_algo": os.path.basename(algo2_dir.rstrip("/")),
            "replay_path": "",
            "duration_s": float(timeout_s + 60),
            "crashed": True,
            "error": "worker_subprocess_timeout",
        }
    except Exception as exc:
        data = {
            "winner": 0,
            "turns": 0,
            "p1_health": 0.0,
            "p2_health": 0.0,
            "p1_algo": os.path.basename(algo1_dir.rstrip("/")),
            "p2_algo": os.path.basename(algo2_dir.rstrip("/")),
            "replay_path": "",
            "duration_s": 0.0,
            "crashed": True,
            "error": str(exc),
        }
    finally:
        # Always clean up the isolated workdir after parsing the result.
        try:
            shutil.rmtree(workdir, ignore_errors=True)
        except Exception:
            pass

    return data


# --------------------------------------------------------------------------- #
#  Aggregate win table                                                         #
# --------------------------------------------------------------------------- #

def build_win_table(results: list[dict]) -> str:
    """
    Build a plain-text win/loss table with mean health margin and mean turns.
    Rows: algo name.  Columns: vs each opponent.
    Cell: W-L (wins as p1 + wins as p2 against that opponent).
    """
    # Per-ordered-pair tracking
    matchup_wins: dict[tuple[str, str], int] = defaultdict(int)
    matchup_total: dict[tuple[str, str], int] = defaultdict(int)
    # For mean health margin: winner_health - loser_health per (winner, loser) ordered pair
    matchup_margin_sum: dict[tuple[str, str], float] = defaultdict(float)
    matchup_turns_sum: dict[tuple[str, str], float] = defaultdict(float)

    algos: set[str] = set()

    for r in results:
        p1 = r.get("p1_algo", "?")
        p2 = r.get("p2_algo", "?")
        winner = r.get("winner", 0)
        p1_health = r.get("p1_health", 0.0)
        p2_health = r.get("p2_health", 0.0)
        turns = r.get("turns", 0)
        algos.add(p1)
        algos.add(p2)

        matchup_total[(p1, p2)] += 1
        matchup_total[(p2, p1)] += 1  # symmetric total

        if winner == 1:
            matchup_wins[(p1, p2)] += 1
            margin = p1_health - p2_health
            matchup_margin_sum[(p1, p2)] += margin
            matchup_turns_sum[(p1, p2)] += turns
        elif winner == 2:
            matchup_wins[(p2, p1)] += 1
            margin = p2_health - p1_health
            matchup_margin_sum[(p2, p1)] += margin
            matchup_turns_sum[(p2, p1)] += turns

    algo_list = sorted(algos)
    total_wins: dict[str, int] = defaultdict(int)
    total_played: dict[str, int] = defaultdict(int)
    total_margin_sum: dict[str, float] = defaultdict(float)
    total_turns_sum: dict[str, float] = defaultdict(float)

    for (row, col), w in matchup_wins.items():
        total_wins[row] += w
        total_margin_sum[row] += matchup_margin_sum[(row, col)]
        total_turns_sum[row] += matchup_turns_sum[(row, col)]
    for (row, col), t in matchup_total.items():
        if row != col:
            total_played[row] += t // 2  # each pair counted twice above

    # Header
    col_w = max(12, max((len(a) for a in algo_list), default=12))
    header = f"{'Algo':<{col_w}}"
    for a in algo_list:
        header += f"  {a[:col_w]:>{col_w}}"
    header += f"  {'Total W':>8}  {'Played':>6}  {'AvgMargin':>10}  {'AvgTurns':>9}"

    sep = "-" * len(header)
    rows = [sep, header, sep]

    for row_algo in algo_list:
        row = f"{row_algo:<{col_w}}"
        for col_algo in algo_list:
            if row_algo == col_algo:
                row += f"  {'—':>{col_w}}"
            else:
                w = matchup_wins.get((row_algo, col_algo), 0)
                t = matchup_total.get((row_algo, col_algo), 0)
                cell = f"{w}/{t}"
                row += f"  {cell:>{col_w}}"
        tw = total_wins[row_algo]
        tp = total_played[row_algo]
        avg_margin = (total_margin_sum[row_algo] / tw) if tw > 0 else 0.0
        avg_turns = (total_turns_sum[row_algo] / tw) if tw > 0 else 0.0
        row += f"  {tw:>8}  {tp:>6}  {avg_margin:>10.2f}  {avg_turns:>9.1f}"
        rows.append(row)

    rows.append(sep)
    return "\n".join(rows)


def print_per_pairing_outcomes(results: list[dict]) -> None:
    """
    Print per-ordered-pairing W/L summary lines so side effects are visible.
    Groups by (p1_algo, p2_algo) ordered pair and shows W/L/Draw counts.
    """
    pairing_wins: dict[tuple[str, str], int] = defaultdict(int)
    pairing_losses: dict[tuple[str, str], int] = defaultdict(int)
    pairing_draws: dict[tuple[str, str], int] = defaultdict(int)
    pairing_total: dict[tuple[str, str], int] = defaultdict(int)

    for r in results:
        p1 = r.get("p1_algo", "?")
        p2 = r.get("p2_algo", "?")
        winner = r.get("winner", 0)
        key = (p1, p2)
        pairing_total[key] += 1
        if winner == 1:
            pairing_wins[key] += 1
        elif winner == 2:
            pairing_losses[key] += 1
        else:
            pairing_draws[key] += 1

    print("Per-ordered-pairing outcomes (p1 perspective):")
    print("-" * 60)
    for key in sorted(pairing_total.keys()):
        p1, p2 = key
        w = pairing_wins[key]
        l = pairing_losses[key]
        d = pairing_draws[key]
        t = pairing_total[key]
        print(f"  {p1} vs {p2}: W={w} L={l} D={d} (of {t})")
    print("-" * 60)


# --------------------------------------------------------------------------- #
#  Main                                                                        #
# --------------------------------------------------------------------------- #

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run Terminal matches in parallel (for big-CPU Linux; NOT for local Mac)."
    )
    parser.add_argument(
        "pairs_file",
        help="JSON file: list of [algo1_dir, algo2_dir] pairs.",
    )
    parser.add_argument(
        "--jobs",
        type=int,
        default=None,
        metavar="N",
        help="Parallel workers (default: os.cpu_count()).",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=900,
        metavar="SECONDS",
        help="Per-match hard timeout in seconds (default: 900).",
    )
    parser.add_argument(
        "--results",
        default="results.jsonl",
        metavar="FILE",
        help="Output JSONL file (default: results.jsonl).",
    )
    args = parser.parse_args()

    with open(args.pairs_file) as f:
        pairs = json.load(f)

    if not isinstance(pairs, list) or not pairs:
        print("ERROR: pairs_file must be a non-empty JSON list of [algo1, algo2] pairs.",
              file=sys.stderr)
        sys.exit(3)

    n_jobs = args.jobs or os.cpu_count() or 4
    total = len(pairs)

    print(f"Running {total} match(es) with {n_jobs} parallel worker(s), "
          f"timeout={args.timeout}s each.")
    print(f"Results → {args.results}")
    print(f"Isolated workdirs: /tmp/tmatch_{_BATCH_PID}_<idx>  (cleaned up per match)")

    # Build worker arg tuples
    work_items = [
        (i, str(pair[0]), str(pair[1]), args.timeout)
        for i, pair in enumerate(pairs)
    ]

    results: list[dict] = []
    t0 = time.time()

    # Open results file for incremental writes
    out_file = open(args.results, "a", buffering=1)  # line-buffered

    try:
        with multiprocessing.Pool(processes=n_jobs) as pool:
            for result in pool.imap_unordered(_run_one, work_items):
                results.append(result)
                out_file.write(json.dumps(result) + "\n")
                out_file.flush()
                done = len(results)
                winner = result.get("winner", 0)
                p1 = result.get("p1_algo", "?")
                p2 = result.get("p2_algo", "?")
                dur = result.get("duration_s", 0.0)
                turns = result.get("turns", 0)
                p1h = result.get("p1_health", 0.0)
                p2h = result.get("p2_health", 0.0)
                crashed_tag = " [CRASHED]" if result.get("crashed") else ""
                winner_name = p1 if winner == 1 else (p2 if winner == 2 else "DRAW")
                print(
                    f"[{done:>4}/{total}] {p1} vs {p2} → winner={winner} ({winner_name}) "
                    f"turns={turns} p1hp={p1h:.1f} p2hp={p2h:.1f} "
                    f"({dur:.1f}s){crashed_tag}"
                )
    finally:
        out_file.close()

    wall = time.time() - t0
    print(f"\nAll {total} matches done in {wall:.1f}s wall time.")
    print()
    print_per_pairing_outcomes(results)
    print()
    print(build_win_table(results))
    print()
    print(f"Full results written to: {os.path.abspath(args.results)}")


if __name__ == "__main__":
    main()
