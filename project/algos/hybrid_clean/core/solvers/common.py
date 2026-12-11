"""Shared, dependency-free types for the hybrid-clean solver family.

The production game integration owns candidate generation and simulation.  This
package deliberately owns only frozen restricted games and the solvers that run
on them.  Keeping the boundary here makes an interrupted search fail closed:
an incomplete game has no policy result that can be selected over the supplied
safe action.
"""

from __future__ import annotations

from dataclasses import dataclass, field, fields
from typing import Any, Callable, Mapping
import time


ActionId = bytes
NodeId = Any


class SolverError(RuntimeError):
    """Base class for solver-boundary errors."""


class IncompleteGameError(SolverError):
    """Raised when a frozen game does not contain every promised transition."""


class DeadlineExceeded(SolverError):
    """Internal control-flow exception used to discard a partial iteration."""


@dataclass(frozen=True)
class SolveLimits:
    """Resource and reproducibility limits for a single restricted solve.

    ``deadline`` is an absolute value in the ``clock`` domain.  A callable
    ``should_stop`` is useful for embedding code and deterministic tests.  Both
    are checked; either one ending means that no partial root policy is usable.
    """

    max_iterations: int = 2_000
    max_simulator_calls: int | None = None
    deadline: float | None = None
    seed: int = 0
    safe_action: Any | None = None
    target_depth: int = 2
    nash_tolerance: float = 1.0e-9
    selection: str = "argmax"
    variant: str = "cfr+"
    method: str = "cfr+"
    cfg: Any = field(default=None, repr=False, compare=False)
    dcfr_alpha: float = 1.5
    dcfr_beta: float = 0.0
    dcfr_gamma: float = 2.0
    average_delay: int = 0
    should_stop: Callable[[], bool] | None = field(default=None, repr=False, compare=False)
    clock: Callable[[], float] = field(default=time.monotonic, repr=False, compare=False)

    def stopped(self) -> bool:
        if self.should_stop is not None and self.should_stop():
            return True
        return self.deadline is not None and self.clock() >= self.deadline


def coerce_limits(limits: SolveLimits | Mapping[str, Any] | Any | None) -> SolveLimits:
    """Accept the small duck-typed limits objects used by runtime callers.

    Older callers commonly use ``iterations`` rather than ``max_iterations``;
    accepting it here keeps all timeout behaviour centralized and conservative.
    """

    if limits is None:
        return SolveLimits()
    if isinstance(limits, SolveLimits):
        return limits

    source: Mapping[str, Any]
    if isinstance(limits, Mapping):
        source = limits
        getter = source.get
    else:
        getter = lambda name, default=None: getattr(limits, name, default)

    values: dict[str, Any] = {}
    for item in fields(SolveLimits):
        value = getter(item.name, None)
        if value is not None:
            values[item.name] = value
    if "max_iterations" not in values:
        legacy_iterations = getter("iterations", None)
        if legacy_iterations is not None:
            values["max_iterations"] = legacy_iterations
    if "max_simulator_calls" not in values:
        legacy_calls = getter("simulator_calls", None)
        if legacy_calls is not None:
            values["max_simulator_calls"] = legacy_calls
    if "cfg" not in values:
        config = getter("config", getter("step_config", None))
        if config is not None:
            values["cfg"] = config
    return SolveLimits(**values)


@dataclass(frozen=True)
class SolverResult:
    """The contract result returned by every public solver entry point.

    Strategies are keyed by stable 32-byte action IDs rather than action-list
    positions.  That makes a result safe to consume after candidate insertion,
    reordering, or a process restart with a different Python hash seed.
    """

    p1_strategy: Mapping[ActionId, float]
    p2_strategy: Mapping[ActionId, float]
    value: float | None
    iterations: int
    simulator_calls: int
    complete: bool
    selected_action: ActionId | None
    diagnostics: Mapping[str, Any] = field(default_factory=dict)
    termination: str = "completed"

    @property
    def row_strategy(self) -> Mapping[ActionId, float]:
        return self.p1_strategy

    @property
    def column_strategy(self) -> Mapping[ActionId, float]:
        return self.p2_strategy

    @property
    def average_p1_strategy(self) -> Mapping[ActionId, float]:
        return self.p1_strategy

    @property
    def average_p2_strategy(self) -> Mapping[ActionId, float]:
        return self.p2_strategy

    @property
    def policy(self) -> Mapping[ActionId, float]:
        """Compatibility alias for the root/player-1 policy."""

        return self.p1_strategy


def finite_float(value: Any, *, name: str = "value") -> float:
    """Convert a finite numeric value or raise a useful boundary error."""

    import math

    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{name} must be a finite float") from exc
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite")
    return result


def check_budget(limits: SolveLimits, simulator_calls: int) -> None:
    """Raise before beginning work that cannot safely be published on timeout."""

    check_deadline(limits)
    if (limits.max_simulator_calls is not None
            and simulator_calls >= max(0, int(limits.max_simulator_calls))):
        raise DeadlineExceeded("simulator-call budget reached")


def check_deadline(limits: SolveLimits) -> None:
    """Check only wall-clock/cancellation state, including after a native call."""

    if limits.stopped():
        raise DeadlineExceeded("solver deadline reached")
