from __future__ import annotations

import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent_controller import StatefulToolController
from heuristic import (BoardSnapshot, DirectPolicy, PolicyConfig, RouteView, UnitView,
                       choose_policy, launch_identity, mobile_edge)
from algo_strategy import AlgoStrategy


def raw_config():
    return {
        "timingAndReplay": {"waitTimeBotSoft": 5000, "waitTimeBotMax": 35000},
        "unitInformation": [
            {"shorthand": "FF", "cost1": 1, "startHealth": 40, "unitCategory": 0,
             "upgrade": {"cost1": 1, "startHealth": 120}},
            {"shorthand": "EF", "cost1": 4, "startHealth": 30, "unitCategory": 0,
             "shieldRange": 2.5, "shieldPerUnit": 2,
             "upgrade": {"shieldRange": 2.5, "shieldPerUnit": 4}},
            {"shorthand": "DF", "cost1": 2, "startHealth": 75, "unitCategory": 0,
             "attackRange": 4.5, "attackDamageWalker": 5,
             "upgrade": {"cost1": 4, "attackRange": 3.5, "attackDamageWalker": 16}},
            {"shorthand": "PI", "cost2": 1, "startHealth": 15, "unitCategory": 1,
             "attackDamageWalker": 2},
            {"shorthand": "EI", "cost2": 2, "startHealth": 5, "unitCategory": 1,
             "attackRange": 4.5, "attackDamageTower": 6},
            {"shorthand": "SI", "cost2": 1, "startHealth": 40, "unitCategory": 1,
             "attackRange": 4.5, "attackDamageWalker": 15},
        ],
    }


def snapshot(turn=4, sp=30, mp=20, units=(), routes=()):
    return BoardSnapshot(turn, 30, 30, sp, mp, 30, 10, tuple(units), tuple(routes))


def unit(name, owner, x, y, hp=75, upgraded=False, stationary=True, attack_range=0, damage=0):
    return UnitView(name, owner, x, y, hp, upgraded, stationary, attack_range, damage)


def safe_route(x=13, y=0, lane="center", structures=0):
    return RouteView(x, y, lane, 28, 0.0, 0, structures)


