"""Anytime CFR+ for the one-turn Terminal normal-form game.

The expensive part of a turn is the exact, deterministic simulation matrix.  Once the
matrix is built, regret matching is deliberately tiny and pure Python.  The opponent
strategy is constrained to retain a configurable share of the opponent-model belief
prior; setting ``opponent_prior_mix`` to zero recovers ordinary zero-sum CFR+.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Sequence


@dataclass
class CFRResult:
    policy: list[float]
    opponent_policy: list[float]
    iterations: int
    value: float
    complete: bool


def _normalize(values: Sequence[float]) -> list[float]:
    clean = [max(0.0, float(v)) for v in values]
    total = sum(clean)
    if total <= 1.0e-12:
        return [1.0 / len(clean)] * len(clean) if clean else []
    return [v / total for v in clean]


def _regret_policy(regrets: Sequence[float]) -> list[float]:
    return _normalize(regrets)


def belief_prior(weights: Sequence[float]) -> list[float]:
    """Normalize opponent-model belief weights, with a uniform safe fallback."""
    return _normalize(weights)


def expected_payoff(matrix: Sequence[Sequence[float]], row: Sequence[float],
                    col: Sequence[float]) -> float:
    return sum(row[i] * col[j] * matrix[i][j]
               for i in range(len(row)) for j in range(len(col)))


def solve_cfr_plus(matrix: Sequence[Sequence[float]], weights: Sequence[float],
                   iterations: int, should_stop: Callable[[], bool] | None = None,
                   opponent_prior_mix: float = 0.0) -> CFRResult:
    """Solve a small zero-sum matrix with regret matching plus (CFR+).

    ``matrix[i][j]`` is our utility.  The column player receives its negation.  To
    preserve the supplied opponent-model belief information without resurrecting the
    harmful hard worst-case floor, the column policy used in every update is
    ``(1-a)*RM(regrets) + a*belief_prior``.  Thus ``a=0`` is normal CFR+, while a
    small positive value gives the threat model a bounded, explicit role.
    """
    n_rows = len(matrix)
    n_cols = len(matrix[0]) if n_rows else 0
    if n_rows == 0 or n_cols == 0:
        return CFRResult([], [], 0, 0.0, False)
    if any(len(row) != n_cols for row in matrix):
        raise ValueError("matrix must be rectangular")

    iters = max(1, int(iterations))
    alpha = min(1.0, max(0.0, float(opponent_prior_mix)))
    prior = belief_prior(weights)
    if len(prior) != n_cols:
        prior = [1.0 / n_cols] * n_cols

    row_regret = [0.0] * n_rows
    col_regret = [0.0] * n_cols
    row_sum = [0.0] * n_rows
    col_sum = [0.0] * n_cols
    completed = True
    ran = 0

    for t in range(1, iters + 1):
        if should_stop is not None and (t & 15) == 0 and should_stop():
            completed = False
            break
        x = _regret_policy(row_regret)
        y_rm = _regret_policy(col_regret)
        y = [(1.0 - alpha) * y_rm[j] + alpha * prior[j] for j in range(n_cols)]

        row_values = [sum(matrix[i][j] * y[j] for j in range(n_cols))
                      for i in range(n_rows)]
        row_value = sum(x[i] * row_values[i] for i in range(n_rows))
        # CFR+: discard negative cumulative regrets after every update.
        for i in range(n_rows):
            row_regret[i] = max(0.0, row_regret[i] + row_values[i] - row_value)

        col_values = [-sum(x[i] * matrix[i][j] for i in range(n_rows))
                      for j in range(n_cols)]
        col_value = sum(y_rm[j] * col_values[j] for j in range(n_cols))
        for j in range(n_cols):
            col_regret[j] = max(0.0, col_regret[j] + col_values[j] - col_value)

        # Linear averaging is conventional for CFR+ and stabilizes short runs.
        for i in range(n_rows):
            row_sum[i] += t * x[i]
        for j in range(n_cols):
            col_sum[j] += t * y[j]
        ran = t

    x_bar = _normalize(row_sum) if sum(row_sum) > 0 else _regret_policy(row_regret)
    y_bar = _normalize(col_sum) if sum(col_sum) > 0 else prior
    return CFRResult(x_bar, y_bar, ran, expected_payoff(matrix, x_bar, y_bar), completed)


def choose_policy_action(policy: Sequence[float], mode: str, random_unit: float) -> int:
    """Return an argmax or one deterministic inverse-CDF sample from ``policy``."""
    if not policy:
        return 0
    if str(mode).lower() == "argmax":
        return max(range(len(policy)), key=lambda i: (policy[i], -i))
    target = min(max(float(random_unit), 0.0), 0.9999999999999999)
    acc = 0.0
    for i, probability in enumerate(policy):
        acc += max(0.0, probability)
        if target < acc:
            return i
    return len(policy) - 1
