from __future__ import annotations

import unittest

from algos.hybrid_clean.core.solvers.search import GrowingTreeSearch


class DeadlineSafeSearchTests(unittest.TestCase):
    def test_safe_action_is_present_before_generation_and_roles_deduplicate(self) -> None:
        search = GrowingTreeSearch("hold")
        search.add_root_action("hold", player=1, roles=("hold", "hard_policy"))
        search.add_root_action("attack", player=1)
        search.add_root_action("threat", player=2)
        self.assertEqual(len(search.p1_records), 2)
        self.assertEqual(search.roles[search.safe_action_id], frozenset({"safe", "hold", "hard_policy"}))

    def test_deadline_or_call_cap_never_publishes_partial_root_support(self) -> None:
        search = GrowingTreeSearch("safe", p1_actions=("risk",), p2_actions=("x", "y"))
        calls: list[tuple[str, str]] = []

        def evaluate(row: str, column: str) -> float:
            calls.append((row, column))
            return 3.0 if row == "risk" else 0.0

        result = search.build_and_solve(evaluate, {"max_simulator_calls": 1, "max_iterations": 100})
        self.assertEqual(len(calls), 1)
        self.assertFalse(result.complete)
        self.assertEqual(result.selected_action, search.safe_action_id)
        self.assertEqual(result.p1_strategy[search.safe_action_id], 1.0)
        self.assertFalse(result.diagnostics["root_support_complete"])

    def test_final_allowed_cell_can_complete_then_solve(self) -> None:
        search = GrowingTreeSearch("safe", p1_actions=("risk",), p2_actions=("x", "y"))

        def evaluate(row: str, column: str) -> float:
            return 1.0 if row == "risk" else 0.0

        result = search.build_and_solve(
            evaluate,
            {"max_simulator_calls": 4, "max_iterations": 3_000, "safe_action": "safe"},
        )
        self.assertTrue(result.complete)
        # Root cells are evaluated once by the growing builder, then preloaded
        # into CFR; the solve neither exceeds nor hides that budget usage.
        self.assertEqual(result.simulator_calls, 4)
        self.assertTrue(result.diagnostics["root_support_complete"])


if __name__ == "__main__":
    unittest.main()
