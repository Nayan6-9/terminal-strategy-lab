from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ALGO = Path(__file__).resolve().parents[1]
ROOT = ALGO.parents[1]
sys.path.insert(0, str(ALGO))
sys.path.insert(0, str(ALGO / "simlib"))

from algo_strategy import (_enemy_stationary_destroyed, _observed_wave_sample,
                           _resolved_scout_count, _retain_observed_wave_column)
from config_sim import SimConfig
from oracle.adapter import Board, EI, PI, SI, SSpec
from oracle.enumerator import DF, _reactive, _resolved_walls
from oracle.observed_wave import ObservedWaveTracker
from oracle.opponent_model import OppSample
from oracle.params import Params
from oracle.safety import bounded_affordable, mobile_cap
from oracle.value import ValueFn


def config():
    return SimConfig(raw=json.loads((ROOT / "configs" / "special.json").read_text()))


def board(turn=0, my_sp=40.0, my_mp=5.0, opp_sp=40.0, opp_mp=5.0,
          my_structs=(), opp_structs=()):
    mine, theirs = list(my_structs), list(opp_structs)
    return Board(config(), turn, 30.0, 30.0, my_sp, my_mp, opp_sp, opp_mp,
                 mine, theirs, {(s.x, s.y) for s in mine + theirs})


def frame(turn, events):
    return {"turnInfo": [0, turn, 0], "events": {"spawn": events}}


def scout_events(turn, count, x=13, y=27, offset=0):
    return frame(turn, [[[x, y], PI, str(offset + index), 2] for index in range(count)])


def post(structures=()):
    return SimpleNamespace(
        p1=SimpleNamespace(hp=30.0, sp=0.0, mp=0.0),
        p2=SimpleNamespace(hp=30.0, sp=0.0, mp=0.0),
        structures=list(structures),
    )


def summary(p1_breaches=0):
    return {"p1_breaches": p1_breaches, "p2_breaches": 0,
            "p1_hp_delta": 0.0, "p2_hp_delta": 0.0}


class LaneAndCornerTests(unittest.TestCase):
    def test_lane_walls_are_live_and_predicted_only(self):
        mine = SSpec(4, 12, DF, False, 75.0, 1, False, 1)
        predicted = SSpec(20, 15, DF, False, 75.0, 2, False, 2)
        walls, source = _resolved_walls(board(my_structs=[mine]), [predicted])
        self.assertEqual(source, [predicted])
        self.assertIn((4, 12), walls)
        self.assertIn((20, 15), walls)
        self.assertNotIn((6, 11), walls)  # a future fortress tile, not live this turn

    def test_extreme_corner_reaction_leads_with_noncolliding_base_turret(self):
        for breach in ((0, 13), (1, 12), (2, 11)):
            with self.subTest(breach=breach):
                ops = _reactive([breach], corner_turrets=True)
                self.assertEqual(ops[0], ("build", DF, 4, 12))
                self.assertEqual(ops.count(("build", DF, 4, 12)), 1)
                self.assertNotIn(("upg", None, 4, 12), ops)
                self.assertNotIn(("build", DF, 2, 11), ops)
        for breach in ((27, 13), (26, 12), (25, 11)):
            with self.subTest(breach=breach):
                ops = _reactive([breach], corner_turrets=True)
                self.assertEqual(ops[0], ("build", DF, 23, 12))
                self.assertEqual(ops.count(("build", DF, 23, 12)), 1)
                self.assertNotIn(("upg", None, 23, 12), ops)

    def test_both_corner_turrets_precede_fortress_and_are_parameter_gated(self):
        ops = _reactive([(0, 13), (27, 13)], corner_turrets=True)
        self.assertEqual(ops[:2], [("build", DF, 4, 12), ("build", DF, 23, 12)])
        disabled = _reactive([(0, 13)], corner_turrets=False)
        self.assertNotIn(("build", DF, 4, 12), disabled)


class ScoutBleedTests(unittest.TestCase):
    def scorer(self, weight=10.0):
        return ValueFn(config(), Params({"value": {"scout_bleed_security_weight": weight}}))

    def test_only_zero_breach_zero_destruction_scout_rows_pay_the_cost(self):
        scorer = self.scorer()
        baseline = scorer.score(post(), summary(), 0)
        penalized = scorer.score(post(), summary(), 0, n_my_scouts=3,
                                 enemy_stationary_destroyed=0)
        cost = config().stat(PI, False).cost_mp
        self.assertAlmostEqual(baseline - penalized, 10.0 * cost * 3)
        self.assertEqual(scorer.score(post(), summary(1), 0, n_my_scouts=3),
                         scorer.score(post(), summary(1), 0))
        self.assertEqual(scorer.score(post(), summary(), 0, n_my_scouts=3,
                                      enemy_stationary_destroyed=1), baseline)

    def test_other_mobile_rows_and_zero_weight_are_not_penalized(self):
        resolved_non_scouts = SimpleNamespace(
            mobiles=[SimpleNamespace(t=EI), SimpleNamespace(t=SI)])
        self.assertEqual(_resolved_scout_count(resolved_non_scouts), 0)
        self.assertEqual(self.scorer().score(post(), summary(), 0, n_my_scouts=0),
                         self.scorer().score(post(), summary(), 2, n_my_scouts=0))
        disabled = self.scorer(weight=0.0)
        self.assertEqual(disabled.score(post(), summary(), 0, n_my_scouts=4),
                         disabled.score(post(), summary(), 0))

    def test_pending_enemy_removals_are_not_false_scout_value(self):
        pre = [SimpleNamespace(rm=False), SimpleNamespace(rm=True)]
        unchanged = post([SimpleNamespace(player=2, turn_start_removal=None),
                          SimpleNamespace(player=2, turn_start_removal=5)])
        destroyed = post([SimpleNamespace(player=2, turn_start_removal=5)])
        self.assertEqual(_enemy_stationary_destroyed(pre, unchanged), 0)
        self.assertEqual(_enemy_stationary_destroyed(pre, destroyed), 1)


