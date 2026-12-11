from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path


ALGO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ALGO))

from heuristic import (BoardSnapshot, PolicyConfig, PolicyMemory, UnitView,
                       canonical_point, choose_policy, enemy_geometry, rotate_point)


def raw_config():
    return {
        "timingAndReplay": {"waitTimeBotSoft": 5000, "waitTimeBotMax": 35000},
        "unitInformation": [
            {"shorthand": "FF", "cost1": 1, "startHealth": 40, "unitCategory": 0,
             "upgrade": {"cost1": 1, "startHealth": 120}},
            {"shorthand": "EF", "cost1": 4, "startHealth": 30, "unitCategory": 0,
             "upgrade": {"cost1": 4}},
            {"shorthand": "DF", "cost1": 2, "startHealth": 75, "unitCategory": 0,
             "attackRange": 4.5, "attackDamageWalker": 5,
             "upgrade": {"cost1": 4, "attackRange": 3.5, "attackDamageWalker": 16}},
            {"shorthand": "PI", "cost2": 1, "startHealth": 15, "unitCategory": 1},
            {"shorthand": "EI", "cost2": 2, "startHealth": 5, "unitCategory": 1},
            {"shorthand": "SI", "cost2": 1, "startHealth": 40, "unitCategory": 1},
        ],
    }


def snapshot(turn=6, sp=30, mp=10, units=()):
    return BoardSnapshot(turn, 30.0, 30.0, float(sp), float(mp), 30.0, 10.0, tuple(units))


def unit(name, owner, x, y, hp=75, upgraded=False, stationary=True, attack_range=0, damage=0):
    return UnitView(name, owner, x, y, float(hp), bool(upgraded), bool(stationary),
                    float(attack_range), float(damage))


class PublicMemoryTests(unittest.TestCase):
    def test_memory_finalizes_own_wave_and_enemy_lane_without_cross_game_state(self):
        cfg = PolicyConfig.from_raw(raw_config())
        memory = PolicyMemory()
        memory.observe_action_frame({
            "turnInfo": [1, 2, 0],
            "events": {"spawn": [[[13, 0], 3, "ours-1", 1],
                                 [[13, 0], 3, "ours-2", 1]]},
        }, cfg)
        memory.observe_action_frame({
            "turnInfo": [1, 2, 1],
            "events": {"breach": [[[13, 14], 1, 0, "ours-1", 1]]},
        }, cfg)
        memory.observe_action_frame({"turnInfo": [1, 3, 0], "events": {}}, cfg)
        outcome = memory.own_history[("PI", "center")][-1]
        self.assertEqual((outcome.count, outcome.breaches), (2, 1))
        self.assertAlmostEqual(memory.lane_breach_rate("PI", "center"), 0.5)

        spawns = [[[14, 27], 3, "enemy-%d" % i, 2] for i in range(8)]
        memory.observe_action_frame({"turnInfo": [1, 3, 1], "events": {"spawn": spawns}}, cfg)
        memory.observe_action_frame({"turnInfo": [1, 4, 0], "events": {}}, cfg)
        self.assertEqual(memory.enemy_history[-1].lane, "center")
        self.assertEqual(memory.enemy_lane_units("center"), 8)

    def test_both_side_rotation_is_an_involution_and_enemy_event_is_canonical(self):
        self.assertEqual(rotate_point(rotate_point((4, 8))), (4, 8))
        self.assertEqual(canonical_point((13, 0), 1), (13, 0))
        self.assertEqual(canonical_point((14, 27), 2), (13, 0))
        cfg = PolicyConfig.from_raw(raw_config())
        memory = PolicyMemory()
        memory.observe_action_frame({
            "turnInfo": [1, 8, 0],
            "events": {"spawn": [[[14, 27], 3, "rotated", 2]]},
        }, cfg)
        memory.observe_action_frame({"turnInfo": [1, 9, 0], "events": {}}, cfg)
        self.assertEqual(memory.enemy_history[-1].lane, "center")

    def test_geometry_repetition_is_public_and_bounded(self):
        cfg = PolicyConfig.from_raw(raw_config())
        memory = PolicyMemory()
        band = [unit("DF", 1, x, 15, attack_range=4.5, damage=5)
                for x in range(10, 18)]
        for turn in range(8):
            memory.observe_board(snapshot(turn=turn, units=band), cfg)
        self.assertEqual(len(memory.geometry_history), 6)
        self.assertEqual(memory.turret_band_repeats(), 6)


