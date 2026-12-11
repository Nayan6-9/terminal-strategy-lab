"""Atomic, checksum-verified Deep CFR training checkpoints."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import tempfile
from typing import Any, Mapping

from .contracts import ContractError, canonical_json, sha256_json


CHECKPOINT_SCHEMA = "terminal.deep_cfr.checkpoint.v1"


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _atomic_bytes(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(prefix="." + path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_name, str(path))
    except BaseException:
        try:
            os.unlink(temporary_name)
        except OSError:
            pass
        raise


def save_checkpoint(path: str, payload: Mapping[str, Any], identity: Mapping[str, Any]) -> dict:
    """Write a torch checkpoint and a JSON sidecar before declaring it resumable."""
    try:
        import torch
    except ImportError as exc:
        raise RuntimeError("torch is required for training checkpoints") from exc
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    saved = dict(payload)
    saved["schema"] = CHECKPOINT_SCHEMA
    saved["identity"] = dict(identity)
    descriptor, temporary_name = tempfile.mkstemp(prefix="." + destination.name + ".", suffix=".tmp", dir=str(destination.parent))
    try:
        with os.fdopen(descriptor, "wb") as handle:
            torch.save(saved, handle)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_name, str(destination))
    except BaseException:
        try:
            os.unlink(temporary_name)
        except OSError:
            pass
        raise
    metadata = {
        "schema": CHECKPOINT_SCHEMA,
        "checkpoint": destination.name,
        "sha256": _sha256_file(destination),
        "identity": dict(identity),
        "progress": dict(saved.get("progress", {})),
        "model_keys": sorted(saved.get("models", {}).keys()),
    }
    metadata["metadata_sha256"] = sha256_json(metadata)
    _atomic_bytes(destination.with_suffix(destination.suffix + ".metadata.json"),
                  (canonical_json(metadata) + "\n").encode("utf-8"))
    return metadata


def load_checkpoint(path: str, identity: Mapping[str, Any]) -> dict:
    try:
        import torch
    except ImportError as exc:
        raise RuntimeError("torch is required for training checkpoints") from exc
    source = Path(path)
    metadata_path = source.with_suffix(source.suffix + ".metadata.json")
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ContractError("checkpoint metadata is unreadable") from exc
    supplied = metadata.pop("metadata_sha256", None)
    if supplied != sha256_json(metadata):
        raise ContractError("checkpoint metadata checksum differs")
    if metadata.get("schema") != CHECKPOINT_SCHEMA or metadata.get("sha256") != _sha256_file(source):
        raise ContractError("checkpoint checksum/schema differs")
    if metadata.get("identity") != dict(identity):
        raise ContractError("checkpoint identity differs; refusing non-deterministic resume")
    try:
        result = torch.load(str(source), map_location="cpu", weights_only=False)
    except TypeError:  # torch versions before weights_only
        result = torch.load(str(source), map_location="cpu")
    if not isinstance(result, Mapping) or result.get("schema") != CHECKPOINT_SCHEMA:
        raise ContractError("checkpoint payload schema differs")
    if result.get("identity") != dict(identity):
        raise ContractError("checkpoint payload identity differs")
    return dict(result)
