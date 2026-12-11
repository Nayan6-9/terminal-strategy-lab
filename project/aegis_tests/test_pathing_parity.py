"""test_pathing_parity.py -- seeded-random boards comparing aegis pathing vs gamelib
ShortestPathFinder.

>=300 cases: random walls on both halves at densities 0.05-0.35, all 4 target edges,
spawns on edges, including fully-blocked cases.
"""

import json
import os
import random
import sys
import unittest

# --- path setup ---------------------------------------------------------------
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AEGIS = os.path.join(REPO, "aegis")
if AEGIS not in sys.path:
    sys.path.insert(0, AEGIS)

# Load competition config once at module level
_CONFIG_PATH = os.path.join(REPO, "configs", "special.json")
with open(_CONFIG_PATH) as _f:
    _CONFIG = json.load(_f)

# import aegis pathing
import pathing as aegis_pathing

# import gamelib (from aegis/gamelib)
from gamelib.game_state import GameState
from gamelib.navigation import ShortestPathFinder

ARENA_SIZE = 28
HALF_ARENA = 14


def _in_arena(x, y):
    row_size = y + 1
    startx = HALF_ARENA - row_size
    endx = startx + (2 * row_size) - 1
    if y < HALF_ARENA and startx <= x <= endx:
        return True
    row_size = (ARENA_SIZE - 1 - y) + 1
    startx = HALF_ARENA - row_size
    endx = startx + (2 * row_size) - 1
    return y >= HALF_ARENA and startx <= x <= endx


def _all_arena_tiles():
    tiles = []
    for x in range(ARENA_SIZE):
        for y in range(ARENA_SIZE):
            if _in_arena(x, y):
                tiles.append((x, y))
    return tiles


ALL_TILES = _all_arena_tiles()


def _edge_tiles(edge):
    """Return the 14 tiles for the given edge constant."""
    out = []
    if edge == 0:  # TOP_RIGHT
        for n in range(HALF_ARENA):
            out.append((HALF_ARENA + n, ARENA_SIZE - 1 - n))
    elif edge == 1:  # TOP_LEFT
        for n in range(HALF_ARENA):
            out.append((HALF_ARENA - 1 - n, ARENA_SIZE - 1 - n))
    elif edge == 2:  # BOTTOM_LEFT
        for n in range(HALF_ARENA):
            out.append((HALF_ARENA - 1 - n, n))
    elif edge == 3:  # BOTTOM_RIGHT
        for n in range(HALF_ARENA):
            out.append((HALF_ARENA + n, n))
    return out


def _make_minimal_turn_state(blocked_set):
    """Construct a minimal stateType=0 JSON string with the given blocked tiles
    represented as Wall (FF) units for player 0 (P1) and player 1 (P2)."""
    # p1Units: 8 lists (FF,EF,DF,PI,EI,SI,RM,UP)
    ff_units_p1 = []
    ff_units_p2 = []
    for (x, y) in blocked_set:
        entry = [x, y, 40.0, "u{}{}".format(x, y)]
        if y < HALF_ARENA:
            ff_units_p1.append(entry)
        else:
            ff_units_p2.append(entry)

    p1units = [ff_units_p1, [], [], [], [], [], [], []]
    p2units = [ff_units_p2, [], [], [], [], [], [], []]

    state = {
        "turnInfo": [0, 0, -1, 0],
        "p1Stats": [40.0, 40.0, 5.0, 0],
        "p2Stats": [40.0, 40.0, 5.0, 0],
        "p1Units": p1units,
        "p2Units": p2units,
        "events": {
            "selfDestruct": [], "breach": [], "damage": [],
            "shield": [], "move": [], "spawn": [], "death": [], "attack": []
        }
    }
    return json.dumps(state)


def _aegis_path(blocked_set, start, target_edge):
    """Call aegis pathing.find_path with blocked set."""
    def bf(x, y):
        return (x, y) in blocked_set
    return aegis_pathing.find_path(bf, start, target_edge)


def _gamelib_path(gs, start, target_edge):
    """Call gamelib ShortestPathFinder.navigate_multiple_endpoints."""
    if gs.contains_stationary_unit(start):
        return None
    end_pts = gs.game_map.get_edge_locations(target_edge)
    spf = ShortestPathFinder()
    path = spf.navigate_multiple_endpoints(list(start), end_pts, gs)
    return path


def _target_edge_for(x, y):
    left = x < HALF_ARENA
    bottom = y < HALF_ARENA
    if left and bottom:
        return 0  # TOP_RIGHT
    if left and not bottom:
        return 3  # BOTTOM_RIGHT
    if not left and bottom:
        return 1  # TOP_LEFT
    return 2  # BOTTOM_LEFT