class ProceduralDecisionTests(unittest.TestCase):
    def test_continuous_band_and_failed_apex_choose_an_alternate_lane_not_global_middle_ban(self):
        cfg = PolicyConfig.from_raw(raw_config())
        memory = PolicyMemory()
        memory.observe_action_frame({
            "turnInfo": [1, 1, 0],
            "events": {"spawn": [[[13, 0], 3, "bad-apex", 1]]},
        }, cfg)
        memory.observe_action_frame({"turnInfo": [1, 2, 0], "events": {}}, cfg)
        # Enemy-local y=12 becomes absolute y=15.  The eight contiguous
        # turret cells create a public current-board kill-box predicate.
        band = [unit("DF", 1, x, 15, attack_range=4.5, damage=5)
                for x in range(10, 18)]
        state = snapshot(mp=10, units=band)
        self.assertTrue(enemy_geometry(state, cfg).turret_band)
        decision = choose_policy(state, cfg, memory)
        scouts = [a for a in decision.actions if a.kind == "deploy" and a.unit == "PI"]
        self.assertTrue(scouts)
        self.assertNotEqual((scouts[0].x, scouts[0].y), (13, 0))
        self.assertIn("alternate-lane-scouts", decision.label)

    def test_right_corner_repair_builds_turret_coverage_before_wall_work(self):
        cfg = PolicyConfig.from_raw(raw_config())
        memory = PolicyMemory()
        memory.observe_action_frame({
            "turnInfo": [1, 6, 0],
            "events": {"breach": [[[27, 13], 1, 0, "enemy", 2]]},
        }, cfg)
        eroded_wall = unit("FF", 0, 27, 13, hp=7, attack_range=0, damage=0)
        decision = choose_policy(snapshot(turn=7, sp=30, mp=4, units=(eroded_wall,)), cfg, memory)
        turret_positions = [index for index, action in enumerate(decision.actions)
                           if action.kind == "build" and action.unit == "DF"]
        wall_positions = [index for index, action in enumerate(decision.actions)
                          if action.kind == "build" and action.unit == "FF"]
        self.assertIn("corner-right-dps-repair", decision.label)
        self.assertTrue(turret_positions)
        self.assertTrue(not wall_positions or min(turret_positions) < min(wall_positions))

    def test_affordability_uses_config_costs_and_banks_when_no_mobile_is_legal(self):
        raw = raw_config()
        raw["unitInformation"][3]["cost2"] = 9
        cfg = PolicyConfig.from_raw(raw)
        decision = choose_policy(snapshot(mp=2), cfg, PolicyMemory())
        self.assertIn("hold-bank", decision.label)
        self.assertFalse(any(action.kind == "deploy" and action.unit == "PI"
                             for action in decision.actions))

    def test_identical_public_state_and_memory_are_bitwise_deterministic(self):
        cfg = PolicyConfig.from_raw(raw_config())
        memory = PolicyMemory()
        memory.observe_action_frame({
            "turnInfo": [1, 2, 0],
            "events": {"spawn": [[[16, 2], 3, "right", 1]]},
        }, cfg)
        memory.observe_action_frame({"turnInfo": [1, 3, 0], "events": {}}, cfg)
        state = snapshot(turn=3, sp=20, mp=8)
        self.assertEqual(choose_policy(state, cfg, memory),
                         choose_policy(state, cfg, copy.deepcopy(memory)))

    def test_hostile_or_incomplete_config_returns_safe_fallback_without_throwing(self):
        cfg = PolicyConfig.from_raw({"unitInformation": [], "timingAndReplay": {"waitTimeBotSoft": "nan"}})
        decision = choose_policy(snapshot(), cfg, PolicyMemory())
        self.assertEqual(decision.label, "safe-fallback")
        self.assertEqual(decision.actions, ())


if __name__ == "__main__":
    unittest.main()
