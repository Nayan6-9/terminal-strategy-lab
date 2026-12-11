"""Stable action identity independent of Python's randomized ``hash``.

FullAction already has a versioned canonical byte representation in the game
layer.  The generic solver also needs to work with small test actions, so this
module supplies a deliberately strict fallback encoder.  Sequence order is
preserved: deploy-operation order can be semantically meaningful.
"""

from __future__ import annotations

from dataclasses import dataclass, fields, is_dataclass
from enum import Enum
import hashlib
import math
import struct
from typing import Any, Iterable, Mapping, Sequence

from .common import ActionId


_ACTION_VERSION = b"hybrid-clean/action/v1\x00"
_OBJECT_VERSION = b"hybrid-clean/object/v1\x00"


def _length(data: bytes) -> bytes:
    return len(data).to_bytes(8, "big") + data


def _external_bytes(value: Any) -> bytes | None:
    """Use an object's explicit canonical representation when it has one."""

    # Builtins such as ``int`` expose ``to_bytes`` but that is not an action
    # protocol; accepting it would erase their type tag (and IntEnum's type).
    if isinstance(value, (type(None), bool, int, float, str, bytes, bytearray, memoryview,
                          Enum, tuple, list, set, frozenset, Mapping)):
        return None
    for name in ("canonical_bytes", "to_canonical_bytes", "to_bytes"):
        member = getattr(value, name, None)
        if member is None:
            continue
        try:
            raw = member() if callable(member) else member
        except TypeError:
            # A method needing player/config belongs to the game boundary; the
            # generic fallback below remains deterministic for simple objects.
            continue
        if isinstance(raw, (bytes, bytearray, memoryview)):
            return bytes(raw)
    return None


def _encode(value: Any, seen: set[int]) -> bytes:
    """Canonical, typed encoding for immutable-ish action values.

    It intentionally refuses opaque objects rather than falling back to repr()
    or ``hash()``, both of which can contain addresses or process-random state.
    """

    if value is None:
        return b"n"
    # IntEnum/StrEnum are also instances of int/str.  Their nominal action type
    # matters, so encode Enum before primitive dispatch.
    if isinstance(value, Enum):
        name = f"{type(value).__module__}.{type(value).__qualname__}:{value.name}"
        return b"e" + _length(name.encode("utf-8"))
    if isinstance(value, bool):
        return b"b\x01" if value else b"b\x00"
    if isinstance(value, int) and not isinstance(value, bool):
        sign = b"+" if value >= 0 else b"-"
        magnitude = abs(value)
        raw = magnitude.to_bytes(max(1, (magnitude.bit_length() + 7) // 8), "big")
        return b"i" + sign + _length(raw)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("canonical actions cannot contain NaN or infinity")
        return b"f" + struct.pack(">d", value)
    if isinstance(value, str):
        return b"s" + _length(value.encode("utf-8"))
    if isinstance(value, (bytes, bytearray, memoryview)):
        return b"y" + _length(bytes(value))

    identity = id(value)
    if identity in seen:
        raise ValueError("canonical actions cannot contain reference cycles")

    external = _external_bytes(value)
    if external is not None:
        return b"x" + _length(external)

    if isinstance(value, tuple):
        seen.add(identity)
        try:
            return b"t" + _length(b"".join(_length(_encode(item, seen)) for item in value))
        finally:
            seen.remove(identity)
    if isinstance(value, list):
        seen.add(identity)
        try:
            return b"l" + _length(b"".join(_length(_encode(item, seen)) for item in value))
        finally:
            seen.remove(identity)
    if isinstance(value, (set, frozenset)):
        seen.add(identity)
        try:
            encoded = sorted(_encode(item, seen) for item in value)
            return b"u" + _length(b"".join(_length(item) for item in encoded))
        finally:
            seen.remove(identity)
    if isinstance(value, Mapping):
        seen.add(identity)
        try:
            encoded = sorted((_encode(key, seen), _encode(item, seen))
                             for key, item in value.items())
            return b"m" + _length(b"".join(_length(key) + _length(item)
                                               for key, item in encoded))
        finally:
            seen.remove(identity)
    if is_dataclass(value) and not isinstance(value, type):
        seen.add(identity)
        try:
            type_name = f"{type(value).__module__}.{type(value).__qualname__}".encode("utf-8")
            members = b"".join(
                _length(field.name.encode("utf-8")) + _length(_encode(getattr(value, field.name), seen))
                for field in fields(value)
            )
            return b"d" + _length(type_name) + _length(members)
        finally:
            seen.remove(identity)
    if hasattr(value, "__dict__"):
        seen.add(identity)
        try:
            type_name = f"{type(value).__module__}.{type(value).__qualname__}".encode("utf-8")
            members = _encode(vars(value), seen)
            return b"o" + _length(type_name) + _length(members)
        finally:
            seen.remove(identity)
    raise TypeError(f"no deterministic canonical encoder for {type(value)!r}")


def canonical_object_bytes(value: Any) -> bytes:
    """Return canonical bytes for public-state / infoset metadata."""

    return _OBJECT_VERSION + _encode(value, set())


def canonical_action_bytes(action: Any) -> bytes:
    """Return versioned canonical bytes for an action (before SHA-256)."""

    external = _external_bytes(action)
    if external is not None:
        return _ACTION_VERSION + b"x" + _length(external)
    return _ACTION_VERSION + _encode(action, set())


def stable_action_hash(action: Any, *, canonical: bytes | None = None) -> ActionId:
    """Return the stable 32-byte action identifier used in regret tables."""

    raw = canonical_action_bytes(action) if canonical is None else bytes(canonical)
    return hashlib.sha256(raw).digest()


def stable_action_hex(action: Any, *, canonical: bytes | None = None) -> str:
    return stable_action_hash(action, canonical=canonical).hex()


@dataclass(frozen=True)
class ActionRecord:
    """An action with its canonical bytes retained for collision detection."""

    action_id: ActionId
    canonical: bytes
    action: Any


class ActionRegistry:
    """Deduplicate actions and reject a SHA-256 collision with different bytes."""

    def __init__(self) -> None:
        self._records: dict[ActionId, ActionRecord] = {}

    def add(self, action: Any) -> ActionRecord:
        canonical = canonical_action_bytes(action)
        action_id = stable_action_hash(action, canonical=canonical)
        prior = self._records.get(action_id)
        if prior is not None:
            if prior.canonical != canonical:
                raise ValueError("stable action hash collision with distinct canonical actions")
            return prior
        record = ActionRecord(action_id, canonical, action)
        self._records[action_id] = record
        return record

    def records(self) -> tuple[ActionRecord, ...]:
        return tuple(self._records[action_id] for action_id in sorted(self._records))


def action_records(actions: Iterable[Any]) -> tuple[ActionRecord, ...]:
    registry = ActionRegistry()
    for action in actions:
        registry.add(action)
    return registry.records()


def resolve_action_id(action_or_id: Any, records: Sequence[ActionRecord]) -> ActionId:
    """Resolve raw action or already-hashed ID against one frozen support."""

    ids = {record.action_id for record in records}
    if isinstance(action_or_id, (bytes, bytearray)) and len(action_or_id) == 32:
        candidate = bytes(action_or_id)
        if candidate in ids:
            return candidate
    try:
        candidate = stable_action_hash(action_or_id)
    except (TypeError, ValueError):
        candidate = b""
    if candidate in ids:
        return candidate
    for record in records:
        try:
            if action_or_id == record.action:
                return record.action_id
        except Exception:
            continue
    raise KeyError("action is not in this frozen support")
