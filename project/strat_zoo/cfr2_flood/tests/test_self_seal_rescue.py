"""v93g self-seal rescue: schedule support removals when every pocket is sealed."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from algo_strategy import AlgoStrategy
from oracle.adapter import Board, EF, FF, MY_EDGE, SSpec, attack_path_length
from oracle.params import Params
from simlib.config_sim import SimConfig


class SelfSealRescueTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[3]
        cls.raw = json.loads((root / "configs" / "special.json").read_text())

    def _strategy(self):
        strategy = AlgoStrategy()
        strategy.params = Params.load()
        strategy.simcfg = SimConfig(raw=self.raw)
        return strategy

    def _board(self, simcfg, my_structs, *, turn=20):
        occupied = {(s.x, s.y) for s in my_structs}
        return Board(simcfg, turn, 30.0, 30.0, 20.0, 10.0, 0.0, 10.0,
                     my_structs, [], occupied)

    def _sealed_board(self, simcfg):
        """Every MY_EDGE spawn either occupied by our wall or pocketed by
        our supports: only (13,0)/(14,0) stay open, ringed by supports."""
        structs = []
        uid = 1
        for (x, y) in sorted(MY_EDGE):
            if (x, y) in ((13, 0), (14, 0)):
                continue
            structs.append(SSpec(x, y, FF, False, 40.0, 1, False, uid))
            uid += 1
        for (x, y) in ((12, 1), (13, 1), (14, 1), (15, 1)):
            structs.append(SSpec(x, y, EF, False, 30.0, 1, False, uid))
            uid += 1
        return structs

    def test_rescue_fires_when_sealed_and_restores_a_lane(self):
        s = self._strategy()
        structs = self._sealed_board(s.simcfg)
        board = self._board(s.simcfg, structs)
        ops = s._self_seal_rescue_ops(board)
        self.assertTrue(ops, "sealed board must schedule removals")
        for op in ops:
            self.assertEqual(op[0], "rm")
        own = {(st.x, st.y) for st in structs}
        removed = {(op[2], op[3]) for op in ops}
        support_tiles = {(st.x, st.y) for st in structs if st.t == EF}
        self.assertTrue(removed <= support_tiles,
                        "rescue must only remove supports")
        after = own - removed
        self.assertTrue(any(sp not in after
                            and attack_path_length(after, sp) is not None
                            for sp in sorted(MY_EDGE)),
                        "removals must reconnect at least one lane")

    def test_no_rescue_when_a_lane_is_open(self):
        s = self._strategy()
        board = self._board(s.simcfg, [
            SSpec(8, 8, EF, False, 30.0, 1, False, 1)])
        self.assertEqual(s._self_seal_rescue_ops(board), [])

    def test_no_rescue_early_game(self):
        s = self._strategy()
        structs = self._sealed_board(s.simcfg)
        board = self._board(s.simcfg, structs, turn=5)
        self.assertEqual(s._self_seal_rescue_ops(board), [])


if __name__ == "__main__":
    unittest.main()
