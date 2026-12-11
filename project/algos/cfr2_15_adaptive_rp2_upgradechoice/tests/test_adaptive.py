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

from config_sim import SimConfig
from algo_strategy import AlgoStrategy
from oracle import lanes
from oracle.adapter import Board, DF, SSpec, PI, resolve_my_plan
from oracle.enumerator import _reactive, fortress_plan
from oracle.intelligence import OpponentIntelligence
from oracle.observed_wave import ObservedWaveTracker, RepeatedScoutWave
from oracle.opponent_model import observed_repeated_scout_sample
from oracle.params import Params
from oracle.responses import (project_opponent, turret_carpet_plan,
                              wall_closure_plan)
from oracle.scout_control import veto_zero_static_control_rows
from oracle.value import select_one_step_scenario


def config():
    return SimConfig(raw=json.loads((ROOT / "configs" / "special.json").read_text()))


def board(turn=0, my_sp=40.0, my_mp=5.0, opp_sp=40.0, opp_mp=5.0,
          my_structs=(), opp_structs=()):
    mine, theirs = list(my_structs), list(opp_structs)
    occupied = {(s.x, s.y) for s in mine + theirs}
    return Board(config(), turn, 30.0, 30.0, my_sp, my_mp, opp_sp, opp_mp,
                 mine, theirs, occupied)


class OpeningAndResponseTests(unittest.TestCase):
    def test_pantheon_carpet_is_full_sp_legal_and_symmetric(self):
        snapshot = board()
        own = resolve_my_plan(snapshot, turret_carpet_plan(), [])
        self.assertEqual(own.sp_left, 0.0)
        self.assertEqual(sum(s.t == 2 for s in own.structs), 18)
        self.assertEqual(sum(s.t == 0 and s.up for s in own.structs), 2)

        projected, left = project_opponent(snapshot, turret_carpet_plan())
        self.assertEqual(left, 0.0)
        self.assertEqual(sum(s.t == 2 for s in projected), 18)
        self.assertEqual(sum(s.t == 0 and s.up for s in projected), 2)
        self.assertEqual({(s.x, s.y) for s in projected if s.t == 0},
                         {(0, 14), (27, 14)})

    def test_wall_closure_column_makes_scout_route_explicitly_unreachable(self):
        snapshot = board()
        projected, _left = project_opponent(snapshot, wall_closure_plan())
        prep = resolve_my_plan(snapshot, [], [("deploy", PI, 14, 0, 5)])
        walls = {(s.x, s.y) for s in prep.structs + list(projected)}
        damage, reached, length = lanes.path_damage(walls, [], (14, 0))
        self.assertEqual(damage, 0.0)
        self.assertFalse(reached)
        self.assertGreater(length, 1)


class IntelligenceTests(unittest.TestCase):
    def test_public_repetition_updates_stationary_and_mobile_attention(self):
        tracker = OpponentIntelligence({
            "carpet_turret_min": 4, "identified_repeats": 2,
            "repeat_attention_gain": 0.5, "dense_wave_min": 4,
        })
        tracker.update_board(board(turn=0))
        turrets = [SSpec(27 - x, 14, 2, False, 75.0, 2, False, x)
                   for x in range(2, 8)]
        tracker.update_board(board(turn=1, opp_structs=turrets))
        self.assertGreaterEqual(tracker.count("stationary_turret"), 1)
        self.assertGreaterEqual(tracker.count("stationary_carpet"), 1)

        spawns = [[[13, 27], 3, str(uid), 2] for uid in range(8)]
        tracker.observe_action_frame({"turnInfo": [1, 1, 0], "events": {"spawn": spawns}})
        tracker.update_board(board(turn=2, opp_structs=turrets))
        self.assertEqual(tracker.count("mobile_scout"), 1)
        self.assertEqual(tracker.count("mobile_scout_dense"), 1)
        self.assertGreater(tracker.attention("stationary_carpet"), 1.0)
        self.assertTrue(tracker.identified())
        self.assertEqual(len(tracker.feature_vector(board(turn=2, opp_structs=turrets))), 12)


class DecisionTests(unittest.TestCase):
    def test_deterministic_selector_filters_belief_best_when_security_requires_it(self):
        stats = {0: (10.0, -100.0), 1: (8.0, 4.0), 2: (7.0, 5.0)}
        self.assertEqual(select_one_step_scenario(stats, 0.0).best_idx, 0)
        self.assertEqual(select_one_step_scenario(stats, 1.0).best_idx, 2)
        self.assertEqual(select_one_step_scenario(stats, 1.0),
                         select_one_step_scenario(stats, 1.0))


def _spawn_frame(turn, count, x=13, y=27, kind=PI, uid_start=0):
    return {
        "turnInfo": [1, turn, 0],
        "events": {"spawn": [[[x, y], kind, str(uid_start + index), 2]
                             for index in range(count)]},
    }


