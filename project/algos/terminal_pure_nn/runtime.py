"""Live execution boundary for the pure checkpointed policy."""
from __future__ import annotations

import os
from pathlib import Path
import time
from typing import Any, Mapping, Union

try:
    from .decoder import ActionPlan, LegalDecoder
    from .encoder import LiveEncoder
    from .network import PureNetwork
except ImportError:  # pragma: no cover - extracted python-algo layout
    from decoder import ActionPlan, LegalDecoder  # type: ignore
    from encoder import LiveEncoder  # type: ignore
    from network import PureNetwork  # type: ignore


class PolicyUnavailable(RuntimeError):
    pass


class CheckpointPolicy:
    """The only normal action path: encode, learned forward, mask/decode, execute."""

    def __init__(self, config: Mapping[str, Any], checkpoint_path: Union[str, Path]) -> None:
        self.encoder = LiveEncoder(config)
        self.decoder = LegalDecoder(config)
        self.network = PureNetwork.load(checkpoint_path)
        self.checkpoint_path = str(checkpoint_path)

    @classmethod
    def from_config(cls, config: Mapping[str, Any]) -> "CheckpointPolicy":
        requested = os.environ.get("TERMINAL_PURE_NN_CHECKPOINT", "").strip()
        here = Path(__file__).resolve().parent
        source = Path(requested) if requested else here / "checkpoint.rust.json"
        if not source.is_file():
            raise PolicyUnavailable("trained checkpoint.rust.json is absent")
        return cls(config, source)

    def decide_and_execute(self, game_state: Any, deadline: float) -> ActionPlan:
        if time.monotonic() >= deadline:
            raise TimeoutError("pure-NN soft budget reached before encoding")
        feature = self.encoder.encode(game_state)
        if time.monotonic() >= deadline:
            raise TimeoutError("pure-NN soft budget reached before forward")
        logits = self.network.forward(feature)
        if time.monotonic() >= deadline:
            raise TimeoutError("pure-NN soft budget reached before decode")
        plan = self.decoder.decode(game_state, logits, self.network.checkpoint_id)
        if time.monotonic() >= deadline:
            raise TimeoutError("pure-NN soft budget reached before execute")
        LegalDecoder.execute(game_state, plan)
        return plan


def explicit_crash_fallback() -> ActionPlan:
    """The only non-neural action: submit a legal zero-operation hold on crash.

    It is never used after a successful checkpoint forward, and it contains no
    old matrix argmax, hand macro, or rule-based takeover.
    """
    return ActionPlan("crash_fallback_hold", (), (), "unavailable")
