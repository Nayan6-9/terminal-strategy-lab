"""Same-turn alpha-strike tell: healthy enemy self-removals telegraph a wave.

The tell is purely state-based: two or more enemy stationary structures that
were healthy at last sight self-removed at this turn start, while the enemy
holds a launch-sized bank.  The response is the mandatory flood-counter-style
interceptor screen prefixed to every candidate row.
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from algo_strategy import AlgoStrategy
from oracle.adapter import Board, DF, FF, PI, SI, SSpec
from oracle.enumerator import Candidate
from oracle.params import Params
from simlib.config_sim import SimConfig


class AlphaTellTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[3]
        cls.raw = json.loads((root / "configs" / "special.json").read_text())

    def _strategy(self):
        strategy = AlgoStrategy()
        strategy.params = Params.load()
        strategy.simcfg = SimConfig(raw=self.raw)
        return strategy

    def _board(self, simcfg, *, turn, my_mp, opp_mp, opp_structs=()):
        opp_structs = list(opp_structs)
        return Board(simcfg, turn, 30.0, 30.0, 0.0, my_mp, 0.0, opp_mp,
                     [], opp_structs, {(s.x, s.y) for s in opp_structs})

    def _enemy_turret(self, x, y, hp_fraction, simcfg, hint):
        return SSpec(x, y, DF, False, hp_fraction * simcfg.full_hp(DF, False),
                     2, False, hint)

    def test_turn_start_removals_record_enemy_stationary_only(self):
        strategy = self._strategy()
        frame = json.dumps({"turnInfo": [0, 12, -1, 0], "events": {"death": [
            [[1, 14], DF, "a", 2, True],     # enemy stationary self-removal
            [[2, 15], FF, "b", 2, True],     # enemy stationary self-removal
            [[5, 14], DF, "c", 2, False],    # combat death: not a removal
            [[3, 12], DF, "d", 1, True],     # our own removal
            [[6, 16], PI, "e", 2, True],     # mobile: never a tell
        ]}})
        strategy._record_turn_start_removals(frame)
        self.assertEqual(sorted(strategy._alpha_removal_tiles),
                         [(1, 14), (2, 15)])

        strategy._record_turn_start_removals("not json")
        self.assertEqual(strategy._alpha_removal_tiles, [])

    def test_tell_requires_two_healthy_removals_and_a_bank(self):
        strategy = self._strategy()
        simcfg = strategy.simcfg
        structs = [self._enemy_turret(1, 14, 1.0, simcfg, 1),
                   self._enemy_turret(2, 15, 1.0, simcfg, 2),
                   self._enemy_turret(5, 14, 0.4, simcfg, 3)]
        prime = self._board(simcfg, turn=11, my_mp=10.0, opp_mp=15.0,
                            opp_structs=structs)
        strategy._update_alpha_tell(prime)
        self.assertEqual(strategy._alpha_tell_turn, -1)

        # Two healthy removals plus a launch-sized bank: the tell fires.
        launch = self._board(simcfg, turn=12, my_mp=10.0, opp_mp=15.0)
        strategy._alpha_removal_tiles = [(1, 14), (2, 15)]
        strategy._update_alpha_tell(launch)
        self.assertEqual(strategy._alpha_tell_turn, 12)

        # Rebuild-churn removals of damaged structures never fire.
        strategy._update_alpha_tell(prime)
        strategy._alpha_removal_tiles = [(1, 14), (5, 14)]
        strategy._update_alpha_tell(launch)
        self.assertEqual(strategy._alpha_tell_turn, -1)

        # A single healthy removal is normal reshaping, not a corridor.
        strategy._update_alpha_tell(prime)
        strategy._alpha_removal_tiles = [(1, 14)]
        strategy._update_alpha_tell(launch)
        self.assertEqual(strategy._alpha_tell_turn, -1)

        # Without a launch-sized bank the removals cannot cash in this turn.
        strategy._update_alpha_tell(prime)
        broke = self._board(simcfg, turn=12, my_mp=10.0, opp_mp=4.0)
        strategy._alpha_removal_tiles = [(1, 14), (2, 15)]
        strategy._update_alpha_tell(broke)
        self.assertEqual(strategy._alpha_tell_turn, -1)

    def test_corner_menu_offers_only_legal_affordable_pieces(self):
        strategy = self._strategy()
        simcfg = strategy.simcfg
        base_turret = SSpec(2, 12, DF, False, simcfg.full_hp(DF, False), 1,
                            False, 1)
        wall = SSpec(0, 13, FF, False, simcfg.full_hp(FF, False), 1, False, 2)
        board = Board(simcfg, 20, 30.0, 30.0, 20.0, 5.0, 0.0, 15.0,
                      [base_turret, wall], [],
                      {(0, 13), (2, 12)})
        menu = strategy._alpha_corner_menu(board, left=True)
        self.assertTrue(menu)
        for ops in menu:
            for op in ops:
                # Never build on an occupied tile.
                if op[0] == "build":
                    self.assertNotIn((op[2], op[3]), {(0, 13), (2, 12)})
        # The existing base turret and wall are offered as upgrades somewhere.
        flat = [op for ops in menu for op in ops]
        self.assertIn(("upg", None, 2, 12), flat)
        self.assertIn(("upg", None, 0, 13), flat)

    def test_wave_hypothesis_finds_a_damaging_enemy_lane(self):
        strategy = self._strategy()
        board = self._board(strategy.simcfg, turn=12, my_mp=5.0, opp_mp=15.0)
        result = strategy._alpha_wave_hypothesis(board, 15)
        self.assertTrue(result)
        # Hypotheses are sorted most damaging first.
        deltas = [delta for _groups, delta in result]
        self.assertEqual(deltas, sorted(deltas, reverse=True))
        groups, delta = result[0]
        # On an open board a full wave must be predicted to hurt.
        self.assertGreater(delta, 2.0)
        self.assertEqual(sum(entry[1] for entry in groups), 15)
        for (x, y), _number, *_unit in groups:
            self.assertGreaterEqual(y, 14)

    def test_tell_defense_is_a_noop_when_nothing_helps(self):
        strategy = self._strategy()
        # No SP: every structural patch is unaffordable, so the resolver
        # produces the bare board and the menu can never save hit points.
        board = self._board(strategy.simcfg, turn=12, my_mp=14.0, opp_mp=15.0)
        candidates = [Candidate([], [], "fortress+hold"),
                      Candidate([], [("deploy", PI, 13, 0, 6)], "poke")]
        strategy._apply_alpha_tell_defense(candidates, board)
        self.assertEqual(candidates[0].label, "fortress+hold")
        self.assertEqual(candidates[1].label, "poke")

        small = self._board(strategy.simcfg, turn=12, my_mp=14.0, opp_mp=6.0)
        strategy._alpha_hyp_cache = None
        candidates = [Candidate([], [], "fortress+hold")]
        strategy._apply_alpha_tell_defense(candidates, small)
        self.assertEqual(candidates[0].label, "fortress+hold")
        self.assertEqual(len(candidates), 1)

    def test_futile_screen_prefixes_are_stripped_on_tell_turns(self):
        strategy = self._strategy()
        board = self._board(strategy.simcfg, turn=12, my_mp=14.0, opp_mp=15.0)
        screen = [("deploy", SI, 13, 0, 6), ("deploy", SI, 14, 0, 6)]
        keep = ("deploy", PI, 13, 0, 6)
        candidates = [Candidate([], list(screen), "screen_row"),
                      Candidate([], list(screen) + [keep], "poke+screen")]
        single = [((14, 27), 15)]
        pair = [((15, 26), 5), ((13, 27), 10)]
        damages = {tuple(map(tuple, single)): 9.0,
                   tuple(map(tuple, pair)): 9.0}
        strategy._alpha_wave_damage = (
            lambda b, g, d, offense_ops=():
            3.0 if offense_ops and tuple(map(tuple, g)) == tuple(
                map(tuple, single)) else 9.0)
        # The screen stops the single stack but not the pair crunch: strip.
        hypotheses = [(single, 9.0), (pair, 9.0)]
        strategy._strip_futile_screens(candidates, board, hypotheses)
        self.assertEqual(candidates[0].offense_ops, [])
        self.assertEqual(candidates[1].offense_ops, [keep])

        # A screen that blunts every plausible shape is preserved.
        candidates = [Candidate([], list(screen), "screen_row")]
        strategy._alpha_wave_damage = (
            lambda b, g, d, offense_ops=(): 3.0 if offense_ops else 9.0)
        strategy._strip_futile_screens(candidates, board, hypotheses)
        self.assertEqual(candidates[0].offense_ops, screen)


if __name__ == "__main__":
    unittest.main()


class AllInEscalationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[3]
        cls.raw = json.loads((root / "configs" / "special.json").read_text())

    def _strategy(self):
        strategy = AlgoStrategy()
        strategy.params = Params.load()
        strategy.simcfg = SimConfig(raw=self.raw)
        return strategy

    def _board(self, simcfg, *, turn, my_mp, opp_mp=0.0):
        return Board(simcfg, turn, 30.0, 30.0, 0.0, my_mp, 0.0, opp_mp,
                     [], [], set())

    def _fail_wave(self, strategy, turn, size):
        strategy._our_mobile_spawns[turn] = {3: size, 4: 0, 5: 0}
        strategy._our_mobile_deaths[turn] = {3: size, 4: 0, 5: 0}

    def test_two_allin_failures_escalate_the_wave_floor(self):
        strategy = self._strategy()
        simcfg = strategy.simcfg
        # First all-in failure: 16 scouts died, no breach, near-empty bank.
        self._fail_wave(strategy, 12, 16)
        strategy._failed_scout_recommit_due(
            self._board(simcfg, turn=13, my_mp=1.0))
        self.assertEqual(strategy._allin_scout_failures, 1)
        self.assertEqual(strategy._scout_recommit_target, 0)

        # Second consecutive all-in failure raises the floor to ~1.25x.
        self._fail_wave(strategy, 18, 19)
        strategy._failed_scout_recommit_due(
            self._board(simcfg, turn=19, my_mp=1.0))
        self.assertEqual(strategy._allin_scout_failures, 2)
        self.assertGreaterEqual(strategy._scout_recommit_target, 21)

    def test_a_breach_resets_the_allin_failure_count(self):
        strategy = self._strategy()
        simcfg = strategy.simcfg
        self._fail_wave(strategy, 12, 16)
        strategy._failed_scout_recommit_due(
            self._board(simcfg, turn=13, my_mp=1.0))
        self.assertEqual(strategy._allin_scout_failures, 1)

        # A scoring wave clears the evidence.
        strategy._our_mobile_spawns[18] = {3: 19, 4: 0, 5: 0}
        strategy._our_mobile_deaths[18] = {3: 19, 4: 0, 5: 0}
        strategy._our_breach_by_turn[18] = {3: 5}
        strategy._failed_scout_recommit_due(
            self._board(simcfg, turn=19, my_mp=1.0))
        self.assertEqual(strategy._allin_scout_failures, 0)
        self.assertEqual(strategy._scout_recommit_target, 0)


class AttritionModeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[3]
        cls.raw = json.loads((root / "configs" / "special.json").read_text())

    def _strategy(self):
        strategy = AlgoStrategy()
        strategy.params = Params.load()
        strategy.simcfg = SimConfig(raw=self.raw)
        return strategy

    def _board(self, simcfg, *, turn, my_mp, my_hp=20.0, opp_hp=25.0):
        return Board(simcfg, turn, my_hp, opp_hp, 0.0, my_mp, 0.0, 0.0,
                     [], [], set())

    def test_attrition_mode_requires_stall_saturation_and_deficit(self):
        strategy = self._strategy()
        simcfg = strategy.simcfg
        income = simcfg.mp_income(25)
        stalled = self._board(simcfg, turn=25, my_mp=3.2 * income)
        self.assertTrue(strategy._attrition_mode(stalled))

        # A recent breach of ours means the normal repair discount applies.
        fresh = self._strategy()
        fresh._our_breach_by_turn[20] = {3: 4}
        self.assertFalse(fresh._attrition_mode(
            self._board(fresh.simcfg, turn=25, my_mp=3.2 * income)))

        # Holding the health lead is not a stall.
        ahead = self._strategy()
        self.assertFalse(ahead._attrition_mode(self._board(
            ahead.simcfg, turn=25, my_mp=3.2 * income, my_hp=28.0,
            opp_hp=11.0)))

        # An unsaturated bank means offense is still being assembled.
        poor = self._strategy()
        self.assertFalse(poor._attrition_mode(
            self._board(poor.simcfg, turn=25, my_mp=1.5 * income)))

        # Never in the opening.
        early = self._strategy()
        self.assertFalse(early._attrition_mode(
            self._board(early.simcfg, turn=10, my_mp=3.2 * income)))
