from __future__ import annotations

import random
import unittest
from enum import IntEnum
import os
from pathlib import Path
import subprocess
import sys

from algos.hybrid_clean.core.solvers.matrix import (
    MatrixGame,
    MatrixRegretSolver,
    expected_payoff,
    nash_conv,
    nashconv,
    solve_matrix_nash,
    solve_root_matrix,
)
from algos.hybrid_clean.core.solvers.actions import stable_action_hash


MATCHING_PENNIES = ((1.0, -1.0), (-1.0, 1.0))
RPS = ((0.0, -1.0, 1.0), (1.0, 0.0, -1.0), (-1.0, 1.0, 0.0))


class MatrixSolverTests(unittest.TestCase):
    def test_stable_hash_keeps_enum_action_type_distinct_from_primitive(self) -> None:
        class Choice(IntEnum):
            ONE = 1

        self.assertNotEqual(stable_action_hash(Choice.ONE), stable_action_hash(1))

    def test_stable_hash_is_process_hash_seed_independent(self) -> None:
        code = (
            "from algos.hybrid_clean.core.solvers.actions import stable_action_hex; "
            "print(stable_action_hex({'ops': [('spawn', 2), ('hold', 0)]}))"
        )
        root = str(Path(__file__).resolve().parents[5])
        outputs = []
        for seed in ("1", "987654"):
            env = {**os.environ, "PYTHONHASHSEED": seed, "PYTHONPATH": root}
            outputs.append(subprocess.check_output([sys.executable, "-c", code], text=True, env=env).strip())
        self.assertEqual(outputs[0], outputs[1])
    def test_matching_pennies_exact_and_rm_plus(self) -> None:
        exact = solve_matrix_nash(MATCHING_PENNIES)
        self.assertAlmostEqual(exact.value, 0.0, places=12)
        self.assertLessEqual(exact.nash_gap, 1.0e-12)
        self.assertEqual(exact.p1_strategy, (0.5, 0.5))
        self.assertEqual(exact.p2_strategy, (0.5, 0.5))

        result = solve_root_matrix(MATCHING_PENNIES, {"max_iterations": 2_000, "seed": 9})
        self.assertTrue(result.complete)
        self.assertAlmostEqual(result.value or 0.0, 0.0, places=12)
        self.assertLess(result.diagnostics["nash_conv"], 1.0e-12)

    def test_rps_and_lcfr_converge_from_asymmetric_regrets(self) -> None:
        solver = MatrixRegretSolver(RPS, variant="lcfr")
        solver.p1_regrets[:] = [3.0, 0.0, 0.0]
        solver.p2_regrets[:] = [0.0, 2.0, 0.0]
        result = solver.run(15_000)
        self.assertTrue(result.complete)
        self.assertLess(result.certificate.nash_conv, 0.025)
        for probability in result.p1_average + result.p2_average:
            self.assertGreaterEqual(probability, 0.0)
        self.assertAlmostEqual(sum(result.p1_average), 1.0)
        self.assertAlmostEqual(sum(result.p2_average), 1.0)

    def test_rectangular_game_and_nashconv_certificate(self) -> None:
        matrix = ((1.0, 2.0, 3.0), (-2.0, -1.0, 0.0))
        exact = solve_matrix_nash(matrix)
        self.assertAlmostEqual(exact.value, 1.0, places=12)
        self.assertEqual(exact.p1_strategy, (1.0, 0.0))
        self.assertEqual(exact.p2_strategy, (1.0, 0.0, 0.0))
        certificate = nash_conv(matrix, exact.p1_strategy, exact.p2_strategy)
        self.assertLess(certificate.nash_conv, 1.0e-12)
        self.assertAlmostEqual(float(certificate), nashconv(matrix, exact.p1_strategy, exact.p2_strategy))

    def test_random_matrix_average_closes_exact_gap(self) -> None:
        rng = random.Random(731)
        matrix = tuple(tuple(rng.uniform(-2.0, 2.0) for _ in range(4)) for _ in range(3))
        exact = solve_matrix_nash(matrix)
        solver = MatrixRegretSolver(matrix, variant="rm+")
        solver.p1_regrets[:] = [1.0, 0.0, 2.0]
        solver.p2_regrets[:] = [0.0, 3.0, 0.0, 1.0]
        approximate = solver.run(40_000)
        self.assertLess(approximate.certificate.nash_conv, 0.02)
        self.assertLess(abs(approximate.value - exact.value), 0.025)

    def test_action_permutation_keeps_hash_keyed_policy(self) -> None:
        first = MatrixGame(
            ((2.0, -1.0), (0.0, 1.0)),
            p1_actions=("A", "B"), p2_actions=("X", "Y"),
        )
        # Same game, but both external supports and associated numeric rows/
        # columns arrive in reverse order.
        second = MatrixGame(
            ((1.0, 0.0), (-1.0, 2.0)),
            p1_actions=("B", "A"), p2_actions=("Y", "X"),
        )
        a = solve_root_matrix(first, {"max_iterations": 10_000, "seed": 41})
        b = solve_root_matrix(second, {"max_iterations": 10_000, "seed": 41})
        self.assertEqual(a.p1_strategy, b.p1_strategy)
        self.assertEqual(a.p2_strategy, b.p2_strategy)
        self.assertEqual(a.selected_action, b.selected_action)

    def test_average_is_more_stable_than_current_strategy(self) -> None:
        solver = MatrixRegretSolver(RPS, variant="rm+")
        solver.p1_regrets[:] = [7.0, 0.0, 0.0]
        solver.p2_regrets[:] = [0.0, 0.0, 5.0]
        result = solver.run(5_000)
        average_gap = result.certificate.nash_conv
        current_gap = nash_conv(RPS, result.p1_current, result.p2_current).nash_conv
        self.assertLessEqual(average_gap, current_gap + 1.0e-12)
        self.assertNotEqual(result.p1_average, result.p1_current)

    def test_incomplete_root_matrix_returns_safe_action_not_partial_policy(self) -> None:
        game = MatrixGame(((1.0, None),), p1_actions=("safe",), p2_actions=("x", "y"), complete=False)
        result = solve_root_matrix(game, {"safe_action": "safe", "max_iterations": 50})
        self.assertFalse(result.complete)
        self.assertEqual(result.selected_action, game.p1_ids[0])
        self.assertEqual(result.p1_strategy[game.p1_ids[0]], 1.0)


if __name__ == "__main__":
    unittest.main()
