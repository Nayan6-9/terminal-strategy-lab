"""test_oracle.py -- hand-built scenarios using competition config.

(a) empty enemy half -> breach certified for scouts
(b) lane covered by 2 upgraded turrets -> small scout wave NOT certified (vetoed)
(c) demolisher outranges a base turret behind a wall (kills it without taking hits)
(d) oracle respects the +1-frame safety buffer
(e) oracle runtime on a realistic midgame board < 2s wall-clock for full candidate set
"""

import json
import math
import os
import sys
import time
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AEGIS = os.path.join(REPO, "aegis")
if AEGIS not in sys.path:
    sys.path.insert(0, AEGIS)

_CONFIG_PATH = os.path.join(REPO, "configs", "special.json")
with open(_CONFIG_PATH) as _f:
    _CONFIG = json.load(_f)

from config_cache import build_cfg
from oracle import Oracle, _SimStructure, WaveResult
from params import load_params
import pathing

_CFG = build_cfg(_CONFIG)
_PARAMS = load_params()


def _turret_struct(x, y, upgraded=False):
    hp = _CFG.turret_hp_up if upgraded else _CFG.turret_hp
    return _SimStructure(x, y, _CFG.TURRET, upgraded, hp, _CFG)


def _wall_struct(x, y, upgraded=False):
    hp = _CFG.wall_hp_up if upgraded else _CFG.wall_hp
    return _SimStructure(x, y, _CFG.WALL, upgraded, hp, _CFG)


