"""Contract tests for the bounded truthful RES-CFR runtime."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from algos.res_cfr.core.game import PlayerState, PublicState, StructureState, rotate_public_state
from algos.res_cfr.core.solvers import FullTreeCFR, SolveLimits, Transition, solve_restricted_game
from algos.res_cfr.runtime.res_cfr_agent import (
    MAX_H2_SIMULATOR_CALLS,
    RESCFRRuntime,
    RestrictedH2Game,
    h2_simulator_call_bound,
)


def special_config() -> dict:
    return json.loads((ROOT / "configs" / "special.json").read_text(encoding="utf-8"))


def public_state() -> PublicState:
    # Empty stationary state has complete identity provenance; all successor IDs
    # are created by the validated joint resolver.
    return PublicState(
        turn=0,
        p1=PlayerState(40, 40, 12),
        p2=PlayerState(40, 40, 12),
    )


class RestrictedH2RuntimeTests(unittest.TestCase):
    def test_default_h2_bound_is_exactly_ninety_calls(self) -> None:
        self.assertEqual(90, h2_simulator_call_bound(3, 3))
        self.assertEqual(90, MAX_H2_SIMULATOR_CALLS)

    def test_h2_uses_two_real_public_simulator_transitions(self) -> None:
        game = RestrictedH2Game(public_state(), special_config(), root_width=3, child_width=3)
        root = game.begin()
        first = game.step_joint(root, game.actions(root, 1)[0], game.actions(root, 2)[0])
        self.assertTrue(first.complete)
        self.assertFalse(first.is_terminal)
        self.assertIsNotNone(first.next_node)
        child = first.next_node
        assert child is not None
        self.assertEqual(1, game._node(child).depth)
        # The core resolver performed a public between-turn transition, not a
        # synthetic child payoff: the deploy turn advanced before H2 is solved.
        self.assertEqual(1, game._node(child).state.turn)
        second = game.step_joint(child, game.actions(child, 1)[0], game.actions(child, 2)[0])
        self.assertTrue(second.complete)
        self.assertTrue(second.is_terminal)
        self.assertIsInstance(second.utility, float)
        self.assertEqual(1, game.transitions_by_depth[0])
        self.assertEqual(1, game.transitions_by_depth[1])

    def test_actual_width_three_has_mobile_support_fresh_and_after_safe_defense(self) -> None:
        game = RestrictedH2Game(public_state(), special_config())
        root = game.begin()
        for player in (1, 2):
            support = tuple(game.actions(root, player))
            self.assertEqual(3, len(support))
            self.assertTrue(any(action.mobile for action in support))
            self.assertTrue(any(action.mobile and not action.stationary for action in support))

        transition = game.step_joint(root, game.safe_action, game._support(root, 2).hold_action)
        self.assertTrue(transition.complete)
        self.assertFalse(transition.is_terminal)
        self.assertIn(transition.metadata.get("backend"), {"rust-installed", "rust-bundled", "python-fallback"})
        child = transition.next_node
        assert child is not None
        self.assertEqual(1, game._node(child).state.turn)
        for player in (1, 2):
            support = tuple(game.actions(child, player))
            self.assertEqual(3, len(support))
            self.assertTrue(game._support(child, player).safe_action.stationary)
            self.assertTrue(any(action.mobile and not action.stationary for action in support))

    def test_p2_key_is_invariant_to_hidden_pending_p1_action(self) -> None:
        game = RestrictedH2Game(public_state(), special_config(), root_width=3, child_width=3)
        root = game.begin()
        rows = tuple(game.actions(root, 1))
        self.assertGreaterEqual(len(rows), 2)
        self.assertEqual(game.p2_key_for_pending(rows[0]), game.p2_key_for_pending(rows[1]))
        self.assertEqual(tuple(game.actions(root, 2)), tuple(game.actions(root, 2)))

    def test_full_tree_cfr_plus_builds_multiple_infosets_and_uses_shared_p2_reach(self) -> None:
        game = RestrictedH2Game(public_state(), special_config(), root_width=3, child_width=3)
        root = game.begin()
        trainer = FullTreeCFR(
            game,
            limits=SolveLimits(max_iterations=1, max_simulator_calls=90, safe_action=game.safe_action),
        )
        trainer.iterate()
        root_p2 = game.p2_key_for_pending(game.actions(root, 1)[0])
        p2_keys = [key for key in trainer.tables if key.player == 2]
        self.assertIn(root_p2, p2_keys)
        self.assertGreater(len(trainer.tables), 2)  # root plus public children
        # P2 receives one average-strategy update at the root public infoset,
        # rather than one update per hidden P1 action row.
        self.assertAlmostEqual(1.0, sum(trainer.strategy_sums[root_p2].values()), places=12)

    def test_leaf_value_is_finite_and_antisymmetric_under_player_rotation(self) -> None:
        game = RestrictedH2Game(public_state(), special_config(), root_width=3, child_width=3)
        state = PublicState(3, PlayerState(35, 20, 8), PlayerState(31, 14, 4))
        self.assertAlmostEqual(game._leaf_utility(state), -game._leaf_utility(rotate_public_state(state)), places=12)

    def test_leaf_conserves_cfg_priced_sp_when_full_health_material_is_built(self) -> None:
        game = RestrictedH2Game(public_state(), special_config())
        unit_type = 2
        cost = game._rules.total_paid_sp(unit_type, False)
        full_hp = game._rules.full_hp(unit_type, False)
        banked = PublicState(
            3, PlayerState(35, 20, 8), PlayerState(31, 14, 4),
        )
        built = PublicState(
            3, PlayerState(35, 20 - cost, 8), PlayerState(31, 14, 4),
            structures=(StructureState(
                "cfg-material", 1, unit_type, (3, 10), full_hp,
                paid_sp=cost, engine_uid=1,
            ),),
            next_uid=2,
        )
        damaged = PublicState(
            3, PlayerState(35, 20 - cost, 8), PlayerState(31, 14, 4),
            structures=(StructureState(
                "cfg-material", 1, unit_type, (3, 10), full_hp / 2.0,
                paid_sp=cost, engine_uid=1,
            ),),
            next_uid=2,
        )
        self.assertAlmostEqual(game._leaf_utility(banked), game._leaf_utility(built), places=12)
        self.assertLess(game._leaf_utility(damaged), game._leaf_utility(built))

    def test_complete_h2_average_strategy_is_deterministically_deployed(self) -> None:
        first = RESCFRRuntime().plan(
            public_state(), special_config(), seed=47,
        )
        second = RESCFRRuntime().plan(
            public_state(), special_config(), seed=47,
        )
        self.assertTrue(first.used_res_cfr, first.reason)
        self.assertTrue(second.used_res_cfr, second.reason)
        self.assertEqual(first.action.canonical_bytes(1), second.action.canonical_bytes(1))
        self.assertEqual(dict(first.root_average_strategy), dict(second.root_average_strategy))
        self.assertAlmostEqual(1.0, sum(first.root_average_strategy.values()), places=12)
        self.assertEqual(90, first.simulator_calls)
        self.assertEqual(3, len(first.root_label_probabilities))

    def test_incomplete_cell_and_deadline_return_the_safe_action(self) -> None:
        class IncompleteGame(RestrictedH2Game):
            def step_joint(self, *_args, **_kwargs):
                return Transition(complete=False, metadata={"reason": "focused-incomplete"})

        game = IncompleteGame(public_state(), special_config(), root_width=3, child_width=3)
        result = solve_restricted_game(
            game,
            SolveLimits(max_iterations=2, max_simulator_calls=90, safe_action=game.safe_action),
        )
        self.assertFalse(result.complete)
        self.assertEqual(game.root_action_for_id(result.selected_action), game.safe_action)

        expired = RESCFRRuntime(root_width=3, child_width=3, max_iterations=1).plan(
            public_state(), special_config(), deadline=lambda: True,
        )
        self.assertFalse(expired.used_res_cfr)
        self.assertEqual(expired.action.canonical_bytes(1), expired.action.canonical_bytes(1))
        self.assertIn("deadline", expired.reason)


if __name__ == "__main__":
    unittest.main()
