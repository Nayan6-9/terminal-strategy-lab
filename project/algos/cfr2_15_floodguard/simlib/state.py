"""Pre-action state schema for the Terminal action-phase simulator (spec Section 6.1).

Absolute board coordinates (player 1 = bottom, player 2 = top). Structures are held in an
insertion-ordered list (== ascending UID == engine IndexMap order); mobiles in spawn order.
Attacker/target tiebreaks depend on this order, so it is preserved everywhere.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Optional

# move-direction encoding shared with pathfinder (SPAWNED=0, HORIZONTAL=1, VERTICAL=2)
SPAWNED, HORIZONTAL, VERTICAL = 0, 1, 2

# unit type indices (fixed engine order)
FF, EF, DF, PI, EI, SI = 0, 1, 2, 3, 4, 5
STRUCTURE_IDXS = (FF, EF, DF)
MOBILE_IDXS = (PI, EI, SI)


@dataclass
class Player:
    hp: float
    sp: float
    mp: float


@dataclass
class Structure:
    xy: tuple            # (x, y) absolute
    type_idx: int        # 0 FF, 1 EF, 2 DF
    upgraded: bool
    hp: float
    uid: str             # numeric string; int(uid) is the tiebreak key
    player: int          # 1 or 2
    turn_start_removal: Optional[int] = None
    # runtime scratch: set of mobile UIDs this support has already shielded (once-per-pair rule)
    shielded_already: set = field(default_factory=set)

    @property
    def iuid(self) -> int:
        return int(self.uid)


@dataclass
class Mobile:
    xy: tuple            # (x, y) absolute, current position
    type_idx: int        # 3 PI, 4 EI, 5 SI
    hp: float
    shield: float
    uid: str
    player: int
    spawn_xy: tuple
    target_edge: int     # 0 TR, 1 TL, 2 BL, 3 BR
    steps_taken: int = 0
    move_buildup: float = 0.0
    last_move: int = SPAWNED
    finished_navigating: bool = False
    reached_target: bool = False
    breached: bool = False

    @property
    def iuid(self) -> int:
        return int(self.uid)


@dataclass
class State:
    turn: int
    p1: Player
    p2: Player
    structures: list      # list[Structure] in insertion order
    mobiles: list         # list[Mobile] in spawn order

    def player(self, idx: int) -> Player:
        return self.p1 if idx == 1 else self.p2

    def enemy(self, idx: int) -> Player:
        return self.p2 if idx == 1 else self.p1

    def clone(self) -> "State":
        import copy
        return copy.deepcopy(self)
