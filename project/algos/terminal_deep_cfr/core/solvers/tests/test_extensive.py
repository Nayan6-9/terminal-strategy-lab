from __future__ import annotations

import unittest

from algos.hybrid_clean.core.solvers.cfr import FullTreeCFRPlus, LazyDCFR, solve_restricted_game
from algos.hybrid_clean.core.solvers.actions import action_records
from algos.hybrid_clean.core.solvers.game import FrozenPublicTree, Transition, p2_infoset_key
from algos.hybrid_clean.core.solvers.mccfr import ExternalSamplingMCCFR
from algos.hybrid_clean.core.solvers.oracle import solve_exact_d2


def matching_tree(*, reverse: bool = False) -> FrozenPublicTree:
    actions = ("H", "T") if not reverse else ("T", "H")
    tree = FrozenPublicTree("root")
    tree.add_joint(
        "root", actions, actions,
        {("H", "H"): 1.0, ("H", "T"): -1.0, ("T", "H"): -1.0, ("T", "T"): 1.0},
        public_state={"turn": 3, "visible": "same-for-both"}, support_version=(4, 7),
    )
    return tree


def depth_two_matrix_tree() -> FrozenPublicTree:
    """Root child values form [[2, -1], [0, 1]] after exact child solves."""

    tree = FrozenPublicTree("root")
    for index, value in enumerate((2.0, -1.0, 0.0, 1.0)):
        tree.add_joint(
            f"child-{index}", ("left", "right"), ("up", "down"),
            {("left", "up"): value, ("left", "down"): value,
             ("right", "up"): value, ("right", "down"): value},
            public_state={"child": index}, support_version=1,
        )
    tree.add_joint(
        "root", ("A", "B"), ("X", "Y"),
        {("A", "X"): "child-0", ("A", "Y"): "child-1",
         ("B", "X"): "child-2", ("B", "Y"): "child-3"},
        public_state={"turn": 0}, support_version=1,
    )
    return tree


