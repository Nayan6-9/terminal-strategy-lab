"""Depth-limited Deep CFR components for the Terminal restricted game.

This package is deliberately separate from the copied immutable mechanics,
candidate compiler, and finite-game solvers.  It trains only from sampled
counterfactual targets produced by :mod:`deep_cfr.traversal`.
"""

from .artifacts import StrategyArtifact, read_strategy_artifact, write_strategy_artifact
from .reservoir import AdvantageReservoir, StrategyReservoir
from .runtime import DeepCFRRuntime
from .traversal import DeepCFRTrainer, TraversalConfig

__all__ = [
    "AdvantageReservoir", "DeepCFRRuntime", "DeepCFRTrainer", "StrategyArtifact",
    "StrategyReservoir", "TraversalConfig", "read_strategy_artifact", "write_strategy_artifact",
]
