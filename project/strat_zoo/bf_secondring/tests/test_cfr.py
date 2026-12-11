from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from oracle.cfr import choose_policy_action, solve_cfr_plus


class CFRPlusTests(unittest.TestCase):
    def test_matching_pennies_is_near_uniform(self):
        result = solve_cfr_plus([[1.0, -1.0], [-1.0, 1.0]], [1.0, 1.0], 6000)
        self.assertTrue(result.complete)
        self.assertAlmostEqual(result.policy[0], 0.5, delta=0.04)
        self.assertAlmostEqual(result.opponent_policy[0], 0.5, delta=0.04)

    def test_argmax_and_sampling_are_deterministic(self):
        policy = [0.2, 0.8]
        self.assertEqual(choose_policy_action(policy, "argmax", 0.99), 1)
        self.assertEqual(choose_policy_action(policy, "sample", 0.19), 0)
        self.assertEqual(choose_policy_action(policy, "sample", 0.2), 1)


if __name__ == "__main__":
    unittest.main()
