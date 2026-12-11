"""Compatibility imports for the explicit simultaneous extensive-game API."""

from .game import (FrozenPublicTree, FrozenTree, InfoSetKey, SimultaneousExtensiveGame,
                   Transition, begin_node, call_step_joint, infoset_key, p2_infoset_key)
from .cfr import FullTreeCFR, FullTreeCFRPlus, solve_restricted_game
from .mccfr import ExternalSamplingMCCFR

__all__ = [
    "Transition", "InfoSetKey", "SimultaneousExtensiveGame", "FrozenPublicTree", "FrozenTree",
    "begin_node", "call_step_joint", "infoset_key", "p2_infoset_key", "FullTreeCFR", "FullTreeCFRPlus",
    "ExternalSamplingMCCFR", "solve_restricted_game",
]
