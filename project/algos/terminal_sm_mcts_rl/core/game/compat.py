"""Small Python-3.9 compatibility boundary for vendored exact mechanics."""
from __future__ import annotations

import sys
from dataclasses import dataclass as _dataclass
from dataclasses import field, replace


def dataclass(_cls=None, **kwargs):
    """Preserve frozen records while ignoring the Python-3.10 ``slots`` flag."""
    requested_slots = bool(kwargs.pop("slots", False))
    if sys.version_info >= (3, 10) and requested_slots:
        kwargs["slots"] = True

    def decorate(cls):
        return _dataclass(cls, **kwargs)

    return decorate if _cls is None else decorate(_cls)