class ObservedRepeatedWaveTests(unittest.TestCase):
    _controls = {
        "enable": True, "min_scouts": 8, "lookback_turns": 8,
        "strategy_scale": 1.25, "belief_weight": 0.8,
    }

    def test_one_mixed_and_small_waves_do_not_activate(self):
        tracker = ObservedWaveTracker(self._controls)
        tracker.observe_action_frame(_spawn_frame(1, 8))
        tracker.finalize_before(2)
        self.assertIsNone(tracker.repeated_pure_scout_wave())

        mixed = _spawn_frame(2, 8)
        mixed["events"]["spawn"].append([[13, 27], 4, "demo", 2])
        tracker.observe_action_frame(mixed)
        tracker.finalize_before(3)
        tracker.observe_action_frame(_spawn_frame(3, 7))
        tracker.finalize_before(4)
        self.assertIsNone(tracker.repeated_pure_scout_wave())

    def test_repeat_uses_exact_coordinate_latest_count_and_dedupes(self):
        tracker = ObservedWaveTracker(self._controls)
        first = _spawn_frame(1, 8, x=13)
        first["events"]["spawn"].append(first["events"]["spawn"][0])
        tracker.observe_action_frame(first)
        tracker.observe_action_frame(first)  # duplicate public frame
        tracker.finalize_before(2)
        tracker.observe_action_frame(_spawn_frame(2, 10, x=13, uid_start=100))
        tracker.finalize_before(3)
        repeated = tracker.repeated_pure_scout_wave()
        self.assertEqual(repeated, RepeatedScoutWave((13, 27), 10, 2, 2))
        self.assertEqual(tracker.completed_turns[0].signatures[0].count, 8)

        wrong_tile = ObservedWaveTracker(self._controls)
        wrong_tile.observe_action_frame(_spawn_frame(1, 8, x=13))
        wrong_tile.finalize_before(2)
        wrong_tile.observe_action_frame(_spawn_frame(2, 8, x=14, uid_start=100))
        wrong_tile.finalize_before(3)
        self.assertIsNone(wrong_tile.repeated_pure_scout_wave())

    def test_memory_is_bounded_and_zero_false_disable(self):
        tracker = ObservedWaveTracker(self._controls)
        for turn in range(1, 13):
            tracker.observe_action_frame(_spawn_frame(turn, 8, uid_start=turn * 100))
            tracker.finalize_before(turn + 1)
        self.assertEqual(len(tracker.completed_turns), 8)
        self.assertEqual([wave.turn for wave in tracker.completed_turns], list(range(5, 13)))

        disabled = ObservedWaveTracker(False)
        disabled.observe_action_frame(_spawn_frame(1, 8))
        disabled.finalize_before(2)
        disabled.observe_action_frame(_spawn_frame(2, 8, uid_start=100))
        disabled.finalize_before(3)
        self.assertIsNone(disabled.repeated_pure_scout_wave())

    def test_repeated_wave_expires_against_current_turn(self):
        tracker = ObservedWaveTracker(self._controls)
        tracker.observe_action_frame(_spawn_frame(1, 8))
        tracker.finalize_before(2)
        tracker.observe_action_frame(_spawn_frame(2, 8, uid_start=100))
        tracker.finalize_before(3)
        self.assertIsNotNone(tracker.repeated_pure_scout_wave(3))
        self.assertIsNone(tracker.repeated_pure_scout_wave(11))

    def test_observed_column_is_exact_affordable_and_fixed_seed_deterministic(self):
        repeated = RepeatedScoutWave((13, 27), 8, 2, 2)
        params = Params({"observed_wave": self._controls, "cfr": {"seed": 424242}})
        snapshot = board(opp_mp=3.0)
        first = observed_repeated_scout_sample(snapshot, params, repeated)
        second = observed_repeated_scout_sample(snapshot, params, repeated)
        signature = lambda sample: (sample.label, sample.mp_left, sample.belief_weight,
                                    tuple((m.x, m.y, m.t, m.shield) for m in sample.mobiles))
        self.assertEqual(signature(first), signature(second))
        self.assertEqual(len(first.mobiles), 3)  # ceil(8 * 1.25), capped by live 3 MP
        self.assertEqual({(mobile.x, mobile.y) for mobile in first.mobiles}, {(13, 27)})
        self.assertEqual({mobile.shield for mobile in first.mobiles}, {0.0})

        def fixed_seed_columns(seed, n_threat_columns=3):
            tracker = ObservedWaveTracker(self._controls)
            tracker.observe_action_frame(_spawn_frame(1, 8))
            tracker.finalize_before(2)
            tracker.observe_action_frame(_spawn_frame(2, 8, uid_start=100))
            tracker.finalize_before(3)
            strategy = AlgoStrategy()
            strategy.seed = seed
            strategy.params = params
            strategy.cfr = {"n_mobile_columns": 3,
                            "n_threat_columns": n_threat_columns,
                            "threat_columns": ["all"]}
            strategy.intelligence = OpponentIntelligence({})
            strategy.observed_waves = tracker
            strategy._jpaulson_cannon_imminent = lambda _board: False
            columns = strategy._columns(snapshot, [], snapshot.opp_sp)
            return tuple((column.label, len(column.mobiles), column.mp_left,
                          tuple((mobile.x, mobile.y, mobile.shield)
                                for mobile in column.mobiles)) for column in columns)

        output = fixed_seed_columns(424242)
        self.assertEqual(output, fixed_seed_columns(424242))
        self.assertIn("threat_observed_repeated_scout", [column[0] for column in output])
        capped = fixed_seed_columns(424242, n_threat_columns=1)
        self.assertEqual([column[0] for column in capped],
                         ["threat_observed_repeated_scout"])


