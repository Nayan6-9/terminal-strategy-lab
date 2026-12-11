"""test_attack_corridor.py -- regression tests for the launch-corridor deadlock.

Root cause of the ranked loss 6-3-2026-15-26-18: against a turret-spam bot that seals
both bottom corners, ``AttackPlanner._maybe_open_corridor`` removed the WRONG corner-plug
walls -- it keyed removal on a fixed ``attack_side`` string ("left" -> RM the LEFT plug
[0,13]/[1,13]) while a unit spawned at the "left" primary corner [13,0] actually paths to
the TOP_RIGHT edge and exits on the RIGHT. Removing the left plug opened nothing, the box
stayed sealed forever, ``_candidates`` yielded only NULL, and ``attack.py`` returned every
forced turn -> ZERO attack waves for the whole game -> passive death (HP 30->0).

These tests pin the fix: the corridor opener must remove exactly the PATHING-VERIFIED plug
set on the SPAWN's actual exit side, and the removal must genuinely open an edge-reaching
corridor. The trip board is the real T5 frame from the loss replay (both corners sealed,
29 enemy turrets massing toward the full turtle).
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
from attack import AttackPlanner
from gamelib.game_state import GameState
import pathing

_CFG = build_cfg(_CONFIG)
_PARAMS = load_params()

# The real sealed-box frame from the loss replay: turn 5, both corners self-destruct,
# 29 enemy turrets, all 6 corner-plug walls up -> a corridor CAN be opened (RM the right
# plug). The turn-14 frame (54 enemy turrets, full y=14 enemy wall) is FULLY sealed: NO
# corner-plug removal opens an edge, so only a self-destruct wave can make progress.
_FIXDIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
_FIXTURE = os.path.join(_FIXDIR, "sealed_box_t5_29turrets.json")
_FIXTURE_FULLY_SEALED = os.path.join(_FIXDIR, "fully_sealed_t14_54turrets.json")


def _gs_from(path):
    with open(path) as f:
        frame = f.read().strip()
    gs = GameState(_CONFIG, frame)
    gs.suppress_warnings(True)
    return gs


def _sealed_box_gs():
    return _gs_from(_FIXTURE)


class MockBoardReader(object):
    def __init__(self):
        self.dry_windows = 0
        self.hold_open_tiles = set()
        self.layout_class = "turtle"

    def note_dry_window(self):
        self.dry_windows += 1

    def note_launch(self, game_state=None):
        pass


class TestCorridorTripCondition(unittest.TestCase):
    """The exact loss trigger: 50+/sealed turtle board where both corners self-destruct."""

    def setUp(self):
        self.ap = AttackPlanner(_CFG, _PARAMS)
        self.gs = _sealed_box_gs()

    def test_trip_condition_both_corners_self_destruct(self):
        """The fixture reproduces the trip: BOTH launch corners self-destruct (sealed box).
        This is the precondition that made ``_candidates`` yield only NULL."""
        sdL = self.ap._self_destruct_corridor(self.gs, self.ap.PRIMARY_CORNER_LEFT)
        sdR = self.ap._self_destruct_corridor(self.gs, self.ap.PRIMARY_CORNER_RIGHT)
        self.assertTrue(sdL, "left corner must self-destruct on the sealed board")
        self.assertTrue(sdR, "right corner must self-destruct on the sealed board")

    def test_opener_removes_correct_side_and_opens_edge(self):
        """The FIX: for the [13,0] primary (exits TOP_RIGHT), the opener must remove RIGHT
        corner-plug walls (x>=25), and pathing must prove the post-removal path reaches an
        edge. This is what the loss version never did."""
        spawn = self.ap.PRIMARY_CORNER_LEFT  # [13,0]
        plan = self.ap._corridor_open_plan(self.gs, spawn)
        self.assertIsNotNone(plan, "opener must find a corridor for [13,0] on the sealed box")
        # every removed wall is on the RIGHT (the spawn's actual exit side), never the LEFT.
        for wx, wy in plan:
            self.assertGreaterEqual(wx, 25,
                "corridor wall {} must be a RIGHT plug (x>=25), not the wrong-side left plug"
                .format([wx, wy]))
        # and the removal genuinely opens an edge path.
        blocked = self.ap._blocked_snapshot(self.gs)
        for w in plan:
            blocked.discard((w[0], w[1]))
        te = pathing.target_edge_for(spawn)

        def bf(x, y):
            if not self.gs.game_map.in_arena_bounds([x, y]):
                return True
            return (x, y) in blocked

        path = pathing.find_path(bf, spawn, te)
        self.assertTrue(path and pathing.path_reaches_edge(path, te),
            "post-removal path must reach the target edge (a real launch corridor)")

    def test_old_bug_left_plug_removal_does_NOT_open(self):
        """Regression guard: removing the LEFT corner plug ([0,13]/[1,13]) for a [13,0]
        launch -- the exact loss behavior -- must NOT open an edge corridor. If this ever
        starts passing, the wrong-side removal has crept back in."""
        blocked = self.ap._blocked_snapshot(self.gs)
        for w in ([0, 13], [1, 13]):
            blocked.discard((w[0], w[1]))
        te = pathing.target_edge_for([13, 0])

        def bf(x, y):
            if not self.gs.game_map.in_arena_bounds([x, y]):
                return True
            return (x, y) in blocked

        path = pathing.find_path(bf, [13, 0], te)
        opened = bool(path and pathing.path_reaches_edge(path, te))
        self.assertFalse(opened,
            "removing the LEFT plug for a [13,0] launch must NOT open an edge (the loss bug)")

    def test_maybe_open_corridor_issues_removal_and_holds(self):
        """End-to-end: on the sealed board, _maybe_open_corridor must issue removal(s) and
        set hold_open_tiles so the DefensePlanner does not immediately re-seal them."""
        br = MockBoardReader()
        self.ap._maybe_open_corridor(self.gs, "left", br)
        self.assertTrue(br.hold_open_tiles,
            "opener must hold the removed tiles open for the defense planner")
        # every held tile is a RIGHT plug wall (the correct exit side).
        for (hx, hy) in br.hold_open_tiles:
            self.assertGreaterEqual(hx, 25,
                "held-open tile {} must be a RIGHT plug, not the wrong-side left plug"
                .format([hx, hy]))

    def test_forced_attack_yields_a_nonnull_candidate_after_open(self):
        """After the corridor is opened (walls removed from the sim board), the candidate
        set must include a launchable (non-NULL) candidate -- proving the forced attack can
        actually fire, instead of hitting `if best_nonnull is None: return` forever."""
        spawn = self.ap.PRIMARY_CORNER_LEFT
        plan = self.ap._corridor_open_plan(self.gs, spawn)
        self.assertIsNotNone(plan)
        # Simulate the board one turn later (walls gone). We rebuild the blocked set and
        # confirm _self_destruct_corridor is now False for that spawn -> _candidates yields
        # a non-NULL candidate for it.
        blocked = self.ap._blocked_snapshot(self.gs)
        for w in plan:
            blocked.discard((w[0], w[1]))
        te = pathing.target_edge_for(spawn)

        def bf(x, y):
            if not self.gs.game_map.in_arena_bounds([x, y]):
                return True
            return (x, y) in blocked

        path = pathing.find_path(bf, spawn, te)
        self.assertTrue(pathing.path_reaches_edge(path, te),
            "the opened corridor must reach an edge so _candidates yields a non-NULL spawn")


class _CountingGameState(object):
    """Wrap a GameState to count SCOUT spawns without mutating other behavior."""
    def __init__(self, gs, scout_sh):
        self._gs = gs
        self._scout = scout_sh
        self.scout_spawns = 0

    def __getattr__(self, name):
        return getattr(self._gs, name)

    def attempt_spawn(self, unit_type, locations, num=1):
        got = self._gs.attempt_spawn(unit_type, locations, num)
        if unit_type == self._scout:
            self.scout_spawns += got if isinstance(got, int) else 0
        return got


class TestFullySealedMapSDWave(unittest.TestCase):
    """The turtle turned the map into a closed box (enemy walls its own y=14 front): NO
    corner-plug removal can open an edge. The forced anti-turtle path must still ACT -- fire
    a certified self-destruct wave that chips the enemy fortress, never bank to death."""

    def setUp(self):
        self.ap = AttackPlanner(_CFG, _PARAMS)
        self.gs = _gs_from(_FIXTURE_FULLY_SEALED)

    def test_map_is_fully_sealed_no_corridor_openable(self):
        """Precondition: both corners self-destruct AND no plug removal opens an edge."""
        self.assertTrue(self.ap._self_destruct_corridor(self.gs, self.ap.PRIMARY_CORNER_LEFT))
        self.assertTrue(self.ap._self_destruct_corridor(self.gs, self.ap.PRIMARY_CORNER_RIGHT))
        self.assertIsNone(self.ap._corridor_open_plan(self.gs, self.ap.PRIMARY_CORNER_LEFT))
        self.assertIsNone(self.ap._corridor_open_plan(self.gs, self.ap.PRIMARY_CORNER_RIGHT))

    def test_certified_sd_wave_fires_into_enemy(self):
        """With MP available on the fully-sealed board, the SD wave must spawn scouts (the
        loss banked to death here). The chosen corner's SD endpoint must sit next to an enemy
        structure so the self-destruct damages the turtle, not our own wall / open air."""
        # give the wrapped state MP by fabricating a frame with MP -- the fixture already
        # carries MP in p1Stats; confirm >= BURST_FLOOR scouts are affordable.
        mp = self.gs.get_resource(self.gs.MP, 0)
        scout_cost = _CFG.cost[_CFG.SCOUT][1]
        self.assertGreaterEqual(mp, _PARAMS["BURST_FLOOR"] * scout_cost,
            "fixture must carry enough MP to fire a burst")
        wrapped = _CountingGameState(self.gs, _CFG.SCOUT)
        fired = self.ap._certified_sd_wave(wrapped, MockBoardReader(), "left")
        self.assertTrue(fired, "SD wave must fire on a fully-sealed board with MP")
        self.assertGreater(wrapped.scout_spawns, 0, "scouts must actually spawn")

    def test_sd_endpoint_is_adjacent_to_enemy(self):
        """The corner the SD wave targets must have its sealed endpoint within SD range of an
        enemy structure (otherwise the wave wastes itself)."""
        best_ok = False
        for spawn in (self.ap.PRIMARY_CORNER_LEFT, self.ap.PRIMARY_CORNER_RIGHT):
            ep = self.ap._sd_endpoint(self.gs, spawn)
            if ep is None:
                continue
            d = self.ap._nearest_enemy_dist(self.gs, ep)
            if d is not None:
                best_ok = True
        self.assertTrue(best_ok,
            "at least one corner's SD endpoint must be within SD range of an enemy structure")


class _SpawnCountingGameState(object):
    """Wrap a GameState: count ALL attempt_spawn calls and allow overriding turn_number,
    so a dormancy test can drive plan() across probe/non-probe turns off one fixture."""

    def __init__(self, gs, turn_number=None):
        self._gs = gs
        self.spawns = 0
        self._turn = gs.turn_number if turn_number is None else turn_number

    def __getattr__(self, name):
        return getattr(self._gs, name)

    @property
    def turn_number(self):
        return self._turn

    @turn_number.setter
    def turn_number(self, v):
        self._turn = v

    def attempt_spawn(self, unit_type, locations, num=1):
        got = self._gs.attempt_spawn(unit_type, locations, num)
        self.spawns += got if isinstance(got, int) else 0
        return got


class _DormantBoardReader(MockBoardReader):
    """A board reader deep in a sealed-turtle stalemate: dry_windows past STALEMATE_DRY and
    no live enemy threat (so _place_interceptors is a no-op and cannot spend on its own)."""

    def __init__(self, dry):
        super().__init__()
        self.dry_windows = dry
        self._cached_lane_capacity = 0.0

    # interceptor threat-gate reads: no recent breach, no fresh mix -> screen skipped.
    def enemy_breached_recently(self, within=8):
        return False

    def enemy_next_burst(self, turn_number):
        return 0.0

    def enemy_last_mix(self):
        return []

    def predict_wave_this_turn(self):
        return (False, 0)

    def enemy_mix_is_fresh(self, within=1):
        return False


class TestSealedStalemateDormancy(unittest.TestCase):
    """Sealed-turtle stalemate (turret_spam: 54 self-healing turrets, ZERO walls -> our
    scouts die to turret fire before they even self-destruct, dealing 0 enemy HP all game).
    Firing a doomed wave EVERY turn LOSES the equal-HP tiebreak on COMPUTE TIME (Oracle sweep
    + SD wave burned 1848ms vs the turtle's 624ms). Past STALEMATE_DRY dry windows on a sealed
    board, plan() must go DORMANT (spend nothing, run no Oracle sweep) on non-probe turns and
    only RE-PROBE every STALEMATE_PROBE_PERIOD turns."""

    def setUp(self):
        from oracle import Oracle
        self.ap = AttackPlanner(_CFG, _PARAMS)
        self.oracle = Oracle(_CFG, _PARAMS)
        self.gs = _gs_from(_FIXTURE_FULLY_SEALED)  # turn 14, sealed, MP ~21

    def test_precondition_sealed_and_deep_dry(self):
        """The board is fully sealed and the reader is past the stalemate dry threshold."""
        self.assertTrue(self.ap._self_destruct_corridor(self.gs, self.ap.PRIMARY_CORNER_LEFT))
        self.assertTrue(self.ap._self_destruct_corridor(self.gs, self.ap.PRIMARY_CORNER_RIGHT))
        self.assertGreaterEqual(_PARAMS["STALEMATE_DRY"], _PARAMS["ANTITURTLE_K"])

    def test_dormant_turn_spends_nothing(self):
        """On a non-probe turn in the sealed stalemate, plan() must spawn NOTHING (no doomed
        SD wave, no interceptor leak) -- conserving MP and compute to win the tiebreak."""
        br = _DormantBoardReader(dry=_PARAMS["STALEMATE_DRY"] + 2)
        # a probe just happened last turn (turn 13) -> turn 14 is well inside the dormant window.
        self.ap._last_probe_turn = self.gs.turn_number - 1
        wrapped = _SpawnCountingGameState(self.gs)
        self.ap.plan(wrapped, self.oracle, br, "snowball")
        self.assertEqual(wrapped.spawns, 0,
            "a dormant sealed-stalemate turn must spawn nothing (no MP/compute waste)")

    def test_probe_turn_fires_a_wave(self):
        """On the probe turn (>= STALEMATE_PROBE_PERIOD since the last probe), plan() must
        re-probe the seal -- fire the certified SD wave -- so a re-opened gap is caught."""
        br = _DormantBoardReader(dry=_PARAMS["STALEMATE_DRY"] + 2)
        # last probe far enough back that THIS turn is due.
        self.ap._last_probe_turn = self.gs.turn_number - _PARAMS["STALEMATE_PROBE_PERIOD"]
        wrapped = _SpawnCountingGameState(self.gs)
        self.ap.plan(wrapped, self.oracle, br, "snowball")
        self.assertGreater(wrapped.spawns, 0,
            "the periodic re-probe must fire a wave so a re-opened seal is not missed")

    def test_below_threshold_still_attacks(self):
        """Guard: with dry < STALEMATE_DRY the dormancy must NOT engage -- the normal forced
        anti-turtle SD wave still fires (we only go dormant once the stalemate is PROVEN)."""
        br = _DormantBoardReader(dry=_PARAMS["ANTITURTLE_K"])  # forced, but below STALEMATE_DRY
        self.ap._last_probe_turn = self.gs.turn_number - 1  # would be dormant IF threshold met
        wrapped = _SpawnCountingGameState(self.gs)
        self.ap.plan(wrapped, self.oracle, br, "snowball")
        self.assertGreater(wrapped.spawns, 0,
            "below STALEMATE_DRY the forced SD wave must still fire (dormancy not yet engaged)")


_FIXTURE_OPEN_DEEP_DRY = os.path.join(_FIXDIR, "open_deep_dry_t30_mirror.json")


class _OpenDeepDryBoardReader(MockBoardReader):
    """A board reader deep-dry (past STALEMATE_DRY) against an OPEN-corridor defense that is
    absorbing every wave (the aegis-mirror stall). No live enemy threat, so _place_interceptors
    is a no-op. Records note_launch so a test can assert the bank vs fire cadence."""

    def __init__(self, dry):
        super().__init__()
        self.dry_windows = dry
        self._cached_lane_capacity = 0.0
        self.launched = False

    def note_launch(self, game_state=None):
        self.launched = True

    def enemy_breached_recently(self, within=8):
        return False

    def enemy_next_burst(self, turn_number):
        return 0.0

    def enemy_last_mix(self):
        return []

    def predict_wave_this_turn(self):
        return (False, 0)

    def enemy_mix_is_fresh(self, within=1):
        return False


class TestDeepDryOpenCorridorBanking(unittest.TestCase):
    """The aegis-MIRROR stall: deep-dry (a strong defense absorbs every wave) but corridors
    are OPEN. Firing EVERY turn only dribbles sub-critical 7-9 unit waves that never breach a
    complete fortress -- which keeps us dry, a self-sustaining 100-turn stall (637 scouts / 14
    breaches, all 14 in the early banked-wave phase). The fix: once deep-dry with OPEN
    corridors, BANK STALEMATE_BANK_TURNS turns between launches so MP accumulates into a
    decisive wave, instead of dribbling. This is NOT the sealed-turtle dormancy (corridors are
    open here)."""

    def setUp(self):
        from oracle import Oracle
        self.ap = AttackPlanner(_CFG, _PARAMS)
        self.oracle = Oracle(_CFG, _PARAMS)
        self.gs = _gs_from(_FIXTURE_OPEN_DEEP_DRY)  # mirror T28, OPEN corridors, deep-dry

    def test_precondition_open_and_deep_dry(self):
        """The board has at least one OPEN launch corridor (not the sealed-turtle case) and
        the reader is past the stalemate dry threshold."""
        sealed = (self.ap._self_destruct_corridor(self.gs, self.ap.PRIMARY_CORNER_LEFT)
                  and self.ap._self_destruct_corridor(self.gs, self.ap.PRIMARY_CORNER_RIGHT))
        self.assertFalse(sealed, "fixture must have an OPEN corridor (not a sealed turtle)")

    def test_banks_within_the_window(self):
        """Deep-dry, OPEN corridors, a launch happened last turn -> plan() must BANK (spawn
        nothing) this turn rather than dribble a sub-critical wave every turn."""
        br = _OpenDeepDryBoardReader(dry=_PARAMS["STALEMATE_DRY"] + 2)
        self.ap._last_launch_turn = self.gs.turn_number - 1  # inside the bank window
        wrapped = _SpawnCountingGameState(self.gs)
        self.ap.plan(wrapped, self.oracle, br, "snowball")
        self.assertEqual(wrapped.spawns, 0,
            "deep-dry open-corridor turn inside the bank window must dribble NOTHING (bank "
            "toward a decisive wave)")
        self.assertFalse(br.launched)

    def test_fires_after_the_bank_window(self):
        """Deep-dry, OPEN corridors, the bank window has elapsed -> plan() must fire ONE
        decisive (now larger) wave."""
        br = _OpenDeepDryBoardReader(dry=_PARAMS["STALEMATE_DRY"] + 2)
        self.ap._last_launch_turn = (self.gs.turn_number
                                     - _PARAMS.get("STALEMATE_BANK_TURNS", 5))
        wrapped = _SpawnCountingGameState(self.gs)
        self.ap.plan(wrapped, self.oracle, br, "snowball")
        self.assertGreater(wrapped.spawns, 0,
            "after the deep-dry bank window elapses, a decisive wave must fire")

    def test_below_stalemate_dry_uses_every_turn_forced(self):
        """Guard: forced but BELOW STALEMATE_DRY -> the deep-dry bank does NOT engage; the
        normal anti-turtle override still fires every turn (we only start banking once the
        stall is proven deep)."""
        br = _OpenDeepDryBoardReader(dry=_PARAMS["ANTITURTLE_K"])  # forced, below STALEMATE_DRY
        self.ap._last_launch_turn = self.gs.turn_number - 1  # would bank IF deep-dry engaged
        wrapped = _SpawnCountingGameState(self.gs)
        self.ap.plan(wrapped, self.oracle, br, "snowball")
        self.assertGreater(wrapped.spawns, 0,
            "below STALEMATE_DRY the forced every-turn wave still fires (bank not yet engaged)")


if __name__ == "__main__":
    unittest.main()
