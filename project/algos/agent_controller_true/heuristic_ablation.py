"""Explicit non-ML ablation; never label this as the learned controller."""
from __future__ import annotations
from typing import Any, Mapping, Sequence

from tools.agent_controller_true.controller import LearnedController, PublicMemory
from tools.agent_controller_true.reference_tools import ImmutableReferenceTools


class HeuristicControllerAblation:
    """Runs only the immutable deterministic reference fallback sequence."""
    def __init__(self, reference_root: str = "algos/heuristic_true") -> None:
        self.controller=LearnedController(ImmutableReferenceTools(reference_root),None);self.memory=PublicMemory()
    def decide(self, *, config: Mapping[str,Any], snapshot: Mapping[str,Any], action_frames: Sequence[Mapping[str,Any]]=()):
        return self.controller.decide(config=config,snapshot=snapshot,sequences=(),memory=self.memory,action_frames=action_frames)
