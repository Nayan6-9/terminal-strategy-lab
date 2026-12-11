from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from algo_strategy import AlgoStrategy
from oracle.adapter import Board, DF, EI, PI, SI, resolve_my_plan
from oracle.enumerator import Candidate, fortress_plan, fortress_tiles
from oracle.flood import (breach_reinforcement_ops, enemy_edge_paths,
                           large_pure_scout_bursts, screen_tiles)
from oracle import lanes
from oracle.params import Params
from simlib.config_sim import SimConfig
from pathfinder import edge_tiles, target_edge_for_spawn
from gamelib.game_state import GameState


class EdgeHardeningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[3]
        cls.raw = json.loads((root / "configs" / "special.json").read_text())
        cls.cfg = SimConfig(raw=cls.raw)

    def _board(self, *, turn=30, my_mp=100.0, opp_mp=40.0,
               opp_hp=30.0, mine=None, enemy=None):
        return Board(self.cfg, turn, 30.0, opp_hp, 100.0, my_mp, 100.0, opp_mp,
                     list(mine or []), list(enemy or []), set())

    def test_dense_funnel_two_pure_bursts_arms_without_sparse_structure_gate(self):
        strategy = AlgoStrategy()
        strategy.params = Params.load()
        strategy.simcfg = self.cfg
        # A 115-structure funnel deliberately fails the inherited sparse gate.
        enemy = [SimpleNamespace(t=DF, up=False, x=13, y=27, pl=2)
                 for _ in range(115)]
        board = self._board(enemy=enemy)
        strategy._opp_mobile_spawns = {
            26: {PI: 38, EI: 0, SI: 0},
            28: {PI: 40, EI: 0, SI: 0},
        }
        strategy._opp_mobile_cumulative = {PI: 78, EI: 0, SI: 0}
        strategy._recent_enemy_edge_breaches = [(29, (0, 13))]

        strategy._update_flood_detection(board)

        self.assertTrue(strategy._burst_screen_due)
        self.assertTrue(strategy._flood_screen_due)
        self.assertEqual(strategy._flood_signal, "burst")

    def test_dense_pure_bursts_without_an_edge_breach_do_nothing_new(self):
        strategy = AlgoStrategy()
        strategy.params = Params.load()
        strategy.simcfg = self.cfg
        board = self._board()
        strategy._opp_mobile_spawns = {
            26: {PI: 38, EI: 0, SI: 0},
            28: {PI: 40, EI: 0, SI: 0},
        }
        strategy._opp_mobile_cumulative = {PI: 78, EI: 0, SI: 0}

        strategy._update_flood_detection(board)

        self.assertFalse(strategy._under_scout_flood_active)
        self.assertFalse(strategy._burst_screen_due)
        self.assertFalse(strategy._flood_screen_due)

    def test_burst_detector_rejects_meaningful_mixed_wave(self):
        params = Params.load().flood
        bursts = large_pure_scout_bursts({
            26: {PI: 40, EI: 0, SI: 0},
            28: {PI: 40, EI: 8, SI: 0},
        }, 30, 10, params)
        self.assertEqual(len(bursts), 1)

    def test_cumulative_scores_above_seamless_threshold_block_flood_diversion(self):
        strategy = AlgoStrategy()
        strategy.params = Params.load()
        strategy.simcfg = self.cfg
        board = self._board(opp_hp=30.0)
        strategy._opp_mobile_spawns = {
            26: {PI: 38, EI: 0, SI: 0},
            28: {PI: 40, EI: 0, SI: 0},
        }
        strategy._opp_mobile_cumulative = {PI: 78, EI: 0, SI: 0}
        strategy._recent_enemy_edge_breaches = [(29, (13, 0))]
        strategy._recent_our_breaches = [29, 29]
        strategy._our_scoring_breaches = 5
        strategy._update_flood_detection(board)
        self.assertFalse(strategy._under_scout_flood_active)
        self.assertFalse(strategy._burst_screen_due)
        self.assertFalse(strategy._flood_screen_due)

    def test_seamless_gate_allows_four_scores_only_after_grace_turn(self):
        strategy = AlgoStrategy()
        strategy.params = Params.load()
        strategy.simcfg = self.cfg
        strategy._opp_mobile_spawns = {
            8: {PI: 38, EI: 0, SI: 0},
            10: {PI: 40, EI: 0, SI: 0},
        }
        strategy._opp_mobile_cumulative = {PI: 78, EI: 0, SI: 0}
        strategy._recent_enemy_edge_breaches = [(11, (13, 0))]
        strategy._our_scoring_breaches = 4

        early = self._board(turn=11)
        strategy._update_flood_detection(early)
        self.assertFalse(strategy._under_scout_flood_active)

        at_grace = self._board(turn=12)
        strategy._recent_enemy_edge_breaches = [(12, (13, 0))]
        strategy._update_flood_detection(at_grace)
        self.assertTrue(strategy._under_scout_flood_active)
        self.assertTrue(strategy._flood_screen_due)

    def test_affordable_burst_screen_keeps_the_normal_scout_op_in_resolved_plan(self):
        strategy = AlgoStrategy()
        strategy.params = Params.load()
        strategy.simcfg = self.cfg
        board = self._board(my_mp=80.0)
        strategy._opp_mobile_spawns = {
            26: {PI: 38, EI: 0, SI: 0},
            28: {PI: 40, EI: 0, SI: 0},
        }
        strategy._opp_mobile_cumulative = {PI: 78, EI: 0, SI: 0}
        strategy._recent_enemy_edge_breaches = [(29, (0, 13))]
        strategy._update_flood_detection(board)
        candidates = [Candidate([], [("deploy", PI, 14, 0, 1)], "probe")]
        strategy._apply_flood_counter(candidates, board)
        prepared = resolve_my_plan(board, candidates[0].defense_ops,
                                   candidates[0].offense_ops)
        types = [op[1] for op in prepared.ops if op[0] == "deploy"]
        self.assertIn(SI, types)
        self.assertIn(PI, types)
        self.assertEqual(strategy._flood_lane, (0, 14))
        self.assertEqual(screen_tiles(strategy._flood_lane)[0], (27, 13))

    def test_side_screen_is_the_legal_mirror_of_side_threat(self):
        self.assertEqual(screen_tiles((0, 14))[0], (27, 13))
        self.assertEqual(screen_tiles((13, 27))[0], (14, 0))

    def test_weakest_paths_are_computed_for_both_own_edges(self):
        paths = enemy_edge_paths(self._board())
        self.assertGreaterEqual(len(paths), 2)
        self.assertTrue(all(record["path"] for record in paths.values()))

    def test_central_tip_path_crosses_cfg_scaled_kill_damage(self):
        mine = [SimpleNamespace(t=unit, x=x, y=y, pl=1, up=False)
                for kind, unit, x, y in fortress_plan() if kind == "build"]
        paths = enemy_edge_paths(self._board(mine=mine))
        central = [record for record in paths.values() if record["path"][-1][1] == 0]
        self.assertTrue(central)
        self.assertGreaterEqual(central[0]["damage"], self.cfg.stat(PI, False).health)

    def test_fortress_turrets_cover_each_real_edge_loss_tile(self):
        mine = [SimpleNamespace(t=unit, x=x, y=y, pl=1, up=False)
                for kind, unit, x, y in fortress_plan() if kind == "build"]
        coverage = lanes.turret_coverage(mine, self.cfg, player=1)
        for x, y in ((0, 13), (27, 13), (13, 0), (14, 0)):
            self.assertTrue(any((tx - x) ** 2 + (ty - y) ** 2 <= radius_sq
                                for tx, ty, radius_sq, _damage in coverage),
                            msg=f"no fortress turret covers {(x, y)}")

    def test_corner_shell_and_central_turrets_leave_both_scout_launches_open(self):
        build_tiles = {(op[2], op[3]) for op in fortress_plan() if op[0] == "build"}
        for tile in ((0, 13), (1, 13), (27, 13), (26, 13),
                     (2, 12), (26, 12), (13, 6), (14, 6)):
            self.assertIn(tile, build_tiles)
        for launch in ((13, 0), (14, 0)):
            path = lanes.scout_path(fortress_tiles(), launch)
            target = target_edge_for_spawn(*launch)
            self.assertTrue(path)
            self.assertIn(path[-1], set(edge_tiles(target)))
            # The lower-centre killzone is turret range only; no launch tile
            # or route tile is walled by this edge hardening.
            self.assertNotIn((13, 6), path)
            self.assertNotIn((14, 6), path)

    def test_live_find_path_to_edge_keeps_both_central_launches_scoring(self):
        """Use GameState's actual path API, not only the simulator mirror."""
        units = [[] for _ in self.raw["unitInformation"]]
        for kind, unit, x, y in fortress_plan():
            if kind != "build":
                continue
            units[unit].append([x, y, self.raw["unitInformation"][unit]["startHealth"]])
        turn = {
            "p1Units": units, "p2Units": [[] for _ in self.raw["unitInformation"]],
            "turnInfo": [0, 30, -1], "p1Stats": [30.0, 100.0, 100.0, 0],
            "p2Stats": [30.0, 100.0, 100.0, 0],
            "events": {"selfDestruct": [], "breach": [], "damage": [], "shield": [],
                       "move": [], "spawn": [], "death": [], "attack": [], "melee": []},
        }
        game = GameState(self.raw, json.dumps(turn))
        for launch in ([13, 0], [14, 0]):
            path = game.find_path_to_edge(launch)
            self.assertTrue(path)
            self.assertIn(path[-1], game.game_map.get_edge_locations(
                game.get_target_edge(launch)))

    def test_reinforcement_is_bounded_upgrade_only(self):
        mine = [SimpleNamespace(t=DF, up=False, x=12, y=2, pl=1),
                SimpleNamespace(t=DF, up=False, x=15, y=2, pl=1)]
        board = self._board(mine=mine)
        ops = breach_reinforcement_ops(board, [(13, 0), (13, 1), (13, 2)],
                                       Params.load().flood)
        self.assertTrue(ops)
        self.assertTrue(all(op[0] == "upg" for op in ops))
        self.assertLessEqual(len(ops), 2)


if __name__ == "__main__":
    unittest.main()
