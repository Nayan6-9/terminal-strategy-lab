from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.candidates import CandidateSet, FullAction
from core.candidates.model import MobileOp, StationaryOp
from runtime import matrix_agent
from runtime.live_adapter import ReplayRejected, replay_full_action
from runtime.matrix_agent import MatrixAgent, SolverResult


def config():
    from core.candidates.test_compiler import test_config
    return test_config()


class Player:
    def __init__(self):
        self.hp, self.sp, self.mp = 30, 40, 20


class State:
    turn = 1
    structures = ()

    def __init__(self):
        self.p1, self.p2 = Player(), Player()


class Transition:
    complete = True
    action_phase_complete = True
    terminal_reason = "focused-test"
    backend = "focused-python"

    def __init__(self, value: float):
        self.terminal_utility_p1 = float(value)


class Provider:
    backend = "focused-python"

    def __init__(self):
        self.calls = []

    def begin(self, state):
        return state

    def step_joint(self, _node, row, column, _cfg):
        self.calls.append((row, column))
        row_score = sum(op.count for op in row.mobile)
        column_score = sum(op.count for op in column.mobile)
        return Transition(row_score - column_score)


def action(index: int, *, mobile: bool = False) -> FullAction:
    if mobile:
        return FullAction(mobile=(MobileOp(3, index % 14, 13 - (index % 2), index + 1),))
    return FullAction(stationary=(StationaryOp("build", 2, index, min(13, index)),))


def support(actions, player: int, diagnostics=()) -> CandidateSet:
    values = tuple(actions)
    tags = (("hold", 0), ("safe", 0), ("hard", 0))
    return CandidateSet(values, player, 12, tags, tuple(diagnostics))


class RootSupportIntegrationTests(unittest.TestCase):
    def _plan_with_supports(self, rows, columns, *, player=1, solver=None):
        provider = Provider()
        with mock.patch.object(matrix_agent, "generate_candidates", side_effect=(rows, columns)):
            decision = MatrixAgent(
                mechanics=provider, solver_iterations=64, solver=solver,
            ).plan(State(), player, config())
        return decision, provider

    def test_complete_one_by_one_support_is_certified(self):
        rows, columns = support((FullAction(),), 1), support((FullAction(),), 2)
        decision, provider = self._plan_with_supports(rows, columns)
        self.assertTrue(decision.used_matrix)
        self.assertTrue(decision.certificate.accepted)
        self.assertEqual((1, 1, 1), (
            decision.certificate.rows,
            decision.certificate.columns,
            decision.certificate.expected_cells,
        ))
        self.assertEqual(1, len(provider.calls))

    def test_complete_unequal_support_uses_n_times_m_and_correct_p2_index(self):
        rows = support((action(1), action(2)), 1)
        columns = support((action(3), action(4), action(5)), 2)

        def choose_last_column(matrix, _limits):
            self.assertEqual((2, 3), (len(matrix), len(matrix[0])))
            return SolverResult((0.75, 0.25), (0.0, 0.0, 1.0),
                                sum(0.75 * matrix[0][column] * (1.0 if column == 2 else 0.0)
                                    + 0.25 * matrix[1][column] * (1.0 if column == 2 else 0.0)
                                    for column in range(3)),
                                1, 0, True, 0, 2)

        decision, provider = self._plan_with_supports(
            rows, columns, player=2, solver=choose_last_column,
        )
        self.assertTrue(decision.used_matrix)
        self.assertIs(decision.action, columns.actions[2])
        self.assertEqual(6, decision.certificate.expected_cells)
        self.assertEqual(6, decision.certificate.evaluated_cells)
        self.assertEqual(6, len(provider.calls))

    def test_full_twelve_by_twelve_support_remains_certified(self):
        rows = support(tuple(action(index, mobile=True) for index in range(12)), 1)
        columns = support(tuple(action(index, mobile=True) for index in range(12)), 2)
        decision, provider = self._plan_with_supports(rows, columns)
        self.assertTrue(decision.certificate.accepted)
        self.assertEqual(144, decision.certificate.expected_cells)
        self.assertEqual(144, len(provider.calls))

    def test_deadline_partial_compiler_support_is_rejected_before_simulation(self):
        rows = support((action(1), action(2)), 1,
                       (("compiler", "deadline-during-optional"),))
        columns = support((action(3),), 2)
        decision, provider = self._plan_with_supports(rows, columns)
        self.assertFalse(decision.used_matrix)
        self.assertEqual("row-candidate-compiler-deadline", decision.reason)
        self.assertTrue(decision.certificate.deadline_hit)
        self.assertEqual([], provider.calls)

    def test_incomplete_compiler_diagnostic_is_rejected_without_fake_deadline(self):
        rows = support((action(1),), 1)
        columns = support((action(3),), 2,
                          (("compiler", "incomplete-expansion"),))
        decision, provider = self._plan_with_supports(rows, columns)
        self.assertFalse(decision.used_matrix)
        self.assertEqual("column-candidate-compiler-incomplete", decision.reason)
        self.assertFalse(decision.certificate.deadline_hit)
        self.assertEqual([], provider.calls)

    def test_production_matrix_agent_calls_core_keyed_solver(self):
        self.assertIsNotNone(matrix_agent._core_solvers)
        rows = support((action(1), action(2)), 1)
        columns = support((action(3), action(4), action(5)), 2)
        original = matrix_agent._core_solvers.solve_root_matrix
        with mock.patch.object(matrix_agent._core_solvers, "solve_root_matrix",
                               wraps=original) as solve_spy:
            decision, _provider = self._plan_with_supports(rows, columns)
        self.assertTrue(decision.used_matrix)
        solve_spy.assert_called_once()
        game = solve_spy.call_args.args[0]
        self.assertIsInstance(game, matrix_agent._core_solvers.MatrixGame)
        self.assertEqual((2, 3), (len(game.p1_actions), len(game.p2_actions)))
        self.assertIn(("solver", "core.solvers.solve_root_matrix"),
                      decision.solver.diagnostics)

    def test_private_solver_is_only_the_explicit_core_import_fallback(self):
        with mock.patch.object(matrix_agent, "_core_solvers", None):
            solved = matrix_agent._solve_core_root_matrix(
                ((1.0, -1.0), (-1.0, 1.0)), {"iterations": 32},
                (action(1), action(2)), (action(3), action(4)),
            )
        self.assertTrue(solved.complete)
        self.assertIn(("solver", "runtime-import-fallback-cfr-plus"),
                      solved.diagnostics)

    def test_keyed_core_selection_survives_row_and_column_permutation(self):
        row_actions = (action(1), action(2))
        column_actions = (action(3), action(4))
        values = ((4.0, 4.0), (1.0, 1.0))
        first = matrix_agent._solve_core_root_matrix(
            values, {"iterations": 64}, row_actions, column_actions,
        )
        permuted = matrix_agent._solve_core_root_matrix(
            ((1.0, 1.0), (4.0, 4.0)), {"iterations": 64},
            tuple(reversed(row_actions)), tuple(reversed(column_actions)),
        )
        self.assertTrue(first.complete and permuted.complete)
        self.assertEqual(row_actions[first.selected_row],
                         tuple(reversed(row_actions))[permuted.selected_row])
        self.assertEqual(column_actions[first.selected_col],
                         tuple(reversed(column_actions))[permuted.selected_col])
        # Strategies are adapted back into each caller's exact order, not sorted-ID order.
        self.assertAlmostEqual(first.row_strategy[0], permuted.row_strategy[1])
        self.assertAlmostEqual(first.row_strategy[1], permuted.row_strategy[0])


