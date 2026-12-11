"""Focused regression tests for the range-for-damage turret-upgrade hotfix.

The file name is intentionally both ``test*.py`` and ``*_test.py``: default
``unittest`` discovery collects it while the upload package probe excludes it.
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path


ALGO_DIR = Path(__file__).resolve().parents[1]
REPO_DIR = ALGO_DIR.parent.parent
if str(ALGO_DIR) not in sys.path:
    sys.path.insert(0, str(ALGO_DIR))
if str(ALGO_DIR / "simlib") not in sys.path:
    sys.path.insert(0, str(ALGO_DIR / "simlib"))

from config_sim import SimConfig  # noqa: E402
from state import Structure  # noqa: E402
from oracle.adapter import Board, DF, PI, MSpec, SSpec, resolve_my_plan  # noqa: E402
from oracle.depth import _continue_defense  # noqa: E402
from oracle.enumerator import fortress_plan  # noqa: E402
from oracle.opponent_model import OppSample  # noqa: E402
from oracle.params import Params  # noqa: E402
from oracle.search import search  # noqa: E402
from oracle.value import ValueFn  # noqa: E402


class DamageUpgradeHotfixTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        raw = json.loads((REPO_DIR / "configs" / "special.json").read_text())
        cls.cfg = SimConfig(raw=raw)
        cls.base = cls.cfg.stat(DF, False)
        cls.upgraded = cls.cfg.stat(DF, True)
        cls.upgrade_cost = cls.base.upgrade_cost()

    def _fortress_complete_board(self):
        """A board where the inherited fortress row can afford only its DF upgrade."""
        target = (25, 12)
        by_pos = {}
        for op in fortress_plan():
            if op[0] != "build":
                continue
            _, unit, x, y = op
            by_pos[(x, y)] = SSpec(
                x, y, unit, (x, y) != target, self.cfg.full_hp(unit, (x, y) != target),
                1, False, len(by_pos) + 1,
            )
        structs = list(by_pos.values())
        return Board(
            self.cfg, 30, 30.0, 30.0, self.upgrade_cost, 0.0, 0.0, 0.0,
            structs, [], set(by_pos),
        )

    def test_existing_fortress_candidate_admits_damage_only_upgrade(self):
        """The existing candidate row now resolves a legal config-derived DF upgrade."""
        self.assertGreater(self.upgraded.dmg_mobile, self.base.dmg_mobile)
        self.assertLess(self.upgraded.attack_range, self.base.attack_range)
        board = self._fortress_complete_board()

        prepared = resolve_my_plan(board, fortress_plan(), [])

        self.assertIn(("upg", DF, 25, 12, 1), prepared.ops)
        self.assertAlmostEqual(prepared.sp_left, 0.0)
        target = next(s for s in prepared.structs if (s.x, s.y) == (25, 12))
        self.assertTrue(target.up)

    def test_depth_two_continuation_keeps_same_damage_upgrade(self):
        """Depth-2 cannot silently reintroduce the one-ply/live disagreement."""
        board = self._fortress_complete_board()
        structs = [
            Structure(
                xy=(s.x, s.y), type_idx=s.t, upgraded=s.up,
                hp=s.hp, uid=str(s.hint), player=1,
            )
            for s in board.my_structs
        ]

        continued, sp_left = _continue_defense(self.cfg, structs, self.upgrade_cost)

        target = next(s for s in continued if s.xy == (25, 12))
        self.assertTrue(target.upgraded)
        self.assertAlmostEqual(sp_left, 0.0)

    def test_exact_action_score_selects_upgrade_when_damage_stops_flood(self):
        """No new value term is needed: the inherited exact score chooses the upgrade."""
        turret = SSpec(
            25, 12, DF, False, self.cfg.full_hp(DF, False), 1, False, 1,
        )
        board = Board(
            self.cfg, 30, 30.0, 30.0, self.upgrade_cost, 0.0, 0.0, 0.0,
            [turret], [], {(25, 12)},
        )
        base_prep = resolve_my_plan(board, [], [])
        upgrade_prep = resolve_my_plan(board, [("upg", None, 25, 12)], [])
        wave = [
            MSpec(13, 27, PI, self.cfg.full_hp(PI, False), 2, 100 + i)
            for i in range(8)
        ]
        sample = OppSample(wave, 0.0, "captured_like_flood", adversarial=True)
        params = Params.load(ALGO_DIR / "oracle" / "params.json")
        params._defense_bias_cache = 0.0
        params.search["depth2_enable"] = False
        params.search["phase2_top_n"] = 2
        params.search["max_rollouts"] = 2

        result = search(
            [base_prep, upgrade_prep], [], 0.0, [sample], ValueFn(self.cfg, params), self.cfg,
            board.my_hp, board.opp_hp, board.turn, params, lambda: False,
            opp_mp=0.0, safe_idx=0,
        )
        base_only = search(
            [base_prep], [], 0.0, [sample], ValueFn(self.cfg, params), self.cfg,
            board.my_hp, board.opp_hp, board.turn, params, lambda: False,
            opp_mp=0.0, safe_idx=0,
        )

        self.assertEqual(result.best_idx, 1)
        self.assertGreater(result.best_score, base_only.best_score)


if __name__ == "__main__":
    unittest.main()
