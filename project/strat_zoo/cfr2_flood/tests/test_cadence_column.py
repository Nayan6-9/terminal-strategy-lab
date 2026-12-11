"""v93h cadence threat columns: recurring-wave replay, due/bank gating."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from algo_strategy import AlgoStrategy
from oracle.adapter import Board, EI, PI
from oracle.params import Params
from simlib.config_sim import SimConfig


class CadenceColumnTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[3]
        cls.raw = json.loads((root / "configs" / "special.json").read_text())

    def _strategy(self, wave_turns=(6, 9, 12), tile=(12, 25), n=14):
        s = AlgoStrategy()
        s.params = Params.load()
        s.simcfg = SimConfig(raw=self.raw)
        s._flood_screen_due = False
        for t in wave_turns:
            s._opp_mobile_spawns[t] = {PI: n, EI: 0}
            s._opp_scout_spawns[t] = {tile: n}
        return s

    def _board(self, simcfg, *, turn, opp_mp):
        return Board(simcfg, turn, 30.0, 30.0, 20.0, 10.0, 0.0, opp_mp,
                     [], [], set())

    def test_column_fires_when_due_and_banked(self):
        s = self._strategy()
        board = self._board(s.simcfg, turn=15, opp_mp=16.0)
        cols = s._cadence_threat_columns(board)
        self.assertEqual(len(cols), 1)
        col = cols[0]
        self.assertTrue(all(m.t == PI for m in col.mobiles))
        self.assertGreaterEqual(len(col.mobiles), 12)
        self.assertTrue(all((m.x, m.y) == (12, 25) for m in col.mobiles))

    def test_no_column_before_cadence_or_without_bank(self):
        s = self._strategy()
        # last wave t12, cadence 3 -> not due at t13
        self.assertEqual(
            s._cadence_threat_columns(self._board(s.simcfg, turn=13,
                                                  opp_mp=16.0)), [])
        # due but bank far below their usual wave cost
        self.assertEqual(
            s._cadence_threat_columns(self._board(s.simcfg, turn=15,
                                                  opp_mp=4.0)), [])

    def test_needs_history(self):
        s = self._strategy(wave_turns=(6, 9))
        self.assertEqual(
            s._cadence_threat_columns(self._board(s.simcfg, turn=15,
                                                  opp_mp=16.0)), [])


if __name__ == "__main__":
    unittest.main()
