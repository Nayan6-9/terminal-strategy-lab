#!/usr/bin/env python3
"""Deterministic captured-state breach oracle for real Terminal loss replays.

The oracle deliberately evaluates one recorded action phase rather than trying
to replay both adaptive bots.  It reconstructs the public pre-action board at
the first terminal pure-scout wave, applies the recorded deploys, then resolves
that wave with the bundled cfr2_edge parity simulator.  Extra operations are
base-turret builds only and are applied after the captured v3 plan, so the
comparison is exactly ``v3`` versus ``v3 + circuit-breaker suffix``.

Usage:
    python3 tools/captured_breach_oracle.py LOSS.replay
    python3 tools/captured_breach_oracle.py LOSS.replay --extra 24,12
    python3 tools/captured_breach_oracle.py LOSS.replay --breaker-suffix

``--extra`` accepts one or more ``x,y`` coordinates; semicolon-separated
coordinates are also accepted.  The tool emits deterministic JSON suitable for
the circuit-breaker report or a batch script.
"""
from __future__ import annotations

import argparse
import copy
import json
import struct
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


ROOT = Path(__file__).resolve().parents[1]
SIM_DIR = ROOT / "strat_zoo" / "cfr2_edge" / "simlib"
if str(SIM_DIR) not in sys.path:
    sys.path.insert(0, str(SIM_DIR))

from config_sim import SimConfig  # noqa: E402
from pathfinder import in_bounds, target_edge_for_spawn  # noqa: E402
from simulator import DEATH_EPS, Simulator  # noqa: E402
from state import MOBILE_IDXS, STRUCTURE_IDXS, Mobile, Player, State, Structure  # noqa: E402


TURRET = 2
SCOUT = 3
UPGRADE = 7
REMOVAL = 6
_BREAKER_SUFFIX = {
    (0, 13): (3, 12), (27, 13): (23, 12),
    (13, 0): (16, 2), (14, 0): (15, 2),
    (18, 4): (20, 7), (19, 5): (20, 8),
}
_ACTIVE_CAPTURE = None


def _units(frame, player):
    units = list(frame.get(f"p{player}Units") or [])
    while len(units) < 8:
        units.append([])
    return units


