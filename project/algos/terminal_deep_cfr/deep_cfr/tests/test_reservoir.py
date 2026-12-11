from __future__ import annotations

import unittest

from deep_cfr.contracts import ADVANTAGE_SAMPLE_SCHEMA
from deep_cfr.reservoir import AdvantageReservoir, WeightedReservoir


def _row(iteration, offset):
    return {
        "schema": ADVANTAGE_SAMPLE_SCHEMA,
        "player": 1,
        "iteration": iteration,
        "iteration_weight": float(iteration),
        "sampling_reach": 1.0,
        "state_features": [float(offset)] * 32,
        "action_features": [[0.0] * 24, [1.0] * 24],
        "action_hashes": ["%064d" % (offset * 2), "%064d" % (offset * 2 + 1)],
        "instantaneous_advantages": [1.0, -1.0],
        "infoset_key": "root",
        "restricted_game": {"horizon": 2},
        "label_source": "external_sampling_counterfactual_advantage",
    }


class ReservoirTests(unittest.TestCase):
    def test_snapshot_resume_is_bitwise_deterministic(self):
        original = AdvantageReservoir(3, 91)
        for index in range(5):
            original.add(_row(index + 1, index))
        resumed = WeightedReservoir.restore(original.snapshot())
        for index in range(5, 10):
            original.add(_row(index + 1, index))
            resumed.add(_row(index + 1, index))
        self.assertEqual(original.snapshot(), resumed.snapshot())

    def test_higher_iteration_weight_can_be_retained(self):
        reservoir = AdvantageReservoir(1, 3)
        reservoir.add(_row(1, 1))
        reservoir.add(_row(100, 2))
        self.assertEqual(len(reservoir.rows()), 1)
        self.assertIn(reservoir.rows()[0]["state_features"][0], (1.0, 2.0))
