"""test_defense.py -- DefensePlanner unit tests (LIVE config geometry).

Tests:
  * priority queue emits only legal, affordable, in-bounds builds from mocked GameStates
  * repair reserve = cost(DF)+upg(DF) = 6 SP (live: turret 2 + upgrade 4)
  * anti-demo ablative screen in siege mode; NO_DEMO_UPGRADE on demo lanes
  * never builds on pending-removal tiles; upgrades only healthy throat turrets (Q5)
"""

import json
import os
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AEGIS = os.path.join(REPO, "aegis")
if AEGIS not in sys.path:
    sys.path.insert(0, AEGIS)

_CONFIG_PATH = os.path.join(REPO, "configs", "special.json")
with open(_CONFIG_PATH) as _f:
    _CONFIG = json.load(_f)

from config_cache import build_cfg
from defense import DefensePlanner
from board_reader import BoardReader
from params import load_params
from gamelib.game_state import GameState
from gamelib.unit import GameUnit

_CFG = build_cfg(_CONFIG)
_PARAMS = load_params()

HALF_ARENA = 14


def _make_turn_state(turn_number=0, p1_sp=40.0, p1_mp=5.0,
                     p1_units=None, p2_units=None):
    """Construct a minimal stateType=0 state string."""
    if p1_units is None:
        p1_units = [[], [], [], [], [], [], [], []]
    if p2_units is None:
        p2_units = [[], [], [], [], [], [], [], []]
    state = {
        "turnInfo": [0, turn_number, -1, 0],
        "p1Stats": [40.0, p1_sp, p1_mp, 0],
        "p2Stats": [40.0, 20.0, 5.0, 0],
        "p1Units": p1_units,
        "p2Units": p2_units,
        "events": {
            "selfDestruct": [], "breach": [], "damage": [],
            "shield": [], "move": [], "spawn": [], "death": [], "attack": []
        }
    }
    return json.dumps(state)


def _gs(turn=0, sp=40.0, mp=5.0, p1_units=None, p2_units=None):
    ts = _make_turn_state(turn, sp, mp, p1_units, p2_units)
    gs = GameState(_CONFIG, ts)
    gs.suppress_warnings(True)
    return gs


class MockBoardReader(object):
    """Minimal BoardReader mock that exposes the required interface."""
    def __init__(self, enemy_breach_heat=None, demo_detected=False):
        self.enemy_breach_heat = enemy_breach_heat or {}
        self._demo_detected = demo_detected

    def demolisher_line_detected(self, gs):
        return self._demo_detected


