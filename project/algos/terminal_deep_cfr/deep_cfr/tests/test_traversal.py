from __future__ import annotations

import unittest

from core.solvers.game import Transition
from deep_cfr.traversal import DeepCFRTrainer, TraversalConfig


class MatchingPenniesRestrictedGame(object):
    """One-turn simultaneous toy restricted game with known sampled targets."""

    values = {("heads", "heads"): 1.0, ("heads", "tails"): -1.0,
              ("tails", "heads"): -1.0, ("tails", "tails"): 1.0}

    def begin(self):
        return "root"

    def is_terminal(self, node):
        return False

    def terminal_utility(self, node):
        raise AssertionError("root is not terminal")

    def public_key(self, node):
        return {"node": node}

    def support_version(self, node, player):
        return {"player": player, "support": 1}

    def actions(self, node, player):
        return ("heads", "tails")

    def step_joint(self, node, p1, p2, cfg=None):
        return Transition(utility=self.values[(p1, p2)])

    def deep_cfr_features(self, node, player, actions):
        return [float(player)] * 32, [[float(index)] * 24 for index, _ in enumerate(actions)], ["a", "b"]

    def restricted_game_metadata(self, node):
        return {"kind": "toy-depth-limited-restricted-game", "horizon": 1}


class TraversalTests(unittest.TestCase):
    def test_alternating_external_sampling_writes_instantaneous_advantages(self):
        trainer = DeepCFRTrainer(TraversalConfig(1, 7, 8, 8))
        trainer.run(MatchingPenniesRestrictedGame())
        p1 = trainer.advantage_buffers[1].rows()
        p2 = trainer.advantage_buffers[2].rows()
        self.assertEqual(len(p1), 1)
        self.assertEqual(len(p2), 1)
        self.assertEqual(p1[0]["label_source"], "external_sampling_counterfactual_advantage")
        self.assertEqual(p1[0]["instantaneous_advantages"], [1.0, -1.0])
        self.assertEqual(p2[0]["instantaneous_advantages"], [-1.0, 1.0])
        self.assertEqual(p1[0]["iteration_weight"], 1.0)
        self.assertEqual(len(trainer.strategy_buffers[1].rows()), 1)
        self.assertEqual(len(trainer.strategy_buffers[2].rows()), 1)
