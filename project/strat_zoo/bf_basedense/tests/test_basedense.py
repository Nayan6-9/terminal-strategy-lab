from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from oracle.adapter import Board, DF, resolve_my_plan
from oracle.base_density import BASE_DENSITY_TILES, base_density_ops
from oracle import lanes
from oracle.enumerator import fortress_tiles
from simlib.config_sim import SimConfig


class BaseDensityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[3]
        cls.cfg = SimConfig(raw=json.loads((root / "configs" / "special.json").read_text()))

    def _board(self, sp=20.0, occupied=None):
        return Board(self.cfg, 30, 30.0, 30.0, sp, 12.0, 30.0, 12.0,
                     [], [], set(occupied or ()))

    def test_fixed_table_is_small_symmetric_and_preserves_launch_tiles(self):
        self.assertEqual(len(BASE_DENSITY_TILES), 6)
        self.assertEqual({(27 - x, y) for x, y in BASE_DENSITY_TILES[::2]},
                         set(BASE_DENSITY_TILES[1::2]))
        self.assertTrue(all(0 <= x < 28 and 0 <= y < 14
                            for x, y in BASE_DENSITY_TILES))
        self.assertNotIn((13, 0), BASE_DENSITY_TILES)
        self.assertNotIn((14, 0), BASE_DENSITY_TILES)

    def test_only_affordable_base_turrets_are_emitted_above_reserve(self):
        board = self._board(sp=7.0)
        prepared = resolve_my_plan(board, [], [])
        ops = base_density_ops(board, prepared, 1.0)
        self.assertEqual(len(ops), 3)
        self.assertTrue(all(kind == "build" and unit == DF
                            for kind, unit, _x, _y in ops))
        self.assertEqual({(x, y) for _kind, _unit, x, y in ops},
                         set(BASE_DENSITY_TILES[:3]))

    def test_existing_tiles_are_skipped_without_geometry_work(self):
        board = self._board(sp=20.0, occupied=BASE_DENSITY_TILES[:2])
        prepared = resolve_my_plan(board, [], [])
        ops = base_density_ops(board, prepared, 0.0)
        self.assertEqual(len(ops), 4)
        self.assertTrue(set((x, y) for _kind, _unit, x, y in ops).isdisjoint(
            set(BASE_DENSITY_TILES[:2])))

    def test_near_deadline_is_a_noop(self):
        board = self._board(sp=20.0)
        prepared = resolve_my_plan(board, [], [])
        self.assertEqual(base_density_ops(board, prepared, 0.0, deadline=0.0), [])

    def test_fixed_table_preserves_both_central_fortress_paths(self):
        baseline = fortress_tiles()
        with_density = baseline | set(BASE_DENSITY_TILES)
        for launch in ((13, 0), (14, 0)):
            self.assertEqual(lanes.scout_path(baseline, launch),
                             lanes.scout_path(with_density, launch))


if __name__ == "__main__":
    unittest.main()
