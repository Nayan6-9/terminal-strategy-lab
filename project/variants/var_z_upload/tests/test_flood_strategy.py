from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from algo_strategy import AlgoStrategy
from oracle.adapter import (Board, DF, EF, EI, FF, PI, SI, MY_EDGE, SSpec,
                            attack_path_length, resolve_my_plan)
from oracle.enumerator import Candidate, _base_range_fortress
from oracle.params import Params
from oracle.value import ValueFn
from simlib.config_sim import SimConfig


class FloodStrategyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[3]
        cls.raw = json.loads((root / "configs" / "special.json").read_text())

    def _board(self, simcfg, *, turn, my_mp, opp_mp):
        return Board(simcfg, turn, 30.0, 30.0, 0.0, my_mp, 0.0, opp_mp,
                     [], [], set())

    def _sealed_replay_board(self, simcfg, turn=21, my_mp=10.0):
        # Reduced from online replay 6-4-2026-11-39-6, where ten scouts spawned at
        # (16,2), entered a disconnected pocket, and all self-destructed at (9,7).
        rows = [
            ((25, 11), DF), ((26, 12), DF), ((12, 5), FF), ((13, 4), FF),
            ((17, 3), FF), ((18, 4), FF), ((19, 5), FF), ((20, 6), FF),
            ((21, 7), FF), ((22, 8), FF), ((23, 9), FF), ((24, 10), FF),
            ((14, 3), FF), ((15, 3), FF), ((16, 3), FF), ((25, 12), DF),
            ((11, 4), DF), ((16, 4), DF), ((13, 6), DF), ((14, 6), DF),
            ((18, 6), DF), ((20, 7), DF), ((21, 9), DF), ((19, 8), DF),
            ((24, 13), FF), ((22, 10), DF), ((27, 13), FF), ((26, 13), FF),
            ((24, 12), FF), ((6, 7), DF), ((7, 6), DF), ((8, 9), FF),
            ((7, 10), FF), ((9, 8), FF), ((10, 7), FF), ((6, 8), DF),
            ((7, 7), DF), ((11, 6), FF), ((5, 8), DF), ((6, 11), FF),
            ((0, 13), FF), ((7, 8), DF), ((8, 7), DF), ((1, 13), FF),
            ((8, 6), DF), ((2, 12), DF), ((1, 12), FF),
        ]
        structs = [SSpec(x, y, unit, False, simcfg.full_hp(unit, False), 1,
                         False, index + 1)
                   for index, ((x, y), unit) in enumerate(rows)]
        return Board(simcfg, turn, 30.0, 30.0, 0.0, my_mp, 0.0, 0.0,
                     structs, [], {(s.x, s.y) for s in structs})

    def test_resolver_never_deploys_offense_into_self_destruct_pocket(self):
        simcfg = SimConfig(raw=self.raw)
        board = self._sealed_replay_board(simcfg)
        self.assertIsNone(attack_path_length(board.occupied, (16, 2)))

        prepared = resolve_my_plan(board, [], [("deploy", PI, 16, 2, 10)])
        self.assertEqual(prepared.n_mobiles, 0)

        # Marking a removal does not open the current action phase.
        blocker = next(s for s in board.my_structs if (s.x, s.y) == (15, 3))
        blocker.rm = True
        prepared = resolve_my_plan(board, [("rm", None, 15, 3)],
                                   [("deploy", PI, 16, 2, 10)])
        self.assertEqual(prepared.n_mobiles, 0)

        board.my_structs.remove(blocker)
        board.occupied.remove((15, 3))
        prepared = resolve_my_plan(board, [], [("deploy", PI, 16, 2, 10)])
        self.assertEqual(prepared.n_mobiles, 10)

    def test_enemy_edge_seal_allows_demo_siege_but_holds_scouts(self):
        simcfg = SimConfig(raw=self.raw)
        enemy = []
        occupied = set()
        # Spawn (14,0) targets the opponent's top-left edge.
        for index, y in enumerate(range(14, 28), 1):
            x = y - 14
            enemy.append(SSpec(x, y, FF, False, simcfg.full_hp(FF, False), 2,
                               False, index))
            occupied.add((x, y))
        board = Board(simcfg, 20, 30.0, 30.0, 0.0, 20.0, 0.0, 0.0,
                      [], enemy, occupied)

        scout = resolve_my_plan(board, [], [("deploy", PI, 14, 0, 10)])
        demo = resolve_my_plan(board, [], [("deploy", EI, 14, 0, 5)])

        self.assertEqual(scout.n_mobiles, 0)
        self.assertEqual(demo.n_mobiles, 5)

        # A MASSED scout wave may deliberately crack the enemy seal: concentrated
        # self-destruct damage exceeds one turn of rebuild capacity.  The mass floor
        # keeps dribbles illegal, and friendly pockets stay forbidden regardless.
        crack = resolve_my_plan(board, [], [("deploy", PI, 14, 0, 12)])
        self.assertEqual(crack.n_mobiles, 12)
        pocket_board = self._sealed_replay_board(simcfg, my_mp=20.0)
        pocket = resolve_my_plan(pocket_board, [], [("deploy", PI, 16, 2, 12)])
        self.assertEqual(pocket.n_mobiles, 0)

    def test_trapped_attack_reroutes_to_existing_open_lane_without_cutting_defense(self):
        strategy = AlgoStrategy()
        strategy.params = Params.load()
        simcfg = SimConfig(raw=self.raw)
        board = self._sealed_replay_board(simcfg)
        candidate = Candidate([], [("deploy", PI, 16, 2, 10)], "attack")

        strategy._protect_attack_corridors([candidate], board)

        self.assertEqual(strategy._reserved_attack_corridor, set())
        self.assertEqual(candidate.offense_ops, [("deploy", PI, 4, 9, 10)])
        self.assertIn("open_lane", candidate.label)

    def test_attack_row_does_not_build_the_wall_that_seals_its_route(self):
        strategy = AlgoStrategy()
        strategy.params = Params.load()
        simcfg = SimConfig(raw=self.raw)
        board = self._sealed_replay_board(simcfg)
        board.my_sp = 10.0
        blocker = next(s for s in board.my_structs if (s.x, s.y) == (15, 3))
        board.my_structs.remove(blocker)
        board.occupied.remove((15, 3))
        candidate = Candidate(
            [("build", FF, 15, 3), ("upg", None, 15, 3)],
            [("deploy", PI, 16, 2, 10)], "attack")

        strategy._protect_attack_corridors([candidate], board)

        self.assertFalse(any(len(op) >= 4 and (op[2], op[3]) == (15, 3)
                             for op in candidate.defense_ops))
        self.assertEqual(candidate.offense_ops, [("deploy", PI, 16, 2, 10)])
        self.assertIn("corridor_build_hold", candidate.label)

    def test_attack_row_does_not_build_on_its_launch_tile(self):
        strategy = AlgoStrategy()
        strategy.params = Params.load()
        simcfg = SimConfig(raw=self.raw)
        board = self._board(simcfg, turn=20, my_mp=20.0, opp_mp=0.0)
        board.my_sp = 10.0
        candidate = Candidate(
            [("build", FF, 14, 0), ("upg", None, 14, 0)],
            [("deploy", PI, 14, 0, 20)], "attack")

        strategy._protect_attack_corridors([candidate], board)

        self.assertFalse(any(len(op) >= 4 and (op[2], op[3]) == (14, 0)
                             for op in candidate.defense_ops))
        prepared = resolve_my_plan(board, candidate.defense_ops, candidate.offense_ops)
        self.assertEqual(prepared.n_mobiles, 20)

    def test_fully_sealed_attack_offers_release_then_keeps_selected_corridor_open(self):
        strategy = AlgoStrategy()
        strategy.params = Params.load()
        simcfg = SimConfig(raw=self.raw)
        board = self._sealed_replay_board(simcfg)
        for index, (x, y) in enumerate(((2, 11), (3, 10), (4, 9)), 100):
            struct = SSpec(x, y, FF, False, simcfg.full_hp(FF, False), 1,
                           False, index)
            board.my_structs.append(struct)
            board.occupied.add((x, y))
        candidate = Candidate([], [("deploy", PI, 16, 2, 10)], "attack")

        candidates = [candidate]
        strategy._protect_attack_corridors(candidates, board)

        release = candidates[0]
        self.assertIn("optional_corridor_release", release.label)
        self.assertEqual(release.corridor_release_tiles, {(15, 3)})
        self.assertIn(("rm", None, 15, 3), release.defense_ops)
        self.assertEqual(release.offense_ops, [])
        self.assertEqual(strategy._reserved_attack_corridor, set())
        self.assertEqual(candidate.offense_ops, [])

        # The release becomes persistent only if the policy actually selects it.
        strategy._reserved_attack_corridor.update(release.corridor_release_tiles)

        board.my_structs = [s for s in board.my_structs if (s.x, s.y) != (15, 3)]
        board.occupied.remove((15, 3))
        candidate = Candidate(
            [("build", FF, 15, 3), ("upg", None, 15, 3)],
            [("deploy", PI, 16, 2, 10)], "attack")
        strategy._protect_attack_corridors([candidate], board)
        self.assertFalse(any(len(op) >= 4 and (op[2], op[3]) == (15, 3)
                             for op in candidate.defense_ops))
        self.assertEqual(candidate.offense_ops, [("deploy", PI, 16, 2, 10)])

    def test_banked_wave_forces_one_turn_release_then_restores_fortress(self):
        strategy = AlgoStrategy()
        strategy.params = Params.load()
        simcfg = SimConfig(raw=self.raw)
        board = self._sealed_replay_board(simcfg, my_mp=25.0)
        for index, (x, y) in enumerate(((2, 11), (3, 10), (4, 9)), 100):
            struct = SSpec(x, y, FF, False, simcfg.full_hp(FF, False), 1,
                           False, index)
            board.my_structs.append(struct)
            board.occupied.add((x, y))
        release = Candidate([], [("deploy", PI, 16, 2, 25)], "banked_attack")

        strategy._protect_attack_corridors([release], board)

        self.assertIn("forced_corridor_release", release.label)
        self.assertEqual(release.corridor_release_tiles, {(15, 3)})
        self.assertIn(("rm", None, 15, 3), release.defense_ops)
        self.assertEqual(release.offense_ops, [])
        strategy._record_corridor_choice(
            release, resolve_my_plan(board, release.defense_ops, release.offense_ops))
        self.assertEqual(strategy._reserved_attack_corridor, {(15, 3)})

        board.my_structs = [s for s in board.my_structs if (s.x, s.y) != (15, 3)]
        board.occupied.remove((15, 3))
        attack = Candidate([("build", FF, 15, 3)],
                           [("deploy", PI, 16, 2, 25)], "routed_attack")
        strategy._protect_attack_corridors([attack], board)
        prepared = resolve_my_plan(board, attack.defense_ops, attack.offense_ops)
        self.assertEqual(prepared.n_mobiles, 25)
        strategy._record_corridor_choice(attack, prepared)
        self.assertEqual(strategy._reserved_attack_corridor, set())

    def test_demo_siege_keeps_corridor_reserved_for_followup(self):
        strategy = AlgoStrategy()
        strategy._reserved_attack_corridor = {(15, 3)}
        candidate = Candidate([], [("deploy", EI, 16, 2, 5)], "edge_siege")

        class Prep:
            ops = [("deploy", EI, 16, 2, 5)]

        strategy._record_corridor_choice(candidate, Prep())

        self.assertEqual(strategy._reserved_attack_corridor, {(15, 3)})

    def test_failed_small_scout_wave_banks_until_double_recommit(self):
        strategy = AlgoStrategy()
        strategy.params = Params.load()
        simcfg = SimConfig(raw=self.raw)
        strategy._our_mobile_spawns = {10: {PI: 10, EI: 0, SI: 0}}
        strategy._our_mobile_deaths = {10: {PI: 10, EI: 0, SI: 0}}
        strategy._our_breach_by_turn = {10: {PI: 0, EI: 0, SI: 0}}
        board = self._board(simcfg, turn=11, my_mp=20.0, opp_mp=0.0)
        candidates = [
            Candidate([], [("deploy", PI, 14, 0, 10)], "scouts"),
            Candidate([], [("deploy", EI, 14, 0, 5)], "demos"),
        ]

        strategy._apply_failed_scout_bank(candidates, board)
        self.assertEqual(strategy._scout_recommit_target, 20)
        self.assertEqual(candidates[0].offense_ops, [("deploy", PI, 14, 0, 20)])
        self.assertEqual(candidates[1].offense_ops, [])

        recommit = [
            Candidate([], [("deploy", PI, 14, 0, 10)], "half_cannon"),
            Candidate([], [("deploy", PI, 14, 0, 20)], "full_wave"),
        ]
        strategy._apply_failed_scout_bank(recommit, board)
        self.assertEqual(recommit[0].offense_ops, [("deploy", PI, 14, 0, 20)])
        self.assertEqual(recommit[1].offense_ops, [("deploy", PI, 14, 0, 20)])

    def test_failed_all_in_scout_probe_does_not_force_long_reserve(self):
        strategy = AlgoStrategy()
        strategy.params = Params.load()
        simcfg = SimConfig(raw=self.raw)
        strategy._our_mobile_spawns = {10: {PI: 10, EI: 0, SI: 0}}
        strategy._our_mobile_deaths = {10: {PI: 10, EI: 0, SI: 0}}
        strategy._our_breach_by_turn = {10: {PI: 0, EI: 0, SI: 0}}
        board = self._board(simcfg, turn=11, my_mp=7.0, opp_mp=0.0)
        demo = Candidate([], [("deploy", EI, 14, 0, 3)], "normal_demo")

        strategy._apply_failed_scout_bank([demo], board)

        self.assertEqual(strategy._scout_recommit_target, 0)
        self.assertEqual(demo.offense_ops, [("deploy", EI, 14, 0, 3)])

    def test_failed_half_commit_banks_only_the_short_gap_to_double(self):
        strategy = AlgoStrategy()
        strategy.params = Params.load()
        simcfg = SimConfig(raw=self.raw)
        strategy._our_mobile_spawns = {10: {PI: 10, EI: 0, SI: 0}}
        strategy._our_mobile_deaths = {10: {PI: 10, EI: 0, SI: 0}}
        strategy._our_breach_by_turn = {10: {PI: 0, EI: 0, SI: 0}}
        board = self._board(simcfg, turn=11, my_mp=12.0, opp_mp=0.0)
        candidate = Candidate([], [("deploy", PI, 14, 0, 6)], "half_cannon")

        strategy._apply_failed_scout_bank([candidate], board)

        self.assertEqual(strategy._scout_recommit_target, 20)
        self.assertEqual(candidate.offense_ops, [])

    @staticmethod
    def _prime_pure_scout_history(strategy, turn, count=20):
        strategy._opp_scout_spawns = {turn: {(13, 27): count}}
        strategy._opp_mobile_spawns = {turn: {PI: count, EI: 0, SI: 0}}

    def test_named_opponent_specialist_is_disabled(self):
        self.assertFalse(Params.load().jpaulson.get("enable", True))

    def test_high_sparse_bank_adds_screen_without_deleting_normal_offense(self):
        strategy = AlgoStrategy()
        strategy.params = Params.load()
        strategy.simcfg = SimConfig(raw=self.raw)
        board = self._board(strategy.simcfg, turn=30, my_mp=100.0, opp_mp=100.0)
        self._prime_pure_scout_history(strategy, 29)

        strategy._update_flood_detection(board)
        self.assertTrue(strategy._flood_mode_active(board))
        self.assertTrue(strategy._flood_screen_due)

        candidates = [Candidate([], [("deploy", 3, 14, 0, 1)], "probe")]
        strategy._apply_flood_counter(candidates, board)
        self.assertTrue(candidates[0].label.startswith("flood-screen+"))
        self.assertTrue(any(op[1] == SI for op in candidates[0].offense_ops))
        self.assertTrue(any(op[1] == PI for op in candidates[0].offense_ops))

    def test_latched_interwave_turn_keeps_normal_offense(self):
        strategy = AlgoStrategy()
        strategy.params = Params.load()
        strategy.simcfg = SimConfig(raw=self.raw)
        armed = self._board(strategy.simcfg, turn=30, my_mp=100.0, opp_mp=100.0)
        self._prime_pure_scout_history(strategy, 29)
        strategy._update_flood_detection(armed)

        interwave = self._board(strategy.simcfg, turn=31, my_mp=10.0, opp_mp=0.0)
        strategy._update_flood_detection(interwave)
        candidates = [Candidate([], [("deploy", 3, 14, 0, 9)], "probe")]
        strategy._apply_flood_counter(candidates, interwave)
        self.assertEqual(candidates[0].offense_ops, [("deploy", 3, 14, 0, 9)])

    def test_high_bank_without_scout_evidence_does_not_false_fire(self):
        strategy = AlgoStrategy()
        strategy.params = Params.load()
        strategy.simcfg = SimConfig(raw=self.raw)
        board = self._board(strategy.simcfg, turn=30, my_mp=100.0, opp_mp=100.0)

        strategy._update_flood_detection(board)
        self.assertFalse(strategy._flood_screen_due)

    def test_action_frames_track_all_enemy_mobile_types_once(self):
        strategy = AlgoStrategy()
        frame = json.dumps({
            "turnInfo": [1, 12, 0, 0],
            "events": {"breach": [], "move": [
                [[13, 27], [13, 26], [0, 0], PI, "scout", 2],
            ], "spawn": [
                [[13, 27], PI, "scout", 2],
                [[13, 27], EI, "demo", 2],
                [[14, 27], SI, "interceptor", 2],
                [[14, 0], PI, "ours", 1],
            ]},
        })
        strategy.on_action_frame(frame)
        strategy.on_action_frame(frame)
        self.assertEqual(strategy._opp_mobile_spawns[12], {PI: 1, EI: 1, SI: 1})
        self.assertEqual(strategy._opp_scout_spawns[12], {(13, 27): 1})
        self.assertEqual(strategy._opp_demo_spawns[12], {(13, 27): 1})
        self.assertEqual(strategy._opp_scout_path_tiles[12], {(13, 27), (13, 26)})

    def test_failed_mobile_screen_is_not_repeated(self):
        strategy = AlgoStrategy()
        events = {
            "move": [], "attack": [],
            "spawn": [[[13, 0], SI, f"ours-{i}", 1] for i in range(4)],
            "breach": [[[27, 13], 1, PI, f"enemy-{i}", 2] for i in range(3)],
        }
        frame = json.dumps({"turnInfo": [1, 18, 0, 0], "events": events})
        strategy.on_action_frame(frame)
        strategy.on_action_frame(frame)

        self.assertEqual(strategy._our_si_spawns[18], 4)
        self.assertTrue(strategy._mobile_screen_demonstrably_ineffective(PI))

        no_breach = AlgoStrategy()
        no_breach_events = dict(events)
        no_breach_events["breach"] = []
        # The wave was stopped by the stationary board, but it WAS present:
        # a breach is not required evidence, enemy crossers are.
        no_breach_events["spawn"] = (list(events["spawn"])
                                     + [[[14, 27], PI, f"enemy-scout-{i}", 2]
                                        for i in range(8)])
        no_breach.on_action_frame(json.dumps({
            "turnInfo": [1, 18, 0, 0], "events": no_breach_events,
        }))
        self.assertTrue(no_breach._mobile_screen_demonstrably_ineffective(PI))
        no_breach._our_si_spawns.clear()
        no_breach._our_si_attack_turns.clear()
        self.assertTrue(no_breach._mobile_screen_demonstrably_ineffective(PI))

        # Interceptors that faced no enemy mobiles at all prove nothing and
        # must not retire the screen for the rest of the game.
        idle = AlgoStrategy()
        idle_events = dict(events)
        idle_events["breach"] = []
        idle.on_action_frame(json.dumps({
            "turnInfo": [1, 18, 0, 0], "events": idle_events,
        }))
        self.assertEqual(idle._our_si_spawns[18], 4)
        self.assertFalse(idle._mobile_screen_demonstrably_ineffective(PI))

        effective = AlgoStrategy()
        events["attack"] = [[[13, 4], [13, 20], 15, SI, "ours-0", "enemy-0", 1]]
        effective.on_action_frame(json.dumps({"turnInfo": [1, 18, 0, 0], "events": events}))
        self.assertFalse(effective._mobile_screen_demonstrably_ineffective(PI))

    def test_adaptive_screen_is_a_scored_candidate_for_a_live_scout_bank(self):
        strategy = AlgoStrategy()
        strategy.params = Params.load()
        strategy.simcfg = SimConfig(raw=self.raw)
        board = self._board(strategy.simcfg, turn=20, my_mp=12.0, opp_mp=24.0)
        profile = {PI: 40, EI: 1, SI: 0}
        strategy._opp_mobile_spawns = {
            12: {PI: 18, EI: 0, SI: 0},
            19: {PI: 20, EI: 0, SI: 0},
        }

        candidate = strategy._adaptive_scout_screen_candidate(board, profile)

        self.assertIsNotNone(candidate)
        self.assertEqual(candidate.label, "refine_banked_scout_screen")
        self.assertTrue(candidate.offense_ops)
        self.assertTrue(all(op[1] == SI for op in candidate.offense_ops))
        self.assertLessEqual(sum(op[4] for op in candidate.offense_ops), 12)

    def test_adaptive_screen_waits_for_full_single_wave_frontier(self):
        strategy = AlgoStrategy()
        strategy.params = Params.load()
        strategy.simcfg = SimConfig(raw=self.raw)
        board = self._board(strategy.simcfg, turn=20, my_mp=12.0, opp_mp=19.0)
        profile = {PI: 40, EI: 0, SI: 0}
        strategy._opp_mobile_spawns = {19: {PI: 20, EI: 0, SI: 0}}

        self.assertIsNone(strategy._adaptive_scout_screen_candidate(board, profile))

    def test_one_opening_wave_is_not_enough_to_predict_recurrence(self):
        strategy = AlgoStrategy()
        strategy.params = Params.load()
        strategy.simcfg = SimConfig(raw=self.raw)
        board = self._board(strategy.simcfg, turn=3, my_mp=9.0, opp_mp=9.0)
        profile = {PI: 8, EI: 0, SI: 0}
        strategy._opp_mobile_spawns = {1: {PI: 8, EI: 0, SI: 0}}

        self.assertIsNone(strategy._adaptive_scout_screen_candidate(board, profile))

    def test_rebuilding_scout_bank_reserves_mp_before_screen_is_due(self):
        strategy = AlgoStrategy()
        strategy.params = Params.load()
        strategy.simcfg = SimConfig(raw=self.raw)
        board = self._board(strategy.simcfg, turn=6, my_mp=12.0, opp_mp=8.0)
        profile = {PI: 9, EI: 0, SI: 0}
        strategy._opp_mobile_spawns = {3: {PI: 9, EI: 0, SI: 0}}

        self.assertTrue(strategy._adaptive_scout_reserve_due(board, profile))
        board.opp_mp = 5.0
        self.assertFalse(strategy._adaptive_scout_reserve_due(board, profile))

    def test_fast_learned_cadence_can_screen_a_smaller_wave(self):
        strategy = AlgoStrategy()
        strategy.params = Params.load()
        strategy.simcfg = SimConfig(raw=self.raw)
        board = self._board(strategy.simcfg, turn=16, my_mp=20.0, opp_mp=19.0)
        profile = {PI: 60, EI: 0, SI: 0}
        strategy._opp_mobile_spawns = {
            4: {PI: 18, EI: 0, SI: 0},
            8: {PI: 20, EI: 0, SI: 0},
            12: {PI: 21, EI: 0, SI: 0},
        }

        candidate = strategy._adaptive_scout_screen_candidate(board, profile)
        self.assertIsNotNone(candidate)
        self.assertEqual(sum(op[4] for op in candidate.offense_ops), 19)

    def test_two_observed_fast_waves_predict_the_third(self):
        strategy = AlgoStrategy()
        strategy.params = Params.load()
        strategy.simcfg = SimConfig(raw=self.raw)
        board = self._board(strategy.simcfg, turn=5, my_mp=10.0, opp_mp=8.0)
        profile = {PI: 17, EI: 0, SI: 0}
        strategy._opp_mobile_spawns = {
            1: {PI: 8, EI: 0, SI: 0},
            3: {PI: 9, EI: 0, SI: 0},
        }

        candidate = strategy._adaptive_scout_screen_candidate(board, profile)
        self.assertIsNotNone(candidate)
        self.assertEqual(sum(op[4] for op in candidate.offense_ops), 8)

    def test_repeated_large_scout_frontier_is_exposed_on_first_crossing(self):
        strategy = AlgoStrategy()
        strategy.params = Params.load()
        strategy.simcfg = SimConfig(raw=self.raw)
        board = self._board(strategy.simcfg, turn=16, my_mp=18.0, opp_mp=18.0)
        profile = {PI: 34, EI: 0, SI: 0}
        strategy._opp_mobile_spawns = {
            5: {PI: 16, EI: 0, SI: 0},
            11: {PI: 18, EI: 0, SI: 0},
        }

        candidate = strategy._adaptive_scout_screen_candidate(board, profile)
        self.assertIsNotNone(candidate)

        prepared = resolve_my_plan(board, candidate.defense_ops, candidate.offense_ops)
        self.assertGreater(prepared.n_mobiles, 0)

    def test_scout_screen_uses_open_exact_mirrors_and_falls_back_when_blocked(self):
        strategy = AlgoStrategy()
        strategy._opp_scout_spawns = {7: {(11, 25): 12, (14, 27): 7}}
        self.assertEqual(set(strategy._observed_scout_screen_tiles()), {(16, 2), (13, 0)})

        strategy._opp_scout_spawns = {8: {(21, 20): 7, (8, 22): 11}}
        self.assertEqual(set(strategy._observed_scout_screen_tiles()),
                         {(13, 0), (14, 0), (12, 1), (15, 1)})

    def test_exact_screen_optimizer_preserves_count_and_legal_edges(self):
        strategy = AlgoStrategy()
        strategy.params = Params.load()
        strategy.simcfg = SimConfig(raw=self.raw)
        strategy._enemy_breach_counts = {(0, 13): {PI: 8}}
        strategy._enemy_breach_turns = {(0, 13): {12}}
        strategy._opp_scout_spawns = {12: {(11, 25): 2, (14, 27): 2}}
        board = self._board(strategy.simcfg, turn=18, my_mp=4.0, opp_mp=4.0)

        ops = strategy._optimized_scout_screen_ops(board, 4, 4)

        self.assertIsNotNone(ops)
        self.assertEqual(sum(op[4] for op in ops), 4)
        self.assertTrue(all((op[2], op[3]) in MY_EDGE for op in ops))
        strategy._opp_scout_path_tiles = {12: {
            (11, 25), (11, 24), (10, 24), (10, 23), (9, 23),
        }}
        path_ops = strategy._path_coverage_scout_screen_ops(board, 6)
        self.assertIsNotNone(path_ops)
        self.assertGreater(len(path_ops), 1)
        self.assertEqual(sum(op[4] for op in path_ops), 6)

    def test_scout_screen_concentrates_on_mirrored_observed_edge(self):
        strategy = AlgoStrategy()
        strategy._opp_scout_spawns = {7: {(3, 17): 9, (4, 18): 3}}
        self.assertEqual(strategy._observed_scout_screen_edge(), (23, 9))
        strategy._opp_scout_spawns = {8: {(23, 18): 12}}
        self.assertEqual(strategy._observed_scout_screen_edge(), (4, 9))

    def test_scout_defense_tapers_only_after_six_clean_waves(self):
        strategy = AlgoStrategy()
        strategy._last_enemy_breach_turn = -10000
        strategy._opp_mobile_spawns = {
            turn: {PI: 9, EI: 0, SI: 0} for turn in (1, 3, 5, 7, 9, 11)
        }
        board = self._board(SimConfig(raw=self.raw), turn=13, my_mp=10.0, opp_mp=10.0)

        self.assertTrue(strategy._scout_defense_stable(board))
        strategy._opp_mobile_spawns[11][PI] = 12
        self.assertFalse(strategy._scout_defense_stable(board))
        strategy._opp_mobile_spawns[11][PI] = 9
        strategy._last_enemy_breach_turn = 11
        self.assertFalse(strategy._scout_defense_stable(board))

    def test_demo_dominance_requires_real_history_and_builds_a_full_cannon(self):
        strategy = AlgoStrategy()
        strategy.params = Params.load()
        strategy.simcfg = SimConfig(raw=self.raw)
        board = self._board(strategy.simcfg, turn=30, my_mp=18.0, opp_mp=20.0)

        self.assertFalse(strategy._demo_dominant_history({PI: 20, EI: 5, SI: 0}))
        self.assertTrue(strategy._demo_dominant_history({PI: 0, EI: 6, SI: 0}))
        candidate = strategy._dense_demo_candidate(board, [])
        self.assertIsNotNone(candidate)
        self.assertEqual(candidate.label, "refine_dense_demo_cannon")
        self.assertEqual(candidate.offense_ops[0][1], EI)
        expected = int(board.my_mp // strategy.simcfg.stat(EI, False).cost_mp)
        self.assertEqual(candidate.offense_ops[0][4], expected)
        variants = strategy._dense_demo_candidates(board, [])
        self.assertGreaterEqual(len(variants), 2)
        self.assertTrue(any("alt" in c.label for c in variants))

    def test_banked_demo_history_rejects_continuous_dribbles(self):
        strategy = AlgoStrategy()
        strategy.simcfg = SimConfig(raw=self.raw)
        board = self._board(strategy.simcfg, turn=12, my_mp=18.0, opp_mp=8.0)
        strategy._opp_mobile_spawns = {
            turn: {PI: 0, EI: 2, SI: 0} for turn in range(1, 12)
        }
        strategy._opp_mobile_spawns[1][EI] = 5
        strategy._opp_mobile_spawns[8][EI] = 3
        self.assertFalse(strategy._banked_demo_cannon_history(board))

        strategy._opp_mobile_spawns = {
            3: {PI: 0, EI: 3, SI: 0},
            6: {PI: 0, EI: 4, SI: 0},
        }
        self.assertTrue(strategy._banked_demo_cannon_history(board))

    def test_consecutive_demo_waves_add_an_affordable_legal_screen(self):
        strategy = AlgoStrategy()
        strategy.params = Params.load()
        strategy.simcfg = SimConfig(raw=self.raw)
        board = self._board(strategy.simcfg, turn=6, my_mp=6.0, opp_mp=6.0)
        strategy._opp_mobile_spawns = {
            4: {PI: 0, EI: 3, SI: 0},
            5: {PI: 0, EI: 3, SI: 0},
        }
        strategy._opp_demo_spawns = {
            4: {(4, 18): 3},
            5: {(4, 18): 3},
        }

        candidate = strategy._adaptive_demo_screen_candidate(board)
        self.assertIsNotNone(candidate)
        self.assertEqual({(op[2], op[3]) for op in candidate.offense_ops},
                         {(13, 0), (14, 0), (15, 1)})
        self.assertFalse(strategy._reserved_screen_edges)
        prepared = resolve_my_plan(board, candidate.defense_ops, candidate.offense_ops)
        self.assertGreater(prepared.n_mobiles, 0)

        strategy._mobile_screen_retired = True
        self.assertIsNone(strategy._adaptive_demo_screen_candidate(board))
        strategy._mobile_screen_retired = False

        board.turn = 7
        self.assertIsNone(strategy._adaptive_demo_screen_candidate(board))

    def test_reserved_mobile_edge_is_removed_and_not_rebuilt(self):
        strategy = AlgoStrategy()
        strategy._reserved_screen_edges = {(23, 9)}
        simcfg = SimConfig(raw=self.raw)
        board = self._board(simcfg, turn=8, my_mp=8.0, opp_mp=8.0)
        board.my_structs = [SSpec(23, 9, FF, False, 40.0, 1, False, 1)]

        ops = strategy._reserve_mobile_screen_tiles(
            [("build", FF, 23, 9), ("upg", None, 23, 9),
             ("build", DF, 3, 10)], board)

        self.assertEqual(ops[0], ("rm", None, 23, 9))
        self.assertFalse(any(len(op) >= 4 and (op[2], op[3]) == (23, 9)
                             for op in ops[1:]))
        self.assertIn(("build", DF, 3, 10), ops)

    def test_repeated_breaches_are_counted_once_and_reinforce_from_live_stats(self):
        strategy = AlgoStrategy()
        frame = json.dumps({
            "turnInfo": [1, 12, 0, 0],
            "events": {"spawn": [], "breach": [
                [[0, 13], 1, PI, "scout-breach", 2],
            ]},
        })
        strategy.on_action_frame(frame)
        strategy.on_action_frame(frame)
        self.assertEqual(strategy._enemy_breach_counts, {(0, 13): {PI: 1}})
        self.assertEqual(strategy._enemy_breach_turns, {(0, 13): {12}})

        strategy._enemy_breach_counts[(0, 13)][PI] = 4
        strategy._enemy_breach_turns[(0, 13)].add(18)
        simcfg = SimConfig(raw=self.raw)
        board = self._board(simcfg, turn=13, my_mp=10.0, opp_mp=10.0)
        board.my_structs = [
            SSpec(2, 12, DF, False, 75.0, 1, False, 1),
            SSpec(3, 10, DF, False, 75.0, 1, False, 2),
            SSpec(8, 8, EF, False, 30.0, 1, False, 30),
            SSpec(9, 7, EF, False, 30.0, 1, False, 31),
            SSpec(10, 6, EF, False, 30.0, 1, False, 32),
            SSpec(11, 5, EF, False, 30.0, 1, False, 33),
        ]
        ops = strategy._breach_reinforcement_ops(board)
        self.assertEqual(ops[:2], [("build", DF, 2, 12), ("build", DF, 3, 10)])
        self.assertIn(("build", DF, 5, 13), ops)
        self.assertIn(("build", DF, 2, 13), ops)
        self.assertIn(("build", DF, 3, 13), ops)
        self.assertIn(("upg", None, 2, 12), ops)
        board.my_structs.extend([
            SSpec(2, 13, DF, False, 75.0, 1, False, 3),
            SSpec(3, 13, DF, False, 75.0, 1, False, 4),
        ])
        self.assertEqual(strategy._breach_reinforcement_ops(board)[:2], ops[:2])

        strategy._enemy_breach_counts = {(25, 11): {EI: 5}}
        strategy._enemy_breach_turns = {(25, 11): {4, 5}}
        ops = strategy._breach_reinforcement_ops(board)
        self.assertEqual(ops[:3], [
            ("build", DF, 25, 11), ("build", DF, 25, 12),
            ("build", DF, 26, 12),
        ])
        self.assertIn(("upg", None, 24, 12), ops)
        self.assertIn(("upg", None, 26, 13), ops)
        self.assertIn(("build", DF, 24, 11), ops)
        self.assertIn(("build", DF, 22, 11), ops)

        strategy._enemy_breach_counts = {(0, 13): {PI: 8}}
        strategy._enemy_breach_turns = {(0, 13): {12}}
        board.my_structs = [SSpec(5, 13, DF, False, 75.0, 1, False, 20)]
        anchor_ops = strategy._breach_reinforcement_ops(board)
        self.assertNotIn(("upg", None, 5, 13), anchor_ops)

    def test_catastrophic_scout_reinforcement_requires_fresh_mature_core_or_recurrence(self):
        strategy = AlgoStrategy()
        board = self._board(SimConfig(raw=self.raw), turn=13, my_mp=10.0, opp_mp=10.0)
        strategy._enemy_breach_counts = {(0, 13): {PI: 4}}
        strategy._enemy_breach_turns = {(0, 13): {12}}
        self.assertEqual(strategy._breach_reinforcement_ops(board), [])
        strategy._enemy_breach_counts[(0, 13)][PI] = 8
        self.assertEqual(strategy._breach_reinforcement_ops(board), [])
        board.my_structs = [
            SSpec(8 + index, 8 - index, EF, False, 30.0, 1, False, 20 + index)
            for index in range(4)
        ]
        board.turn = 14
        self.assertNotIn(("build", DF, 5, 13), strategy._breach_reinforcement_ops(board))

        board.turn = 13
        strategy._reinforcement_armed_tiles = set()
        self.assertIn(("build", DF, 5, 13), strategy._breach_reinforcement_ops(board))
        board.turn = 14
        self.assertIn(("build", DF, 5, 13), strategy._breach_reinforcement_ops(board))
        strategy._reinforcement_armed_tiles = set()
        strategy._enemy_breach_turns[(0, 13)].add(18)
        self.assertIn(("build", DF, 5, 13), strategy._breach_reinforcement_ops(board))

    def test_critical_wall_replacement_only_between_separated_waves(self):
        strategy = AlgoStrategy()
        strategy._enemy_breach_counts = {(27, 13): {PI: 8}}
        strategy._enemy_breach_turns = {(27, 13): {12}}
        strategy._opp_mobile_spawns = {
            12: {PI: 19, EI: 0, SI: 0},
            18: {PI: 19, EI: 0, SI: 0},
        }
        simcfg = SimConfig(raw=self.raw)
        board = self._board(simcfg, turn=19, my_mp=10.0, opp_mp=2.0)
        board.my_structs = [
            SSpec(27, 13, FF, True, 19.0, 1, False, 1),
            SSpec(23, 13, DF, True, 33.0, 1, False, 2),
        ]

        self.assertIn(("rm", None, 27, 13), strategy._breach_reinforcement_ops(board))
        self.assertIn(("rm", None, 23, 13), strategy._breach_reinforcement_ops(board))

        strategy._opp_mobile_spawns = {
            17: {PI: 4, EI: 0, SI: 0},
            18: {PI: 4, EI: 0, SI: 0},
        }
        self.assertNotIn(("rm", None, 27, 13), strategy._breach_reinforcement_ops(board))
        self.assertNotIn(("rm", None, 23, 13), strategy._breach_reinforcement_ops(board))

    def test_damage_gated_scout_cadence_reserves_only_between_recurrences(self):
        strategy = AlgoStrategy()
        strategy.params = Params.load()
        strategy._enemy_breach_counts = {(0, 13): {PI: 8}}
        strategy._enemy_breach_turns = {(0, 13): {12, 18}}
        strategy._opp_mobile_spawns = {
            5: {PI: 16, EI: 0, SI: 0},
            12: {PI: 19, EI: 0, SI: 0},
        }
        board = self._board(SimConfig(raw=self.raw), turn=15, my_mp=9.0, opp_mp=8.0)
        profile = {PI: 35, EI: 0, SI: 0}
        self.assertTrue(strategy._damaging_scout_cadence_reserve_due(board, profile))
        board.opp_mp = 20.0
        self.assertTrue(strategy._damaging_scout_cadence_reserve_due(board, profile))
        board.opp_mp = 8.0
        board.turn = 19
        self.assertTrue(strategy._damaging_scout_cadence_reserve_due(board, profile))
        board.turn = 20
        self.assertFalse(strategy._damaging_scout_cadence_reserve_due(board, profile))

        board.turn = 15
        board.my_hp = 20.0
        board.opp_hp = 23.0
        self.assertFalse(strategy._damaging_scout_cadence_reserve_due(board, profile))
        board.my_hp = 19.0
        self.assertTrue(strategy._damaging_scout_cadence_reserve_due(board, profile))
        board.my_hp = 30.0
        board.opp_hp = 30.0

        # Strike window: the first turns after a learned wave keep the offensive rows
        # when a full cannon bank is already available (the enemy bank is spent and
        # income rebuilds the reserve before the next recurrence).  Later window turns
        # and sub-threshold banks still reserve; passivity must never become terminal
        # while holding a full bank.
        board = self._board(SimConfig(raw=self.raw), turn=13, my_mp=30.0, opp_mp=2.0)
        self.assertFalse(strategy._damaging_scout_cadence_reserve_due(board, profile))
        board.turn = 15
        self.assertFalse(strategy._damaging_scout_cadence_reserve_due(board, profile))
        board.turn = 16
        self.assertTrue(strategy._damaging_scout_cadence_reserve_due(board, profile))
        board.turn = 13
        board.my_mp = 9.0
        self.assertTrue(strategy._damaging_scout_cadence_reserve_due(board, profile))

        board = self._board(SimConfig(raw=self.raw), turn=15, my_mp=9.0, opp_mp=8.0)
        strategy._enemy_breach_counts = {}
        board.turn = 15
        self.assertFalse(strategy._damaging_scout_cadence_reserve_due(board, profile))
        strategy._enemy_breach_counts = {(14, 0): {PI: 8}}
        strategy._enemy_breach_turns = {(14, 0): {12, 18}}
        self.assertFalse(strategy._damaging_scout_cadence_reserve_due(board, profile))

    def test_launch_zone_breaches_are_ignored_for_stationary_reinforcement(self):
        strategy = AlgoStrategy()
        strategy._enemy_breach_counts = {(14, 0): {PI: 4}}
        strategy._enemy_breach_turns = {(14, 0): {35, 44}}
        board = self._board(SimConfig(raw=self.raw), turn=36, my_mp=12.0, opp_mp=12.0)
        self.assertEqual(strategy._breach_reinforcement_ops(board), [])

        strategy._enemy_breach_counts = {(5, 0): {PI: 8}}
        strategy._enemy_breach_turns = {(5, 0): {35, 44}}
        self.assertEqual(strategy._breach_reinforcement_ops(board), [])

    def test_base_range_fortress_is_a_distinct_upgrade_free_row(self):
        base_ops = _base_range_fortress()
        self.assertTrue(any(op[0] == "build" and op[1] == DF for op in base_ops))
        self.assertFalse(any(op[0] == "upg" for op in base_ops))


    def test_range_tradeoff_preserves_base_turrets_without_affecting_walls(self):
        strategy = AlgoStrategy()
        simcfg = SimConfig(raw=self.raw)
        board = self._board(simcfg, turn=3, my_mp=5.0, opp_mp=5.0)

        self.assertTrue(strategy._base_turret_range_preferred(board, {}))
        self.assertTrue(strategy._base_turret_range_preferred(board, {PI: 0, EI: 6, SI: 0}))
        self.assertTrue(strategy._base_turret_range_preferred(board, {PI: 10, EI: 0, SI: 0}))

        ops = [
            ("build", DF, 3, 10),
            ("upg", None, 3, 10),
            ("build", FF, 0, 13),
            ("upg", None, 0, 13),
        ]
        kept = strategy._without_turret_upgrades(ops, board)

        self.assertNotIn(("upg", None, 3, 10), kept)
        self.assertIn(("upg", None, 0, 13), kept)

    def test_refined_defense_prioritizes_endpoint_walls_and_turret_upgrades(self):
        tail = [("build", 0, 6, 11), ("build", 2, 4, 9), ("upg", None, 23, 9)]
        ops = AlgoStrategy._refined_defense_ops(tail)

        self.assertEqual(tail, [("build", 0, 6, 11),
                                ("build", 2, 4, 9), ("upg", None, 23, 9)])
        self.assertIn(("build", 0, 6, 11), ops)
        self.assertNotIn(("build", 2, 4, 9), ops)
        self.assertNotIn(("upg", None, 23, 9), ops)
        upgrades = {(op[2], op[3]) for op in ops if op[0] == "upg"}
        self.assertTrue({(25, 11), (3, 10), (4, 10), (26, 12)} <= upgrades)
        self.assertIn(("build", 0, 27, 13), ops[:3])

    def test_edge5_expert_latches_after_attack_removes_a_sector_turret(self):
        strategy = AlgoStrategy()
        strategy.simcfg = SimConfig(raw=self.raw)
        profile = {PI: 16, EI: 0, SI: 0}
        board = self._board(strategy.simcfg, turn=5, my_mp=9.0, opp_mp=2.0)
        board.opp_structs = [
            SSpec(x, 20, DF, False, 75.0, 2, False, i)
            for i, x in enumerate((3, 9, 16, 24))
        ]
        self.assertTrue(strategy._edge5_expert_active(board, profile))

        board.opp_structs.pop()
        self.assertFalse(strategy._balanced_sector_scout_mode(board, profile))
        self.assertTrue(strategy._edge5_expert_active(board, profile))

    def test_edge5_expert_uses_mobile_and_sector_evidence_not_wall_style(self):
        strategy = AlgoStrategy()
        strategy.simcfg = SimConfig(raw=self.raw)
        profile = {PI: 16, EI: 0, SI: 0}
        board = self._board(strategy.simcfg, turn=5, my_mp=9.0, opp_mp=2.0)
        turrets = [SSpec(x, 20, DF, False, 75.0, 2, False, i)
                   for i, x in enumerate((3, 9, 16, 24))]
        board.opp_structs = turrets + [SSpec(13, 20, EF, False, 30.0, 2, False, 10)]
        self.assertTrue(strategy._balanced_sector_scout_mode(board, profile))

        board.opp_structs = turrets + [
            SSpec(i, 20, FF, False, 60.0, 2, False, 20 + i) for i in range(13)
        ]
        self.assertTrue(strategy._balanced_sector_scout_mode(board, profile))

        board.opp_structs = [
            SSpec((i % 4) * 7, 14 + i // 4, DF, False, 75.0, 2, False, i)
            for i in range(17)
        ]
        self.assertFalse(strategy._balanced_sector_scout_mode(board, profile))

    def test_damage_for_range_turret_upgrade_is_not_discarded(self):
        simcfg = SimConfig(raw=self.raw)
        board = Board(simcfg, 3, 30.0, 30.0, 10.0, 0.0, 0.0, 0.0,
                      [], [], set())

        prepared = resolve_my_plan(
            board,
            [("build", DF, 3, 10), ("upg", None, 3, 10)],
            [],
        )

        self.assertIn(("upg", DF, 3, 10, 1), prepared.ops)
        turret = next(s for s in prepared.structs if (s.x, s.y) == (3, 10))
        self.assertTrue(turret.up)
        self.assertEqual(prepared.sp_left, 4.0)

    def test_cold_crack_lanes_track_repeated_yieldless_scout_waves(self):
        strategy = AlgoStrategy()
        strategy.params = Params.load()
        simcfg = SimConfig(raw=self.raw)
        board = self._board(simcfg, turn=13, my_mp=40.0, opp_mp=5.0)

        strategy._our_scout_spawn_tiles = {6: {(14, 0): 13}, 10: {(14, 0): 14}}
        strategy._our_breach_by_turn = {}
        self.assertEqual(strategy._cold_crack_lanes(board), {(14, 0)})

        # A breaching wave resets the failure counter for that lane.
        strategy._our_breach_by_turn = {10: {PI: 3}}
        self.assertEqual(strategy._cold_crack_lanes(board), set())
        strategy._our_breach_by_turn = {}

        # Cold status expires after twelve quiet turns so the lane can be re-probed.
        board.turn = 23
        self.assertEqual(strategy._cold_crack_lanes(board), set())
        board.turn = 13

        # One failed wave is not enough; two are (user rule: n stays small).
        strategy._our_scout_spawn_tiles = {10: {(14, 0): 14}}
        self.assertEqual(strategy._cold_crack_lanes(board), set())

    def test_seal_crack_rows_require_cannon_mass_and_a_warm_lane(self):
        strategy = AlgoStrategy()
        strategy.params = Params.load()
        simcfg = SimConfig(raw=self.raw)
        enemy = []
        occupied = set()
        index = 0
        for y in range(14, 28):
            for x in (y - 14, 41 - y):
                index += 1
                enemy.append(SSpec(x, y, FF, False, simcfg.full_hp(FF, False), 2,
                                   False, index))
                occupied.add((x, y))
        # income 6 -> cannon threshold ~13.2 MP -> crack bar ~16.6 scouts.
        board = Board(simcfg, 20, 30.0, 30.0, 0.0, 40.0, 0.0, 0.0,
                      [], enemy, occupied)

        big = Candidate([], [("deploy", PI, 14, 0, 30)], "attack")
        strategy._protect_attack_corridors([big], board)
        self.assertEqual(big.offense_ops, [("deploy", PI, 14, 0, 30)])
        self.assertIn("scout_seal_crack", big.label)

        # Two failed big cracks from the tile suppress the third (no sprinkles).
        strategy._our_scout_spawn_tiles = {12: {(14, 0): 14}, 16: {(14, 0): 15}}
        strategy._our_breach_by_turn = {}
        cold = Candidate([], [("deploy", PI, 14, 0, 30)], "attack")
        strategy._protect_attack_corridors([cold], board)
        self.assertEqual(cold.offense_ops, [])
        self.assertIn("enemy_edge_scout_hold", cold.label)

    def test_repair_capacity_discounts_pure_siege_damage_only(self):
        simcfg = SimConfig(raw=self.raw)
        valuefn = ValueFn(simcfg, Params.load())
        from types import SimpleNamespace
        post = SimpleNamespace(
            p1=SimpleNamespace(hp=30.0, sp=5.0, mp=5.0),
            p2=SimpleNamespace(hp=30.0, sp=10.0, mp=5.0),
            structures=[])
        summary = {"p1_breaches": 0, "p2_breaches": 0,
                   "p1_hp_delta": 0.0, "p2_hp_delta": 0.0}
        pre_opp_sv = 6.0

        siege = valuefn.score(post, summary, 0, pre_opp_sv)
        undiscounted = valuefn.score(post, summary, 0)
        # Destroying repairable structures without a breach must not score as durable
        # progress: the discounted row is strictly worse than the naive pricing.
        self.assertLess(siege, undiscounted)

        breach_summary = dict(summary, p1_breaches=3)
        breach_scored = valuefn.score(post, breach_summary, 0, pre_opp_sv)
        breach_plain = valuefn.score(post, breach_summary, 0)
        # A wave that actually breaches keeps full structure-damage credit.
        self.assertEqual(breach_scored, breach_plain)

if __name__ == "__main__":
    unittest.main()
