"""Finite zero-sum matrix utilities, regret matching, and a tiny exact oracle.

No scipy (or any numeric dependency) is required.  The exact oracle enumerates
linear-program vertices, which is intentionally appropriate only for the small
restricted supports used by a depth-two public-state search.  Larger matrices
should use the anytime regret solvers in this module.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import combinations
import math
import random
from typing import Any, Callable, Iterable, Mapping, Sequence

from .actions import ActionRecord, resolve_action_id
from .common import ActionId, DeadlineExceeded, SolveLimits, SolverResult, coerce_limits, finite_float


Matrix = tuple[tuple[float, ...], ...]


def validate_matrix(matrix: "MatrixGame | Sequence[Sequence[Any]]") -> Matrix:
    """Validate a nonempty, finite, rectangular player-1 payoff matrix."""

    if isinstance(matrix, MatrixGame):
        if not matrix.complete:
            raise ValueError("matrix is explicitly incomplete")
        return matrix.values
    rows = tuple(tuple(finite_float(value, name="matrix payoff") for value in row) for row in matrix)
    if not rows:
        raise ValueError("matrix must contain at least one row")
    width = len(rows[0])
    if width == 0:
        raise ValueError("matrix must contain at least one column")
    if any(len(row) != width for row in rows):
        raise ValueError("matrix must be rectangular")
    return rows


def matrix_shape(matrix: Sequence[Sequence[Any]]) -> tuple[int, int]:
    values = validate_matrix(matrix)
    return len(values), len(values[0])


def _records_in_input_order(actions: Sequence[Any]) -> tuple[ActionRecord, ...]:
    from .actions import ActionRegistry

    registry = ActionRegistry()
    records: list[ActionRecord] = []
    seen: set[ActionId] = set()
    for action in actions:
        record = registry.add(action)
        if record.action_id in seen:
            raise ValueError("a matrix support cannot contain duplicate canonical actions")
        seen.add(record.action_id)
        records.append(record)
    if len(records) != len(actions):
        raise ValueError("a matrix support cannot contain duplicate canonical actions")
    return tuple(records)


@dataclass(frozen=True)
class MatrixGame:
    """A complete or explicitly incomplete restricted root matrix.

    Numerical vectors retain the caller's row/column order (the conventional
    matrix API), while every exported policy is keyed by a stable action ID.
    This permits both intuitive vector use and order-independent downstream
    action selection.
    """

    values: Sequence[Sequence[Any]]
    p1_actions: Sequence[Any] = ()
    p2_actions: Sequence[Any] = ()
    complete: bool = True
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.complete:
            # An incomplete matrix may deliberately contain missing cells.  It
            # is retained only to select the safe action, never numerically read.
            object.__setattr__(self, "values", tuple(tuple(row) for row in self.values))
            object.__setattr__(self, "p1_actions", tuple(self.p1_actions))
            object.__setattr__(self, "p2_actions", tuple(self.p2_actions))
            return

        values = validate_matrix(self.values)
        n_rows, n_cols = len(values), len(values[0])
        raw_rows = tuple(self.p1_actions) or tuple(("p1", index) for index in range(n_rows))
        raw_cols = tuple(self.p2_actions) or tuple(("p2", index) for index in range(n_cols))
        if len(raw_rows) != n_rows or len(raw_cols) != n_cols:
            raise ValueError("action supports must match matrix dimensions")
        _records_in_input_order(raw_rows)
        _records_in_input_order(raw_cols)
        object.__setattr__(self, "values", values)
        object.__setattr__(self, "p1_actions", raw_rows)
        object.__setattr__(self, "p2_actions", raw_cols)

    @property
    def row_actions(self) -> tuple[Any, ...]:
        return tuple(self.p1_actions)

    @property
    def column_actions(self) -> tuple[Any, ...]:
        return tuple(self.p2_actions)

    @property
    def p1_records(self) -> tuple[ActionRecord, ...]:
        return _records_in_input_order(self.p1_actions)

    @property
    def p2_records(self) -> tuple[ActionRecord, ...]:
        return _records_in_input_order(self.p2_actions)

    @property
    def p1_ids(self) -> tuple[ActionId, ...]:
        return tuple(record.action_id for record in self.p1_records)

    @property
    def p2_ids(self) -> tuple[ActionId, ...]:
        return tuple(record.action_id for record in self.p2_records)


def coerce_matrix_game(matrix: MatrixGame | Sequence[Sequence[Any]]) -> MatrixGame:
    if isinstance(matrix, MatrixGame):
        return matrix
    return MatrixGame(matrix)


def normalize(values: Sequence[Any], *, uniform_on_zero: bool = True) -> tuple[float, ...]:
    """Normalize nonnegative finite weights, with a deterministic uniform fallback."""

    clean = []
    for value in values:
        number = finite_float(value, name="strategy weight")
        if number < -1.0e-14:
            raise ValueError("strategy weights cannot be negative")
        clean.append(max(0.0, number))
    if not clean:
        return ()
    total = sum(clean)
    if total <= 1.0e-15:
        return tuple(1.0 / len(clean) for _ in clean) if uniform_on_zero else tuple(0.0 for _ in clean)
    return tuple(value / total for value in clean)


def uniform(size: int) -> tuple[float, ...]:
    if size <= 0:
        return ()
    return tuple(1.0 / size for _ in range(size))


def expected_payoff(matrix: Sequence[Sequence[Any]], p1: Sequence[Any], p2: Sequence[Any]) -> float:
    values = validate_matrix(matrix)
    x = normalize(p1)
    y = normalize(p2)
    if len(x) != len(values) or len(y) != len(values[0]):
        raise ValueError("strategy lengths must match matrix dimensions")
    return sum(x[row] * y[col] * values[row][col]
               for row in range(len(values)) for col in range(len(values[0])))


def row_action_values(matrix: Sequence[Sequence[Any]], p2: Sequence[Any]) -> tuple[float, ...]:
    values = validate_matrix(matrix)
    y = normalize(p2)
    if len(y) != len(values[0]):
        raise ValueError("column strategy length must match matrix")
    return tuple(sum(values[row][col] * y[col] for col in range(len(y)))
                 for row in range(len(values)))


def column_action_values(matrix: Sequence[Sequence[Any]], p1: Sequence[Any]) -> tuple[float, ...]:
    """P1 payoffs for every pure column against ``p1``."""

    values = validate_matrix(matrix)
    x = normalize(p1)
    if len(x) != len(values):
        raise ValueError("row strategy length must match matrix")
    return tuple(sum(x[row] * values[row][col] for row in range(len(x)))
                 for col in range(len(values[0])))


@dataclass(frozen=True)
class NashConv:
    """Best-response certificate for a two-player zero-sum profile."""

    value: float
    p1_best_response_value: float
    p2_best_response_value: float
    p1_gain: float
    p2_gain: float
    nash_conv: float
    lower_bound: float
    upper_bound: float

    @property
    def gap(self) -> float:
        return self.nash_conv

    def __float__(self) -> float:
        return self.nash_conv


def nash_conv(matrix: Sequence[Sequence[Any]], p1: Sequence[Any], p2: Sequence[Any]) -> NashConv:
    """Return the zero-sum NashConv / duality-gap certificate.

    The matrix is P1 utility.  A general rectangular game need not be
    skew-symmetric: P2's utility is simply its negation.
    """

    values = validate_matrix(matrix)
    x = normalize(p1)
    y = normalize(p2)
    if len(x) != len(values) or len(y) != len(values[0]):
        raise ValueError("strategy lengths must match matrix dimensions")
    value = expected_payoff(values, x, y)
    rows = row_action_values(values, y)
    columns = column_action_values(values, x)
    upper = max(rows)
    lower = min(columns)
    p1_gain = max(0.0, upper - value)
    p2_gain = max(0.0, value - lower)
    # ``upper - lower`` is mathematically the same sum.  Preserve the sum so
    # a benign roundoff cannot make a reported exploitability negative.
    return NashConv(
        value=value,
        p1_best_response_value=upper,
        p2_best_response_value=-lower,
        p1_gain=p1_gain,
        p2_gain=p2_gain,
        nash_conv=p1_gain + p2_gain,
        lower_bound=lower,
        upper_bound=upper,
    )


def nashconv(matrix: Sequence[Sequence[Any]], p1: Sequence[Any], p2: Sequence[Any]) -> float:
    """Numeric compatibility spelling for :func:`nash_conv`."""

    return nash_conv(matrix, p1, p2).nash_conv


def nash_conv_value(matrix: Sequence[Sequence[Any]], p1: Sequence[Any], p2: Sequence[Any]) -> float:
    """Explicit numeric spelling for callers that do not need the certificate."""

    return nash_conv(matrix, p1, p2).nash_conv


def regret_matching(regrets: Sequence[Any]) -> tuple[float, ...]:
    return normalize(tuple(max(0.0, finite_float(value, name="regret")) for value in regrets))


@dataclass(frozen=True)
class MatrixSolveResult:
    p1_average: tuple[float, ...]
    p2_average: tuple[float, ...]
    p1_current: tuple[float, ...]
    p2_current: tuple[float, ...]
    iterations: int
    value: float
    certificate: NashConv
    complete: bool
    termination: str


class MatrixRegretSolver:
    """Two-sided RM, RM+, CFR+, and LCFR for a fixed zero-sum matrix.

    In a normal-form game CFR+ and RM+ have the same regret projection; CFR+
    is exposed separately to make the intended linear-average convention clear.
    """

    _PLUS_VARIANTS = {"rm+", "rm_plus", "cfr+", "cfr_plus"}
    _LCFR_VARIANTS = {"lcfr", "linear_cfr"}

    def __init__(self, matrix: MatrixGame | Sequence[Sequence[Any]], *, variant: str = "cfr+",
                 linear_averaging: bool = True) -> None:
        self.game = coerce_matrix_game(matrix)
        if not self.game.complete:
            raise ValueError("cannot run regret matching on an incomplete matrix")
        self.matrix = self.game.values
        self.variant = str(variant).lower().replace(" ", "")
        if self.variant not in {"rm", "regret_matching", "rm+", "rm_plus", "cfr+", "cfr_plus",
                                "lcfr", "linear_cfr"}:
            raise ValueError(f"unsupported matrix regret variant {variant!r}")
        self.linear_averaging = bool(linear_averaging)
        self.p1_regrets = [0.0] * len(self.matrix)
        self.p2_regrets = [0.0] * len(self.matrix[0])
        self.p1_sum = [0.0] * len(self.matrix)
        self.p2_sum = [0.0] * len(self.matrix[0])
        self.iterations = 0
        self._last_p1 = uniform(len(self.matrix))
        self._last_p2 = uniform(len(self.matrix[0]))

    @property
    def p1_current(self) -> tuple[float, ...]:
        return regret_matching(self.p1_regrets)

    @property
    def p2_current(self) -> tuple[float, ...]:
        return regret_matching(self.p2_regrets)

    @property
    def p1_average(self) -> tuple[float, ...]:
        return normalize(self.p1_sum) if sum(self.p1_sum) > 0.0 else self.p1_current

    @property
    def p2_average(self) -> tuple[float, ...]:
        return normalize(self.p2_sum) if sum(self.p2_sum) > 0.0 else self.p2_current

    def step(self) -> None:
        """Perform one simultaneous two-sided regret update."""

        t = self.iterations + 1
        p1 = self.p1_current
        p2 = self.p2_current
        row_values = row_action_values(self.matrix, p2)
        column_values = column_action_values(self.matrix, p1)
        value = sum(p1[index] * row_values[index] for index in range(len(p1)))

        regret_weight = float(t) if self.variant in self._LCFR_VARIANTS else 1.0
        p1_deltas = tuple(regret_weight * (row_values[index] - value) for index in range(len(p1)))
        # P2 maximizes -M, so its action regret is (-column_value) - (-value).
        p2_deltas = tuple(regret_weight * (value - column_values[index]) for index in range(len(p2)))
        if self.variant in self._PLUS_VARIANTS:
            self.p1_regrets = [max(0.0, regret + delta)
                               for regret, delta in zip(self.p1_regrets, p1_deltas)]
            self.p2_regrets = [max(0.0, regret + delta)
                               for regret, delta in zip(self.p2_regrets, p2_deltas)]
        else:
            self.p1_regrets = [regret + delta for regret, delta in zip(self.p1_regrets, p1_deltas)]
            self.p2_regrets = [regret + delta for regret, delta in zip(self.p2_regrets, p2_deltas)]

        average_weight = float(t) if self.linear_averaging else 1.0
        self.p1_sum = [total + average_weight * probability
                       for total, probability in zip(self.p1_sum, p1)]
        self.p2_sum = [total + average_weight * probability
                       for total, probability in zip(self.p2_sum, p2)]
        self._last_p1, self._last_p2 = p1, p2
        self.iterations = t

    def run(self, iterations: int, *, should_stop: Callable[[], bool] | None = None) -> MatrixSolveResult:
        target = max(0, int(iterations))
        complete = True
        termination = "completed"
        while self.iterations < target:
            if should_stop is not None and should_stop():
                complete = False
                termination = "deadline"
                break
            self.step()
        p1_average, p2_average = self.p1_average, self.p2_average
        certificate = nash_conv(self.matrix, p1_average, p2_average)
        return MatrixSolveResult(
            p1_average=p1_average,
            p2_average=p2_average,
            p1_current=self.p1_current,
            p2_current=self.p2_current,
            iterations=self.iterations,
            value=certificate.value,
            certificate=certificate,
            complete=complete and self.iterations == target,
            termination=termination,
        )


def solve_matrix_regret_matching(matrix: MatrixGame | Sequence[Sequence[Any]], iterations: int,
                                 *, variant: str = "rm", linear_averaging: bool = True,
                                 should_stop: Callable[[], bool] | None = None) -> MatrixSolveResult:
    """Run a named two-sided RM-family variant over a complete matrix."""

    solver = MatrixRegretSolver(matrix, variant=variant, linear_averaging=linear_averaging)
    return solver.run(iterations, should_stop=should_stop)


def solve_rm(matrix: MatrixGame | Sequence[Sequence[Any]], iterations: int,
             *, should_stop: Callable[[], bool] | None = None) -> MatrixSolveResult:
    return solve_matrix_regret_matching(matrix, iterations, variant="rm", should_stop=should_stop)


def solve_rm_plus(matrix: MatrixGame | Sequence[Sequence[Any]], iterations: int,
                  *, should_stop: Callable[[], bool] | None = None) -> MatrixSolveResult:
    return solve_matrix_regret_matching(matrix, iterations, variant="rm+", should_stop=should_stop)


def solve_cfr_plus(matrix: MatrixGame | Sequence[Sequence[Any]], iterations: int,
                   *, should_stop: Callable[[], bool] | None = None) -> MatrixSolveResult:
    return solve_matrix_regret_matching(matrix, iterations, variant="cfr+", should_stop=should_stop)


def _solve_linear_system(coefficients: Sequence[Sequence[float]], rhs: Sequence[float],
                         *, tolerance: float = 1.0e-12) -> tuple[float, ...] | None:
    """Small deterministic Gaussian elimination with partial pivoting."""

    size = len(coefficients)
    if size == 0 or any(len(row) != size for row in coefficients) or len(rhs) != size:
        return None
    table = [list(map(float, row)) + [float(rhs[index])]
             for index, row in enumerate(coefficients)]
    for column in range(size):
        pivot = max(range(column, size), key=lambda row: abs(table[row][column]))
        if abs(table[pivot][column]) <= tolerance:
            return None
        if pivot != column:
            table[column], table[pivot] = table[pivot], table[column]
        divisor = table[column][column]
        for index in range(column, size + 1):
            table[column][index] /= divisor
        for row in range(size):
            if row == column:
                continue
            factor = table[row][column]
            if factor == 0.0:
                continue
            for index in range(column, size + 1):
                table[row][index] -= factor * table[column][index]
    return tuple(table[row][size] for row in range(size))


@dataclass(frozen=True)
class MatrixNash:
    """A support-enumeration maximin/minimax certificate."""

    p1_strategy: tuple[float, ...]
    p2_strategy: tuple[float, ...]
    value: float
    lower_bound: float
    upper_bound: float
    nash_gap: float
    expected_value: float
    row_vertices: int
    column_vertices: int


def _row_maximin(values: Matrix, *, tolerance: float, max_vertices: int) -> tuple[tuple[float, ...], float, int]:
    n_rows, n_cols = len(values), len(values[0])
    constraints: tuple[tuple[str, int], ...] = (
        tuple(("payoff", column) for column in range(n_cols))
        + tuple(("zero", row) for row in range(n_rows))
    )
    best: tuple[float, ...] | None = None
    best_lower = -math.inf
    examined = 0
    for active in combinations(constraints, n_rows):
        examined += 1
        if examined > max_vertices:
            raise ValueError("exact matrix oracle exceeded its vertex-enumeration limit")
        coefficients = [[1.0] * n_rows + [0.0]]
        rhs = [1.0]
        for kind, index in active:
            if kind == "payoff":
                coefficients.append([values[row][index] for row in range(n_rows)] + [-1.0])
            else:
                coefficients.append([1.0 if row == index else 0.0 for row in range(n_rows)] + [0.0])
            rhs.append(0.0)
        solution = _solve_linear_system(coefficients, rhs, tolerance=tolerance * 0.01)
        if solution is None:
            continue
        x = solution[:-1]
        if any(probability < -tolerance for probability in x):
            continue
        x = normalize(tuple(max(0.0, probability) for probability in x))
        columns = column_action_values(values, x)
        lower = min(columns)
        # All constraints A^T x >= v are satisfied iff the recomputed security
        # level is at least the candidate LP variable.
        if lower + tolerance < solution[-1]:
            continue
        if lower > best_lower + tolerance:
            best, best_lower = x, lower
    if best is None:
        raise ValueError("exact matrix oracle found no feasible maximin vertex")
    return best, best_lower, examined


def _column_minimax(values: Matrix, *, tolerance: float, max_vertices: int) -> tuple[tuple[float, ...], float, int]:
    n_rows, n_cols = len(values), len(values[0])
    constraints: tuple[tuple[str, int], ...] = (
        tuple(("payoff", row) for row in range(n_rows))
        + tuple(("zero", column) for column in range(n_cols))
    )
    best: tuple[float, ...] | None = None
    best_upper = math.inf
    examined = 0
    for active in combinations(constraints, n_cols):
        examined += 1
        if examined > max_vertices:
            raise ValueError("exact matrix oracle exceeded its vertex-enumeration limit")
        coefficients = [[1.0] * n_cols + [0.0]]
        rhs = [1.0]
        for kind, index in active:
            if kind == "payoff":
                coefficients.append([values[index][column] for column in range(n_cols)] + [-1.0])
            else:
                coefficients.append([1.0 if column == index else 0.0 for column in range(n_cols)] + [0.0])
            rhs.append(0.0)
        solution = _solve_linear_system(coefficients, rhs, tolerance=tolerance * 0.01)
        if solution is None:
            continue
        y = solution[:-1]
        if any(probability < -tolerance for probability in y):
            continue
        y = normalize(tuple(max(0.0, probability) for probability in y))
        rows = row_action_values(values, y)
        upper = max(rows)
        if upper - tolerance > solution[-1]:
            continue
        if upper < best_upper - tolerance:
            best, best_upper = y, upper
    if best is None:
        raise ValueError("exact matrix oracle found no feasible minimax vertex")
    return best, best_upper, examined


def solve_matrix_nash(matrix: MatrixGame | Sequence[Sequence[Any]], *, tolerance: float = 1.0e-9,
                      max_vertices: int = 200_000) -> MatrixNash:
    """Solve a small zero-sum matrix by deterministic LP-vertex enumeration."""

    game = coerce_matrix_game(matrix)
    if not game.complete:
        raise ValueError("cannot exactly solve an incomplete matrix")
    values = game.values
    tolerance = max(1.0e-12, float(tolerance))
    x, lower, row_vertices = _row_maximin(values, tolerance=tolerance, max_vertices=max_vertices)
    y, upper, column_vertices = _column_minimax(values, tolerance=tolerance, max_vertices=max_vertices)
    gap = max(0.0, upper - lower)
    return MatrixNash(
        p1_strategy=x,
        p2_strategy=y,
        value=(lower + upper) / 2.0,
        lower_bound=lower,
        upper_bound=upper,
        nash_gap=gap,
        expected_value=expected_payoff(values, x, y),
        row_vertices=row_vertices,
        column_vertices=column_vertices,
    )


solve_exact_matrix = solve_matrix_nash
solve_zero_sum_matrix = solve_matrix_nash


def select_action(strategy: Mapping[ActionId, float], *, seed: int = 0,
                  selection: str = "argmax") -> ActionId | None:
    """Pick a root action deterministically or by deterministic inverse-CDF."""

    if not strategy:
        return None
    ordered = tuple(sorted(strategy))
    if str(selection).lower() != "sample":
        return max(ordered, key=lambda action_id: (float(strategy[action_id]), bytes(255 - byte for byte in action_id)))
    rng = random.Random(int(seed))
    target = rng.random()
    total = 0.0
    normalized = normalize(tuple(strategy[action_id] for action_id in ordered))
    for action_id, probability in zip(ordered, normalized):
        total += probability
        if target < total:
            return action_id
    return ordered[-1]


def _safe_action_id(game: MatrixGame, requested: Any | None) -> ActionId:
    records = game.p1_records
    if not records:
        raise ValueError("root support is empty")
    if requested is None:
        return records[0].action_id
    try:
        return resolve_action_id(requested, records)
    except KeyError:
        # A specified action outside the frozen root support is a structural
        # error.  Falling back to a stable first action remains fail-closed.
        return records[0].action_id


def _fallback_result(game: MatrixGame, limits: SolveLimits, *, reason: str,
                     simulator_calls: int = 0) -> SolverResult:
    safe = _safe_action_id(game, limits.safe_action)
    p1 = {action_id: 1.0 if action_id == safe else 0.0 for action_id in game.p1_ids}
    p2 = {action_id: probability for action_id, probability in zip(game.p2_ids, uniform(len(game.p2_ids)))}
    return SolverResult(
        p1_strategy=p1,
        p2_strategy=p2,
        value=None,
        iterations=0,
        simulator_calls=simulator_calls,
        complete=False,
        selected_action=safe,
        diagnostics={"fallback": True, "reason": reason, "root_support_complete": False},
        termination=reason,
    )


def solve_root_matrix(matrix: MatrixGame | Sequence[Sequence[Any]], limits: SolveLimits | Mapping[str, Any] | Any | None = None) -> SolverResult:
    """Solve only a fully materialized root matrix, otherwise return its safe row.

    This deliberately never treats a missing matrix cell as a zero payoff and
    never returns a partial iterative policy after a deadline.
    """

    game = coerce_matrix_game(matrix)
    bound = coerce_limits(limits)
    if not game.complete:
        return _fallback_result(game, bound, reason="incomplete-root-matrix")
    if bound.stopped():
        return _fallback_result(game, bound, reason="deadline-before-root-solve")
    if int(bound.max_iterations) <= 0:
        return _fallback_result(game, bound, reason="zero-iteration-budget")
    solver = MatrixRegretSolver(game, variant=bound.variant)
    result = solver.run(int(bound.max_iterations), should_stop=bound.stopped)
    if not result.complete:
        return _fallback_result(game, bound, reason=result.termination)
    p1 = {action_id: probability for action_id, probability in zip(game.p1_ids, result.p1_average)}
    p2 = {action_id: probability for action_id, probability in zip(game.p2_ids, result.p2_average)}
    selected = select_action(p1, seed=bound.seed, selection=bound.selection)
    return SolverResult(
        p1_strategy=p1,
        p2_strategy=p2,
        value=result.value,
        iterations=result.iterations,
        simulator_calls=0,
        complete=True,
        selected_action=selected,
        diagnostics={
            "nash_conv": result.certificate.nash_conv,
            "lower_bound": result.certificate.lower_bound,
            "upper_bound": result.certificate.upper_bound,
            "current_p1_strategy": {action_id: probability
                                    for action_id, probability in zip(game.p1_ids, result.p1_current)},
            "current_p2_strategy": {action_id: probability
                                    for action_id, probability in zip(game.p2_ids, result.p2_current)},
            "variant": solver.variant,
            "linear_averaging": solver.linear_averaging,
            "root_support_complete": True,
        },
        termination="completed",
    )