def _uid_key(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return -1


def _load_replay(path):
    config = None
    frames = []
    end = None
    with Path(path).open() as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if config is None and "unitInformation" in record:
                config = record
            if "turnInfo" in record and "p1Stats" in record and "p2Stats" in record:
                frames.append(record)
            if "endStats" in record:
                end = record["endStats"]
    if config is None:
        raise ValueError("replay has no embedded game configuration")
    if not frames:
        raise ValueError("replay has no state frames")
    return config, frames, end or {}


def _turn_frames(frames):
    turns = {}
    for frame in frames:
        info = frame.get("turnInfo") or []
        if len(info) < 2:
            continue
        try:
            phase, turn = int(info[0]), int(info[1])
        except (TypeError, ValueError):
            continue
        bundle = turns.setdefault(turn, {"deploy": None, "action": []})
        if phase == 0:
            bundle["deploy"] = frame
        elif phase == 1:
            bundle["action"].append(frame)
    for bundle in turns.values():
        bundle["action"].sort(key=lambda frame: int((frame.get("turnInfo") or [0, 0, 0])[2]))
    return turns


def _winner(end, frames):
    try:
        winner = int(end.get("winner"))
        if winner in (1, 2):
            return winner
    except (TypeError, ValueError):
        pass
    last = frames[-1]
    p1, p2 = float(last["p1Stats"][0]), float(last["p2Stats"][0])
    return 1 if p1 > p2 else 2


def _events_for_turn(bundle):
    """Unique spawns/breaches for one action phase, preserving frame order."""
    spawns, breaches = [], []
    seen_spawns, seen_breaches = set(), set()
    for frame in bundle["action"]:
        events = frame.get("events") or {}
        for event in events.get("spawn", ()):
            if len(event) < 4:
                continue
            try:
                xy, unit, uid, player = event[:4]
                key = (str(uid), int(unit), int(player))
                normalized = ((int(xy[0]), int(xy[1])), int(unit), str(uid), int(player))
            except (TypeError, ValueError, IndexError):
                continue
            if key not in seen_spawns:
                seen_spawns.add(key)
                spawns.append(normalized)
        for event in events.get("breach", ()):
            if len(event) < 5:
                continue
            try:
                xy, _damage, unit, uid, player = event[:5]
                normalized = ((int(xy[0]), int(xy[1])), int(unit), str(uid), int(player))
                key = (normalized[0], normalized[2], normalized[3])
            except (TypeError, ValueError, IndexError):
                continue
            if key not in seen_breaches:
                seen_breaches.add(key)
                breaches.append(normalized)
    return spawns, breaches


def _select_turn(turns, attacker, defender, requested_turn=None):
    """Select the first terminal all-scout wave, or validate ``--turn``."""
    candidates = [int(requested_turn)] if requested_turn is not None else sorted(turns)
    for turn in candidates:
        bundle = turns.get(turn)
        if not bundle or not bundle["deploy"] or not bundle["action"]:
            continue
        spawns, breaches = _events_for_turn(bundle)
        attacker_mobiles = [event for event in spawns if event[3] == attacker and event[1] in MOBILE_IDXS]
        scout_ids = {event[2] for event in attacker_mobiles if event[1] == SCOUT}
        only_scouts = bool(scout_ids) and len(scout_ids) == len(attacker_mobiles)
        scored = [event for event in breaches if event[3] == attacker and event[1] == SCOUT
                  and event[2] in scout_ids]
        hp_end = float(bundle["action"][-1][f"p{defender}Stats"][0])
        if only_scouts and scored and (requested_turn is not None or hp_end <= 0.0):
            return turn, scout_ids, scored
    if requested_turn is not None:
        raise ValueError(f"turn {requested_turn} is not a breaching pure-scout action phase")
    raise ValueError("no terminal pure-scout breach wave found")


def _removal_starts(turns):
    starts, prior = {}, set()
    for turn in sorted(turns):
        deploy = turns[turn]["deploy"]
        if deploy is None:
            continue
        marked = set()
        for player in (1, 2):
            for entry in _units(deploy, player)[REMOVAL]:
                try:
                    marked.add((int(entry[0]), int(entry[1])))
                except (TypeError, ValueError, IndexError):
                    continue
        for xy in marked:
            if xy not in prior and xy not in starts:
                starts[xy] = turn
        for xy in tuple(starts):
            if xy not in marked:
                del starts[xy]
        prior = marked
    return starts


def _float32(value):
    return struct.unpack("f", struct.pack("f", float(value)))[0]


def _rehydrate_state(bundle, cfg, turn, removal_starts):
    """Construct exact pre-action state from deploy-frame HP plus action0 deploys."""
    deploy, action = bundle["deploy"], bundle["action"]
    action0 = action[0]
    by_pos = {}
    for player in (1, 2):
        units = _units(deploy, player)
        upgraded = {str(entry[3]) for entry in units[UPGRADE] if len(entry) >= 4}
        for unit in STRUCTURE_IDXS:
            for entry in units[unit]:
                try:
                    xy = (int(entry[0]), int(entry[1]))
                    uid = str(entry[3])
                    by_pos[xy] = Structure(xy=xy, type_idx=unit, upgraded=uid in upgraded,
                                           hp=float(entry[2]), uid=uid, player=player)
                except (TypeError, ValueError, IndexError):
                    continue
    action0_spawns, _unused_breaches = _events_for_turn({"action": [action0]})
    for xy, unit, uid, player in action0_spawns:
        if unit in STRUCTURE_IDXS:
            by_pos[xy] = Structure(xy=xy, type_idx=unit, upgraded=False,
                                   hp=cfg.full_hp(unit, False), uid=uid, player=player)
        elif unit == UPGRADE:
            current = by_pos.get(xy)
            if current is None:
                continue
            current_max = cfg.full_hp(current.type_idx, False)
            upgraded_max = cfg.full_hp(current.type_idx, True)
            by_pos[xy] = Structure(
                xy=xy, type_idx=current.type_idx, upgraded=True,
                hp=_float32(current.hp + upgraded_max - current_max), uid=uid,
                player=current.player)
    marked = set()
    for player in (1, 2):
        for entry in _units(action0, player)[REMOVAL]:
            try:
                marked.add((int(entry[0]), int(entry[1])))
            except (TypeError, ValueError, IndexError):
                continue
    for xy, structure in by_pos.items():
        if xy in marked:
            structure.turn_start_removal = removal_starts.get(xy, turn)

    all_spawns, _unused_breaches = _events_for_turn(bundle)
    mobiles = []
    for xy, unit, uid, player in all_spawns:
        if unit not in MOBILE_IDXS:
            continue
        mobiles.append(Mobile(
            xy=xy, type_idx=unit, hp=cfg.full_hp(unit, False), shield=0.0, uid=uid,
            player=player, spawn_xy=xy, target_edge=target_edge_for_spawn(*xy)))
    mobiles.sort(key=lambda mobile: _uid_key(mobile.uid))
    structures = sorted(by_pos.values(), key=lambda structure: _uid_key(structure.uid))
    p1, p2 = action0["p1Stats"], action0["p2Stats"]
    return State(
        turn=turn,
        p1=Player(hp=float(p1[0]), sp=float(p1[1]), mp=float(p1[2])),
        p2=Player(hp=float(p2[0]), sp=float(p2[1]), mp=float(p2[2])),
        structures=structures, mobiles=mobiles)


@dataclass
class CapturedState:
    path: str
    turn: int
    config: SimConfig
    state: State
    attacker: int
    defender: int
    scout_ids: frozenset[str]
    scout_spawns: tuple[tuple[int, int], ...]
    recorded_breaches: tuple[tuple[int, int], ...]


class _TileCountingSimulator(Simulator):
    """Parity simulator with an observation hook before its native breach pass."""
    def __init__(self, state, cfg, selected_scout_ids, *args, **kwargs):
        super().__init__(state, cfg, *args, **kwargs)
        self.selected_scout_ids = set(selected_scout_ids)
        self.selected_breaches = []

    def system_breach(self):
        for mobile in self.st.mobiles:
            if (mobile.uid in self.selected_scout_ids and mobile.type_idx == SCOUT
                    and not mobile.breached and mobile.hp > DEATH_EPS
                    and mobile.finished_navigating and mobile.reached_target):
                self.selected_breaches.append(tuple(mobile.xy))
        super().system_breach()


def _apply_extra_ops(state, capture, extra_ops):
    """Validate and append only affordable base-DF builds for the defender."""
    occupied = {tuple(structure.xy) for structure in state.structures}
    requested = []
    for op in extra_ops or ():
        try:
            kind, unit, x, y = op[:4]
            xy = (int(x), int(y))
        except (TypeError, ValueError, IndexError):
            raise ValueError(f"invalid extra operation: {op!r}")
        if kind != "build" or int(unit) != TURRET:
            raise ValueError("oracle extras must be base-turret ('build', 2, x, y) operations")
        if not in_bounds(*xy) or xy in occupied or xy in requested:
            raise ValueError(f"extra turret tile is invalid or occupied: {xy}")
        requested.append(xy)
    cost = float(capture.config.stat(TURRET, False).cost_sp)
    player = state.player(capture.defender)
    if cost <= 0.0 or player.sp + 1.0e-9 < cost * len(requested):
        raise ValueError("captured defender has insufficient SP for requested base turrets")
    next_uid = max([_uid_key(structure.uid) for structure in state.structures]
                   + [_uid_key(mobile.uid) for mobile in state.mobiles] + [0]) + 1
    for xy in requested:
        state.structures.append(Structure(
            xy=xy, type_idx=TURRET, upgraded=False,
            hp=capture.config.full_hp(TURRET, False), uid=str(next_uid),
            player=capture.defender))
        next_uid += 1
    state.structures.sort(key=lambda structure: _uid_key(structure.uid))
    player.sp = round(player.sp - cost * len(requested), 4)
    return requested


def breach_margin(our_structs, extra_ops, *, capture=None):
    """Resolve the active captured wave and return selected-scout breach/survivor metrics.

    ``our_structs`` is normally ``capture.state.structures`` and is an explicit
    parameter so callers can vary the public stationary board.  ``extra_ops``
    is a candidate base-turret suffix.  When called by the CLI, ``capture`` is
    provided; an active capture is retained for interactive use of the exact
    two-argument API requested by the work order.
    """
    current = capture or _ACTIVE_CAPTURE
    if current is None:
        raise RuntimeError("load a capture first or pass capture=...")
    state = copy.deepcopy(current.state)
    state.structures = copy.deepcopy(list(our_structs))
    applied = _apply_extra_ops(state, current, extra_ops)
    sim = _TileCountingSimulator(state, current.config, current.scout_ids,
                                 max_frames=200, trace=False)
    post = sim.run()
    survivors = sorted(
        mobile.uid for mobile in post.mobiles
        if mobile.uid in current.scout_ids and mobile.type_idx == SCOUT)
    by_tile = Counter(sim.selected_breaches)
    return {
        "breaches": int(sum(by_tile.values())),
        "breaches_by_tile": {f"{x},{y}": by_tile[(x, y)] for x, y in sorted(by_tile)},
        "survivors": len(survivors),
        "survivor_ids": survivors,
        "frames": sim.frame,
        "extra_ops_applied": [["build", "DF", x, y] for x, y in applied],
        "backend": "python-parity",
    }


def capture_replay(path, turn=None):
    """Load a real replay and capture its qualifying terminal scout action."""
    global _ACTIVE_CAPTURE
    raw_config, frames, end = _load_replay(path)
    turns = _turn_frames(frames)
    attacker = _winner(end, frames)
    defender = 3 - attacker
    selected_turn, scout_ids, recorded = _select_turn(turns, attacker, defender, turn)
    cfg = SimConfig(raw=raw_config)
    state = _rehydrate_state(turns[selected_turn], cfg, selected_turn, _removal_starts(turns))
    # The requested oracle threat is the recorded enemy scout wave.  Retain
    # defender mobiles from its v3 action (e.g. interceptor screen), but no
    # unrelated attacker mobile can enter because qualifying waves are pure.
    state.mobiles = [mobile for mobile in state.mobiles
                     if mobile.player != attacker or mobile.uid in scout_ids]
    all_spawns, _unused_breaches = _events_for_turn(turns[selected_turn])
    scout_spawns = tuple(xy for xy, unit, uid, player in all_spawns
                         if player == attacker and unit == SCOUT and uid in scout_ids)
    _ACTIVE_CAPTURE = CapturedState(
        path=str(Path(path)), turn=selected_turn, config=cfg, state=state,
        attacker=attacker, defender=defender, scout_ids=frozenset(scout_ids),
        scout_spawns=scout_spawns,
        recorded_breaches=tuple(xy for xy, _unit, _uid, _player in recorded))
    return _ACTIVE_CAPTURE


def _parse_extra(values: Iterable[str]):
    ops = []
    for value in values or ():
        for chunk in str(value).split(";"):
            chunk = chunk.strip()
            if not chunk:
                continue
            parts = [piece.strip() for piece in chunk.split(",")]
            if len(parts) != 2:
                raise ValueError(f"extra must be x,y (got {chunk!r})")
            ops.append(("build", TURRET, int(parts[0]), int(parts[1])))
    return ops


def _local_tile(xy, defender):
    """Map absolute replay coordinates to the defender's live bottom frame."""
    return xy if defender == 1 else (27 - xy[0], 27 - xy[1])


def _absolute_tile(xy, defender):
    return xy if defender == 1 else (27 - xy[0], 27 - xy[1])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("replay", help="real-loss .replay path")
    parser.add_argument("--turn", type=int, help="capture a specific pure-scout action turn")
    parser.add_argument("--extra", action="append", default=[], metavar="X,Y",
                        help="base DF addition; may be repeated or semicolon separated")
    parser.add_argument("--breaker-suffix", action="store_true",
                        help="add this capture's configured fixed circuit-breaker suffix")
    parser.add_argument("--pretty", action="store_true", help="indent JSON output")
    args = parser.parse_args(argv)
    try:
        capture = capture_replay(args.replay, args.turn)
        extra = _parse_extra(args.extra)
        if args.breaker_suffix:
            tile = capture.recorded_breaches[0] if capture.recorded_breaches else None
            suffix = _BREAKER_SUFFIX.get(_local_tile(tile, capture.defender)) if tile else None
            if suffix is None:
                raise ValueError(f"no fixed circuit-breaker suffix for recorded tile {tile}")
            absolute = _absolute_tile(suffix, capture.defender)
            extra.append(("build", TURRET, absolute[0], absolute[1]))
        before = breach_margin(capture.state.structures, (), capture=capture)
        after = breach_margin(capture.state.structures, extra, capture=capture)
        result = {
            "replay": capture.path,
            "turn": capture.turn,
            "attacker": capture.attacker,
            "defender": capture.defender,
            "recorded_wave": {
                "scouts": len(capture.scout_ids),
                "spawn_tiles": {
                    f"{x},{y}": count
                    for (x, y), count in sorted(Counter(capture.scout_spawns).items())
                },
                "breaches_by_tile": {
                    f"{x},{y}": count
                    for (x, y), count in sorted(Counter(capture.recorded_breaches).items())
                },
            },
            "captured_resources": {
                "defender_sp": capture.state.player(capture.defender).sp,
                "defender_mp": capture.state.player(capture.defender).mp,
            },
            "before": before,
            "after": after,
            "breach_margin": {
                "breaches_reduced": before["breaches"] - after["breaches"],
                "survivors_reduced": before["survivors"] - after["survivors"],
            },
        }
        print(json.dumps(result, indent=2 if args.pretty else None, sort_keys=True))
        return 0
    except (OSError, ValueError, KeyError) as exc:
        print(json.dumps({"error": str(exc), "replay": str(args.replay)}, sort_keys=True))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
