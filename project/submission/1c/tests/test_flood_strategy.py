from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from algo_strategy import AlgoStrategy
from oracle.adapter import Board, EI, PI, SI
from oracle.enumerator import Candidate
from oracle.params import Params
from simlib.config_sim import SimConfig


class FloodStrategyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[3]
        cls.raw = json.loads((root / "configs" / "special.json").read_text())

    def _board(self, simcfg, *, turn, my_mp, opp_mp):
        return Board(simcfg, turn, 30.0, 30.0, 0.0, my_mp, 0.0, opp_mp,
                     [], [], set())

    @staticmethod
    def _prime_pure_scout_history(strategy, turn, count=20):
        strategy._opp_scout_spawns = {turn: {(13, 27): count}}
        strategy._opp_mobile_spawns = {turn: {PI: count, EI: 0, SI: 0}}
        strategy._opp_mobile_cumulative = {PI: count, EI: 0, SI: 0}

    def test_high_sparse_bank_adds_screen_only_after_losing_edge_breach(self):
        strategy = AlgoStrategy()
        strategy.params = Params.load()
        strategy.simcfg = SimConfig(raw=self.raw)
        board = self._board(strategy.simcfg, turn=30, my_mp=100.0, opp_mp=100.0)
        self._prime_pure_scout_history(strategy, 29)
        strategy._recent_enemy_edge_breaches = [(29, (13, 0))]

        strategy._update_flood_detection(board)
        self.assertTrue(strategy._flood_mode_active(board))
        self.assertTrue(strategy._flood_screen_due)

        candidates = [Candidate([], [("deploy", 3, 14, 0, 1)], "probe")]
        strategy._apply_flood_counter(candidates, board)
        self.assertTrue(candidates[0].label.startswith("flood-screen+"))
        self.assertTrue(any(op[1] == SI for op in candidates[0].offense_ops))
        self.assertTrue(any(op[1] == PI for op in candidates[0].offense_ops))

    def test_latched_interwave_turn_keeps_normal_offense(self):
        strategy = AlgoStrategy()
        strategy.params = Params.load()
        strategy.simcfg = SimConfig(raw=self.raw)
        armed = self._board(strategy.simcfg, turn=30, my_mp=100.0, opp_mp=100.0)
        self._prime_pure_scout_history(strategy, 29)
        strategy._recent_enemy_edge_breaches = [(29, (13, 0))]
        strategy._update_flood_detection(armed)

        interwave = self._board(strategy.simcfg, turn=31, my_mp=10.0, opp_mp=0.0)
        strategy._update_flood_detection(interwave)
        candidates = [Candidate([], [("deploy", 3, 14, 0, 9)], "probe")]
        strategy._apply_flood_counter(candidates, interwave)
        self.assertEqual(candidates[0].offense_ops, [("deploy", 3, 14, 0, 9)])

    def test_high_bank_without_scout_evidence_does_not_false_fire(self):
        strategy = AlgoStrategy()
        strategy.params = Params.load()
        strategy.simcfg = SimConfig(raw=self.raw)
        board = self._board(strategy.simcfg, turn=30, my_mp=100.0, opp_mp=100.0)

        strategy._update_flood_detection(board)
        self.assertFalse(strategy._flood_screen_due)

    def test_pure_scout_bank_without_edge_breach_keeps_candidates_byte_for_byte_normal(self):
        strategy = AlgoStrategy()
        strategy.params = Params.load()
        strategy.simcfg = SimConfig(raw=self.raw)
        board = self._board(strategy.simcfg, turn=30, my_mp=100.0, opp_mp=100.0)
        self._prime_pure_scout_history(strategy, 29)

        strategy._update_flood_detection(board)
        self.assertFalse(strategy._under_scout_flood_active)
        self.assertFalse(strategy._flood_screen_due)
        candidate = Candidate([("upg", None, 2, 12)], [("deploy", PI, 14, 0, 1)], "probe")
        strategy._apply_flood_counter([candidate], board)
        strategy._apply_recent_breach_reinforcement([candidate], board)
        self.assertEqual(candidate.defense_ops, [("upg", None, 2, 12)])
        self.assertEqual(candidate.offense_ops, [("deploy", PI, 14, 0, 1)])
        self.assertEqual(candidate.label, "probe")

    def test_action_frames_track_all_enemy_mobile_types_once(self):
        strategy = AlgoStrategy()
        frame = json.dumps({
            "turnInfo": [1, 12, 0, 0],
            "events": {"breach": [
                [[0, 13], 1, PI, "enemy-edge", 2],
                [[13, 27], 1, PI, "our-score", 1],
                [[13, 1], 1, PI, "enemy-inner", 2],
            ], "spawn": [
                [[13, 27], PI, "scout", 2],
                [[13, 27], EI, "demo", 2],
                [[14, 27], SI, "interceptor", 2],
                [[14, 0], PI, "ours", 1],
            ]},
        })
        strategy.on_action_frame(frame)
        strategy.on_action_frame(frame)
        self.assertEqual(strategy._opp_mobile_spawns[12], {PI: 1, EI: 1, SI: 1})
        self.assertEqual(strategy._opp_scout_spawns[12], {(13, 27): 1})
        self.assertEqual(strategy._opp_mobile_cumulative, {PI: 1, EI: 1, SI: 1})
        self.assertEqual(strategy._recent_enemy_edge_breaches, [(12, (0, 13))])
        self.assertEqual(strategy._recent_our_breaches, [12])
        self.assertEqual(strategy._our_scoring_breaches, 1)


if __name__ == "__main__":
    unittest.main()