class ProceduralPolicyTests(unittest.TestCase):
    def test_opening_is_symmetric_affordable_and_keeps_central_launches_free(self):
        cfg = PolicyConfig.from_raw(raw_config())
        decision = choose_policy(snapshot(turn=0, sp=16, mp=5), cfg)
        built = {(action.unit, action.x, action.y) for action in decision.actions if action.kind == "build"}
        self.assertIn(("DF", 3, 12), built)
        self.assertIn(("DF", 24, 12), built)
        self.assertNotIn(("FF", 13, 0), built)
        self.assertNotIn(("DF", 14, 0), built)
        self.assertTrue(mobile_edge((13, 0)) and mobile_edge((14, 0)))
        self.assertLessEqual(sum(2 if item.unit == "DF" else 1 for item in decision.actions
                                 if item.kind == "build"), 16)

    def test_exact_right_breach_repairs_turret_coverage_before_wall(self):
        cfg = PolicyConfig.from_raw(raw_config())
        policy = DirectPolicy(cfg)
        policy.observe_action_frame({"turnInfo": [1, 6, 1],
                                     "events": {"breach": [[[27, 13], 1, 0, "enemy", 2]]}})
        decision = policy.decide(snapshot(turn=7, sp=30, mp=0))
        repair = [action for action in decision.actions if action.kind == "build"
                  and action.x >= 24]
        self.assertTrue(repair)
        self.assertEqual(repair[0].unit, "DF")
        self.assertIn("corner-right-repair", [item.label for item in decision.tool_trace])

    def test_observed_large_mobile_wave_is_the_only_interceptor_trigger(self):
        cfg = PolicyConfig.from_raw(raw_config())
        policy = DirectPolicy(cfg)
        policy.observe_action_frame({"turnInfo": [1, 4, 1], "events": {
            "spawn": [[[0, 14], 3, "e%d" % index, 2] for index in range(8)]}})
        decision = policy.decide(snapshot(turn=5, sp=0, mp=8))
        interceptors = [item for item in decision.actions if item.unit == "SI"]
        self.assertTrue(interceptors)

        no_wave = DirectPolicy(cfg).decide(snapshot(turn=5, sp=0, mp=8))
        self.assertFalse(any(item.unit == "SI" for item in no_wave.actions))

    def test_two_zero_breach_scout_waves_gate_that_lane_mode_and_bank(self):
        cfg = PolicyConfig.from_raw(raw_config())
        policy = DirectPolicy(cfg)
        for turn in (1, 2):
            policy.observe_action_frame({"turnInfo": [1, turn, 1], "events": {
                "spawn": [[[13, 0], 3, "ours-%d-%d" % (turn, index), 1]
                          for index in range(6)]}})
            policy.book.observe_board(snapshot(turn=turn + 1))
        decision = policy.decide(snapshot(turn=4, sp=0, mp=20, routes=(safe_route(),)))
        self.assertFalse(any(item.kind == "deploy" and item.unit == "PI" for item in decision.actions))
        self.assertIn("attack-held", [item.label for item in decision.tool_trace])

    def test_wave_feedback_is_keyed_by_exact_canonical_launch_not_exit_lane(self):
        cfg = PolicyConfig.from_raw(raw_config())
        policy = DirectPolicy(cfg)
        for turn in (1, 2):
            policy.observe_action_frame({"turnInfo": [1, turn, 1], "events": {
                "spawn": [[[16, 2], 3, "right-%d-%d" % (turn, index), 1]
                          for index in range(3)]}})
            policy.book.observe_board(snapshot(turn=turn + 1))
        self.assertEqual(2, policy.book.failure_streak("PI", (16, 2)))
        self.assertEqual(0, policy.book.failure_streak("PI", (11, 2)))
        self.assertEqual((16, 2), launch_identity((16, 2)))

    def test_route_sampler_includes_all_audited_special_launches_and_corners(self):
        # This is the special-config lower-edge enumeration, not a synthetic
        # evenly-spaced list: it contains the actual replay launch cells.
        edges = [(0, 13), (11, 2), (13, 0), (16, 2), (27, 13),
                 (2, 11), (25, 11)]
        selected = AlgoStrategy._route_probe_points(edges)
        self.assertTrue({(0, 13), (27, 13), (13, 0), (16, 2), (11, 2)}.issubset(selected))

    def test_opening_is_state_conditioned_without_randomness(self):
        cfg = PolicyConfig.from_raw(raw_config())
        mobile_threat = choose_policy(snapshot(turn=0, sp=16, mp=5), cfg)
        structure_threat = choose_policy(BoardSnapshot(0, 30, 30, 30, 20, 40, 4, (), ()), cfg)
        first = {(a.unit, a.x, a.y) for a in mobile_threat.actions if a.kind == "build"}
        second = {(a.unit, a.x, a.y) for a in structure_threat.actions if a.kind == "build"}
        self.assertNotEqual(first, second)
        self.assertEqual(mobile_threat, choose_policy(snapshot(turn=0, sp=16, mp=5), cfg))

    def test_tied_route_scores_are_scalar_tiebroken_not_route_compared(self):
        cfg = PolicyConfig.from_raw(raw_config())
        left = RouteView(11, 2, "center", 28, 0.0, 0, 0)
        right = RouteView(16, 2, "center", 28, 0.0, 0, 0)
        decision = choose_policy(snapshot(turn=4, sp=0, mp=20, routes=(left, right)), cfg)
        self.assertTrue(decision.tool_trace)

    def test_corner_breach_type_blocks_supports_on_either_exact_corner(self):
        cfg = PolicyConfig.from_raw(raw_config())
        policy = DirectPolicy(cfg)
        policy.observe_action_frame({"turnInfo": [1, 6, 1], "events": {
            "spawn": [[[14, 27], 5, "enemy-si", 2]],
            "breach": [[[0, 13], 1, 0, "enemy-si", 2]],
        }})
        # Complete the action phase and retain a geometry that would otherwise
        # make a support legal.
        policy.book.observe_board(snapshot(turn=7))
        units = (
            unit("DF", 0, 3, 12, attack_range=4.5, damage=5),
            unit("DF", 0, 2, 11, attack_range=4.5, damage=5),
            unit("DF", 0, 24, 12, attack_range=4.5, damage=5),
            unit("DF", 0, 25, 11, attack_range=4.5, damage=5),
            unit("FF", 0, 0, 13), unit("FF", 0, 1, 12),
            unit("FF", 0, 27, 13), unit("FF", 0, 26, 12),
        )
        decision = policy.decide(snapshot(turn=7, sp=30, mp=0, units=units))
        self.assertIn("SI", policy.book.corner_pressure_types(7, "left"))
        self.assertFalse(any(action.kind == "build" and action.unit == "EF"
                             for action in decision.actions))

    def test_demolishers_require_a_reachable_structure(self):
        cfg = PolicyConfig.from_raw(raw_config())
        no_target = choose_policy(snapshot(turn=4, sp=0, mp=20, routes=(safe_route(structures=0),)), cfg)
        self.assertTrue(any(item.unit == "PI" for item in no_target.actions))
        self.assertFalse(any(item.unit == "EI" for item in no_target.actions))

        with_target = choose_policy(snapshot(turn=4, sp=0, mp=20, routes=(safe_route(structures=2),)), cfg)
        self.assertTrue(any(item.unit == "EI" for item in with_target.actions))

    def test_high_damage_route_is_not_an_initial_attack_condition(self):
        cfg = PolicyConfig.from_raw(raw_config())
        dangerous = RouteView(13, 0, "center", 28, 100.0, 8, 0)
        decision = choose_policy(snapshot(turn=4, sp=0, mp=20, routes=(dangerous,)), cfg)
        self.assertFalse(any(item.kind == "deploy" and item.unit in ("PI", "EI")
                             for item in decision.actions))

    def test_range_trade_upgrade_is_not_used_when_it_loses_corner_coverage(self):
        raw = raw_config()
        raw["unitInformation"][2]["upgrade"]["attackRange"] = 2.0
        cfg = PolicyConfig.from_raw(raw)
        policy = DirectPolicy(cfg)
        policy.observe_action_frame({"turnInfo": [1, 3, 1],
                                     "events": {"breach": [[[27, 13], 1, 0, "x", 2]]}})
        existing = unit("DF", 0, 24, 12, attack_range=4.5, damage=5)
        decision = policy.decide(snapshot(turn=4, sp=30, mp=8, units=(existing,)))
        self.assertFalse(any(item.kind == "upgrade" and (item.x, item.y) == (24, 12)
                             for item in decision.actions))

    def test_live_costs_and_identical_inputs_are_deterministic(self):
        raw = raw_config()
        raw["unitInformation"][3]["cost2"] = 9
        cfg = PolicyConfig.from_raw(raw)
        state = snapshot(turn=4, sp=0, mp=8, routes=(safe_route(),))
        first = choose_policy(state, cfg)
        second = choose_policy(state, cfg)
        self.assertEqual(first, second)
        self.assertFalse(any(item.unit == "PI" for item in first.actions))

    def test_agent_controller_records_the_same_public_state_without_runtime_service(self):
        controller = StatefulToolController(raw_config())
        decision = controller.decide(snapshot(turn=0, sp=8, mp=5))
        self.assertTrue(decision.tool_trace)
        self.assertEqual(controller.audit_state()["records"][0]["turn"], 0)


if __name__ == "__main__":
    unittest.main()
