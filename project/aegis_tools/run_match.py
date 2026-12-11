#!/usr/bin/env python3
"""
run_match.py — Run a single Terminal engine match with hard timeout and orphan protection.

Usage:
    python3 run_match.py <algo1_dir> <algo2_dir> [--timeout 900] [--replay-dir /path/to/replays]
                         [--workdir /tmp/some_isolated_dir]

Outputs ONE JSON line to stdout:
    {"winner": 1|2, "turns": N, "p1_health": F, "p2_health": F,
     "p1_algo": "name", "p2_algo": "name", "replay_path": "/abs/path",
     "duration_s": F, "crashed": bool}

Exit codes: 0=success, 1=timeout, 2=engine error, 3=bad args.
"""

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time

# --------------------------------------------------------------------------- #
#  Paths — absolute so this script is runnable from any cwd                   #
# --------------------------------------------------------------------------- #
KIT_ROOT = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "C1GamesStarterKit")
)
ENGINE_JAR = os.path.join(KIT_ROOT, "engine.jar")
LIVE_CONFIG = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "configs", "special.json")
)


# --------------------------------------------------------------------------- #
#  Config management                                                           #
# --------------------------------------------------------------------------- #

def ensure_live_config_in(workdir: str) -> None:
    """
    Stage the canonical live config into <workdir>/game-configs.json.
    Also create <workdir>/replays/ if not present.
    """
    dest = os.path.join(workdir, "game-configs.json")
    shutil.copy2(LIVE_CONFIG, dest)
    replays_sub = os.path.join(workdir, "replays")
    os.makedirs(replays_sub, exist_ok=True)


def prepare_workdir(workdir: str) -> None:
    """
    Set up an isolated engine working directory:
      <workdir>/engine.jar   -> symlink to real ENGINE_JAR
      <workdir>/game-configs.json  <- copy of the canonical live config
      <workdir>/replays/     <- empty dir for this match's replay
    """
    os.makedirs(workdir, exist_ok=True)
    # Symlink to engine.jar
    jar_link = os.path.join(workdir, "engine.jar")
    if not os.path.exists(jar_link):
        os.symlink(ENGINE_JAR, jar_link)
    # Canonical live config + replays subdir
    ensure_live_config_in(workdir)


# --------------------------------------------------------------------------- #
#  Algo dir → absolute run.sh path                                            #
# --------------------------------------------------------------------------- #

def resolve_run_sh(algo_dir: str) -> str:
    algo_dir = os.path.abspath(algo_dir)
    if algo_dir.endswith("run.sh"):
        return algo_dir
    run_sh = os.path.join(algo_dir, "run.sh")
    if not os.path.exists(run_sh):
        print(
            json.dumps({"error": f"run.sh not found in {algo_dir}"}),
            file=sys.stderr,
        )
        sys.exit(3)
    return run_sh


def algo_name(algo_dir: str) -> str:
    """Best-effort algo name: algo.json 'name' field, else directory basename."""
    algo_dir = os.path.abspath(algo_dir)
    if algo_dir.endswith("run.sh"):
        algo_dir = os.path.dirname(algo_dir)
    algo_json = os.path.join(algo_dir, "algo.json")
    if os.path.exists(algo_json):
        try:
            with open(algo_json) as f:
                data = json.load(f)
            if "name" in data:
                return str(data["name"])
        except Exception:
            pass
    return os.path.basename(algo_dir.rstrip("/"))


# --------------------------------------------------------------------------- #
#  Replay parsing                                                              #
# --------------------------------------------------------------------------- #

def find_newest_replay(replays_dir: str, after_mtime: float) -> str | None:
    """Return the newest .replay file in replays_dir with mtime > after_mtime, or None."""
    best_path = None
    best_mtime = after_mtime
    if not os.path.isdir(replays_dir):
        return None
    for fname in os.listdir(replays_dir):
        if not fname.endswith(".replay"):
            continue
        fpath = os.path.join(replays_dir, fname)
        try:
            mt = os.path.getmtime(fpath)
        except OSError:
            continue
        if mt > best_mtime:
            best_mtime = mt
            best_path = fpath
    return best_path


