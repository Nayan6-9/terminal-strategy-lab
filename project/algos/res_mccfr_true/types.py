"""Dependency-light values shared by the true restricted-game solver."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import math
import time
from typing import Any, Callable, Mapping


ActionId = bytes
NodeId = Any


class RestrictedGameError(RuntimeError):
    """Base error at the exact restricted-game boundary."""


class IncompleteGameError(RestrictedGameError):
    """A promised support or transition is unavailable and must not be used."""


class DeadlineExceeded(RestrictedGameError):
    """Control flow used to discard an uncommitted sampled iteration."""


def finite(value: Any, name: str = "value") -> float:
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{name} must be finite") from exc
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite")
    return result


def _json_value(value: Any) -> Any:
    if isinstance(value, bytes):
        return {"$bytes": value.hex()}
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return finite(value)
    if isinstance(value, Mapping):
        return {str(key): _json_value(item) for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))}
    if isinstance(value, (tuple, list)):
        return [_json_value(item) for item in value]
    canonical = getattr(value, "canonical_bytes", None)
    if callable(canonical):
        try:
            return {"$canonical": bytes(canonical()).hex()}
        except TypeError:
            pass
    if hasattr(value, "__dict__"):
        return {"$type": type(value).__qualname__, "$fields": _json_value(vars(value))}
    raise TypeError(f"{type(value).__name__} has no stable canonical representation")


def canonical_bytes(value: Any) -> bytes:
    """Return process-independent bytes; never fall back to ``repr`` or hash()."""

    return json.dumps(_json_value(value), sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def stable_digest(value: Any) -> bytes:
    return hashlib.sha256(canonical_bytes(value)).digest()


@dataclass(frozen=True, order=True)
class InfoSetKey:
    """A behavioral key containing public information and support only.

    There is deliberately no pending P1 action field.  P2 therefore cannot
    condition on the simultaneous hidden row being evaluated by the solver.
    """

    public_state: bytes
    player: int
    support_version: bytes


@dataclass(frozen=True)
class Transition:
    next_node: NodeId | None = None
    utility: float | None = None
    complete: bool = True
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.utility is not None:
            object.__setattr__(self, "utility", finite(self.utility, "terminal utility"))
        if self.complete and self.next_node is None and self.utility is None:
            raise ValueError("complete transition needs a child or terminal utility")
        if self.next_node is not None and self.utility is not None:
            raise ValueError("transition cannot be terminal and nonterminal")

    @property
    def is_terminal(self) -> bool:
        return self.utility is not None


@dataclass(frozen=True)
class SolveLimits:
    max_iterations: int = 10_000
    max_simulator_calls: int | None = None
    deadline: float | None = None
    seed: int = 0
    should_stop: Callable[[], bool] | None = field(default=None, repr=False, compare=False)
    clock: Callable[[], float] = field(default=time.monotonic, repr=False, compare=False)

    def stopped(self) -> bool:
        if self.should_stop is not None:
            try:
                if self.should_stop():
                    return True
            except Exception:
                return True
        if self.deadline is None:
            return False
        try:
            return self.clock() >= float(self.deadline)
        except (TypeError, ValueError, OverflowError):
            return True


def check_deadline(limits: SolveLimits) -> None:
    if limits.stopped():
        raise DeadlineExceeded("solver deadline reached")


def check_call_budget(limits: SolveLimits, calls: int) -> None:
    check_deadline(limits)
    if limits.max_simulator_calls is not None and calls >= max(0, int(limits.max_simulator_calls)):
        raise DeadlineExceeded("simulator-call budget reached")
