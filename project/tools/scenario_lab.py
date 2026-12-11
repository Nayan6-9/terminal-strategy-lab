"""Scenario lab: run controlled experiments on the real engine.

Build two scripted algos from scenario dicts, run a match, and return the full frame stream so
you can inspect EXACT engine behavior (pathing, targeting, damage order, self-destruct, shields,
resource generation). This is ground truth for verifying mechanics and validating the simulator.

Usage (as a library):
    from scenario_lab import run_scenario, frames_of
    rep = run_scenario(p1_scenario, p2_scenario, name="path_test")
    for fr in frames_of(rep):   # each fr is the parsed JSON of one frame
        ...

CLI:
    python tools/scenario_lab.py examples   # writes a couple of example experiments and prints frames
"""
from __future__ import annotations
import os
import sys
import json
import shutil
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTED = ROOT / "tools" / "scripted_algo"
SCRATCH = ROOT / "tools" / "_scratch"
sys.path.insert(0, str(ROOT / "engine"))
from harness import run_match, DEFAULT_CONFIG  # noqa: E402


def _build_algo_dir(scenario: dict, dst: Path):
    if dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True)
    # copy gamelib + run.sh + algo_strategy + algo.json, write scenario.json
    shutil.copytree(SCRIPTED / "gamelib", dst / "gamelib")
    for f in ("run.sh", "algo_strategy.py", "algo.json"):
        shutil.copy(SCRIPTED / f, dst / f)
    (dst / "scenario.json").write_text(json.dumps(scenario))
    return dst


def run_scenario(p1_scenario: dict, p2_scenario: dict, name: str = None,
                 config_path: Path = DEFAULT_CONFIG, timeout: int = 120) -> str:
    """Run a controlled match. Returns the replay path."""
    name = name or time.strftime("scn-%Y%m%d-%H%M%S")
    base = SCRATCH / name
    a1 = _build_algo_dir(p1_scenario, base / "p1")
    a2 = _build_algo_dir(p2_scenario, base / "p2")
    res = run_match(a1, a2, base / "work", config_path=config_path, timeout=timeout)
    if not res.get("replay"):
        raise RuntimeError(f"scenario produced no replay: {res.get('error')}\n{res.get('err_tail','')}")
    return res["replay"]


def frames_of(replay_path):
    """Yield parsed JSON of each frame (skips the config line and blanks)."""
    first = True
    with open(replay_path) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            d = json.loads(line)
            if first and "unitInformation" in d:
                first = False
                continue
            first = False
            yield d


def action_frames_for_turn(replay_path, turn):
    """Return the list of ACTION frames (stateType==1) belonging to a given turn number."""
    out = []
    for fr in frames_of(replay_path):
        ti = fr.get("turnInfo", [])
        if len(ti) >= 2 and int(ti[0]) == 1 and int(ti[1]) == turn:
            out.append(fr)
    return out


def summarize_units(frame):
    """Compact view of all units in a frame: {player: {shorthand: [[x,y,hp],...]}}"""
    order = ["FF", "EF", "DF", "PI", "EI", "SI", "RM", "UP"]
    out = {}
    for pk in ("p1Units", "p2Units"):
        d = {}
        for i, group in enumerate(frame.get(pk, [])):
            if group:
                d[order[i]] = [[u[0], u[1], u[2]] for u in group]
        out[pk] = d
    return out


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "examples":
        # Example 1: place a lone turret, opponent sends scouts down one lane — observe targeting/damage.
        p1 = {"turns": {"0": {"build": [["DF", [13, 11]]], "upgrade": [[13, 11]]}}, "default": {}}
        p2 = {"turns": {"1": {"deploy": [["PI", [14, 0], 5]]}}, "default": {}}
        rep = run_scenario(p1, p2, name="ex_turret_vs_scouts")
        print("replay:", rep)
        afs = action_frames_for_turn(rep, 1)
        print(f"turn 1 action frames: {len(afs)}")
        for k, fr in enumerate(afs[:6]):
            ev = fr.get("events", {})
            print(f" frame {k}: attacks={len(ev.get('attack',[]))} damage={len(ev.get('damage',[]))} "
                  f"deaths={len(ev.get('death',[]))} moves={len(ev.get('move',[]))}")
    else:
        print(__doc__)
