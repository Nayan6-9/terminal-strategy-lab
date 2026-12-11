"""v91 castle relayout tests: mode switching, detector latch, layout invariants,
corridor-aware support ramp, and corner spending discipline."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from algo_strategy import AlgoStrategy
from oracle.adapter import Board, DF, EF, FF, SSpec
from oracle import lanes
from oracle.enumerator import (fortress_plan, fortress_plan_castle,
                               fortress_plan_funnel, fortress_tiles,
                               get_fortress_mode, set_fortress_mode,
                               sp_overflow_plan)
from oracle.params import Params
from simlib.config_sim import SimConfig


# v92 deep-row corner turrets: the point-blank breach-row blank (both corners).
DEEP_ROW_TURRETS = {(23, 13), (24, 13), (25, 13), (2, 13), (3, 13), (4, 13)}
# v92 corner corridor: 2nd turret row behind the deep-row for late-wave depth.
CORNER_CORRIDOR = {(22, 12), (23, 12), (4, 12), (5, 12)}
# all intentional castle tiles that are NOT in the funnel tile-set:
CASTLE_NEW_TILES = DEEP_ROW_TURRETS | CORNER_CORRIDOR


class CastleModeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[3]
        cls.raw = json.loads((root / "configs" / "special.json").read_text())

    def setUp(self):
        set_fortress_mode("funnel")

    def tearDown(self):
        set_fortress_mode("funnel")

    def _strategy(self):
        strategy = AlgoStrategy()
        strategy.params = Params.load()
        strategy.simcfg = SimConfig(raw=self.raw)
        return strategy

    def _board(self, simcfg, opp_structs, *, turn=12, my_structs=None, my_sp=10.0):
        my_structs = my_structs or []
        occupied = {(s.x, s.y) for s in my_structs}
        occupied.update((s.x, s.y) for s in opp_structs)
        return Board(simcfg, turn, 30.0, 30.0, my_sp, 10.0, 0.0, 10.0,
                     my_structs, opp_structs, occupied)

    def _enemy_wall(self, simcfg, turrets, walls):
        structs = []
        uid = 1
        count = 0
        for y in (14, 15, 16):
            for x in range(1, 27):
                if count >= turrets:
                    break
                structs.append(SSpec(x, y, DF, False, simcfg.full_hp(DF, False),
                                     2, False, uid))
                uid += 1
                count += 1
        for i in range(walls):
            structs.append(SSpec(i, 17, FF, False, simcfg.full_hp(FF, False),
                                 2, False, uid))
            uid += 1
        return structs

    # ---- mode plumbing ----------------------------------------------------
    def test_default_mode_is_funnel_and_plan_unchanged(self):
        self.assertEqual(get_fortress_mode(), "funnel")
        self.assertEqual(fortress_plan(), fortress_plan_funnel())
        # the verified opening of the jpaulson-line funnel must be intact
        self.assertEqual(fortress_plan()[0], ("build", FF, 0, 13))
        self.assertIn(("build", DF, 2, 12), fortress_plan()[:8])

    def test_mode_switch_changes_plan_and_tile_cache(self):
        funnel_tiles = set(fortress_tiles())
        set_fortress_mode("castle")
        self.assertEqual(get_fortress_mode(), "castle")
        self.assertEqual(fortress_plan(), fortress_plan_castle())
        castle_tiles = set(fortress_tiles())
        self.assertNotEqual(funnel_tiles, castle_tiles)
        self.assertNotIn((11, 4), castle_tiles)   # throat guard amputated
        # castle is the funnel MINUS the amputated tail PLUS the v92 deep-row
        # corner turrets (the point-blank breach-row blank, lab-proven).
        self.assertTrue((castle_tiles - CASTLE_NEW_TILES) < funnel_tiles)
        self.assertTrue(DEEP_ROW_TURRETS <= castle_tiles)
        set_fortress_mode("funnel")
        self.assertEqual(set(fortress_tiles()), funnel_tiles)

    def test_unknown_mode_is_coerced_to_funnel(self):
        set_fortress_mode("nonsense")
        self.assertEqual(get_fortress_mode(), "funnel")

    # ---- castle (v91b) layout invariants -------------------------------------
    # v91a (mid-map keep, 1sp corners) was falsified vs dwei_mew1: naked corners
    # conceded 8/11/15 breaches on waves 2/3/4 -> dead t24.  v91b = the funnel's
    # proven corner tiers + amputated tail + far-forward shield diagonal.

    def test_castle_keeps_the_funnel_corner_opening_verbatim(self):
        funnel = fortress_plan_funnel()
        castle = fortress_plan_castle()
        # Tier 0 corner survival (the first 11 funnel ops) must match exactly:
        # this is what blanks the mid-game corner crunches.
        self.assertEqual(castle[:11], funnel[:11])

    def test_castle_amputates_the_funnel_tail(self):
        castle_builds = {(int(op[2]), int(op[3])) for op in fortress_plan_castle()
                         if op[0] == "build"}
        v_arm_walls = {(6, 11), (7, 10), (8, 9), (9, 8), (10, 7), (11, 6),
                       (12, 5), (13, 4), (17, 3), (18, 4), (19, 5), (20, 6),
                       (21, 7), (22, 8), (23, 9), (24, 10),
                       (14, 3), (15, 3), (16, 3)}
        throat_guards = {(11, 4), (16, 4), (13, 6), (14, 6), (18, 6),
                         (20, 7), (21, 9), (19, 8), (22, 10), (6, 7), (7, 6)}
        self.assertFalse(castle_builds & v_arm_walls)
        self.assertFalse(castle_builds & throat_guards)
        # every castle tile is a funnel tile EXCEPT the v92 deep-row corner
        # turrets: the center launch corridor is untouched (deep-row is at the
        # front corners, y=13), so the verified corridor properties carry over.
        funnel_builds = {(int(op[2]), int(op[3])) for op in fortress_plan_funnel()
                         if op[0] == "build"}
        self.assertTrue((castle_builds - CASTLE_NEW_TILES) <= funnel_builds)
        self.assertTrue(DEEP_ROW_TURRETS <= castle_builds)

    def test_castle_is_cheaper_and_funds_supports_early(self):
        simcfg = SimConfig(raw=self.raw)

        def costs(plan):
            total = 0.0
            first_support_at = None
            builds = {}
            for op in plan:
                if len(op) < 4:
                    continue
                tile = (int(op[2]), int(op[3]))
                if op[0] == "build":
                    builds[tile] = op[1]
                    if op[1] == EF and first_support_at is None:
                        first_support_at = total
                    total += simcfg.stat(op[1], False).cost_sp
                elif op[0] == "upg":
                    total += simcfg.stat(builds.get(tile, FF), True).cost_sp
            return total, first_support_at

        castle_total, castle_first = costs(fortress_plan_castle())
        funnel_total, funnel_first = costs(fortress_plan_funnel())
        # Castle is still cheaper than the funnel (tail amputated) even after the
        # v92 deep-row corner turrets are added back — those spend part of the
        # savings on the point-blank breach blank (which pays for itself by
        # eliminating the ~20hp early concession + the reinforcement churn), so
        # the bar is "meaningfully cheaper", not the old "much cheaper".
        self.assertLess(castle_total, 0.90 * funnel_total)
        # the shield diagonal still starts far earlier in the castle spend order
        self.assertLess(castle_first, 0.75 * funnel_first)

    # ---- detector -----------------------------------------------------------
    def test_detector_latches_on_dense_wall_and_never_unlatches(self):
        strategy = self._strategy()
        simcfg = strategy.simcfg
        dense = self._board(simcfg, self._enemy_wall(simcfg, 41, 2))
        strategy._update_castle_mode(dense)
        self.assertTrue(strategy._castle_mode)
        self.assertEqual(get_fortress_mode(), "castle")
        # counts dropping (our wave killed turrets) must NOT unlatch
        sparse = self._board(simcfg, self._enemy_wall(simcfg, 10, 2), turn=20)
        strategy._update_castle_mode(sparse)
        self.assertTrue(strategy._castle_mode)
        self.assertEqual(get_fortress_mode(), "castle")

    def test_detector_ignores_phi_ceiling_and_wall_builders(self):
        strategy = self._strategy()
        simcfg = strategy.simcfg
        # phi's empirical ceiling: 39 turrets, 2 walls -> stay funnel
        phi = self._board(simcfg, self._enemy_wall(simcfg, 39, 2))
        strategy._update_castle_mode(phi)
        self.assertFalse(strategy._castle_mode)
        self.assertEqual(get_fortress_mode(), "funnel")
        # a wall-heavy 41-turret builder (mirror-family shape) -> stay funnel
        wally = self._board(simcfg, self._enemy_wall(simcfg, 41, 20))
        strategy._update_castle_mode(wally)
        self.assertFalse(strategy._castle_mode)
        self.assertEqual(get_fortress_mode(), "funnel")

    # ---- support ramp ---------------------------------------------------------
    def test_castle_support_ramp_is_corridor_aware(self):
        strategy = self._strategy()
        strategy._castle_mode = True
        set_fortress_mode("castle")
        simcfg = strategy.simcfg
        board = self._board(simcfg, self._enemy_wall(simcfg, 41, 2), turn=15)
        ramp = strategy._castle_support_ramp(board, None)
        builds = [(int(op[2]), int(op[3])) for op in ramp
                  if op[0] == "build" and op[1] == EF]
        self.assertTrue(builds, "ramp produced no supports on an open board")
        self.assertLessEqual(len(builds), 14)
        # supports must be in our half and NEVER on the wave's own path
        walls = set(fortress_tiles())
        for s in board.opp_structs:
            walls.add((s.x, s.y))
        from oracle.enumerator import _best_offense_lane
        main, _ = _best_offense_lane(board, None)
        path = set(lanes.scout_path(walls, (int(main[0]), int(main[1]))))
        for tile in builds:
            self.assertLess(tile[1], 14)
            self.assertNotIn(tile, path)
        # every build comes with its upgrade queued
        upgrades = {(int(op[2]), int(op[3])) for op in ramp if op[0] == "upg"}
        for tile in builds:
            self.assertIn(tile, upgrades)

    def test_castle_support_ramp_caps_and_survives_bad_input(self):
        strategy = self._strategy()
        strategy._castle_mode = True
        set_fortress_mode("castle")
        simcfg = strategy.simcfg
        supports = [SSpec(9 + i % 5, 3 + i // 5, EF, True,
                          simcfg.full_hp(EF, True), 1, False, 100 + i)
                    for i in range(14)]
        board = self._board(simcfg, self._enemy_wall(simcfg, 41, 2),
                            my_structs=supports)
        self.assertEqual(strategy._castle_support_ramp(board, None), [])

    # ---- blob guard on the unlatched big-sink -----------------------------
    def test_blob_guard_keeps_tuned_diagonal_when_no_reroute(self):
        """Zoo-safety: when the sink opens no new breach and no turret-dodging
        reroute, the guard returns the tuned diagonal byte-identical (this is why
        phi/mirror stay green — the fixed diagonal is untouched)."""
        strategy = self._strategy()
        simcfg = strategy.simcfg
        # A dense enemy turret wall the enemy already breaches through; the
        # center-bottom overflow diagonal sits off any descent lane.
        board = self._board(simcfg, self._enemy_wall(simcfg, 39, 2),
                            turn=30, my_sp=80.0)
        overflow = sp_overflow_plan()
        self.assertEqual(strategy._blob_guarded_overflow(board, overflow),
                         overflow)

    def test_blob_guard_only_ever_removes_never_adds(self):
        """The guard is a filter: its output is always a subset of its input,
        so it can never invent a build or change the sink's intent."""
        strategy = self._strategy()
        simcfg = strategy.simcfg
        board = self._board(simcfg, self._enemy_wall(simcfg, 45, 2),
                            turn=25, my_sp=90.0)
        overflow = sp_overflow_plan()
        guarded = strategy._blob_guarded_overflow(board, overflow)
        for op in guarded:
            self.assertIn(op, overflow)

    def test_blob_guard_no_supports_and_bad_input_are_safe(self):
        """No support builds -> unchanged; a malformed board never raises."""
        strategy = self._strategy()
        simcfg = strategy.simcfg
        board = self._board(simcfg, [], turn=30, my_sp=60.0)
        turret_only = [("build", DF, 8, 6), ("upg", None, 8, 6)]
        self.assertEqual(
            strategy._blob_guarded_overflow(board, turret_only), turret_only)
        self.assertEqual(strategy._blob_guarded_overflow(None, []), [])

if __name__ == "__main__":
    unittest.main()
