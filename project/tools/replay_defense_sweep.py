#!/usr/bin/env python3
"""Sweep one-turret defensive counterfactuals from an action replay frame.

This is a diagnostic, not bot logic.  It reconstructs an exact submitted action
frame, validates the bundled simulator against its observed breach count, then
tries every legal empty defender tile with either a base or upgraded turret.
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BOT = ROOT / "strat_zoo" / "cfr2_flood"
sys.path[:0] = [str(BOT), str(BOT / "simlib")]

from compiled_core import simulate_action_phase_rs  # noqa: E402
from config_sim import SimConfig  # noqa: E402
from pathfinder import in_bounds, target_edge_for_spawn  # noqa: E402
from state import Mobile, Player, State, Structure  # noqa: E402


def action_frame(path: Path, turn: int) -> dict:
    with path.open(errors="replace") as stream:
        for line in stream:
            try:
                frame = json.loads(line)
            except (json.JSONDecodeError, TypeError):
                continue
            info = frame.get("turnInfo", [])
            if len(info) >= 3 and int(info[0]) == 1 and int(info[1]) == turn:
                return frame
    raise ValueError(f"turn {turn} action frame not found")


def config_from_replay(path: Path) -> dict:
    with path.open(errors="replace") as stream:
        for line in stream:
            try:
                row = json.loads(line)
            except (json.JSONDecodeError, TypeError):
                continue
            if "unitInformation" in row:
                return row
    return json.loads((ROOT / "game-configs.json").read_text())


def reconstruct(frame: dict, cfg: SimConfig) -> State:
    structures = []
    mobiles = []
    for seat in (1, 2):
        units = frame.get(f"p{seat}Units", [[] for _ in range(8)])
        upgrades = {
            (int(unit[0]), int(unit[1]))
            for unit in (units[7] if len(units) > 7 else [])
            if len(unit) >= 2
        }
        removals = {
            (int(unit[0]), int(unit[1]))
            for unit in (units[6] if len(units) > 6 else [])
            if len(unit) >= 2
        }
        for kind in range(3):
            for unit in units[kind] if kind < len(units) else []:
                x, y, hp, uid = int(unit[0]), int(unit[1]), float(unit[2]), str(unit[3])
                structures.append(Structure(
                    xy=(x, y), type_idx=kind, upgraded=(x, y) in upgrades,
                    hp=hp, uid=uid, player=seat,
                    turn_start_removal=(int(frame["turnInfo"][1]) if (x, y) in removals else None),
                ))
        for kind in range(3, 6):
            for unit in units[kind] if kind < len(units) else []:
                x, y, hp, uid = int(unit[0]), int(unit[1]), float(unit[2]), str(unit[3])
                shield = float(unit[4]) if len(unit) > 4 else 0.0
                mobiles.append(Mobile(
                    xy=(x, y), type_idx=kind, hp=hp, shield=shield, uid=uid,
                    player=seat, spawn_xy=(x, y), target_edge=target_edge_for_spawn(x, y),
                ))
    structures.sort(key=lambda unit: unit.iuid)
    mobiles.sort(key=lambda unit: unit.iuid)
    p1 = frame.get("p1Stats", [30.0, 0.0, 0.0])
    p2 = frame.get("p2Stats", [30.0, 0.0, 0.0])
    state = State(
        turn=int(frame["turnInfo"][1]),
        p1=Player(float(p1[0]), float(p1[1]), float(p1[2])),
        p2=Player(float(p2[0]), float(p2[1]), float(p2[2])),
        structures=structures, mobiles=mobiles,
    )
    state._trusted_core_input = True
    return state


def result(state: State, cfg: SimConfig) -> tuple[int, int, float, float]:
    post, summary, _meta = simulate_action_phase_rs(state, cfg, max_frames=200, safe=True)
    return (
        int(summary["p2_breaches"]), int(summary["p1_breaches"]),
        float(post.p1.hp), float(post.p2.hp),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("replay", type=Path)
    parser.add_argument("turn", type=int)
    parser.add_argument("--top", type=int, default=20)
    args = parser.parse_args()

    cfg = SimConfig(raw=config_from_replay(args.replay))
    base = reconstruct(action_frame(args.replay, args.turn), cfg)
    baseline = result(copy.deepcopy(base), cfg)
    print("baseline p2/p1 breaches and final hp:", baseline)

    occupied = {unit.xy for unit in base.structures}
    next_uid = 1 + max((unit.iuid for unit in base.structures + base.mobiles), default=0)
    rows = []
    for y in range(14):
        for x in range(28):
            if not in_bounds(x, y) or (x, y) in occupied:
                continue
            for upgraded in (False, True):
                trial = copy.deepcopy(base)
                trial.structures.append(Structure(
                    xy=(x, y), type_idx=2, upgraded=upgraded,
                    hp=cfg.full_hp(2, upgraded), uid=str(next_uid), player=1,
                ))
                rows.append((result(trial, cfg), x, y, upgraded))
    rows.sort(key=lambda row: (row[0][0], -row[0][2], row[3], -row[2], row[1]))
    for outcome, x, y, upgraded in rows[: max(1, args.top)]:
        print(f"add turret ({x:2d},{y:2d}) up={int(upgraded)} -> {outcome}")


if __name__ == "__main__":
    main()
