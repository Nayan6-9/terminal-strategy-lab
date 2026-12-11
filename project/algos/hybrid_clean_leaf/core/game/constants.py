"""Small, configuration-independent parts of the Terminal board contract.

The unit *statistics* deliberately do not live here.  They are read from the
provided game configuration in :mod:`mechanics`.  The geometry and the engine
unit-index protocol are part of the wire format and are stable across the
competition configs this project supports.
"""
from __future__ import annotations

from typing import Final


BOARD_SIZE: Final[int] = 28
HALF_BOARD: Final[int] = BOARD_SIZE // 2

# Engine/replay unit indices.  Keep these as protocol constants rather than
# unit stats; action resolution obtains every cost/health/combat value from cfg.
FF, EF, DF, PI, EI, SI = range(6)
STRUCTURE_TYPES: Final[tuple[int, ...]] = (FF, EF, DF)
MOBILE_TYPES: Final[tuple[int, ...]] = (PI, EI, SI)

UNIT_NAMES: Final[dict[str, int]] = {
    "FF": FF,
    "EF": EF,
    "DF": DF,
    "PI": PI,
    "EI": EI,
    "SI": SI,
    "wall": FF,
    "filter": FF,
    "support": EF,
    "encryptor": EF,
    "turret": DF,
    "destructor": DF,
    "ping": PI,
    "scout": PI,
    "emp": EI,
    "demolisher": EI,
    "scrambler": SI,
    "interceptor": SI,
}


def in_bounds(x: int, y: int) -> bool:
    """Return whether ``(x, y)`` is an engine arena cell."""
    if not (0 <= x < BOARD_SIZE and 0 <= y < BOARD_SIZE):
        return False
    width = y + 1 if y < HALF_BOARD else BOARD_SIZE - y
    return HALF_BOARD - width <= x <= HALF_BOARD + width - 1


def home_buildable(player: int, xy: tuple[int, int]) -> bool:
    """Whether a player may place a stationary unit on ``xy``."""
    x, y = xy
    return in_bounds(x, y) and ((y < HALF_BOARD) if player == 1 else (y >= HALF_BOARD))


def edge_tiles(edge: str) -> tuple[tuple[int, int], ...]:
    """Return an absolute Terminal edge rail in engine order."""
    if edge == "tr":
        return tuple((41 - y, y) for y in range(HALF_BOARD, BOARD_SIZE))
    if edge == "tl":
        return tuple((y - HALF_BOARD, y) for y in range(HALF_BOARD, BOARD_SIZE))
    if edge == "bl":
        return tuple((13 - y, y) for y in range(HALF_BOARD))
    if edge == "br":
        return tuple((y + HALF_BOARD, y) for y in range(HALF_BOARD))
    raise ValueError(f"unknown Terminal edge: {edge!r}")


def spawn_tiles(player: int) -> frozenset[tuple[int, int]]:
    """Return the two legal mobile rails for ``player`` in absolute space."""
    if player == 1:
        return frozenset(edge_tiles("bl") + edge_tiles("br"))
    if player == 2:
        return frozenset(edge_tiles("tr") + edge_tiles("tl"))
    raise ValueError(f"player must be 1 or 2, got {player!r}")


def rotate_xy(xy: tuple[int, int]) -> tuple[int, int]:
    """Rotate a neutral board coordinate into the opposing actor's frame."""
    return BOARD_SIZE - 1 - int(xy[0]), BOARD_SIZE - 1 - int(xy[1])


def mirror_xy(xy: tuple[int, int]) -> tuple[int, int]:
    """Reflect a local actor coordinate left-to-right for augmentation/tests."""
    return BOARD_SIZE - 1 - int(xy[0]), int(xy[1])


def other_player(player: int) -> int:
    if player not in (1, 2):
        raise ValueError(f"player must be 1 or 2, got {player!r}")
    return 3 - player
