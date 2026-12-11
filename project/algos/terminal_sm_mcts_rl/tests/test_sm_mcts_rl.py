"""Small deterministic tests for simultaneous MCTS and search-supervised RL."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
import tempfile
import unittest

try:
    from core.game import FullAction, PlayerState, PublicState
    from core.sm_mcts_rl.exact import ExactJointModel
    from core.sm_mcts_rl.learning import PolicyValueModel, SearchTrainer, TrainingExample, observable_features
    from core.sm_mcts_rl.mcts import JointOutcome, SearchConfig, SimultaneousMCTS, action_key
    from core.sm_mcts_rl.selfplay import SelfPlayRunner
except ImportError:
    from algos.terminal_sm_mcts_rl.core.game import FullAction, PlayerState, PublicState
    from algos.terminal_sm_mcts_rl.core.sm_mcts_rl.exact import ExactJointModel
    from algos.terminal_sm_mcts_rl.core.sm_mcts_rl.learning import PolicyValueModel, SearchTrainer, TrainingExample, observable_features
    from algos.terminal_sm_mcts_rl.core.sm_mcts_rl.mcts import JointOutcome, SearchConfig, SimultaneousMCTS, action_key
    from algos.terminal_sm_mcts_rl.core.sm_mcts_rl.selfplay import SelfPlayRunner


@dataclass(frozen=True)
class ToyState:
    game: str
    stage: int = 0
    score: float = 0.0

    @property
    def key(self):
        return "%s:%d:%.3f" % (self.game, self.stage, self.score)


class ToyExactModel:
    """Exact deterministic toy transitions used only to test search mechanics."""

    def __init__(self, game, horizon=1, guidance=None):
        self.game = game
        self.horizon = horizon
        self.guidance = guidance

    def tree_context_key(self):
        return "toy-exact-v1|" + self.game + "|" + str(getattr(self.guidance, "checkpoint_id", "none"))

    def legal_actions(self, state, player):
        if self.game == "rps":
            return ("R", "P", "S")
        if self.game == "depth":
            return ("advance", "hold")
        return ("H", "T")

    def safe_action(self, state, player, actions):
        return actions[0]

    def policy_prior(self, state, player, actions):
        if self.guidance is None:
            return {}
        return self.guidance.policy_prior(state, player, actions)

    def leaf_value(self, state):
        return max(-1.0, min(1.0, state.score))

    def step_joint(self, state, p1, p2):
        if self.game == "rps":
            order = {"R": 0, "P": 1, "S": 2}
            payoff = 0.0 if p1 == p2 else (1.0 if (order[p1] - order[p2]) % 3 == 1 else -1.0)
        elif self.game == "depth":
            payoff = 1.0 if p1 == "advance" and p2 == "advance" else -0.25
        else:
            payoff = 1.0 if p1 == p2 else -1.0
        total = state.score + payoff / float(self.horizon)
        if state.stage + 1 >= self.horizon:
            return JointOutcome(None, total, True, "toy-terminal")
        return JointOutcome(ToyState(state.game, state.stage + 1, total), None, True, "toy-successor")


class SimultaneousMCTSTests(unittest.TestCase):
    def _policy_for(self, result, action, player):
        return result.p1_policy[action_key(action, player)] if player == 1 else result.p2_policy[action_key(action, player)]

    def test_matching_pennies_converges_to_mixed_root_visits(self):
        result = SimultaneousMCTS(ToyExactModel("mp")).search(
            ToyState("mp"), SearchConfig(max_depth=1, max_simulations=4096, exp3_gamma=0.12, seed=19),
        )
        self.assertFalse(result.fallback)
        self.assertAlmostEqual(sum(result.p1_policy.values()), 1.0, places=9)
        self.assertAlmostEqual(sum(result.p2_policy.values()), 1.0, places=9)
        for action in ("H", "T"):
            self.assertGreater(self._policy_for(result, action, 1), 0.18)
            self.assertLess(self._policy_for(result, action, 1), 0.82)

    def test_rps_converges_to_broad_mixed_root_visits(self):
        result = SimultaneousMCTS(ToyExactModel("rps")).search(
            ToyState("rps"), SearchConfig(max_depth=1, max_simulations=6144, exp3_gamma=0.12, seed=23),
        )
        self.assertFalse(result.fallback)
        for action in ("R", "P", "S"):
            self.assertGreater(self._policy_for(result, action, 1), 0.10)
            self.assertLess(self._policy_for(result, action, 1), 0.60)

    def test_depth_expansion_joint_backup_and_public_reuse(self):
        model = ToyExactModel("depth", horizon=3)
        search = SimultaneousMCTS(model)
        state = ToyState("depth")
        first = search.search(state, SearchConfig(max_depth=3, max_simulations=96, seed=3))
        self.assertFalse(first.fallback)
        self.assertGreaterEqual(first.max_depth_reached, 2)
        self.assertGreater(first.simulations, 0)
        self.assertGreater(len(search._nodes), 1)
        root = next(node for node in search._nodes.values() if node.state == state)
        self.assertTrue(root.joint)
        self.assertGreater(sum(stat.visits for stat in root.joint.values()), 0)
        same = search.search(state, SearchConfig(max_depth=3, max_simulations=4, seed=4))
        self.assertTrue(same.tree_reused)
        different = search.search(ToyState("depth", stage=1), SearchConfig(max_depth=2, max_simulations=4, seed=5))
        self.assertFalse(different.tree_reused)

    def test_deadline_before_first_transition_selects_safe_action(self):
        model = ToyExactModel("mp")
        result = SimultaneousMCTS(model).search(
            ToyState("mp"), SearchConfig(max_depth=2, max_simulations=20, seed=7, should_stop=lambda: True),
        )
        self.assertTrue(result.fallback)
        self.assertEqual(result.p1_action, "H")
        self.assertEqual(result.reason, "deadline-before-search")


class ExactMechanicsAndLearningTests(unittest.TestCase):
    def test_special_config_exact_hold_transition_is_not_a_matrix_proxy(self):
        repository = Path(__file__).resolve().parents[3]
        with open(repository / "configs" / "special.json", "r") as stream:
            config = json.load(stream)
        state = PublicState(turn=0, p1=PlayerState(30.0, 5.0, 5.0), p2=PlayerState(30.0, 5.0, 5.0))
        model = ExactJointModel(config, width=1, max_frames=200, turn_cap=100)
        outcome = model.step_joint(state, FullAction.hold(), FullAction.hold())
        self.assertTrue(outcome.complete)
        self.assertIsNotNone(outcome.next_state)
        self.assertEqual(outcome.next_state.turn, 1)

    def test_selfplay_train_checkpoint_reload_and_search_guidance(self):
        state = ToyState("mp")
        base = PolicyValueModel(dimension=16)
        features = observable_features(state, 1, 16)
        heads = (action_key("H", 1), action_key("T", 1))
        example = TrainingExample("train-game", 0, 1, features, heads, {heads[0]: 1.0, heads[1]: 0.0}, 0.75, "resolved")
        metrics = SearchTrainer(base, policy_lr=0.20, value_lr=0.10).fit((example,), epochs=12)
        self.assertGreater(metrics.examples, 0)
        with tempfile.TemporaryDirectory() as directory:
            checkpoint = str(Path(directory) / "policy_value.json")
            base.save(checkpoint)
            loaded = PolicyValueModel.load(checkpoint)
        guided = ToyExactModel("mp", guidance=loaded)
        result = SimultaneousMCTS(guided).search(
            state, SearchConfig(max_depth=1, max_simulations=0, seed=11),
        )
        self.assertTrue(result.fallback)
        self.assertGreater(result.p1_policy[heads[0]], result.p1_policy[heads[1]])
        game = SelfPlayRunner(ToyExactModel("mp"), depth=1, simulations=8).play(state, "selfplay-1", 17, max_turns=1)
        self.assertEqual(game.return_kind, "resolved")
        self.assertEqual(len(game.records), 2)


if __name__ == "__main__":
    unittest.main()
