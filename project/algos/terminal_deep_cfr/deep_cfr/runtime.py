"""Opt-in live consumption of a trained average-strategy representation."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.candidates import ROOT_WIDTH, generate_candidates

from .artifacts import StrategyArtifact, read_strategy_artifact
from .contracts import ContractError
from .features import action_matrix, state_features


@dataclass(frozen=True)
class RuntimeDecision:
    action: Any
    used_strategy_network: bool
    reason: str
    probabilities: tuple


class DeepCFRRuntime(object):
    """Fail closed to compiler-safe action if no validated trained artifact exists."""

    def __init__(self, artifact: StrategyArtifact = None, artifact_path: str = "") -> None:
        self.artifact = artifact
        self.artifact_path = artifact_path

    @classmethod
    def from_path(cls, path: str) -> "DeepCFRRuntime":
        if not path:
            return cls()
        try:
            return cls(read_strategy_artifact(path), str(path))
        except (ContractError, OSError, ValueError):
            return cls(None, str(path))

    @classmethod
    def from_environment(cls) -> "DeepCFRRuntime":
        return cls.from_path(os.environ.get("TERMINAL_DEEP_CFR_STRATEGY", ""))

    @property
    def ready(self) -> bool:
        return self.artifact is not None

    def choose(self, public_state: Any, player: int, cfg: Any, width: int = ROOT_WIDTH,
               deadline: Any = None) -> RuntimeDecision:
        candidates = generate_candidates(public_state, player, cfg, width, deadline)
        fallback = candidates.safe_action
        if self.artifact is None:
            return RuntimeDecision(fallback, False, "strategy-artifact-unavailable", ())
        if self.artifact.player != player:
            return RuntimeDecision(fallback, False, "strategy-artifact-player-mismatch", ())
        try:
            actions = tuple(candidates.actions)
            probabilities = self.artifact.probabilities(
                state_features(public_state, player, cfg), action_matrix(actions, player, cfg),
            )
            # Deterministic tie break is the compiler's stable action order.
            chosen = max(range(len(actions)), key=lambda index: (probabilities[index], -index))
            return RuntimeDecision(actions[chosen], True, "trained-average-strategy", tuple(probabilities))
        except (ContractError, ValueError, TypeError, OverflowError):
            return RuntimeDecision(fallback, False, "strategy-inference-failed", ())