class ScoutStaticControlTests(unittest.TestCase):
    def setUp(self):
        self.prep = SimpleNamespace(mobiles=[
            SimpleNamespace(t=PI) for _ in range(8)
        ])
        self.observed = [SSpec(13, 15, DF, False,
                               config().full_hp(DF, False), 2, False, 1)]
        self.surviving = SimpleNamespace(structures=[
            SimpleNamespace(xy=(13, 15), type_idx=DF, player=2)
        ])

    def test_exact_zero_breach_zero_destroyed_is_vetoed(self):
        vetoed = veto_zero_static_control_rows(
            [self.prep], self.observed, 8,
            lambda _prep: (self.surviving, {"p1_breaches": 0}))
        self.assertEqual(vetoed, {0})
        pre_marked = [SSpec(13, 15, DF, False,
                            config().full_hp(DF, False), 2, True, 1)]
        self.assertEqual(veto_zero_static_control_rows(
            [self.prep], pre_marked, 8,
            lambda _prep: (SimpleNamespace(structures=[]), {"p1_breaches": 0})), {0})

    def test_breach_or_destroyed_structure_remains_eligible(self):
        breach = veto_zero_static_control_rows(
            [self.prep], self.observed, 8,
            lambda _prep: (self.surviving, {"p1_breaches": 1}))
        destroyed = veto_zero_static_control_rows(
            [self.prep], self.observed, 8,
            lambda _prep: (SimpleNamespace(structures=[]), {"p1_breaches": 0}))
        self.assertEqual(breach, set())
        self.assertEqual(destroyed, set())

    def test_deadline_or_sim_failure_fails_open(self):
        called = []
        def should_not_run(_prep):
            called.append(True)
            return self.surviving, {"p1_breaches": 0}
        self.assertEqual(veto_zero_static_control_rows(
            [self.prep], self.observed, 8,
            should_not_run,
            should_stop=lambda: True), set())
        self.assertEqual(called, [])
        self.assertEqual(veto_zero_static_control_rows(
            [self.prep], self.observed, 8,
            lambda _prep: (_ for _ in ()).throw(RuntimeError("sim failure"))), set())

        class Deadline(RuntimeError):
            _terminal_deadline = True

        with self.assertRaises(Deadline):
            veto_zero_static_control_rows(
                [self.prep], self.observed, 8,
                lambda _prep: (_ for _ in ()).throw(Deadline("alarm")))

    def test_strategy_wrapper_checks_only_requested_candidate_index(self):
        strategy = AlgoStrategy()
        strategy.params = Params({"scout_static_control": {"enable": True, "min_scouts": 8}})
        strategy.simcfg = config()
        strategy._scout_static_control_vetoes(
            [SimpleNamespace(mobiles=[]), self.prep],
            board(opp_structs=self.observed), lambda: False, safe_idx=0,
            candidate_indices=(0,))
        # The protected safe/hold index is never simulated or rejected.
        self.assertEqual(strategy._scout_static_control_vetoes(
            [SimpleNamespace(mobiles=[]), self.prep],
            board(opp_structs=self.observed), lambda: False, safe_idx=0,
            candidate_indices=(0,)), set())


class ReactiveCornerTests(unittest.TestCase):
    def test_corner_turret_is_first_priority_and_never_collides_with_fortress(self):
        left = _reactive([(0, 13), (1, 12)], config())
        right = _reactive([(27, 13), (26, 12)], config())
        self.assertEqual(left[0], ("build", DF, 4, 12))
        self.assertEqual(right[0], ("build", DF, 23, 12))
        self.assertEqual(sum(op == ("build", DF, 4, 12) for op in left), 1)
        self.assertEqual(sum(op == ("build", DF, 23, 12) for op in right), 1)
        fortress_tiles = {(op[2], op[3]) for op in fortress_plan() if op[0] == "build"}
        self.assertNotIn((4, 12), fortress_tiles)
        self.assertNotIn((23, 12), fortress_tiles)


if __name__ == "__main__":
    unittest.main()
