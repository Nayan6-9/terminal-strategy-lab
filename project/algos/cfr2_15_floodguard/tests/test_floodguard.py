from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
import unittest
from pathlib import Path


ALGO = Path(__file__).resolve().parents[1]
ROOT = ALGO.parents[1]
sys.path.insert(0, str(ALGO))

from algo_strategy import AlgoStrategy  # noqa: E402
from oracle.adapter import Board, EI, PI, SI  # noqa: E402
from oracle.enumerator import Candidate  # noqa: E402
from oracle.flood import screen_tiles  # noqa: E402
from oracle.params import Params  # noqa: E402
from simlib.config_sim import SimConfig  # noqa: E402


def _load_baseline_module():
    path = ROOT / "algos" / "cfr2_15" / "algo_strategy.py"
    spec = importlib.util.spec_from_file_location("cfr2_15_baseline_for_flood_test", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _candidate_bytes(candidates):
    payload = [
        [candidate.label, candidate.defense_ops, candidate.offense_ops]
        for candidate in candidates
    ]
    return json.dumps(payload, separators=(",", ":"), sort_keys=False).encode()


class FloodGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = json.loads((ROOT / "configs" / "special.json").read_text())
        cls.cfg = SimConfig(raw=cls.raw)
        cls.baseline = _load_baseline_module()

    def _strategy(self):
        strategy = AlgoStrategy()
        strategy.params = Params.load()
        strategy.cfr = dict(strategy.params.raw.get("cfr", {}))
        strategy.simcfg = self.cfg
        return strategy

    def _board(self, turn, *, my_sp=30.0, my_mp=100.0, opp_mp=100.0):
        return Board(self.cfg, turn, 30.0, 30.0, my_sp, my_mp,
                     0.0, opp_mp, [], [], set())

    def _prime_waves(self, strategy, waves):
        strategy._opp_scout_spawns = {
            turn: {tile: scouts} for turn, tile, scouts in waves
        }
        strategy._opp_mobile_spawns = {
            turn: {PI: scouts, EI: 0, SI: 0}
            for turn, _tile, scouts in waves
        }
        strategy._opp_mobile_cumulative = {
            PI: sum(scouts for _turn, _tile, scouts in waves),
            EI: 0,
            SI: 0,
        }

    def test_nontrigger_candidate_and_breach_stream_equal_baseline(self):
        for turn, my_sp, my_mp, opp_mp in ((0, 40.0, 5.0, 5.0),
                                           (15, 16.0, 42.0, 31.0)):
            with self.subTest(turn=turn):
                board = self._board(turn, my_sp=my_sp, my_mp=my_mp,
                                    opp_mp=opp_mp)
                guarded = self._strategy()
                guarded._update_flood_detection(board)
                self.assertFalse(guarded._under_scout_flood_active)
                self.assertFalse(guarded._flood_screen_due)

                baseline = self.baseline.AlgoStrategy()
                baseline.params = guarded.params
                baseline.cfr = dict(guarded.cfr)
                baseline.simcfg = self.cfg
                expected = baseline._candidates(board, [])
                actual = guarded._candidates(board, [])
                self.assertEqual(_candidate_bytes(actual), _candidate_bytes(expected))

        frame = json.dumps({
            "turnInfo": [1, 9, 0, 0],
            "events": {"breach": [
                [[0, 13], 1, PI, "enemy-score", 2],
                [[13, 27], 1, PI, "our-score", 1],
            ], "spawn": []},
        })
        guarded = self._strategy()
        baseline = self.baseline.AlgoStrategy()
        guarded.on_action_frame(frame)
        baseline.on_action_frame(frame)
        self.assertEqual(guarded.scored_on, baseline.scored_on)

    def test_repeated_pure_scout_flood_tracks_a_lane_switch(self):
        strategy = self._strategy()
        self._prime_waves(strategy, [
            (27, (2, 15), 20),
            (29, (2, 15), 20),
        ])
        strategy._recent_enemy_edge_breaches = [(29, (0, 13))]
        board = self._board(30)
        strategy._update_flood_detection(board)
        self.assertTrue(strategy._under_scout_flood_active)
        self.assertTrue(strategy._flood_screen_due)
        self.assertEqual(strategy._flood_lane, (2, 15))

        first = Candidate([], [("deploy", PI, 14, 0, 1)], "normal")
        strategy._apply_flood_counter([first], board)
        first_screen = {(op[2], op[3]) for op in first.offense_ops if op[1] == SI}
        self.assertTrue(first_screen)
        self.assertTrue(first_screen.issubset(set(screen_tiles((2, 15)))))

        # A later public pure-scout spawn on the opposite side becomes the
        # lane key.  The response follows that evidence, not the old latch.
        strategy._opp_scout_spawns[30] = {(25, 15): 20}
        strategy._opp_mobile_spawns[30] = {PI: 20, EI: 0, SI: 0}
        strategy._opp_mobile_cumulative[PI] += 20
        strategy._recent_enemy_edge_breaches = [(30, (27, 13))]
        switched_board = self._board(31)
        strategy._update_flood_detection(switched_board)
        self.assertTrue(strategy._flood_screen_due)
        self.assertEqual(strategy._flood_lane, (25, 15))
        second = Candidate([], [("deploy", PI, 14, 0, 1)], "normal")
        strategy._apply_flood_counter([second], switched_board)
        second_screen = {(op[2], op[3]) for op in second.offense_ops if op[1] == SI}
        self.assertTrue(second_screen)
        self.assertTrue(second_screen.issubset(set(screen_tiles((25, 15)))))
        self.assertNotEqual(first_screen, second_screen)

    def test_single_wave_or_any_mixed_mobile_offense_never_activates(self):
        cases = (
            ({PI: 20, EI: 0, SI: 0}, [(29, (2, 15), 20)], "single-wave"),
            ({PI: 40, EI: 1, SI: 0},
             [(27, (2, 15), 20), (29, (2, 15), 20)], "demolisher"),
            ({PI: 40, EI: 0, SI: 1},
             [(27, (2, 15), 20), (29, (2, 15), 20)], "interceptor"),
        )
        for cumulative, waves, label in cases:
            with self.subTest(label=label):
                strategy = self._strategy()
                self._prime_waves(strategy, waves)
                strategy._opp_mobile_cumulative = dict(cumulative)
                if cumulative[EI] or cumulative[SI]:
                    strategy._opp_mobile_spawns[29] = dict(cumulative)
                strategy._recent_enemy_edge_breaches = [(29, (0, 13))]
                strategy._update_flood_detection(self._board(30))
                self.assertFalse(strategy._under_scout_flood_active)
                self.assertFalse(strategy._flood_screen_due)

    def test_source_copy_and_package_hygiene_invariants(self):
        """Only the explicit floodguard surface may differ from cfr2_15."""
        baseline = ROOT / "algos" / "cfr2_15"
        allowed_changed = {"algo_strategy.py", "oracle/params.py"}
        allowed_new = {"oracle/flood.py", "tests/test_floodguard.py"}
        forbidden_parts = {"__pycache__", ".pytest_cache"}

        for source in baseline.rglob("*"):
            if not source.is_file() or any(part in forbidden_parts for part in source.parts):
                continue
            relative = source.relative_to(baseline).as_posix()
            if relative.endswith(".pyc") or relative in allowed_changed:
                continue
            target = ALGO / relative
            self.assertTrue(target.is_file(), relative)
            self.assertEqual(hashlib.sha256(target.read_bytes()).digest(),
                             hashlib.sha256(source.read_bytes()).digest(), relative)

        extras = {
            path.relative_to(ALGO).as_posix()
            for path in ALGO.rglob("*")
            if path.is_file()
            and not any(part in forbidden_parts for part in path.parts)
            and not path.name.endswith(".pyc")
            and not (baseline / path.relative_to(ALGO)).exists()
        }
        self.assertEqual(extras, allowed_new)
        for required in ("run.sh", "algo.json", "algo_strategy.py", "gamelib", "simlib"):
            self.assertTrue((ALGO / required).exists(), required)


if __name__ == "__main__":
    unittest.main()
