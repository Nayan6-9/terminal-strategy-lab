"""Replay parsing for C1 Terminal .replay files.

Replay format (verified against real engine output):
  - Newline-delimited JSON with leading blank line(s).
  - First non-empty line = the config the engine actually used.
  - Middle lines = frames: turnInfo=[stateType,turn,actionFrame,frameCount],
    p1Stats/p2Stats=[health,SP,MP,time], p1Units/p2Units indexed [FF,EF,DF,PI,EI,SI,RM],
    events={spawn,move,attack,damage,death,breach,selfDestruct,shield,melee}.
  - Last line contains endStats{winner, turns, frames, duration, player1{}, player2{}}.
"""
from __future__ import annotations
import json
from pathlib import Path

UNIT_ORDER = ["FF", "EF", "DF", "PI", "EI", "SI", "RM", "UP"]


def iter_lines(path):
    with open(path) as f:
        for line in f:
            line = line.strip()
            if line:
                yield line


def parse_replay(path):
    """Parse a replay into a structured summary. Robust to partial/crashed replays."""
    path = Path(path)
    lines = list(iter_lines(path))
    if not lines:
        return {"ok": False, "error": "empty replay", "path": str(path)}

    config = None
    end = None
    frames = 0
    deploy_frames = 0
    # health trajectory sampled at each deploy frame (turn start)
    health_traj = []  # (turn, p1_health, p2_health)
    breaches = []     # (turn, [x,y], scored_by)  scored_by: 1=p1 unit scored, 2=p2 unit scored
    last_stats = None

    for i, line in enumerate(lines):
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            continue
        if i == 0 and "unitInformation" in d:
            config = d
            continue
        if "endStats" in d:
            end = d["endStats"]
        if "turnInfo" not in d:
            continue
        frames += 1
        ti = d["turnInfo"]
        state_type = int(ti[0]) if len(ti) > 0 else None
        turn = int(ti[1]) if len(ti) > 1 else None
        p1 = d.get("p1Stats"); p2 = d.get("p2Stats")
        if p1 and p2:
            last_stats = (turn, float(p1[0]), float(p2[0]))
        if state_type == 0:  # deploy frame = turn boundary
            deploy_frames += 1
            if p1 and p2:
                health_traj.append((turn, float(p1[0]), float(p2[0])))
        # breaches (scoring events)
        ev = d.get("events", {})
        for b in ev.get("breach", []):
            # b = [location, damage?, unitType?, unitId?, unitOwner, ...]; owner index 4 (1=p1,2=p2)
            loc = b[0] if b else None
            owner = b[4] if len(b) > 4 else None
            if turn is not None and loc is not None:
                breaches.append((turn, loc, owner))

    result = {
        "ok": True,
        "path": str(path),
        "config_startHP": (config or {}).get("resources", {}).get("startingHP"),
        "frames": frames,
        "deploy_frames": deploy_frames,
        "health_traj": health_traj,
        "final_health": (last_stats[1], last_stats[2]) if last_stats else (None, None),
        "breaches": breaches,
    }
    if end:
        result.update({
            "winner": end.get("winner"),          # 1 or 2
            "turns": end.get("turns"),
            "duration_ms": end.get("duration"),
            "p1": _player_stats(end.get("player1", {})),
            "p2": _player_stats(end.get("player2", {})),
        })
    else:
        result["winner"] = None
        result["incomplete"] = True
    return result


def _player_stats(p):
    return {
        "name": p.get("name"),
        "points_scored": p.get("points_scored"),
        "crashed": p.get("crashed"),
        "timeout_death": p.get("timeout_death"),
        "computation_time_ms": p.get("total_computation_time"),
        "sp_spent": p.get("stationary_resource_spent"),
        "mp_spent": p.get("dynamic_resource_spent"),
        "mp_spoiled": p.get("dynamic_resource_spoiled"),
        "sp_left": p.get("stationary_resource_left_on_board"),
        "mp_destroyed": p.get("dynamic_resource_destroyed"),
        "time_damage_taken": p.get("time_damage_taken"),
    }


if __name__ == "__main__":
    import sys
    for p in sys.argv[1:]:
        r = parse_replay(p)
        print(json.dumps({k: v for k, v in r.items() if k not in ("health_traj", "breaches")}, indent=2))
        print(f"  breaches: {len(r.get('breaches', []))}  final_health: {r.get('final_health')}")
