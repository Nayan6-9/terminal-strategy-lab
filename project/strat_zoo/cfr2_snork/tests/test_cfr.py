from __future__ import annotations

import sys
import unittest
import json
from types import SimpleNamespace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from oracle.cfr import choose_policy_action, solve_cfr_plus
from oracle.adapter import Board, DF, resolve_my_plan
from oracle.snorkel import (add_flank_pressure, interceptor_screen_count, mirror_xy,
                            mirror_balance_build_group, mirrored_opening_ops, pressure_target,
                            snorkeldink_flank_score, snorkeldink_signature)
from config_sim import SimConfig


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


class SnorkeldinkCounterTests(unittest.TestCase):
    def setUp(self):
        self.params = {
            "enable": True,
            "detect_max_turn": 10,
            "signature_xs": [2, 3, 10, 17, 24, 25],
            "signature_min_matches": 6,
            "signature_max_unupgraded_turrets": 6,
            "flank_wall_value": 1.0,
            "flank_turret_value": 6.0,
            "flank_min_pressure": 1.0,
            "flank_concentration_ratio": 1.5,
            "intercept_screen_frac": 0.5,
            "intercept_min": 1,
            "intercept_max": 24,
        }

    def test_signature_requires_the_full_opening_backbone(self):
        backbone = [SimpleNamespace(x=x, y=14, t=DF, up=False)
                    for x in self.params["signature_xs"]]
        self.assertTrue(snorkeldink_signature(backbone, 2, self.params))
        self.assertFalse(snorkeldink_signature(backbone[:-1], 2, self.params))
        self.assertFalse(snorkeldink_signature(backbone, 11, self.params))

    def test_signature_rejects_dense_dwei_like_turret_band(self):
        dense = [SimpleNamespace(x=x, y=14, t=DF, up=False)
                 for x in self.params["signature_xs"] + [4, 5, 6]]
        self.assertFalse(snorkeldink_signature(dense, 2, self.params))

    def test_mirror_template_is_coordinate_and_unit_symmetric(self):
        ops = mirrored_opening_ops(include_repair=True, target_left=True)
        build_pairs = [op for op in ops if op[0] == "build_pair"]
        upgrade_pairs = [op for op in ops if op[0] == "upg_pair"]
        self.assertEqual(len(build_pairs), len(upgrade_pairs))
        for op in build_pairs:
            self.assertEqual((op[4], op[5]), mirror_xy((op[2], op[3])))
        for op in upgrade_pairs:
            self.assertEqual((op[4], op[5]), mirror_xy((op[2], op[3])))

    def test_pair_resolver_never_spends_one_flank_without_its_mirror(self):
        root = Path(__file__).resolve().parents[3]
        cfg = SimConfig(raw=json.loads((root / "configs" / "special.json").read_text()))
        board = Board(cfg, 1, 30.0, 30.0, 3.0, 5.0, 3.0, 5.0, [], [], set())
        prepared = resolve_my_plan(board, mirrored_opening_ops(), [])
        built = {(op[2], op[3], op[1]) for op in prepared.ops if op[0] == "build"}
        for _kind, unit, x, y, rx, ry in [op for op in mirrored_opening_ops()
                                           if op[0] == "build_pair"]:
            self.assertEqual((x, y, unit) in built, (rx, ry, unit) in built)

    def test_full_special_opening_has_equal_snorkeldink_flank_value(self):
        root = Path(__file__).resolve().parents[3]
        cfg = SimConfig(raw=json.loads((root / "configs" / "special.json").read_text()))
        board = Board(cfg, 1, 30.0, 30.0, 40.0, 5.0, 40.0, 5.0, [], [], set())
        prepared = resolve_my_plan(board, mirrored_opening_ops(), [])
        # This is Snorkeldink's actual outer-flank score: filters=1, destructors=6.
        def flank_score(left):
            return sum((1 if s.t == 0 else 6 if s.t == DF else 0)
                       for s in prepared.structs
                       if (s.x < 10 if left else s.x > 17))
        self.assertEqual(flank_score(True), flank_score(False))

    def test_prior_asymmetric_prefix_gets_an_atomic_mirror_completion(self):
        # The inherited turn-zero anchor is left-heavy. Its missing mirrors at (23,10) and
        # (24,10) close the precise 12-point (two-turret) adaptive-opening gap as one group.
        left_heavy = [
            SimpleNamespace(x=0, y=13, t=0), SimpleNamespace(x=1, y=13, t=0),
            SimpleNamespace(x=1, y=12, t=0),
            SimpleNamespace(x=2, y=11, t=0), SimpleNamespace(x=6, y=11, t=0),
            SimpleNamespace(x=7, y=10, t=0), SimpleNamespace(x=8, y=9, t=0),
            SimpleNamespace(x=9, y=8, t=0),
            SimpleNamespace(x=2, y=12, t=DF), SimpleNamespace(x=3, y=10, t=DF),
            SimpleNamespace(x=4, y=10, t=DF),
            SimpleNamespace(x=27, y=13, t=0), SimpleNamespace(x=26, y=13, t=0),
            SimpleNamespace(x=25, y=11, t=DF), SimpleNamespace(x=26, y=12, t=DF),
        ]
        occupied = {(s.x, s.y) for s in left_heavy}
        group = mirror_balance_build_group(left_heavy, occupied, self.params)
        self.assertEqual(group, [("build_group", ((DF, 23, 10), (DF, 24, 10)))])
        repaired = left_heavy + [SimpleNamespace(x=x, y=y, t=t) for t, x, y in group[0][1]]
        self.assertEqual(snorkeldink_flank_score(repaired, True, self.params),
                         snorkeldink_flank_score(repaired, False, self.params))

    def test_one_sided_pressure_selects_only_the_damaged_lane(self):
        pressure = add_flank_pressure((0.0, 0.0), 3, 3.0)
        self.assertTrue(pressure_target(pressure, self.params))
        pressure = add_flank_pressure((0.0, 0.0), 24, 3.0)
        self.assertFalse(pressure_target(pressure, self.params))
        self.assertIsNone(pressure_target((3.0, 3.0), self.params))

    def test_interceptor_screen_scales_with_live_interceptor_damage(self):
        def cfg(si_damage):
            return SimpleNamespace(stat=lambda t, _up: {
                3: SimpleNamespace(health=15.0),
                4: SimpleNamespace(health=5.0, cost_mp=2.0),
                5: SimpleNamespace(dmg_mobile=si_damage),
            }[t])

        strong = interceptor_screen_count(cfg(15.0), 20.0, self.params, 192)
        weak = interceptor_screen_count(cfg(7.5), 20.0, self.params, 192)
        self.assertEqual(strong, 5)
        self.assertEqual(weak, 10)


if __name__ == "__main__":
    unittest.main()