def parse_replay(replay_path: str) -> dict:
    """
    Parse replay JSON-lines format. Final frame (stateType 2) contains 'endStats'.
    Returns dict with keys: winner, turns, p1_health, p2_health, crashed.
    """
    end_frame = None
    last_turn_frame = None

    with open(replay_path, "r") as f:
        for raw_line in f:
            raw_line = raw_line.strip()
            if not raw_line:
                continue
            try:
                frame = json.loads(raw_line)
            except json.JSONDecodeError:
                continue

            turn_info = frame.get("turnInfo")
            if turn_info is None:
                continue

            state_type = turn_info[0] if len(turn_info) > 0 else -1

            if state_type == 2:  # End Game frame
                end_frame = frame
                break

            # Keep track of the last deploy-phase frame for turn count fallback
            if state_type == 0:
                last_turn_frame = frame

    if end_frame is None:
        # Incomplete / crashed replay — fall back to last turn frame
        frame = last_turn_frame
    else:
        frame = end_frame

    if frame is None:
        return {"winner": 0, "turns": 0, "p1_health": 0.0, "p2_health": 0.0, "crashed": True}

    end_stats = frame.get("endStats", {})
    p1_stats = frame.get("p1Stats", [0])
    p2_stats = frame.get("p2Stats", [0])

    # p1Stats[0] / p2Stats[0] is HP remaining (negative if dead)
    p1_health = float(p1_stats[0]) if p1_stats else 0.0
    p2_health = float(p2_stats[0]) if p2_stats else 0.0

    winner = int(end_stats.get("winner", 0))
    if winner == 0:
        # Infer from health
        if p1_health > p2_health:
            winner = 1
        elif p2_health > p1_health:
            winner = 2
        else:
            winner = 0  # true draw / unknown

    turns = int(end_stats.get("turns", frame.get("turnInfo", [0, 0])[1]))

    p1_info = end_stats.get("player1", {})
    p2_info = end_stats.get("player2", {})
    crashed = bool(p1_info.get("crashed", False) or p2_info.get("crashed", False)
                   or p1_info.get("timeout_death", False) or p2_info.get("timeout_death", False))

    return {
        "winner": winner,
        "turns": turns,
        "p1_health": p1_health,
        "p2_health": p2_health,
        "crashed": crashed,
    }


# --------------------------------------------------------------------------- #
#  Process-group kill helpers (no orphans)                                    #
# --------------------------------------------------------------------------- #

