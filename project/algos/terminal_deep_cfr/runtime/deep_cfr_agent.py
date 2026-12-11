"""Compatibility bridge from the upload entrypoint to the Deep CFR runtime."""
from __future__ import annotations

try:
    from deep_cfr.runtime import DeepCFRRuntime, RuntimeDecision
except ImportError:
    from ..deep_cfr.runtime import DeepCFRRuntime, RuntimeDecision

__all__ = ["DeepCFRRuntime", "RuntimeDecision"]