class ObservedWaveTests(unittest.TestCase):
    def options(self, **override):
        base = {
            "observed_wave_enable": True,
            "observed_wave_min_scouts": 8,
            "observed_wave_lookback": 8,
            "observed_wave_scale": 1.25,
            "observed_wave_belief_weight": 0.20,
        }
        base.update(override)
        return base

    def test_no_activation_after_one_mixed_or_small_wave(self):
        one = ObservedWaveTracker()
        one.observe_action_frame(scout_events(1, 8, offset=100))
        self.assertIsNone(one.repeated_pure_scout_wave(2, self.options()))

        mixed = ObservedWaveTracker()
        mixed.observe_action_frame(frame(1, [[[13, 27], PI, str(i), 2]
                                              for i in range(8)]
                                        + [[[13, 27], EI, "9", 2]]))
        mixed.observe_action_frame(frame(2, [[[13, 27], PI, str(20 + i), 2]
                                              for i in range(8)]
                                          + [[[13, 27], EI, "29", 2]]))
        self.assertIsNone(mixed.repeated_pure_scout_wave(3, self.options()))

        small = ObservedWaveTracker()
        small.observe_action_frame(scout_events(1, 7, offset=200))
        small.observe_action_frame(scout_events(2, 7, offset=300))
        self.assertIsNone(small.repeated_pure_scout_wave(3, self.options()))

    def test_empty_action_turn_finalizes_without_becoming_a_wave(self):
        tracker = ObservedWaveTracker()
        tracker.observe_action_frame(frame(1, []))
        tracker.observe_action_frame(scout_events(2, 8, offset=350))
        self.assertEqual(len(tracker.completed), 1)
        self.assertFalse(tracker.completed[0].pure_scout)
        self.assertEqual(tracker.completed[0].total_scouts, 0)
        self.assertIsNone(tracker.repeated_pure_scout_wave(3, self.options()))

    def test_two_repeated_pure_scout_waves_activate_at_the_exact_spawn(self):
        tracker = ObservedWaveTracker()
        tracker.observe_action_frame(scout_events(1, 8, x=7, y=21, offset=100))
        tracker.observe_action_frame(scout_events(2, 10, x=7, y=21, offset=200))
        observed = tracker.repeated_pure_scout_wave(3, self.options())
        self.assertIsNotNone(observed)
        self.assertEqual(observed.dominant_spawn, (7, 21))
        self.assertEqual(observed.total_scouts, 10)
        self.assertEqual(observed.signature, ((PI, 7, 21, 10),))

    def test_replay_dedup_and_memory_bound(self):
        tracker = ObservedWaveTracker()
        repeated_frame = scout_events(1, 8, offset=400)
        tracker.observe_action_frame(repeated_frame)
        tracker.observe_action_frame(repeated_frame)
        tracker.observe_action_frame(scout_events(2, 8, offset=500))
        self.assertEqual(tracker.completed[0].total_scouts, 8)
        for turn in range(3, 16):
            tracker.observe_action_frame(scout_events(turn, 1, offset=turn * 100))
        tracker.finalize_before(20)
        self.assertLessEqual(len(tracker.completed), 8)

    def test_observed_column_uses_exact_spawn_and_current_affordability(self):
        tracker = ObservedWaveTracker()
        tracker.observe_action_frame(scout_events(1, 12, x=13, y=27, offset=600))
        tracker.observe_action_frame(scout_events(2, 12, x=13, y=27, offset=700))
        options = self.options(observed_wave_scale=1.25)
        observed = tracker.repeated_pure_scout_wave(3, options)
        params = Params({"opponent": options})
        cfg = config()
        scout_cost = cfg.stat(PI, False).cost_mp
        snapshot = board(opp_mp=3.1 * scout_cost)
        sample = _observed_wave_sample(snapshot, params, observed)
        affordable = bounded_affordable(snapshot.opp_mp, scout_cost, mobile_cap(params))
        expected = min(affordable, round(1.25 * observed.total_scouts))
        self.assertEqual(len(sample.mobiles), expected)
        self.assertTrue(all((mobile.x, mobile.y, mobile.t, mobile.shield) == (13, 27, PI, 0.0)
                            for mobile in sample.mobiles))

    def test_observed_column_replaces_the_last_generic_mobile_without_expanding(self):
        bank = OppSample([], 0.0, "threat_bank")
        generic_a = OppSample([SimpleNamespace()], 0.0, "threat_scout_lane0")
        generic_b = OppSample([SimpleNamespace()], 0.0, "threat_forecast_flood")
        observed = OppSample([SimpleNamespace()], 0.0, "threat_observed_scout_wave")
        retained = _retain_observed_wave_column([bank, generic_a, generic_b], observed, 3)
        self.assertEqual(len(retained), 3)
        self.assertIs(retained[0], bank)
        self.assertIs(retained[-1], observed)


if __name__ == "__main__":
    unittest.main()
