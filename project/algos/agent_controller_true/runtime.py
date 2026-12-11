"""Runtime deployment path for a trained learned tool-router artifact."""
from __future__ import annotations
import json
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence, Union

from tools.agent_controller_true.controller import JsonToolSequenceSupport, LearnedController, LearnedToolRouterCritic, PublicMemory
from tools.agent_controller_true.reference_tools import ImmutableReferenceTools


class LearnedAgentToolRuntime:
    def __init__(self, *, checkpoint: Optional[Union[str, Path]], support: Optional[Union[str, Path]],
                 reference_root: Union[str, Path] = "algos/heuristic_true") -> None:
        self.reference=ImmutableReferenceTools(reference_root);self.memory=PublicMemory();self.error=None;self.model=None;self.support=()
        try:
            if checkpoint is None or support is None:raise ValueError("checkpoint/support unset")
            self.model=LearnedToolRouterCritic.from_checkpoint(json.loads(Path(checkpoint).read_text(encoding="utf-8")))
            if self.model.training_steps<1:raise ValueError("checkpoint has no optimizer step")
            self.support=JsonToolSequenceSupport.from_file(support).sequences
        except (OSError,ValueError,TypeError,json.JSONDecodeError) as exc:self.model=None;self.support=();self.error="artifact-invalid:"+type(exc).__name__
        self.controller=LearnedController(self.reference,self.model)
    def decide(self, *, config: Mapping[str,Any], snapshot: Mapping[str,Any], action_frames: Sequence[Mapping[str,Any]]=(), advisory_output: Optional[Mapping[str,Any]] = None)->dict[str,Any]:
        result=self.controller.decide(config=config,snapshot=snapshot,sequences=self.support,memory=self.memory,action_frames=action_frames,advisory_output=advisory_output)
        if self.error is not None:result["diagnostic"]={"source":"heuristic-ablation-fallback","reason":self.error}
        return result