class ReplayFailClosedTests(unittest.TestCase):
    def test_replay_stops_at_first_explicit_rejection(self):
        class Sink:
            def __init__(self):
                self.calls = 0

            def attempt_spawn(self, *_args, **_kwargs):
                self.calls += 1
                return 1 if self.calls == 1 else 0

        resolved = FullAction(stationary=(
            StationaryOp("build", 2, 10, 10),
            StationaryOp("build", 2, 11, 10),
            StationaryOp("build", 2, 12, 10),
        ))
        sink = Sink()
        with self.assertRaisesRegex(ReplayRejected, r"stationary\[1\].*expected 1"):
            replay_full_action(sink, resolved, config())
        self.assertEqual(2, sink.calls)

    def test_mobile_partial_acceptance_is_a_rejection(self):
        class Sink:
            def attempt_spawn(self, *_args, **_kwargs):
                return 2

        resolved = FullAction(mobile=(MobileOp(3, 13, 0, 4),))
        with self.assertRaisesRegex(ReplayRejected, "expected 4"):
            replay_full_action(Sink(), resolved, config())

    def test_non_deadline_rejection_submits_once_and_never_appends_fallback(self):
        spec = importlib.util.spec_from_file_location(
            "hybrid_clean_rejection_submit", ROOT / "algo_strategy.py",
        )
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)

        class LiveState:
            SP, MP = "SP", "MP"
            my_health = enemy_health = 30
            turn_number = 1
            game_map = []

            def __init__(self):
                self._player_resources = [{"SP": 40, "MP": 20}, {"SP": 40, "MP": 20}]
                self.attempts = 0
                self.submits = 0

            def get_resource(self, resource, player):
                return self._player_resources[player][resource]

            def attempt_spawn(self, *_args, **_kwargs):
                self.attempts += 1
                return 0

            def submit_turn(self):
                self.submits += 1

        forced = FullAction(stationary=(
            StationaryOp("build", 2, 10, 10),
            StationaryOp("build", 2, 11, 10),
        ))
        algorithm = module.AlgoStrategy()
        algorithm.on_game_start(config())
        algorithm._agent = SimpleNamespace(plan=lambda *_args, **_kwargs: SimpleNamespace(
            action=forced, used_matrix=True, reason="forced",
        ))
        state = LiveState()
        algorithm.on_turn(state)
        self.assertEqual(1, state.attempts)
        self.assertEqual(1, state.submits)
        self.assertTrue(algorithm._action_replay_started)


if __name__ == "__main__":
    unittest.main()
