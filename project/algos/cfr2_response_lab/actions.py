"""Typed, deterministic macro action vocabulary.

The action layer contains no neural inference.  A model or Bayesian fingerprint emitter can
produce a :class:`MotifState`; the catalog maps that small schema to these plain operations.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Union

from .sim_support import BL, BR, edge_tiles

WALL, SUPPORT, TURRET = 0, 1, 2
SCOUT, DEMOLISHER, INTERCEPTOR = 3, 4, 5
STRUCTURES = frozenset((WALL, SUPPORT, TURRET))
MOBILES = frozenset((SCOUT, DEMOLISHER, INTERCEPTOR))
Coord = tuple[int, int]


@dataclass(frozen=True)
class Build:
    unit: int
    xy: Coord


@dataclass(frozen=True)
class Upgrade:
    xy: Coord


@dataclass(frozen=True)
class Remove:
    xy: Coord


@dataclass(frozen=True)
class Deploy:
    unit: int
    spawn: Coord
    count: int


Action = Union[Build, Upgrade, Remove, Deploy]


@dataclass(frozen=True)
class Macro:
    name: str
    family: str
    defense: tuple[Action, ...] = ()
    offense: tuple[Action, ...] = ()
    tags: tuple[str, ...] = ()
    rationale: str = ""

    def all_actions(self) -> tuple[Action, ...]:
        return self.defense + self.offense


def B(unit: int, x: int, y: int) -> Build:
    return Build(unit, (x, y))


def U(x: int, y: int) -> Upgrade:
    return Upgrade((x, y))


def R(x: int, y: int) -> Remove:
    return Remove((x, y))


def D(unit: int, x: int, y: int, count: int) -> Deploy:
    return Deploy(unit, (x, y), count)


def mirror_action(action: Action) -> Action:
    """Mirror a canonical macro across the vertical board axis."""
    from .geometry import mirror_xy

    if isinstance(action, Build):
        return Build(action.unit, mirror_xy(action.xy))
    if isinstance(action, Upgrade):
        return Upgrade(mirror_xy(action.xy))
    if isinstance(action, Remove):
        return Remove(mirror_xy(action.xy))
    if isinstance(action, Deploy):
        return Deploy(action.unit, mirror_xy(action.spawn), action.count)
    raise TypeError(action)


def mirror_macro(macro: Macro) -> Macro:
    return Macro(
        name=macro.name, family=macro.family,
        defense=tuple(mirror_action(a) for a in macro.defense),
        offense=tuple(mirror_action(a) for a in macro.offense),
        tags=macro.tags, rationale=macro.rationale,
    )


def action_key(action: Action):
    if isinstance(action, Build):
        return ("build", action.unit, *action.xy)
    if isinstance(action, Upgrade):
        return ("upgrade", *action.xy)
    if isinstance(action, Remove):
        return ("remove", *action.xy)
    if isinstance(action, Deploy):
        return ("deploy", action.unit, *action.spawn, action.count)
    raise TypeError(action)


def macro_key(macro: Macro):
    return (macro.name, tuple(action_key(a) for a in macro.defense),
            tuple(action_key(a) for a in macro.offense))


def is_canonical_spawn(xy: Coord) -> bool:
    return tuple(xy) in set(edge_tiles(BL)) | set(edge_tiles(BR))
