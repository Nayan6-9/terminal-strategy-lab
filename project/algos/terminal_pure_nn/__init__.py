"""Search-free, checkpointed structured neural policy for Terminal.

This package intentionally has no dependency on the prior matrix/CFR agents.
The deploy path is ``encode -> checkpoint forward -> legal decoder -> execute``.
"""

from .contract import CHECKPOINT_FORMAT, FEATURE_VERSION

__all__ = ["CHECKPOINT_FORMAT", "FEATURE_VERSION"]
