"""Legal learned-checkpoint selection for the true SoG/MoE branch.

The game-facing integration owns state encoding, exact action features, and
legality.  This module only ranks already-complete legal actions, and returns
the caller's legal fallback for missing/corrupt/untrained artifacts.
"""
from __future__ import annotations
import json
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence, Union

from tools.agent_controller_true.interfaces import CompleteAction
from tools.sog_moe_true.core import CHECKPOINT_FORMAT, LearnedMoE


class LearnedSoGRuntime:
    def __init__(self, checkpoint: Optional[Union[str, Path]]) -> None:
        self.model = None; self.error = "checkpoint-unset"
        if checkpoint is not None:
            try:
                raw=json.loads(Path(checkpoint).read_text(encoding="utf-8"))
                self.model=LearnedMoE.from_checkpoint(raw)
                if self.model.training_steps < 1: raise ValueError("checkpoint has no optimization step")
                self.error=None
            except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
                self.model=None; self.error="checkpoint-invalid:"+type(exc).__name__

    def choose(self, public_features: Sequence[float], legal_actions: Sequence[CompleteAction],
               action_features: Callable[[CompleteAction], Sequence[float]], fallback: CompleteAction) -> tuple[CompleteAction, dict[str, Any]]:
        if self.model is None or not legal_actions:
            return fallback,{"source":"legal-fallback","reason":self.error or "empty-legal-support"}
        try:
            vectors=[tuple(action_features(a)) for a in legal_actions]
            result=self.model.predict(public_features,vectors); index=max(range(len(legal_actions)),key=lambda i:(result["policy"][i],legal_actions[i].action_id))
            return legal_actions[index],{"source":"learned-sog-moe","checkpoint_format":CHECKPOINT_FORMAT,"value":result["value"],"gate":result["gate"],"policy":result["policy"]}
        except (ValueError, TypeError, ArithmeticError) as exc:
            return fallback,{"source":"legal-fallback","reason":"inference-error:"+type(exc).__name__}
