from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ALGO = Path(__file__).resolve().parents[1]
ROOT = ALGO.parents[1]
sys.path.insert(0, str(ALGO))
sys.path.insert(0, str(ALGO / "simlib"))

from config_sim import SimConfig
from oracle import lanes
from oracle.adapter import Board, SSpec, PI, resolve_my_plan
from oracle.intelligence import OpponentIntelligence
from oracle.responses import (project_opponent, turret_carpet_plan,
                              wall_closure_plan)
from oracle.value import restricted_nash_response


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
    def test_deterministic_rnr_filters_belief_best_when_security_requires_it(self):
        stats = {0: (10.0, -100.0), 1: (8.0, 4.0), 2: (7.0, 5.0)}
        self.assertEqual(restricted_nash_response(stats, 0.0).best_idx, 0)
        self.assertEqual(restricted_nash_response(stats, 1.0).best_idx, 2)
        self.assertEqual(restricted_nash_response(stats, 1.0),
                         restricted_nash_response(stats, 1.0))


if __name__ == "__main__":
    unittest.main()
