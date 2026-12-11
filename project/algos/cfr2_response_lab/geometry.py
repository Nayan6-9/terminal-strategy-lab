"""Canonical Terminal geometry.

Macros are authored in bottom-player coordinates.  For player 2, the same canonical action is
point-reflected into absolute coordinates.  The reflection is the only orientation transform;
left/right variants use the board's vertical mirror x -> 27-x.
"""
from __future__ import annotations

from .sim_support import BL, BR, edge_tiles, in_bounds

ARENA = 28
HALF = 14


def mirror_xy(xy: tuple[int, int]) -> tuple[int, int]:
    return ARENA - 1 - int(xy[0]), int(xy[1])


def orient_xy(xy: tuple[int, int], orientation: str = "left") -> tuple[int, int]:
    if orientation == "left":
        return int(xy[0]), int(xy[1])
    if orientation == "right":
        return mirror_xy((int(xy[0]), int(xy[1])))
    raise ValueError(f"unknown orientation: {orientation}")


def canonical_to_absolute(xy: tuple[int, int], player: int) -> tuple[int, int]:
    x, y = int(xy[0]), int(xy[1])
    if player == 1:
        return x, y
    if player == 2:
        return ARENA - 1 - x, ARENA - 1 - y
    raise ValueError(f"player must be 1 or 2, got {player}")


def absolute_to_canonical(xy: tuple[int, int], player: int) -> tuple[int, int]:
    return canonical_to_absolute(xy, player)


def canonical_structure_legal(xy: tuple[int, int]) -> bool:
    x, y = int(xy[0]), int(xy[1])
    return y < HALF and in_bounds(x, y)


def canonical_spawn_legal(xy: tuple[int, int]) -> bool:
    return tuple(xy) in set(edge_tiles(BL)) | set(edge_tiles(BR))


def canonical_spawn_tiles() -> tuple[tuple[int, int], ...]:
    return tuple(sorted(set(edge_tiles(BL)) | set(edge_tiles(BR)), key=lambda p: (p[1], p[0])))
