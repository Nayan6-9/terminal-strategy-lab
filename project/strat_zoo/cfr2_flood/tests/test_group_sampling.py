"""v93n group sampling: intent groups pool probability; argmax within group."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from algo_strategy import AlgoStrategy
from oracle.enumerator import Candidate
from oracle.params import Params
from simlib.config_sim import SimConfig


class _PrepStub:
    def __init__(self, ops):
        self.ops = ops


class GroupSamplingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[3]
        cls.raw = json.loads((root / "configs" / "special.json").read_text())

    def _strategy(self):
        s = AlgoStrategy()
        s.params = Params.load()
        s.simcfg = SimConfig(raw=self.raw)
        return s

    def test_same_intent_pools_probability(self):
        s = self._strategy()
        # three defense-atom variants of the same wave (0.2 each) + a hold (0.4)
        wave_ops = [("deploy", 3, 15, 1, 12)]
        cands = [Candidate([], list(wave_ops), lbl) for lbl in
                 ("fortress+wave", "base_range+wave", "anchor+wave")]
        cands.append(Candidate([], [], "fortress+hold"))
        preps = [_PrepStub(list(wave_ops)) for _ in range(3)] + [_PrepStub([])]
        policy = [0.2, 0.2, 0.2, 0.4]
        # wave group mass 0.6 -> any target < 0.6 picks a wave member (argmax = idx 0)
        self.assertEqual(
            s._choose_grouped_action(policy, cands, preps, 0.30), 0)
        self.assertEqual(
            s._choose_grouped_action(policy, cands, preps, 0.59), 0)
        # target beyond 0.6 lands in the hold group
        self.assertEqual(
            s._choose_grouped_action(policy, cands, preps, 0.75), 3)

    def test_special_families_stay_separate(self):
        s = self._strategy()
        cands = [Candidate([], [], "tell_patch+fortress+hold"),
                 Candidate([], [], "fortress+hold")]
        preps = [_PrepStub([]), _PrepStub([])]
        # identical (empty) deploys but different families -> separate groups
        self.assertEqual(
            s._choose_grouped_action([0.5, 0.5], cands, preps, 0.25), 0)
        self.assertEqual(
            s._choose_grouped_action([0.5, 0.5], cands, preps, 0.75), 1)

    def test_degenerate_inputs(self):
        s = self._strategy()
        self.assertEqual(s._choose_grouped_action([], [], [], 0.5), 0)


if __name__ == "__main__":
    unittest.main()
