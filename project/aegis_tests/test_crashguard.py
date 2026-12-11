"""test_crashguard.py -- crash-guard self-heal + DEGRADED mode + fallback attack gate.

Requirements pinned here (from the ranked-loss fix brief):
  (1) the crash-guard must LOG a full traceback to stderr AND set a self-heal flag; after
      DEGRADE_AFTER consecutive guarded turns it must switch to DEGRADED mode -- the FULL
      defense priority queue + a certified sim-free attack -- never the do-almost-nothing
      fallback for a whole game;
  (2) fallback's attack gate must NOT require being ahead on HP -- it dumps MP into the best
      genuinely-open corridor on a ~BANK_TURNS cadence regardless of HP.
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
from params import load_params
from gamelib.game_state import GameState
import fallback
import algo_strategy

_CFG = build_cfg(_CONFIG)
_PARAMS = load_params()


def _empty_deploy_state(turn=0, my_hp=30.0, en_hp=30.0, sp=40.0, mp=20.0,
                        p1_units=None, p2_units=None):
    if p1_units is None:
        p1_units = [[], [], [], [], [], [], [], []]
    if p2_units is None:
        p2_units = [[], [], [], [], [], [], [], []]
    state = {
        "turnInfo": [0, turn, -1, 0],
        "p1Stats": [my_hp, sp, mp, 0],
        "p2Stats": [en_hp, 20.0, 5.0, 0],
        "p1Units": p1_units,
        "p2Units": p2_units,
        "events": {"selfDestruct": [], "breach": [], "damage": [],
                   "shield": [], "move": [], "spawn": [], "death": [], "attack": []},
    }
    return json.dumps(state)


def _gs(**kw):
    gs = GameState(_CONFIG, _empty_deploy_state(**kw))
    gs.suppress_warnings(True)
    return gs


class _CountingGameState(object):
    """Wrap a GameState to count how many attempt_spawn(SCOUT,...) calls happen."""
    def __init__(self, gs, scout_sh):
        self._gs = gs
        self._scout = scout_sh
        self.scout_spawns = 0

    def __getattr__(self, name):
        return getattr(self._gs, name)

    def attempt_spawn(self, unit_type, locations, num=1):
        if unit_type == self._scout:
            self.scout_spawns += num if isinstance(num, int) else 1
        return self._gs.attempt_spawn(unit_type, locations, num)


class TestFallbackAttackGate(unittest.TestCase):
    """(2) fallback attacks regardless of HP lead, on cadence, into an open corridor."""

    def test_attacks_when_behind_on_hp(self):
        """On an OPEN board (no walls) while BEHIND on HP, fallback must still launch scouts.
        The old gate (enemy_health < my_health) blocked this -> zero waves all game."""
        gs = _gs(turn=6, my_hp=9.0, en_hp=30.0, sp=40.0, mp=20.0)  # we are far behind
        wrapped = _CountingGameState(gs, _CFG.SCOUT)
        # open board: [13,0] paths straight to TOP_RIGHT edge -> a real corridor exists.
        fallback.certified_attack(wrapped, _CFG, _PARAMS, "left", board_reader=None)
        self.assertGreater(wrapped.scout_spawns, 0,
            "fallback must attack even when behind on HP (old HP-lead gate is removed)")

    def test_respects_bank_cadence(self):
        """With a board_reader carrying a recent launch, fallback banks (no double-fire)."""
        class BR(object):
            hold_open_tiles = set()
            _fb_last_launch_turn = 6
        gs = _gs(turn=7, my_hp=30.0, en_hp=30.0, sp=40.0, mp=20.0)
        wrapped = _CountingGameState(gs, _CFG.SCOUT)
        fallback.certified_attack(wrapped, _CFG, _PARAMS, "left", board_reader=BR())
        self.assertEqual(wrapped.scout_spawns, 0,
            "fallback must bank within BANK_TURNS of the last launch")

    def test_certified_attack_never_raises(self):
        """The certified attack must be exception-proof (it runs in the finally-guarded path)."""
        gs = _gs(turn=3, mp=20.0)
        try:
            fallback.certified_attack(gs, _CFG, _PARAMS, "left", board_reader=None)
            fallback.heuristic_turn(gs, _CFG, _PARAMS, "left", board_reader=None)
        except Exception as e:
            self.fail("certified_attack/heuristic_turn raised: {}".format(e))


class TestCrashGuardSelfHeal(unittest.TestCase):
    """(1) traceback logging + consecutive-trip counter + DEGRADED switch."""

    def _make_algo(self):
        algo = algo_strategy.AlgoStrategy()
        algo.on_game_start(_CONFIG)  # builds real planners
        self.assertTrue(algo._ready, "setup must succeed")
        return algo

    def test_degrades_after_two_consecutive_trips(self):
        """Force _run_turn to raise; after DEGRADE_AFTER trips the algo must be DEGRADED."""
        algo = self._make_algo()

        def boom(_game_state):
            raise RuntimeError("synthetic strategy crash")
        algo._run_turn = boom

        self.assertFalse(algo._degraded)
        algo.on_turn(_empty_deploy_state(turn=1))
        self.assertEqual(algo._guard_trips, 1)
        self.assertFalse(algo._degraded, "one trip should NOT degrade yet")
        algo.on_turn(_empty_deploy_state(turn=2))
        self.assertTrue(algo._degraded,
            "two consecutive trips must switch to DEGRADED mode")

    def test_clean_turn_resets_trip_counter(self):
        """A clean turn between trips resets the counter (transient errors don't degrade)."""
        algo = self._make_algo()
        state = {"n": 0}

        def flaky(_game_state):
            state["n"] += 1
            if state["n"] == 1:
                raise RuntimeError("one-off crash")
            # subsequent turns run clean
        algo._run_turn = flaky

        algo.on_turn(_empty_deploy_state(turn=1))  # trip 1
        self.assertEqual(algo._guard_trips, 1)
        algo.on_turn(_empty_deploy_state(turn=2))  # clean -> reset
        self.assertEqual(algo._guard_trips, 0)
        self.assertFalse(algo._degraded)

    def test_degraded_turn_runs_defense_and_attack_not_empty(self):
        """DEGRADED mode must run the FULL defense PQ (real fortress build) -- on a fresh
        board it emits a non-empty build stack (the anti-no-op invariant), NOT the empty
        do-nothing path."""
        algo = self._make_algo()
        gs = _gs(turn=0, sp=40.0, mp=5.0)
        algo._degraded_turn(gs)
        build = gs.get_command_string(0) if hasattr(gs, "get_command_string") else None
        # the build stack should be non-empty (fortress goes up in degraded mode).
        stack = gs._build_stack if hasattr(gs, "_build_stack") else None
        self.assertTrue(stack, "degraded mode must emit a non-empty build stack on T0")

    def test_traceback_is_logged(self):
        """The guard must write a real traceback to stderr (the server hides it otherwise)."""
        import io
        import contextlib
        algo = self._make_algo()

        def boom(_game_state):
            raise ValueError("trace me")
        algo._run_turn = boom
        buf = io.StringIO()
        # gamelib.debug_write goes to stderr; capture it.
        with contextlib.redirect_stderr(buf):
            algo.on_turn(_empty_deploy_state(turn=1))
        out = buf.getvalue()
        self.assertIn("Traceback", out, "guard must log a full traceback")
        self.assertIn("trace me", out, "traceback must include the exception message")


if __name__ == "__main__":
    unittest.main()
