"""Deterministic, actor-symmetric FullAction candidate compilation.

This package deliberately has no dependency on a particular simulator implementation.
It accepts the public mechanics objects described by ``WORKER_CONTRACT.md`` through
small duck-typed adapters, so importing it is safe while the mechanics worker's
module is absent.
"""

from .model import CandidateSet, FullAction, MobileOp, StationaryOp, canonical_action
from .compiler import ROOT_WIDTH, generate_candidates

__all__ = [
    "CandidateSet",
    "FullAction",
    "MobileOp",
    "ROOT_WIDTH",
    "StationaryOp",
    "canonical_action",
    "generate_candidates",
]
