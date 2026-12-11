"""Deterministic captured-state harness over the real local action-phase simulator."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from statistics import mean

from .actions import Build, Deploy, Macro, Remove, Upgrade
from .catalog import by_name, catalog
from .resolver import ResolvedMacro, resolve_macro
from .sim_support import Mobile, Player, SimConfig, State, Structure, target_edge_for_spawn, simulate_action_phase


@dataclass(frozen=True)
class Capture:
    cfg_path: str
    turn: int
    sp: float
    mp: float


def capture_resources(cfg: SimConfig, turn: int = 12) -> Capture:
    """Create a reproducible pre-action resource snapshot from config economy only."""
    sp = float(cfg.cfg.starting_sp) + float(turn) * float(cfg.sp_per_round)
    mp = float(cfg.project_mp(cfg.cfg.starting_mp, 0, turn))
    return Capture(str(cfg.cfg.path or "<raw>"), turn, round(sp, 4), round(mp, 4))


def _empty_state(cfg: SimConfig, capture: Capture) -> State:
    hp = float(cfg.starting_hp)
    return State(capture.turn,
                 Player(hp, capture.sp, capture.mp),
                 Player(hp, capture.sp, capture.mp), [], [])


def resolve_sides(cfg: SimConfig, capture: Capture, our: Macro, opponent: Macro):
    """Resolve both sides independently, then combine their applied operations."""
    probe = _empty_state(cfg, capture)
    ours = resolve_macro(our, probe, cfg, player=1)
    enemy = resolve_macro(opponent, probe, cfg, player=2)
    return ours, enemy


def _structures(cfg: SimConfig, resolved: ResolvedMacro, player: int, start_uid: int):
    out = []
    uid = start_uid
    from .geometry import canonical_to_absolute
    for action in resolved.defense:
        if not isinstance(action, Build):
            if isinstance(action, Upgrade):
                absolute = canonical_to_absolute(action.xy, player)
                target = next((s for s in out if s.xy == absolute), None)
                if target is not None and not target.upgraded:
                    base = cfg.stat(target.type_idx, False)
                    target.upgraded = True
                    target.hp += cfg.full_hp(target.type_idx, True) - base.health
            elif isinstance(action, Remove):
                absolute = canonical_to_absolute(action.xy, player)
                out = [s for s in out if s.xy != absolute]
            continue
        out.append(Structure(
            xy=canonical_to_absolute(action.xy, player), type_idx=action.unit,
            upgraded=False, hp=cfg.full_hp(action.unit, False), uid=str(uid), player=player))
        uid += 1
    return out


def _mobiles(cfg: SimConfig, resolved: ResolvedMacro, player: int, start_uid: int):
    out = []
    uid = start_uid
    from .geometry import canonical_to_absolute
    for action in resolved.offense:
        if not isinstance(action, Deploy):
            continue
        spawn = canonical_to_absolute(action.spawn, player)
        for _ in range(action.count):
            out.append(Mobile(
                xy=spawn, type_idx=action.unit, hp=cfg.full_hp(action.unit, False), shield=0.0,
                uid=str(uid), player=player, spawn_xy=spawn,
                target_edge=target_edge_for_spawn(*spawn)))
            uid += 1
    return out


def run_capture(cfg: SimConfig, capture: Capture, our: Macro, opponent: Macro) -> dict:
    ours, enemy = resolve_sides(cfg, capture, our, opponent)
    structures = _structures(cfg, ours, 1, 1) + _structures(cfg, enemy, 2, 500)
    mobiles = _mobiles(cfg, ours, 1, 10_000) + _mobiles(cfg, enemy, 2, 20_000)
    state = State(
        capture.turn,
        Player(float(cfg.starting_hp), ours.sp_remaining, ours.mp_remaining),
        Player(float(cfg.starting_hp), enemy.sp_remaining, enemy.mp_remaining),
        structures, mobiles,
    )
    initial_enemy_hp = sum(s.hp for s in structures if s.player == 2)
    initial_our_hp = sum(s.hp for s in structures if s.player == 1)
    post, summary, _sim = simulate_action_phase(state, cfg, max_frames=260, trace=False)
    final_enemy_hp = sum(s.hp for s in post.structures if s.player == 2)
    final_our_hp = sum(s.hp for s in post.structures if s.player == 1)
    return {
        "response": our.name,
        "opponent": opponent.name,
        "turn": capture.turn,
        "applied_defense": len(ours.defense),
        "applied_offense_units": sum(a.count for a in ours.offense if isinstance(a, Deploy)),
        "rejected": len(ours.rejected),
        "rejected_reasons": list(ours.rejected),
        "opponent_rejected": len(enemy.rejected),
        "p1_hp_end": round(float(post.p1.hp), 4),
        "p2_hp_end": round(float(post.p2.hp), 4),
        "hp_margin": round(float(post.p1.hp - post.p2.hp), 4),
        "p1_breaches": summary["p1_breaches"],
        "p2_breaches": summary["p2_breaches"],
        "our_structure_damage": round(initial_enemy_hp - final_enemy_hp, 4),
        "our_structure_loss": round(initial_our_hp - final_our_hp, 4),
        "p1_survivors": len(summary["p1_survivors"]),
        "p2_survivors": len(summary["p2_survivors"]),
        "sp_left": ours.sp_remaining,
        "mp_left": ours.mp_remaining,
    }


def opponent_patterns() -> tuple[Macro, ...]:
    carpet_tiles = (
        (2, 12), (3, 10), (4, 10), (5, 8), (6, 9), (7, 8), (8, 7), (9, 6),
        (10, 6), (11, 5), (12, 5), (13, 4), (13, 7), (12, 8), (8, 10),
        (5, 11), (3, 12), (10, 9),
    )
    return (
        Macro("opponent_turret_carpet", "opponent",
              tuple(Build(2, xy) for xy in carpet_tiles)),
        Macro("opponent_lane_plug", "opponent", (
            Build(0, (13, 5)), Build(0, (13, 6)), Build(0, (14, 6)), Build(2, (12, 7)))),
        Macro("opponent_adjacent_split", "opponent", offense=(
            Deploy(3, (13, 0), 5), Deploy(3, (14, 0), 5))),
        Macro("opponent_demolisher_pressure", "opponent", offense=(
            Deploy(4, (13, 0), 4), Deploy(4, (14, 0), 3))),
    )


def run_matrix(cfg_path: str | Path, turn: int = 12) -> dict:
    cfg = SimConfig(str(cfg_path))
    capture = capture_resources(cfg, turn)
    responses = catalog()
    patterns = opponent_patterns()
    rows = [run_capture(cfg, capture, response, pattern)
            for response in responses for pattern in patterns]
    aggregate = []
    for response in responses:
        subset = [r for r in rows if r["response"] == response.name]
        aggregate.append({
            "response": response.name,
            "family": response.family,
            "captures": len(subset),
            "mean_hp_margin": round(mean(r["hp_margin"] for r in subset), 4),
            "mean_structure_damage": round(mean(r["our_structure_damage"] for r in subset), 4),
            "mean_breaches": round(mean(r["p1_breaches"] for r in subset), 4),
            "mean_rejected": round(mean(r["rejected"] for r in subset), 4),
            "zero_breach_captures": sum(r["p1_breaches"] == 0 for r in subset),
        })
    aggregate.sort(key=lambda r: (-r["mean_hp_margin"], -r["mean_structure_damage"], r["response"]))
    return {
        "capture": {"config": str(cfg_path), "turn": capture.turn, "sp": capture.sp, "mp": capture.mp},
        "catalog_size": len(responses),
        "opponent_patterns": [p.name for p in patterns],
        "aggregate_ranked": aggregate,
        "captures": rows,
    }


def write_matrix(cfg_path: str | Path, out_path: str | Path, turn: int = 12) -> dict:
    result = run_matrix(cfg_path, turn)
    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    return result
