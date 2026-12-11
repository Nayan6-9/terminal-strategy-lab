"""v93f persistent-corridor plug: gap tracking, seal checks, bank floor."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from algo_strategy import AlgoStrategy
from oracle.adapter import Board, DF, FF, SSpec
from oracle.params import Params
from simlib.config_sim import SimConfig


def _enemy_wall_with_gap(simcfg, gap_cols=(13, 14, 15)):
    structs = []
    uid = 1
    for x in range(1, 27):
        if x in gap_cols:
            continue
        structs.append(SSpec(x, 14, DF, False, 75.0, 2, False, uid))
        uid += 1
    return structs


class PersistentPlugTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[3]
        cls.raw = json.loads((root / "configs" / "special.json").read_text())

    def _strategy(self):
        strategy = AlgoStrategy()
        strategy.params = Params.load()
        strategy.simcfg = SimConfig(raw=self.raw)
        return strategy

    def _board(self, simcfg, opp, *, turn, my_structs=None, opp_mp=20.0):
        my_structs = my_structs or []
        occupied = {(s.x, s.y) for s in my_structs}
        occupied.update((s.x, s.y) for s in opp)
        return Board(simcfg, turn, 30.0, 30.0, 20.0, 10.0, 0.0, opp_mp,
                     my_structs, opp, occupied)

    def test_persistent_gap_arms_after_streak(self):
        s = self._strategy()
        opp = _enemy_wall_with_gap(s.simcfg)
        for t in range(10, 14):
            s._update_known_corridors(self._board(s.simcfg, opp, turn=t))
        self.assertIsNotNone(s._persistent_plug_corridor)
        cols = sorted(x for x, _y in s._persistent_plug_corridor)
        self.assertEqual(cols, [13, 14, 15])

    def test_no_arm_below_streak_or_bank(self):
        s = self._strategy()
        opp = _enemy_wall_with_gap(s.simcfg)
        for t in range(10, 12):
            s._update_known_corridors(self._board(s.simcfg, opp, turn=t))
        self.assertIsNone(s._persistent_plug_corridor)
        s2 = self._strategy()
        for t in range(10, 16):
            s2._update_known_corridors(
                self._board(s2.simcfg, opp, turn=t, opp_mp=3.0))
        self.assertIsNone(s2._persistent_plug_corridor)

    def test_standing_seal_suppresses_plug(self):
        s = self._strategy()
        opp = _enemy_wall_with_gap(s.simcfg)
        full = s.simcfg.full_hp(FF, True)
        seal = [SSpec(x, 13, FF, True, full, 1, False, 900 + x)
                for x in (13, 14, 15)]
        for t in range(10, 16):
            s._update_known_corridors(
                self._board(s.simcfg, opp, turn=t, my_structs=seal))
        self.assertIsNone(s._persistent_plug_corridor)

    def test_no_gap_no_arm(self):
        s = self._strategy()
        opp = _enemy_wall_with_gap(s.simcfg, gap_cols=())
        for t in range(10, 16):
            s._update_known_corridors(self._board(s.simcfg, opp, turn=t))
        self.assertIsNone(s._persistent_plug_corridor)


if __name__ == "__main__":
    unittest.main()