def kill_pgid(pgid: int) -> None:
    """Send SIGKILL to the entire process group; ignore errors."""
    try:
        os.killpg(pgid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        pass


def sweep_orphans(marker_args: list[str]) -> None:
    """
    Final sweep: kill any remaining processes whose argv contains all marker_args.
    Uses /bin/ps (stdlib-only, no psutil).
    """
    try:
        result = subprocess.run(
            ["/bin/ps", "-eo", "pid,args"],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except Exception:
        return

    for line in result.stdout.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) < 2:
            continue
        pid_str, args_str = parts
        if all(m in args_str for m in marker_args):
            try:
                pid = int(pid_str)
                if pid == os.getpid():
                    continue
                os.kill(pid, signal.SIGKILL)
            except (ValueError, ProcessLookupError, PermissionError, OSError):
                pass


# --------------------------------------------------------------------------- #
#  Main match runner                                                           #
# --------------------------------------------------------------------------- #

def run_match(
    algo1_dir: str,
    algo2_dir: str,
    timeout_s: int = 900,
    replay_dir: str | None = None,
    workdir: str | None = None,
) -> dict:
    """Run one match. Returns result dict (same schema as the JSON output line).

    The engine runs isolated in the supplied directory, or a temporary directory when
    none is supplied:
      - engine.jar symlink, game-configs.json, and replays/ subdir are set up there.
      - Replay is discovered only from <workdir>/replays/.
    This helper never writes a persistent config into the StarterKit directory.
    """

    run_sh1 = resolve_run_sh(algo1_dir)
    run_sh2 = resolve_run_sh(algo2_dir)
    name1 = algo_name(algo1_dir)
    name2 = algo_name(algo2_dir)

    if workdir is None:
        workdir = tempfile.mkdtemp(prefix="terminal-match-")
    prepare_workdir(workdir)
    engine_cwd = workdir
    effective_replays_dir = os.path.join(workdir, "replays")
    # Use the symlinked engine.jar inside the workdir so the engine's cwd resolves
    # game-configs.json and replays/ locally.
    engine_jar_path = os.path.join(workdir, "engine.jar")

    # Snapshot mtime watermark before launch to identify new replay
    before_start = time.time() - 1.0  # 1s buffer to handle clock skew

    cmd = ["java", "-jar", engine_jar_path, "work", run_sh1, run_sh2]
    # Marker strings for orphan sweep — unique enough to identify this engine run
    orphan_markers = ["engine.jar", "work", run_sh1]

    # Child env: the engine spawns each algo (python3) inheriting this env. When many
    # concurrent matches share one algo dir, two python processes can race writing the
    # same __pycache__/*.pyc, corrupting it → a turn-0 double crash. Disabling bytecode
    # caching removes the shared write target entirely (and a per-match cache prefix as a
    # belt-and-braces fallback isolates any cache the interpreter still wants to write).
    child_env = dict(os.environ)
    child_env["PYTHONDONTWRITEBYTECODE"] = "1"
    child_env["PYTHONPYCACHEPREFIX"] = os.path.join(workdir, "__pycache_iso__")

    proc = None
    pgid = None
    timed_out = False
    engine_exit_code = 0
    t0 = time.time()

    try:
        proc = subprocess.Popen(
            cmd,
            cwd=engine_cwd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=child_env,
            start_new_session=True,  # new process group → we can killpg the whole tree
        )
        pgid = os.getpgid(proc.pid)

        try:
            proc.wait(timeout=timeout_s)
            engine_exit_code = proc.returncode
        except subprocess.TimeoutExpired:
            timed_out = True
            engine_exit_code = -9
    except Exception as exc:
        # Engine failed to start
        print(json.dumps({"error": f"Failed to start engine: {exc}"}), file=sys.stderr)
        sys.exit(2)
    finally:
        # Kill the process group regardless of how we got here
        if pgid is not None:
            kill_pgid(pgid)
        # Final orphan sweep
        sweep_orphans(orphan_markers)

    duration_s = time.time() - t0

    if timed_out:
        print(json.dumps({"error": "Match timed out", "timeout_s": timeout_s}), file=sys.stderr)
        sys.exit(1)

    # Find replay produced during this run
    replay_path = find_newest_replay(effective_replays_dir, before_start)

    if replay_path is None:
        print(
            json.dumps({"error": "No replay file found", "replays_dir": effective_replays_dir}),
            file=sys.stderr,
        )
        sys.exit(2)

    parsed = parse_replay(replay_path)

    result = {
        "winner": parsed["winner"],
        "turns": parsed["turns"],
        "p1_health": parsed["p1_health"],
        "p2_health": parsed["p2_health"],
        "p1_algo": name1,
        "p2_algo": name2,
        "replay_path": os.path.abspath(replay_path),
        "duration_s": round(duration_s, 2),
        "crashed": parsed["crashed"],
    }
    return result


# --------------------------------------------------------------------------- #
#  Entry point                                                                 #
# --------------------------------------------------------------------------- #

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run one Terminal engine match and emit a single JSON result line."
    )
    parser.add_argument("algo1_dir", help="Directory of algo 1 (must contain run.sh)")
    parser.add_argument("algo2_dir", help="Directory of algo 2 (must contain run.sh)")
    parser.add_argument(
        "--timeout",
        type=int,
        default=900,
        metavar="SECONDS",
        help="Hard timeout in seconds (default: 900). Match is killed on expiry.",
    )
    parser.add_argument(
        "--replay-dir",
        default=None,
        metavar="DIR",
        help="Directory to look for replays (default: C1GamesStarterKit/replays/). "
             "Ignored when --workdir is given.",
    )
    parser.add_argument(
        "--workdir",
        default=None,
        metavar="DIR",
        help=(
            "Isolated working directory for this match. When given, the engine runs with "
            "cwd=<workdir>, which is set up with a symlink to engine.jar, a copy of the "
             "canonical live game-configs.json, and an empty replays/ subdir. Replay discovery "
            "uses only <workdir>/replays/. Use this in parallel-batch mode to avoid "
            "workers grabbing each other's replays."
        ),
    )
    args = parser.parse_args()

    result = run_match(
        algo1_dir=args.algo1_dir,
        algo2_dir=args.algo2_dir,
        timeout_s=args.timeout,
        replay_dir=args.replay_dir,
        workdir=args.workdir,
    )
    print(json.dumps(result))


if __name__ == "__main__":
    main()