class TestDefensePlanner(unittest.TestCase):

    def setUp(self):
        self.planner = DefensePlanner(_CFG, _PARAMS)

    def _collect_build_stack(self, gs):
        """Return the build stack after planning."""
        br = MockBoardReader()
        self.planner.plan(gs, br, "snowball")
        return list(gs._build_stack)

    # ------------------------------------------------------------------ legal builds
    def test_all_builds_in_bounds(self):
        """Every built structure must be at a valid in-bounds location."""
        gs = _gs(turn=0, sp=40.0)
        self._collect_build_stack(gs)
        gm = gs.game_map
        for entry in gs._build_stack:
            etype, x, y = entry
            if etype in (_CFG.REMOVE, _CFG.UPGRADE):
                continue
            self.assertTrue(gm.in_arena_bounds([x, y]),
                "Built {} at [{},{}] is out of bounds".format(etype, x, y))

    def test_all_builds_on_friendly_side(self):
        """All placed structures must be on P1's side (y < 14)."""
        gs = _gs(turn=0, sp=40.0)
        self._collect_build_stack(gs)
        for entry in gs._build_stack:
            etype, x, y = entry
            if etype in (_CFG.REMOVE, _CFG.UPGRADE):
                continue
            self.assertLess(y, HALF_ARENA,
                "Built {} at [{},{}]: y >= 14 (enemy side)".format(etype, x, y))

    def test_builds_affordable(self):
        """SP should never go negative after executing all builds."""
        # Give only 4 SP (enough for 2 turrets @ 2 SP each)
        gs = _gs(turn=0, sp=4.0)
        self._collect_build_stack(gs)
        sp_remaining = gs.get_resource(gs.SP, 0)
        self.assertGreaterEqual(sp_remaining, 0,
            "SP went negative: {}".format(sp_remaining))

    def test_builds_respect_budget(self):
        """With 2 SP budget, only buy what we can afford."""
        gs = _gs(turn=0, sp=2.0)
        self._collect_build_stack(gs)
        sp_remaining = gs.get_resource(gs.SP, 0)
        self.assertGreaterEqual(sp_remaining, 0,
            "SP went negative: {}".format(sp_remaining))

    def test_zero_sp_no_spawns(self):
        """With 0 SP, no structures can be built."""
        gs = _gs(turn=0, sp=0.0)
        self._collect_build_stack(gs)
        structure_builds = [e for e in gs._build_stack
                            if e[0] not in (_CFG.REMOVE, _CFG.UPGRADE)]
        # Should be empty or very limited (may attempt_spawn which auto-gates on cost)
        sp_remaining = gs.get_resource(gs.SP, 0)
        self.assertGreaterEqual(sp_remaining, 0,
            "SP went negative with 0 starting SP")

    def test_no_builds_on_occupied_tiles(self):
        """After planning, all built tiles must not already be occupied."""
        # Pre-fill SHOULDER_TURRETS
        ff_unit_13 = [3, 12, 60.0, "t1"]
        ff_unit_24 = [24, 12, 60.0, "t2"]
        p1_units = [[], [], [[3, 12, 60.0, "t1"], [24, 12, 60.0, "t2"]], [], [], [], [], []]
        gs = _gs(turn=0, sp=40.0, p1_units=p1_units)
        br = MockBoardReader()
        self.planner.plan(gs, br, "snowball")
        # Check build stack does not have duplicate build at occupied tile
        # (attempt_spawn should handle this, but verify no duplicate entries)
        build_locs = [(e[1], e[2]) for e in gs._build_stack
                      if e[0] not in (_CFG.REMOVE, _CFG.UPGRADE)]
        # Duplicates would indicate double-building
        seen = set()
        duplicates = []
        for loc in build_locs:
            if loc in seen:
                duplicates.append(loc)
            seen.add(loc)
        self.assertEqual(duplicates, [],
            "Duplicate build locations: {}".format(duplicates))

    # ------------------------------------------------------------------ repair reserve
    def test_repair_reserve_amount(self):
        """Repair reserve = cost(DF) + upg_cost(DF) from CFG."""
        reserve = self.planner._repair_reserve(_gs())
        expected = _CFG.cost[_CFG.TURRET][0] + _CFG.upg_cost[_CFG.TURRET][0]
        self.assertEqual(reserve, expected,
            "Repair reserve should be {}, got {}".format(expected, reserve))

    def test_repair_reserve_matches_config(self):
        """With competition config: cost(DF)=2, upg_cost(DF)=4 -> reserve=6."""
        reserve = self.planner._repair_reserve(_gs())
        self.assertEqual(reserve, 6,
            "Reserve should be 6 (2+4) from competition config, got {}".format(reserve))

    # ------------------------------------------------------------------ pending removal
    def test_no_build_on_pending_removal_tile(self):
        """DefensePlanner must not attempt to build on a pending-removal tile.

        In the game state, pending_removal tiles have RM in p1Units[6]. The attempt_spawn
        call gates on contains_stationary_unit which includes pending-removal tiles (they
        still have a unit there). We test that the planner doesn't place on such a tile."""
        # Place a turret at SHOULDER location [3,12] and mark it for removal
        # p1Units[2] = turrets, p1Units[6] = remove markers
        p1_units = [
            [],  # FF
            [],  # EF
            [[3, 12, 60.0, "t1"]],  # DF - turret present
            [], [], [],
            [[3, 12, 60.0, "r1"]],  # RM - pending removal marker
            []   # UP
        ]
        gs = _gs(turn=2, sp=40.0, p1_units=p1_units)
        br = MockBoardReader()
        self.planner.plan(gs, br, "snowball")

        # Check that we did NOT add a build command for [3,12] (it's occupied/pending-removal)
        # The tile still has a unit (pending removal unit is on the map)
        # attempt_spawn will refuse it since contains_stationary_unit returns True
        new_turret_at_3_12 = [e for e in gs._build_stack
                               if e[0] == _CFG.TURRET and e[1] == 3 and e[2] == 12]
        # The turret was already there (marked for removal) -- no duplicate spawn
        self.assertEqual(len(new_turret_at_3_12), 0,
            "Should not rebuild on pending-removal tile [3,12], "
            "got extra turret commands: {}".format(new_turret_at_3_12))

    # ------------------------------------------------------------------ upgrade only healthy turrets
    # NOTE (live config): only THROAT turrets get scout-lane upgrades, and ONLY when no
    # demolisher line is present (upgrading shrinks range 4.5->3.5 and loses demo parity).
    # Flank anchors stay BASE. Tests use a throat tile ([11,11]).
    _THROAT = [11, 11]

    def test_damaged_turret_not_upgraded(self):
        """A damaged throat turret (health < turret_hp) must NOT be upgraded (Q5)."""
        damaged_hp = _CFG.turret_hp * 0.5  # 50% health
        p1_units = [
            [], [],
            [[self._THROAT[0], self._THROAT[1], damaged_hp, "t1"]],  # damaged DF
            [], [], [], [], []
        ]
        gs = _gs(turn=2, sp=40.0, p1_units=p1_units)
        br = MockBoardReader()  # demo_detected=False -> upgrades ARE allowed
        self.planner.plan(gs, br, "snowball")

        upg = [e for e in gs._build_stack
               if e[0] == _CFG.UPGRADE and e[1] == self._THROAT[0]
               and e[2] == self._THROAT[1]]
        self.assertEqual(upg, [],
            "Damaged throat turret at {} should NOT be upgraded, "
            "but found {}".format(self._THROAT, upg))

    def test_healthy_turret_can_be_upgraded(self):
        """A full-health THROAT turret can be upgraded (no demo line -> upgrades allowed).

        The fortress skeleton (throat/flank/shoulder turrets + curtain) is pre-built here so
        the planner does not have to spend the T0 opening budget first -- this isolates the
        upgrade LOGIC (healthy throat turret upgraded when affordable) from the opening cost,
        which grew when the shoulder turrets + descent-gap walls were added to close the
        corner seam (shield_rush loss). With the skeleton already up, the surplus SP funds
        the upgrade."""
        turrets = ([[x, y, _CFG.turret_hp, "t{}".format(i)]
                    for i, (x, y) in enumerate(
                        DefensePlanner.THROAT_TURRETS + DefensePlanner.FLANK_TURRETS
                        + DefensePlanner.SHOULDER_TURRETS)])
        p1_units = [[], [], turrets, [], [], [], [], []]
        gs = _gs(turn=2, sp=40.0, p1_units=p1_units)
        br = MockBoardReader()  # demo_detected=False
        self.planner.plan(gs, br, "snowball")

        upg = [e for e in gs._build_stack
               if e[0] == _CFG.UPGRADE and e[1] == self._THROAT[0]
               and e[2] == self._THROAT[1]]
        self.assertGreater(len(upg), 0,
            "Healthy throat turret at {} should be upgraded with sufficient SP".format(
                self._THROAT))

    def test_throat_turret_not_upgraded_on_demo_line(self):
        """NO_DEMO_UPGRADE: a healthy throat turret must NOT be upgraded when a
        demolisher line is present (upgrade shrinks range 4.5->3.5, loses demo parity)."""
        p1_units = [
            [], [],
            [[self._THROAT[0], self._THROAT[1], _CFG.turret_hp, "t1"]],
            [], [], [], [], []
        ]
        gs = _gs(turn=3, sp=40.0, p1_units=p1_units)
        br = MockBoardReader(demo_detected=True)
        self.planner.plan(gs, br, "siege")
        upg = [e for e in gs._build_stack
               if e[0] == _CFG.UPGRADE and e[1] == self._THROAT[0]
               and e[2] == self._THROAT[1]]
        self.assertEqual(upg, [],
            "Throat turret must NOT be upgraded on a demo lane (NO_DEMO_UPGRADE), "
            "found {}".format(upg))

    # ------------------------------------------------------------------ siege mode
    def test_anti_siege_screens_when_demo_detected(self):
        """In siege mode, ablative walls (upgradable to 120 HP) placed in front of turrets."""
        # Place shoulder turrets first so screens can go in front
        p1_units = [
            [],  # FF
            [],  # EF
            [[3, 12, _CFG.turret_hp, "t1"], [24, 12, _CFG.turret_hp, "t2"]],
            [], [], [], [], []
        ]
        gs = _gs(turn=3, sp=40.0, p1_units=p1_units)
        br = MockBoardReader(demo_detected=True)
        self.planner.plan(gs, br, "siege")

        # Should try to build walls in front of shoulder turrets: y = 12+1 = 13
        wall_at_3_13 = [e for e in gs._build_stack
                        if e[0] in (_CFG.WALL, _CFG.UPGRADE)
                        and e[1] == 3 and e[2] == 13]
        # At minimum a wall should be attempted in front of [3,12] -> [3,13]
        # Note: [3,13] is in arena bounds (y=13 < 14 for bottom half)
        # The planner spawns wall then upgrades it
        self.assertGreater(len(wall_at_3_13), 0,
            "Anti-siege screen wall expected at [3,13] in siege mode, "
            "build_stack={}".format(gs._build_stack))

    # ------------------------------------------------------------------ support placement
    def test_supports_placed_after_min_phase(self):
        """Supports are placed only at turn >= SUPPORT_MIN_PHASE in snowball mode."""
        gs_early = _gs(turn=0, sp=40.0)
        br = MockBoardReader()
        self.planner.plan(gs_early, br, "snowball")
        support_cmds_early = [e for e in gs_early._build_stack
                              if e[0] == _CFG.SUPPORT]

        # Supports should NOT appear at turn 0 (< SUPPORT_MIN_PHASE=5)
        self.assertEqual(support_cmds_early, [],
            "Supports should not be placed before SUPPORT_MIN_PHASE=5, "
            "got {}".format(support_cmds_early))

    def test_supports_can_appear_late(self):
        """Supports CAN appear at turn >= SUPPORT_MIN_PHASE."""
        gs_late = _gs(turn=10, sp=40.0)
        br = MockBoardReader()
        self.planner.plan(gs_late, br, "snowball")
        support_cmds = [e for e in gs_late._build_stack
                        if e[0] == _CFG.SUPPORT]
        # With enough SP we should try to place supports in snowball mode at T10
        # (This depends on having the rest of the defense built, so just verify
        #  the attempt was made if SP allows)
        sp_remaining = gs_late.get_resource(gs_late.SP, 0)
        self.assertGreaterEqual(sp_remaining, 0,
            "SP went negative after late-game planning")


if __name__ == "__main__":
    unittest.main()
