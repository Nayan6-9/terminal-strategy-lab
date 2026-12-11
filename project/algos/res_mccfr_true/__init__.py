"""H3 restricted public-game external-sampling MCCFR.

This package is intentionally separate from the older one-turn/H2 agents.  It
uses their validated immutable mechanics as a transition backend, but owns its
action abstraction, tree, solver, policy artifact, and deployment lookup.
"""

from .actions import AbstractionSpec, ActionChoice, ActionSupport, CompleteActionGenerator
from .game import HORIZON, RestrictedPublicGame, candidate_action_to_mechanics, leaf_utility
from .mccfr import ExternalSamplingMCCFR, MCCFRResult

__all__ = [
    "AbstractionSpec",
    "ActionChoice",
    "ActionSupport",
    "CompleteActionGenerator",
    "ExternalSamplingMCCFR",
    "HORIZON",
    "MCCFRResult",
    "RestrictedPublicGame",
    "candidate_action_to_mechanics",
    "leaf_utility",
]
