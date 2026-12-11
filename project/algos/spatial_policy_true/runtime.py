"""Normal deploy paths for standalone action policy and advisory support model."""
from __future__ import annotations
import os
from pathlib import Path
import time
from typing import Any, Mapping

try:
    from .contract import EXPERTS
    from .decoder import ActionPlan, LegalDecoder, advisory_proposals
    from .encoder import LiveEncoder, PublicHistory
    from .network import PortableNetwork
except ImportError:
    from contract import EXPERTS
    from decoder import ActionPlan, LegalDecoder, advisory_proposals
    from encoder import LiveEncoder, PublicHistory
    from network import PortableNetwork


class PolicyUnavailable(RuntimeError): pass


def runtime_budget_seconds(config: Mapping[str, Any]) -> float:
    """Derive a conservative model deadline from the supplied game config."""
    timing=config.get("timingAndReplay",{}) if isinstance(config,Mapping) else {}
    timing=timing if isinstance(timing,Mapping) else {}
    def seconds(key, default):
        try: value=float(timing.get(key,default)) / 1000.0
        except (TypeError,ValueError,OverflowError): value=float(default)/1000.0
        return value if value > 0.0 else float(default)/1000.0
    soft=seconds("waitTimeBotSoft",5000.0); hard=seconds("waitTimeBotMax",35000.0)
    # Retain enough budget for construction, legal submission, and an engine
    # hiccup.  A small lower bound still allows a prompt fail-closed hold.
    return max(0.02,min(3.0,soft*0.55,max(0.02,hard-0.75)))


def explicit_fail_closed_hold() -> ActionPlan:
    """The only fallback.  It contains no hand policy, search, or matrix path."""
    return ActionPlan("fail_closed_hold",(),(),0.0)


class _Base:
    def __init__(self, config: Mapping[str,Any], path: Path, expected: str) -> None:
        self.history=PublicHistory(); self.encoder=LiveEncoder(config,self.history); self.network=PortableNetwork.load(path)
        if self.network.variant!=expected: raise PolicyUnavailable("artifact variant is %s, expected %s"%(self.network.variant,expected))
        self.path=str(path)
    @staticmethod
    def path_from_environment() -> Path:
        supplied=os.environ.get("TERMINAL_SPATIAL_TRUE_MODEL","").strip(); path=Path(supplied) if supplied else Path(__file__).resolve().parent/"model.portable.json"
        if not path.is_file(): raise PolicyUnavailable("trained model.portable.json is absent")
        return path
    def observe_public_breaches(self, breaches, *, own: bool) -> None:
        """Optional game/controller callback; only public resolved breach events."""
        for xy in breaches or (): self.history.observed_breach(xy,own=own)
    def observe_action_frame(self, frame: Mapping[str, Any]) -> None:
        self.encoder.observe_action_frame(frame)
    def expert_interface(self, logits):
        return {name:float(logits["expert_gate"][i]) for i,name in enumerate(EXPERTS)}


class StandalonePolicy(_Base):
    def __init__(self, config, path): super().__init__(config,path,"standalone"); self.decoder=LegalDecoder(config)
    def decide_and_execute(self,state,deadline:float) -> ActionPlan:
        if time.monotonic()>=deadline: raise TimeoutError("deadline before encode")
        feature=self.encoder.encode(state)
        if time.monotonic()>=deadline: raise TimeoutError("deadline before forward")
        logits=self.network.forward(feature)
        if time.monotonic()>=deadline: raise TimeoutError("deadline before legal decode")
        plan=self.decoder.decode(state,logits)
        if time.monotonic()>=deadline: raise TimeoutError("deadline before execute")
        self.decoder.execute(state,plan,self.history); self.history.age(); return plan


class AdvisoryPolicy(_Base):
    """Support-only model.  An external procedural controller owns execution."""
    def __init__(self, config, path): super().__init__(config,path,"advisory")
    def advise(self,state,deadline:float):
        if time.monotonic()>=deadline: raise TimeoutError("deadline before advisory encode")
        logits=self.network.forward(self.encoder.encode(state))
        if time.monotonic()>=deadline: raise TimeoutError("deadline after advisory forward")
        self.history.age()
        # Preserve the validated raw advisory surface consumed by
        # agent_controller_true.advisory_hints.  ``proposals`` and
        # ``expert_scores`` are convenience views only; they must not replace
        # the proposal/cell tensors which bind the two learned components.
        return {
            "variant": "advisory",
            "value": float(logits["value"]),
            "opponent_value": float(logits["opponent_value"]),
            "expert_gate": logits["expert_gate"],
            "proposal": logits["proposal"],
            "cell_rank": logits["cell_rank"],
            "mobile_unit": logits["mobile_unit"],
            "mobile_cell": logits["mobile_cell"],
            "risk": float(logits["risk"]),
            "mp_bank": float(logits["mp_bank"]),
            "proposals": advisory_proposals(logits),
            "expert_scores": self.expert_interface(logits),
        }
