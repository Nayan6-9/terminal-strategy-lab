"""Stable configuration/deadline helpers shared by offline and live paths."""

from __future__ import annotations

import hashlib
import json
import time
from typing import Any, Mapping


def deadline_expired(deadline: Any) -> bool:
    """Unreadable deadlines are expired; speculative work always fails closed."""

    if deadline is None:
        return False
    try:
        expired = getattr(deadline, "expired", None)
        if callable(expired):
            return bool(expired())
        if callable(deadline):
            return bool(deadline())
        return time.monotonic() >= float(deadline)
    except (TypeError, ValueError, OverflowError):
        return True


def normalize_config(cfg: Any) -> Any:
    """Canonicalize the six protocol units without inventing game statistics."""

    if not isinstance(cfg, Mapping):
        return cfg
    entries = cfg.get("unitInformation", ())
    if not isinstance(entries, (tuple, list)):
        return cfg
    expected = ("FF", "EF", "DF", "PI", "EI", "SI")
    by_name = {
        str(entry.get("shorthand", "")).upper(): entry
        for entry in entries
        if isinstance(entry, Mapping)
    }
    if any(name not in by_name for name in expected):
        return cfg
    normalized = dict(cfg)
    normalized["unitInformation"] = [by_name[name] for name in expected] + list(entries[len(expected):])
    resources = cfg.get("resources", {})
    resources = resources if isinstance(resources, Mapping) else {}
    if not (
        cfg.get("economyRestoreRule")
        or resources.get("economyRestoreRule")
        or cfg.get("_official")
        or cfg.get("_source")
    ):
        # Explicit compatibility provenance for old official replay payloads.
        resources = dict(resources)
        resources["economyRestoreRule"] = "legacy"
        normalized["resources"] = resources
    return normalized


def config_fingerprint(cfg: Any) -> str:
    normalized = normalize_config(cfg)
    payload = json.dumps(normalized, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    return hashlib.sha256(payload.encode("ascii")).hexdigest()
