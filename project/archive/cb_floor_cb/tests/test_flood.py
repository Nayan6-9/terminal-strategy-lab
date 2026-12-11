from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from oracle.adapter import DF, EI, PI, SI
from oracle.flood import (confirmed_signature, cumulative_structure_investment,
                           interceptor_screen_count, lane_defense_ops,
                           own_edge_or_tip, pure_scout_mobile_spend,
                           scout_dominant_mobile_history, screen_tiles, wave_estimate)
from simlib.config_sim import SimConfig


class FloodCounterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[3]
        cls.cfg = SimConfig(raw=json.loads((root / "configs" / "special.json").read_text()))
        cls.params = {
            "detect_bank_income_mult": 2.0,
            "detect_high_bank_income_mult": 3.0,
            "detect_wave_income_mult": 1.25,
            "detect_min_prior_waves": 2,
            "detect_cumulative_structure_sp_fraction": 0.18,
            "detect_cumulative_structure_count_fraction": 0.05,
            "detect_min_scout_mobile_share": 0.95,
            "strict_min_scout_spend_share": 0.90,
            "strict_max_non_scout_spend_share": 0.10,
            "screen_damage_margin": 1.0,
            "screen_mobile_cap": 192,
        }

    def _board(self, *, opp_mp=100.0, my_mp=100.0, turn=30, opp_structs=None):
        return SimpleNamespace(cfg=self.cfg, opp_mp=opp_mp, my_mp=my_mp, turn=turn,
                               opp_structs=list(opp_structs or []))

    def test_special_wave_and_screen_are_live_stat_scaled(self):
        board = self._board()
        estimate = wave_estimate(board, self.cfg, self.params, 192)
        self.assertTrue(estimate["banked"])
        self.assertEqual(estimate["expected_scouts"], 100)
        # special.json has 15-HP scouts and 15-damage interceptors, so one
        # interceptor hit per predicted scout is enough before affordability.
        self.assertEqual(interceptor_screen_count(board, 100, self.params, 192), 100)

    def test_signature_needs_scout_history_and_two_waves_or_a_high_bank(self):
        estimate = {"banked": True, "income": 10.0, "opp_mp": 20.0}
        self.assertFalse(confirmed_signature(estimate, True, False, 2, self.params))
        self.assertFalse(confirmed_signature(estimate, True, True, 1, self.params))
        self.assertTrue(confirmed_signature(estimate, True, True, 2, self.params))
        self.assertTrue(confirmed_signature(
            {"banked": True, "income": 10.0, "opp_mp": 30.0},
            True, True, 1, self.params))

    def test_cumulative_structure_gate_rejects_an_established_fortress(self):
        sparse = self._board(opp_structs=[
            SimpleNamespace(t=DF, up=False) for _ in range(4)])
        fortress = self._board(opp_structs=[
            SimpleNamespace(t=DF, up=False) for _ in range(25)])
        sparse_summary = cumulative_structure_investment(sparse, self.params)
        fortress_summary = cumulative_structure_investment(fortress, self.params)
        self.assertTrue(sparse_summary["sparse"])
        self.assertFalse(fortress_summary["sparse"])
        self.assertGreater(fortress_summary["count"], sparse_summary["count_limit"])

    def test_mobile_history_rejects_meaningful_non_scout_use(self):
        self.assertFalse(scout_dominant_mobile_history({}, 10, self.params)["scout_dominant"])
        self.assertTrue(scout_dominant_mobile_history({PI: 20}, 10, self.params)["scout_dominant"])
        self.assertFalse(scout_dominant_mobile_history(
            {PI: 20, EI: 2}, 10, self.params)["scout_dominant"])

    def test_strict_spend_gate_requires_scout_only_cumulative_profile(self):
        pure = pure_scout_mobile_spend({PI: 100, EI: 0, SI: 0}, self.cfg, 10, self.params)
        mixed = pure_scout_mobile_spend({PI: 100, EI: 100, SI: 100}, self.cfg, 10, self.params)
        self.assertTrue(pure["pure_scout"])
        self.assertAlmostEqual(pure["scout_share"], 1.0)
        self.assertFalse(mixed["pure_scout"])

    def test_own_edge_filter_accepts_only_scoring_edge_and_tip_tiles(self):
        for tile in ((0, 13), (27, 13), (13, 0), (14, 0)):
            self.assertTrue(own_edge_or_tip(tile))
        self.assertFalse(own_edge_or_tip((13, 1)))

    def test_lane_reinforcement_is_upgrade_only_and_path_safe(self):
        board = SimpleNamespace(
            my_structs=[SimpleNamespace(x=14, y=12, t=DF, up=False)],
            occupied={(14, 12)},
        )
        ops = lane_defense_ops(board, [(13, 13)], {"lane_reinforcement_pairs": 1})
        self.assertEqual(ops, [("upg", None, 14, 12)])

    def test_back_center_screen_mirrors_the_enemy_lane(self):
        self.assertEqual(screen_tiles((13, 27))[0], (14, 0))
        self.assertEqual(screen_tiles((14, 27))[0], (13, 0))


if __name__ == "__main__":
    unittest.main()