def _gen_cases(seed, n_cases=320):
    """Generate (blocked_set, start, target_edge) tuples."""
    rng = random.Random(seed)
    cases = []
    # all 4 edges for spawn
    edge_groups = [
        [(x, y) for (x, y) in _edge_tiles(2)],  # BOTTOM_LEFT
        [(x, y) for (x, y) in _edge_tiles(3)],  # BOTTOM_RIGHT
    ]
    # Include all 4 edge spawns (P1 uses BL+BR, but test all for parity)
    all_spawn_edges = (list(_edge_tiles(0)) + list(_edge_tiles(1)) +
                       list(_edge_tiles(2)) + list(_edge_tiles(3)))

    densities = [0.05, 0.10, 0.15, 0.20, 0.25, 0.30, 0.35]

    for i in range(n_cases - 10):
        density = densities[i % len(densities)]
        # randomly block tiles (both halves) -- but DON'T block spawn
        spawn = list(rng.choice(all_spawn_edges))
        blocked = set()
        for tx, ty in ALL_TILES:
            if (tx, ty) == (spawn[0], spawn[1]):
                continue
            if rng.random() < density:
                blocked.add((tx, ty))
        te = _target_edge_for(spawn[0], spawn[1])
        cases.append((frozenset(blocked), tuple(spawn), te))

    # Fully-blocked cases (spawn tile clear, target edge fully blocked)
    for edge in range(4):
        spawn_edge_map = {0: 2, 1: 3, 2: 0, 3: 1}
        # spawn on opposite edge
        spawn_tiles = _edge_tiles(spawn_edge_map[edge])
        spawn = spawn_tiles[0]
        # block all tiles in target edge
        target_tiles = set(_edge_tiles(edge))
        # add walls on intermediate tiles to block path
        blocked = set(target_tiles)
        for tx, ty in ALL_TILES:
            if (tx, ty) not in (spawn,):
                if rng.random() < 0.9:
                    blocked.add((tx, ty))
        blocked.discard((spawn[0], spawn[1]))
        te = _target_edge_for(spawn[0], spawn[1])
        cases.append((frozenset(blocked), spawn, te))

    # Additional random cases with specific edge coverage
    for i in range(6):
        spawn = list(rng.choice(all_spawn_edges))
        te = _target_edge_for(spawn[0], spawn[1])
        blocked = set()
        cases.append((frozenset(blocked), tuple(spawn), te))

    return cases


class TestPathingParity(unittest.TestCase):
    """Compare aegis pathing with gamelib ShortestPathFinder element-by-element."""

    @classmethod
    def setUpClass(cls):
        cls.cases = _gen_cases(seed=42, n_cases=320)

    def _run_parity(self, blocked, start, target_edge):
        # Build a GameState with the blocked tiles
        turn_str = _make_minimal_turn_state(blocked)
        gs = GameState(_CONFIG, turn_str)
        gs.suppress_warnings(True)

        ref_path = _gamelib_path(gs, list(start), target_edge)
        our_path = _aegis_path(blocked, list(start), target_edge)

        # normalise to lists-of-lists for comparison
        if ref_path is None:
            ref_norm = None
        else:
            ref_norm = [[int(p[0]), int(p[1])] for p in ref_path]
        if our_path is None:
            our_norm = None
        else:
            our_norm = [[int(p[0]), int(p[1])] for p in our_path]

        return ref_norm, our_norm

    def test_parity_all_cases(self):
        mismatches = []
        for idx, (blocked, start, te) in enumerate(self.cases):
            ref, ours = self._run_parity(blocked, start, te)
            if ref != ours:
                mismatches.append(
                    "Case {} start={} edge={}: ref[0:3]={} ours[0:3]={}".format(
                        idx, start, te,
                        (ref or [])[:3], (ours or [])[:3]))
        self.assertEqual(
            mismatches, [],
            "Pathing mismatches ({}/{}): {}".format(
                len(mismatches), len(self.cases),
                "\n".join(mismatches[:10])))

    def test_empty_board_parity(self):
        """Sanity: empty board paths for all edge spawns must match."""
        all_spawns = (list(_edge_tiles(2)) + list(_edge_tiles(3)))
        for start in all_spawns:
            te = _target_edge_for(start[0], start[1])
            ref, ours = self._run_parity(frozenset(), start, te)
            self.assertEqual(ref, ours,
                "Empty-board mismatch start={} edge={}: ref={} ours={}".format(
                    start, te, (ref or [])[:3], (ours or [])[:3]))

    def test_blocked_spawn_returns_none(self):
        """A blocked start tile must give None from both."""
        start = (13, 0)
        blocked = frozenset({start})
        ref, ours = self._run_parity(blocked, start, 0)
        # gamelib returns None for blocked start; aegis should too
        self.assertIsNone(ours,
            "aegis should return None for blocked spawn, got {}".format(ours))

    def test_count_at_least_300(self):
        self.assertGreaterEqual(len(self.cases), 300,
            "Expected at least 300 test cases, got {}".format(len(self.cases)))


if __name__ == "__main__":
    unittest.main()
