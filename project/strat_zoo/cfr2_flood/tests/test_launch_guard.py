"""Launch-channel guard tests (v93): appended sink/ramp builds must never
reroute one of OUR OWN active launch lanes, land on a MY_EDGE spawn tile,
or fall outside the diamond (sp_overflow_plan contains both defects)."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from algo_strategy import AlgoStrategy
from oracle.adapter import Board, EF, MY_EDGE, PI, in_bounds
from oracle import lanes
from oracle.enumerator import Candidate, fortress_tiles, sp_overflow_plan
from oracle.params import Params
from simlib.config_sim import SimConfig


class LaunchGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[3]
        cls.raw = json.loads((root / "configs" / "special.json").read_text())

    def _strategy(self):
        strategy = AlgoStrategy()
        strategy.params = Params.load()
        strategy.simcfg = SimConfig(raw=self.raw)
        return strategy

    def _board(self, simcfg, *, turn=22, my_sp=50.0):
        return Board(simcfg, turn, 30.0, 30.0, my_sp, 20.0, 0.0, 10.0,
                     [], [], set())

    def _walls(self):
        return set(fortress_tiles())

    def _lane_candidate(self, spawn, n=14):
        return Candidate([], [("deploy", PI, spawn[0], spawn[1], n)], "wave")

    def test_edge_and_oob_builds_always_dropped(self):
        strategy = self._strategy()
        simcfg = strategy.simcfg
        board = self._board(simcfg)
        ops = list(sp_overflow_plan())
        out = strategy._launch_safe_support_ops(board, None, [], ops)
        tiles = {(op[2], op[3]) for op in out}
        self.assertNotIn((12, 1), tiles)   # ON the BL launch edge
        self.assertNotIn((16, 1), tiles)   # outside the diamond
        for (x, y) in tiles:
            self.assertNotIn((x, y), MY_EDGE)
            self.assertTrue(in_bounds(x, y) and y < 14)

    def test_build_on_active_lane_path_dropped_with_its_upgrade(self):
        strategy = self._strategy()
        simcfg = strategy.simcfg
        board = self._board(simcfg)
        walls = self._walls()
        spawn = next(s for s in sorted(MY_EDGE) if s not in walls)
        path = lanes.scout_path(walls, spawn)
        blocker = next((int(x), int(y)) for (x, y) in path
                       if (int(x), int(y)) not in MY_EDGE and int(y) < 14
                       and (int(x), int(y)) not in walls)
        ops = [("build", EF, blocker[0], blocker[1]),
               ("upg", None, blocker[0], blocker[1])]
        out = strategy._launch_safe_support_ops(
            board, None, [self._lane_candidate(spawn)], ops)
        self.assertEqual(out, [])

    def test_path_preserving_build_kept(self):
        strategy = self._strategy()
        simcfg = strategy.simcfg
        board = self._board(simcfg)
        walls = self._walls()
        spawn = next(s for s in sorted(MY_EDGE) if s not in walls)
        candidates = [self._lane_candidate(spawn)]
        # reference paths for every lane the guard protects (candidate + best pair)
        from oracle.enumerator import _best_offense_lane
        main, alt = _best_offense_lane(board, None)
        lanes_protected = {spawn, (int(main[0]), int(main[1])),
                           (int(alt[0]), int(alt[1]))}
        lanes_protected = {s for s in lanes_protected
                           if s in MY_EDGE and s not in walls}
        refs = {s: tuple(lanes.scout_path(walls, s) or ())
                for s in lanes_protected}
        harmless = None
        for y in range(9, 3, -1):
            for x in range(6, 22):
                t = (x, y)
                if t in walls or t in MY_EDGE or not in_bounds(x, y):
                    continue
                trial = walls | {t}
                if all(tuple(lanes.scout_path(trial, s) or ()) == ref
                       for s, ref in refs.items()):
                    harmless = t
                    break
            if harmless:
                break
        self.assertIsNotNone(harmless, "arena has no path-preserving tile?!")
        ops = [("build", EF, harmless[0], harmless[1]),
               ("upg", None, harmless[0], harmless[1])]
        out = strategy._launch_safe_support_ops(board, None, candidates, ops)
        self.assertEqual(out, ops)

    def test_no_builds_passthrough(self):
        strategy = self._strategy()
        board = self._board(strategy.simcfg)
        ops = [("upg", None, 8, 8)]
        self.assertEqual(
            strategy._launch_safe_support_ops(board, None, [], ops), ops)


if __name__ == "__main__":
    unittest.main()