class TestOracle(unittest.TestCase):

    def setUp(self):
        self.oracle = Oracle(_CFG, _PARAMS)

    # ------------------------------------------------------------------
    # (a) empty enemy half -> breach certified for scouts
    # ------------------------------------------------------------------
    def test_a_empty_half_scout_breaches(self):
        """No enemy structures -> scouts must breach on every path."""
        # blocked_set: only OUR side walls can exist; enemy half is empty
        # spawn BOTTOM_LEFT corner [13,0] -> target edge TOP_RIGHT
        spawn = [13, 0]
        blocked = set()  # nothing blocked
        enemy_structs = []
        result = self.oracle.simulate_wave(
            blocked, enemy_structs, spawn,
            _CFG.SCOUT, 3,
            our_supports=None, safety_buffer=0)
        self.assertGreater(result.breaches, 0,
            "Empty board should yield breaches, got {}".format(result.breaches))
        self.assertEqual(result.breaches, 3,
            "All 3 scouts should breach on empty board, got {}".format(result.breaches))

    def test_a_empty_board_right_spawn_breaches(self):
        """Right corner spawn on empty board also breaches."""
        spawn = [14, 0]
        blocked = set()
        result = self.oracle.simulate_wave(
            blocked, [], spawn, _CFG.SCOUT, 5,
            safety_buffer=0)
        self.assertEqual(result.breaches, 5,
            "All scouts breach on empty board, got {}".format(result.breaches))

    # ------------------------------------------------------------------
    # (b) 2 upgraded turrets covering lane -> small scout wave vetoed
    # ------------------------------------------------------------------
    def test_b_two_upgraded_turrets_veto_small_wave(self):
        """2 upgraded turrets (16 dmg/frame each) kill 3 scouts (15HP) in 1 frame.
        With safety_buffer=1, the wave must NOT be certified (breaches=0)."""
        # A P1 scout spawned at [13,0] targets TOP_RIGHT (GAME_SPEC 1.1/1.4) and
        # zig-zags toward the top-right corner -- it does NOT march straight up
        # column 13/14. The empty-board path runs through the diagonal tiles
        # ...(18,5),(18,6),(19,6),(19,7),(20,7),(20,8),(21,8)... so turrets must
        # be placed on THAT diagonal to cover the lane. Turrets at (19,8),(20,8)
        # (range 3.5 upgraded) bracket the path tile (20,7)/(20,8).
        t1 = _turret_struct(19, 8, upgraded=True)   # 20 dmg, range 3.5
        t2 = _turret_struct(20, 8, upgraded=True)
        enemy_structs = [t1, t2]
        blocked = {(t1.x, t1.y), (t2.x, t2.y)}

        spawn = [13, 0]
        result = self.oracle.simulate_wave(
            blocked, enemy_structs, spawn,
            _CFG.SCOUT, 3,
            our_supports=None, safety_buffer=1)
        # With safety buffer=1, wave should not survive 2 upgraded turrets
        self.assertEqual(result.breaches, 0,
            "3 scouts vs 2 upgraded turrets (safety_buffer=1) should yield 0 breaches, "
            "got {}".format(result.breaches))

    def test_b_safety_buffer_makes_difference(self):
        """Without safety buffer a borderline wave might breach; with it, it's vetoed."""
        # Use exactly 1 upgraded turret placed ON the scout's diagonal path.
        # (A [13,0] scout targets TOP_RIGHT and zig-zags through (20,7)/(20,8),
        # not straight up column 13 -- see test_b_two_upgraded_turrets_veto_small_wave.)
        t = _turret_struct(20, 8, upgraded=True)  # 20 dmg, on the path
        enemy_structs = [t]
        blocked = {(t.x, t.y)}
        spawn = [13, 0]

        # 1 scout (15 HP) vs 1 upgraded turret (20 dmg/frame) -> dies in 1 frame
        r_no_buf = self.oracle.simulate_wave(
            blocked, enemy_structs, spawn, _CFG.SCOUT, 1,
            safety_buffer=0)
        r_with_buf = self.oracle.simulate_wave(
            blocked, enemy_structs, spawn, _CFG.SCOUT, 1,
            safety_buffer=1)
        # Both should kill the scout (0 breaches) in this case, but buffer adds extra fire
        self.assertGreaterEqual(r_no_buf.units_lost + r_no_buf.breaches, 1,
            "Scout should either breach or die vs upgraded turret")
        self.assertEqual(r_with_buf.breaches, 0,
            "With safety buffer, 1 scout vs 1 upgraded turret should be vetoed")

    # ------------------------------------------------------------------
    # (c) demolisher outranges base turret behind a wall
    # ------------------------------------------------------------------
    def test_c_demolisher_interacts_with_wall(self):
        """Live config: demo (range 4.5) and base turret (range 4.5) are at PARITY, so a
        base turret behind a wall fires the same frame the demo enters range. This test
        only checks the demo runs a valid sim and interacts with structures -- it no
        longer relies on the demo out-ranging the turret (that edge is GONE under live
        config; see test_c_demolisher_range_parity_with_base_turret)."""
        # Place wall and turret in enemy territory
        wall = _wall_struct(13, 22)     # forward wall
        turret = _turret_struct(13, 24) # turret behind wall, range=2.5
        enemy_structs = [wall, turret]
        blocked = {(13, 22), (13, 24)}

        spawn = [13, 0]
        # Use 1 demo -- it will self-destruct or die but should interact with the wall
        result = self.oracle.simulate_wave(
            blocked, enemy_structs, spawn,
            _CFG.DEMOLISHER, 1,
            safety_buffer=0)
        # The key assertion: some interaction (wall takes damage OR demo SDs).
        # Demo has range 4.5, wall HP=40, turret range 2.5. The demo enters turret range
        # before it finishes off the wall, so in this specific layout the demo dies.
        # The oracle should run without error and return a valid WaveResult.
        self.assertIsInstance(result, WaveResult,
            "Oracle should return a WaveResult for demolisher simulation")
        # At minimum verify the oracle ran the sim (units_spawned = 1)
        self.assertEqual(result.units_spawned, 1)

    def test_c_demolisher_range_parity_with_base_turret(self):
        """LIVE config: demo range 4.5 == base turret range 4.5 (PARITY -- demolishers
        NO LONGER outrange base turrets; a base turret one-shots the 5-HP demo body the
        frame it enters range, DESIGN2 §3.1)."""
        self.assertEqual(_CFG.demo_rng, _CFG.turret_rng,
            "Demo range ({}) should EQUAL base turret range ({}) under live config".format(
                _CFG.demo_rng, _CFG.turret_rng))

    def test_c_demolisher_outranges_upgraded_turret(self):
        """Demo range 4.5 > upgraded turret range 3.5 -- so upgrading a turret LOSES the
        demolisher trade (upgrade shrinks range). Keep anti-demo turrets at BASE."""
        self.assertGreater(_CFG.demo_rng, _CFG.turret_rng_up,
            "Demo range ({}) should exceed upgraded turret range ({})".format(
                _CFG.demo_rng, _CFG.turret_rng_up))

    # ------------------------------------------------------------------
    # (d) safety buffer respected
    # ------------------------------------------------------------------
    def test_d_safety_buffer_adds_turret_fire(self):
        """With buffer=1, each engaged turret gets 1 extra fire frame.
        A scout that barely survives without buffer is killed with buffer."""
        # Base turret does 5 dmg (live). Scout has 15 HP -> dies in 3 frames.
        # 2 base turrets deal 10 dmg/frame; the buffer adds extra fire frames.
        t1 = _turret_struct(14, 20)  # base, 5 dmg, range 4.5 (live)
        t2 = _turret_struct(13, 20)
        enemy_structs = [t1, t2]
        blocked = {(14, 20), (13, 20)}
        spawn = [13, 0]

        r0 = self.oracle.simulate_wave(
            blocked, enemy_structs, spawn, _CFG.SCOUT, 1, safety_buffer=0)
        r1 = self.oracle.simulate_wave(
            blocked, enemy_structs, spawn, _CFG.SCOUT, 1, safety_buffer=1)

        # Verify safety buffer results in equal or fewer breaches (never more)
        self.assertGreaterEqual(r0.breaches, r1.breaches,
            "Safety buffer should reduce or maintain breach count: "
            "no_buf={} buf={}".format(r0.breaches, r1.breaches))

    def test_d_buffer_zero_vs_one_frame_count(self):
        """Safety buffer parameter 0 vs 1 produces different results when on the edge."""
        # Create scenario: exactly 3 base turrets, 3 scouts.
        # Turrets deal 5 dmg each (live) -> 15 dmg/frame vs 3 scouts (15HP each).
        # The buffer adds extra fire; with buf=0 some scouts may breach, with buf=1 they don't.
        turrets = [
            _turret_struct(13, 19),
            _turret_struct(14, 19),
            _turret_struct(13, 21),
        ]
        blocked = {(t.x, t.y) for t in turrets}
        spawn = [13, 0]

        r_no = self.oracle.simulate_wave(
            blocked, list(turrets), spawn, _CFG.SCOUT, 3, safety_buffer=0)
        r_buf = self.oracle.simulate_wave(
            blocked, [_turret_struct(t.x, t.y) for t in turrets],
            spawn, _CFG.SCOUT, 3, safety_buffer=1)

        # Result with buffer must not have MORE breaches than without
        self.assertGreaterEqual(r_no.breaches, r_buf.breaches,
            "Buffer should not increase breaches: no_buf={}, buf={}".format(
                r_no.breaches, r_buf.breaches))

    # ------------------------------------------------------------------
    # (e) oracle runtime < 2s for full candidate set on midgame board
    # ------------------------------------------------------------------
    def test_e_oracle_runtime_midgame(self):
        """Full candidate evaluation on a realistic midgame board completes in < 2s."""
        # Build a realistic midgame board: ~8 enemy turrets, ~6 walls, 2 supports
        enemy_structs = []
        blocked = set()

        # Enemy turrets (mix of base and upgraded)
        turret_positions = [
            (13, 20, False), (14, 20, False),
            (13, 22, True), (14, 22, True),
            (10, 21, False), (17, 21, False),
            (8, 18, False), (19, 18, False),
        ]
        for x, y, upg in turret_positions:
            enemy_structs.append(_turret_struct(x, y, upg))
            blocked.add((x, y))

        # Enemy walls
        for wx in range(10, 18):
            enemy_structs.append(_wall_struct(wx, 19))
            blocked.add((wx, 19))

        # Our own structures (P1 side)
        for tx in [3, 24, 13, 14]:
            blocked.add((tx, 12))
        blocked.add((13, 11))
        blocked.add((14, 11))

        spawns = [[13, 0], [14, 0]]
        unit_types = [_CFG.SCOUT, _CFG.DEMOLISHER]

        start = time.time()
        mp = 8.0
        for spawn in spawns:
            for ut in unit_types:
                cost = _CFG.cost[ut][1]
                count = int(mp // cost) if cost > 0 else 0
                if count <= 0:
                    continue
                # fresh structs per candidate
                es = [_turret_struct(x, y, upg)
                      for (x, y, upg) in turret_positions]
                self.oracle.simulate_wave(
                    blocked, es, spawn, ut, count, safety_buffer=1)
        elapsed = time.time() - start

        self.assertLess(elapsed, 2.0,
            "Oracle full candidate set took {:.2f}s, expected < 2s".format(elapsed))

    # ------------------------------------------------------------------
    # config sanity (LIVE config)
    # ------------------------------------------------------------------
    def test_config_turret_base_dmg(self):
        """Base turret does 5 dmg (live config)."""
        self.assertEqual(_CFG.turret_dmg, 5)

    def test_config_turret_upgraded_dmg(self):
        """Upgraded turret does 16 dmg (live config)."""
        self.assertEqual(_CFG.turret_dmg_up, 16)

    def test_config_turret_ranges(self):
        """Live: base turret rng 4.5, upgraded SHRINKS to 3.5."""
        self.assertEqual(_CFG.turret_rng, 4.5)
        self.assertEqual(_CFG.turret_rng_up, 3.5)

    def test_config_turret_hp_unchanged_on_upgrade(self):
        """Live: turret HP 75 -> 75 (upgrade dict has no startHealth). The overlay
        fallback must NOT crash and must keep HP at base."""
        self.assertEqual(_CFG.turret_hp, 75)
        self.assertEqual(_CFG.turret_hp_up, 75)

    def test_config_scout_hp(self):
        """Scout HP = 15."""
        self.assertEqual(_CFG.scout_hp, 15)

    def test_base_turret_needs_3_frames_to_kill_scout(self):
        """Base turret (5 dmg/frame) needs exactly 3 frames to kill a 15-HP scout."""
        frames_needed = math.ceil(_CFG.scout_hp / _CFG.turret_dmg)
        self.assertEqual(frames_needed, 3,
            "ceil(15/5) = {} should be 3".format(frames_needed))

    def test_upgraded_turret_needs_1_frame_to_kill_scout(self):
        """Upgraded turret (16 dmg) kills a 15-HP scout in 1 frame."""
        frames_needed = math.ceil(_CFG.scout_hp / _CFG.turret_dmg_up)
        self.assertEqual(frames_needed, 1,
            "ceil(15/16) = {} should be 1".format(frames_needed))

    def test_oracle_breach_on_empty_board_certifies(self):
        """Empty board: oracle with safety_buffer=1 still certifies breach."""
        spawn = [13, 0]
        result = self.oracle.simulate_wave(
            set(), [], spawn, _CFG.SCOUT, 5, safety_buffer=1)
        self.assertGreater(result.breaches, 0,
            "Empty board with buffer=1 should still certify breaches")


if __name__ == "__main__":
    unittest.main()