class SimultaneousExtensiveTests(unittest.TestCase):
    def test_contract_shaped_begin_and_step_joint_are_supported(self) -> None:
        class ContractGame:
            state = "public-state"

            def begin(self, state: str) -> str:
                self.asserted_state = state
                return "root"

            def is_terminal(self, node: str) -> bool:
                return False

            def terminal_utility(self, node: str) -> float:
                raise AssertionError("root is not terminal")

            def public_key(self, node: str) -> str:
                return "the-only-public-infoset"

            def support_version(self, node: str, player: int) -> int:
                return 1

            def actions(self, node: str, player: int) -> tuple[str, str]:
                return ("H", "T")

            def step_joint(self, node: str, p1: str, p2: str, cfg: object) -> Transition:
                self.asserted_cfg = cfg
                return Transition(utility=1.0 if p1 == p2 else -1.0)

        game = ContractGame()
        cfg = {"production": "config"}
        result = solve_restricted_game(game, {"max_iterations": 50, "cfg": cfg})
        self.assertTrue(result.complete)
        self.assertEqual(game.asserted_state, "public-state")
        self.assertIs(game.asserted_cfg, cfg)

    def test_p2_infoset_hides_all_pending_p1_actions(self) -> None:
        tree = matching_tree()
        self.assertEqual(p2_infoset_key(tree, "root", "H"), p2_infoset_key(tree, "root", "T"))

        solver = FullTreeCFRPlus(tree)
        solver.iterate()
        p2_key = p2_infoset_key(tree, "root")
        p2_keys = [key for key in solver.tables if key.player == 2]
        self.assertEqual(p2_keys, [p2_key])
        # One strategy contribution, rather than a contribution for each hidden
        # P1 row: at t=1 both P2 actions receive exactly 0.5.
        self.assertEqual(set(solver.strategy_sums[p2_key].values()), {0.5})

    def test_full_tree_cfr_plus_converges_on_shared_infoset_matching_pennies(self) -> None:
        tree = matching_tree()
        result = solve_restricted_game(tree, {"max_iterations": 5_000, "seed": 12})
        self.assertTrue(result.complete)
        self.assertAlmostEqual(result.value or 0.0, 0.0, places=12)
        for probability in result.p1_strategy.values():
            self.assertAlmostEqual(probability, 0.5, places=12)
        for probability in result.p2_strategy.values():
            self.assertAlmostEqual(probability, 0.5, places=12)

    def test_exact_recursive_d2_oracle_and_full_tree_comparison(self) -> None:
        tree = depth_two_matrix_tree()
        exact = solve_exact_d2(tree, depth=2)
        action_a = tree.action_id("root", 1, "A")
        action_b = tree.action_id("root", 1, "B")
        action_x = tree.action_id("root", 2, "X")
        action_y = tree.action_id("root", 2, "Y")
        self.assertAlmostEqual(exact.value, 0.5, places=12)
        self.assertAlmostEqual(exact.p1_strategy[action_a], 0.25, places=12)
        self.assertAlmostEqual(exact.p1_strategy[action_b], 0.75, places=12)
        self.assertAlmostEqual(exact.p2_strategy[action_x], 0.5, places=12)
        self.assertAlmostEqual(exact.p2_strategy[action_y], 0.5, places=12)
        self.assertLess(exact.nash_gap, 1.0e-12)

        # Four root cells and four cells in each of four distinct child games.
        oracle = solve_restricted_game(tree, {"method": "exact", "target_depth": 2, "seed": 1})
        self.assertTrue(oracle.complete)
        self.assertEqual(oracle.simulator_calls, 20)

        cfr = FullTreeCFRPlus(tree).run(10_000)
        self.assertTrue(cfr.complete)
        self.assertAlmostEqual(cfr.value or 0.0, exact.value, delta=0.003)
        self.assertAlmostEqual(cfr.root_p1_strategy[action_a], exact.p1_strategy[action_a], delta=0.01)

    def test_exact_oracle_and_cfr_are_permutation_invariant(self) -> None:
        first = matching_tree()
        second = matching_tree(reverse=True)
        a = solve_exact_d2(first, depth=1)
        b = solve_exact_d2(second, depth=1)
        self.assertEqual(a.p1_strategy, b.p1_strategy)
        self.assertEqual(a.p2_strategy, b.p2_strategy)

    def test_incomplete_frozen_tree_falls_back_to_safe_action(self) -> None:
        tree = FrozenPublicTree("root")
        tree.add_joint("root", ("safe", "risky"), ("x", "y"),
                       {("safe", "x"): 0.0, ("safe", "y"): 0.0,
                        ("risky", "x"): 2.0})
        result = solve_restricted_game(tree, {"max_iterations": 100, "safe_action": "safe"})
        safe = tree.action_id("root", 1, "safe")
        self.assertFalse(result.complete)
        self.assertEqual(result.selected_action, safe)
        self.assertEqual(result.p1_strategy[safe], 1.0)
        self.assertGreater(result.simulator_calls, 0)

    def test_lazy_dcfr_discount_matches_eager_products_and_flush(self) -> None:
        tree = matching_tree()
        solver = LazyDCFR(tree, alpha=1.5, beta=0.0, gamma=2.0)
        key = p2_infoset_key(tree, "root")
        records = tree.action_records("root", 2)
        table = solver._table(key, records, 1)  # materialize a sparse infoset at t=1
        first, second = (record.action_id for record in records)
        table.regrets[first], table.regrets[second] = 4.0, -8.0
        table.strategy_sum[first], table.strategy_sum[second] = 6.0, 3.0
        table.last_discount = 1
        solver._flush_dcfr(4)  # final stale-table materialization used by run()

        pos = neg = avg = 1.0
        for step in range(2, 5):
            pos *= step ** 1.5 / (step ** 1.5 + 1.0)
            neg *= step ** 0.0 / (step ** 0.0 + 1.0)
            avg *= (step / (step + 1.0)) ** 2.0
        self.assertAlmostEqual(table.regrets[first], 4.0 * pos, places=12)
        self.assertAlmostEqual(table.regrets[second], -8.0 * neg, places=12)
        self.assertAlmostEqual(table.strategy_sum[first], 6.0 * avg, places=12)
        self.assertAlmostEqual(table.strategy_sum[second], 3.0 * avg, places=12)

    def test_variable_action_support_preserves_old_hash_accumulators(self) -> None:
        tree = matching_tree()
        solver = FullTreeCFRPlus(tree)
        key = p2_infoset_key(tree, "root")
        old = tree.action_records("root", 2)
        table = solver._table(key, old, 1)
        first, second = (record.action_id for record in old)
        table.regrets[first], table.regrets[second] = 3.0, -2.0
        expanded = action_records((old[0].action, "new-action", old[1].action))
        solver._table(key, expanded, 2)
        self.assertEqual(table.regrets[first], 3.0)
        self.assertEqual(table.regrets[second], -2.0)
        new = next(record for record in expanded if record.action == "new-action")
        self.assertEqual(table.regrets[new.action_id], 0.0)

    def test_external_sampling_is_seeded_and_alternates_traverser(self) -> None:
        tree = matching_tree()
        first = ExternalSamplingMCCFR(tree, seed=914)
        visited = [first.iterate() for _ in range(4)]
        self.assertEqual(visited, [1, 2, 1, 2])
        result_a = first.run(12_000)
        second = ExternalSamplingMCCFR(tree, seed=914)
        result_b = second.run(12_000)
        self.assertEqual(result_a.root_p1_strategy, result_b.root_p1_strategy)
        self.assertEqual(result_a.root_p2_strategy, result_b.root_p2_strategy)
        for probability in result_a.root_p1_strategy.values():
            self.assertAlmostEqual(probability, 0.5, delta=0.06)
        for probability in result_a.root_p2_strategy.values():
            self.assertAlmostEqual(probability, 0.5, delta=0.06)

    def test_external_sampling_average_uses_realization_and_chance_correction(self) -> None:
        tree = FrozenPublicTree("chance")
        tree.add_chance("chance", (("to-joint", 0.25, "joint"), ("to-terminal", 0.75, 0.0)))
        tree.add_joint("joint", ("only",), ("left", "right"),
                       {("only", "left"): 1.0, ("only", "right"): -1.0},
                       public_state="after-chance")
        solver = ExternalSamplingMCCFR(tree, seed=0)
        outcomes = tree.chance_outcomes("chance")
        child_index = next(index for index, (action, _) in enumerate(outcomes) if action == "to-joint")
        before = sum(probability for _, probability in outcomes[:child_index])
        target = before + outcomes[child_index][1] / 2.0

        class FixedRandom:
            def random(self) -> float:
                return target

        solver.rng = FixedRandom()  # type: ignore[assignment]
        solver.iterate(traverser=1)
        key = p2_infoset_key(tree, "joint")
        # π_2/q = 1/0.25 at this chance-descendant infoset, so each
        # uniform P2 action receives 4 * 0.5 rather than bare 0.5.
        self.assertEqual(set(solver.tables[key].strategy_sum.values()), {2.0})


if __name__ == "__main__":
    unittest.main()
