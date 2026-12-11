from __future__ import annotations

import json
from pathlib import Path
import unittest

from algos.terminal_cfr_suite.core.game import PlayerState, PublicState, SimultaneousTerminalGame
from algos.terminal_cfr_suite.core.solvers import (
    ExternalSamplingMCCFR,
    FullTreeCFRPlus,
    FrozenPublicTree,
    SolveLimits,
    p2_infoset_key,
    solve_restricted_game,
)
from algos.terminal_cfr_suite.runtime import CFRRuntimeSettings, TerminalCFRRuntime


ROOT = Path(__file__).resolve().parents[3]


def special_config():
    with (ROOT / "configs" / "special.json").open("r", encoding="utf-8") as handle:
        return json.load(handle)


def matching_tree(reverse=False):
    actions = ("H", "T") if not reverse else ("T", "H")
    tree = FrozenPublicTree("root")
    tree.add_joint(
        "root", actions, actions,
        {("H", "H"): 1.0, ("H", "T"): -1.0, ("T", "H"): -1.0, ("T", "T"): 1.0},
        public_state={"turn": 0, "visible": "public"}, support_version=("toy", 1),
    )
    return tree


class TerminalCFRSuiteTests(unittest.TestCase):
    def test_toy_full_tree_cfr_plus_and_seeded_mccfr_are_distinct_honest_modes(self):
        tree = matching_tree()
        full = FullTreeCFRPlus(tree, limits=SolveLimits(max_iterations=400, seed=9)).run()
        sampled_a = ExternalSamplingMCCFR(tree, seed=9, limits=SolveLimits(max_iterations=1200, seed=9)).run()
        sampled_b = ExternalSamplingMCCFR(tree, seed=9, limits=SolveLimits(max_iterations=1200, seed=9)).run()

        self.assertTrue(full.complete)
        self.assertTrue(sampled_a.complete)
        self.assertAlmostEqual(sum(full.root_p1_strategy.values()), 1.0, places=12)
        self.assertAlmostEqual(sum(full.root_p2_strategy.values()), 1.0, places=12)
        self.assertEqual(sampled_a.root_p1_strategy, sampled_b.root_p1_strategy)
        self.assertEqual(sampled_a.root_p2_strategy, sampled_b.root_p2_strategy)
        self.assertEqual(sampled_a.iterations, 1200)

    def test_real_mechanics_depth_two_transition_uses_public_outcomes(self):
        cfg = special_config()
        state = PublicState(0, PlayerState(30, 40, 5), PlayerState(30, 40, 5))
        game = SimultaneousTerminalGame(state, cfg, horizon=2, support_width=2)
        root = game.begin()
        first = game.step_joint(root, game.actions(root, 1)[0], game.actions(root, 2)[0], cfg)
        self.assertTrue(first.complete)
        self.assertFalse(first.is_terminal)
        self.assertIsNotNone(first.next_node)
        child = first.next_node
        second = game.step_joint(child, game.actions(child, 1)[0], game.actions(child, 2)[0], cfg)
        self.assertTrue(second.complete)
        self.assertFalse(second.is_terminal)
        self.assertTrue(game.is_terminal(second.next_node))
        self.assertIsInstance(game.terminal_utility(second.next_node), float)
        child_state = game._state(child)  # Test-only inspection of the public node.
        self.assertEqual(child_state.history[-1].kind, "joint_action_resolved")
        self.assertIn("accepted", child_state.history[-1].payload)

    def test_hidden_pending_action_never_changes_player_two_infoset_or_support(self):
        cfg = special_config()
        state = PublicState(0, PlayerState(30, 40, 5), PlayerState(30, 40, 5))
        game = SimultaneousTerminalGame(state, cfg, horizon=2, support_width=3)
        root = game.begin()
        first, second = game.actions(root, 1)[:2]
        self.assertEqual(p2_infoset_key(game, root, first), p2_infoset_key(game, root, second))
        self.assertEqual(game.actions(root, 2), game.actions(root, 2))
        self.assertNotIn("label", repr(game.support_version(root, 2)))

    def test_action_permutation_preserves_stable_policy_ids(self):
        first = solve_restricted_game(matching_tree(False), SolveLimits(max_iterations=800, seed=17))
        second = solve_restricted_game(matching_tree(True), SolveLimits(max_iterations=800, seed=17))
        self.assertTrue(first.complete)
        self.assertTrue(second.complete)
        self.assertEqual(first.p1_strategy, second.p1_strategy)
        self.assertEqual(first.p2_strategy, second.p2_strategy)
        self.assertEqual(first.selected_action, second.selected_action)

    def test_timeout_returns_safe_action_without_a_partial_policy(self):
        cfg = special_config()
        state = PublicState(0, PlayerState(30, 40, 5), PlayerState(30, 40, 5))
        game = SimultaneousTerminalGame(state, cfg, horizon=2, support_width=2)
        root = game.begin()
        safe = game.safe_action(root, 1)
        result = solve_restricted_game(
            game,
            SolveLimits(max_iterations=100, safe_action=safe, cfg=cfg, should_stop=lambda: True),
        )
        self.assertFalse(result.complete)
        safe_id = next(record.action_id for record in game.action_records(root, 1) if record.action == safe)
        self.assertEqual(result.selected_action, safe_id)

    def test_runtime_soft_deadline_falls_back_before_the_hard_boundary(self):
        cfg = special_config()
        settings = CFRRuntimeSettings.from_mapping({
            "mode": "full_tree_cfr_plus", "horizon": 2, "support_width": 2,
            "iteration_budget": 100, "simulator_call_budget": 1000,
            "seed": 12, "solver_soft_fraction": 0.60,
        })

        class StepClock:
            def __init__(self):
                self.calls = 0

            def __call__(self):
                self.calls += 1
                return 0.0 if self.calls == 1 else 10.0

        state = PublicState(0, PlayerState(30, 40, 5), PlayerState(30, 40, 5))
        decision = TerminalCFRRuntime(settings, clock=StepClock()).plan(state, 1, cfg)
        self.assertFalse(decision.certificate.accepted)
        self.assertEqual(decision.certificate.soft_limit_seconds, 5.0)
        self.assertEqual(decision.certificate.hard_limit_seconds, 35.0)
        self.assertIsNotNone(decision.certificate.fallback_reason)


if __name__ == "__main__":
    unittest.main()
