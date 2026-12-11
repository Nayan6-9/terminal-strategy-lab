"""Config-relative legality and affordability resolution for macro plans."""
from __future__ import annotations

from dataclasses import dataclass
from math import floor

from .actions import Build, Deploy, Macro, Remove, Upgrade, STRUCTURES, MOBILES, Action
from .geometry import canonical_to_absolute, canonical_spawn_legal, canonical_structure_legal
from .sim_support import BL, BR, State, edge_tiles, in_bounds


@dataclass(frozen=True)
class ResolvedMacro:
    macro: Macro
    player: int
    defense: tuple[Action, ...]
    offense: tuple[Action, ...]
    rejected: tuple[str, ...]
    sp_remaining: float
    mp_remaining: float

    @property
    def all_applied(self) -> tuple[Action, ...]:
        return self.defense + self.offense


def _player_structures(state: State, player: int):
    return [s for s in state.structures if s.player == player]


def _resources(state: State, player: int):
    p = state.player(player)
    return float(p.sp), float(p.mp)


def _existing_at(state: State, player: int, canonical_xy):
    absolute = canonical_to_absolute(canonical_xy, player)
    return next((s for s in _player_structures(state, player) if s.xy == absolute), None)


def resolve_macro(macro: Macro, state: State, cfg, player: int = 1) -> ResolvedMacro:
    """Greedily resolve in listed order, matching the action adapter's deterministic contract."""
    sp, mp = _resources(state, player)
    occupied = {s.xy for s in state.structures}
    own_at = {s.xy: s for s in _player_structures(state, player)}
    defense: list[Action] = []
    offense: list[Action] = []
    rejected: list[str] = []

    for action in macro.defense:
        if isinstance(action, Build):
            if action.unit not in STRUCTURES or not canonical_structure_legal(action.xy):
                rejected.append(f"illegal build {action}"); continue
            absolute = canonical_to_absolute(action.xy, player)
            if not in_bounds(*absolute) or absolute in occupied:
                rejected.append(f"occupied build {action}"); continue
            cost = max(0.0, float(cfg.stat(action.unit, False).cost_sp))
            if cost <= 0.0 or sp + 1e-9 < cost:
                rejected.append(f"unaffordable build {action}"); continue
            sp -= cost
            occupied.add(absolute)
            own_at[absolute] = action
            defense.append(action)
        elif isinstance(action, Upgrade):
            absolute = canonical_to_absolute(action.xy, player)
            existing = own_at.get(absolute)
            if existing is None:
                rejected.append(f"missing upgrade {action}"); continue
            unit = existing.unit if isinstance(existing, Build) else existing.type_idx
            stat = cfg.stat(unit, False)
            up = cfg.stat(unit, True)
            if up.health <= stat.health and up.attack_range <= stat.attack_range \
                    and up.shield_per_unit <= stat.shield_per_unit:
                rejected.append(f"nonmeaningful upgrade {action}"); continue
            cost = max(0.0, float(stat.upgrade_cost()))
            if cost <= 0.0 or sp + 1e-9 < cost:
                rejected.append(f"unaffordable upgrade {action}"); continue
            sp -= cost
            defense.append(action)
        elif isinstance(action, Remove):
            absolute = canonical_to_absolute(action.xy, player)
            if absolute not in own_at:
                rejected.append(f"missing remove {action}"); continue
            defense.append(action)
        else:
            rejected.append(f"offense action in defense {action}")

    max_mobiles = 192
    for action in macro.offense:
        if not isinstance(action, Deploy):
            rejected.append(f"defense action in offense {action}"); continue
        if action.unit not in MOBILES or not canonical_spawn_legal(action.spawn):
            rejected.append(f"illegal deploy {action}"); continue
        absolute = canonical_to_absolute(action.spawn, player)
        if absolute in occupied:
            rejected.append(f"occupied deploy {action}"); continue
        count = max(0, int(action.count))
        cost = max(0.0, float(cfg.stat(action.unit, False).cost_mp))
        affordable = 0 if cost <= 0.0 else int(floor((mp + 1e-9) / cost))
        n = min(count, affordable, max_mobiles)
        if n <= 0:
            rejected.append(f"unaffordable deploy {action}"); continue
        mp -= n * cost
        offense.append(Deploy(action.unit, action.spawn, n))
        max_mobiles -= n

    return ResolvedMacro(macro, player, tuple(defense), tuple(offense), tuple(rejected),
                         round(max(0.0, sp), 4), round(max(0.0, mp), 4))
