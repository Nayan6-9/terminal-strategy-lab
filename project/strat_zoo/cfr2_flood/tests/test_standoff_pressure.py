"""r2 stand-off pressure: latch on demo-farmed supports, suppress hot rebuilds."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from algo_strategy import AlgoStrategy
from oracle.adapter import Board, EF, FF, SSpec
from oracle.enumerator import Candidate
from oracle.params import Params
from simlib.config_sim import SimConfig


class StandoffPressureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[3]
        cls.raw = json.loads((root / "configs" / "special.json").read_text())

    def _strategy(self):
        s = AlgoStrategy()
        s.params = Params.load()
        s.simcfg = SimConfig(raw=self.raw)
        return s

    def _board(self, simcfg, my_structs, *, turn):
        occ = {(st.x, st.y) for st in my_structs}
        return Board(simcfg, turn, 30.0, 30.0, 20.0, 10.0, 0.0, 10.0,
                     my_structs, [], occ)

    def test_latch_and_filter(self):
        s = self._strategy()
        sup = [SSpec(x, 8 + i, EF, False, 30.0, 1, False, i)
               for i, x in enumerate((8, 9, 10))]
        s._update_standoff_pressure(self._board(s.simcfg, sup, turn=20))
        # next turn: all three supports gone, enemy demos were adjacent
        s._opp_demo_path_tiles[20] = {(9, 10), (10, 11)}
        s._update_standoff_pressure(self._board(s.simcfg, [], turn=21))
        self.assertTrue(s._standoff_pressure)
        # filter drops an EF build near the recorded demo path, keeps a deep one
        cand = Candidate([("build", EF, 9, 8), ("build", EF, 13, 2),
                          ("build", FF, 9, 8)], [], "row")
        s._standoff_safe_filter([cand], self._board(s.simcfg, [], turn=22))
        kinds = [(op[0], op[1], op[2], op[3]) for op in cand.defense_ops]
        self.assertNotIn(("build", EF, 9, 8), kinds)
        self.assertIn(("build", EF, 13, 2), kinds)
        self.assertIn(("build", FF, 9, 8), kinds)  # walls untouched

    def test_no_latch_without_demo_presence(self):
        s = self._strategy()
        sup = [SSpec(x, 8, EF, False, 30.0, 1, False, x) for x in (8, 9, 10)]
        s._update_standoff_pressure(self._board(s.simcfg, sup, turn=20))
        s._update_standoff_pressure(self._board(s.simcfg, [], turn=21))
        self.assertFalse(s._standoff_pressure)


if __name__ == "__main__":
    unittest.main()
