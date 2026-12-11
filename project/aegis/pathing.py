"""pathing.py -- bit-identical reimplementation of gamelib.ShortestPathFinder
(GAME_SPEC section 1.4), using ``collections.deque`` instead of ``queue.Queue``
for ~2x speed with no threading-lock overhead.

Correctness contract: for any board + start + target edge, ``find_path`` MUST return
the EXACT same list of [x,y] tiles that
``GameState.find_path_to_edge`` / ``ShortestPathFinder.navigate_multiple_endpoints``
returns. Every ordering detail below is copied verbatim from navigation.py:

  * neighbor order:            [[x,y+1],[x,y-1],[x+1,y],[x-1,y]]  (up,down,right,left)
  * idealness:                 sys.maxsize on an endpoint, else 28*(y or 27-y)+(x or 27-x)
  * idealness update:          compared for EVERY in-bounds unblocked neighbor
                               (even already-visited), enqueue only if unvisited
  * validate BFS roots:        all end_points at pathlength 0 if edge reachable,
                               else the single most_ideal tile at 0
  * greedy walk / tiebreak:    _choose_next_move + _better_direction (H/V zigzag)
  * direction from endpoints:  derived from end_points[0]

The pathfinder is board-agnostic: it consumes a ``blocked(x, y) -> bool`` predicate
and an ``in_bounds(x, y) -> bool`` predicate, so the Oracle can drive it over a
hypothetical board where pending-removal tiles are treated as SOLID.
"""

import sys
from collections import deque

ARENA_SIZE = 28
HALF_ARENA = 14

# Edge constants -- MUST match GameMap: TOP_RIGHT=0, TOP_LEFT=1, BOTTOM_LEFT=2,
# BOTTOM_RIGHT=3.
TOP_RIGHT = 0
TOP_LEFT = 1
BOTTOM_LEFT = 2
BOTTOM_RIGHT = 3


def in_arena_bounds(x, y):
    """Diamond bound check -- identical logic to GameMap.in_arena_bounds."""
    row_size = y + 1
    startx = HALF_ARENA - row_size
    endx = startx + (2 * row_size) - 1
    top_half = (y < HALF_ARENA and x >= startx and x <= endx)

    row_size = (ARENA_SIZE - 1 - y) + 1
    startx = HALF_ARENA - row_size
    endx = startx + (2 * row_size) - 1
    bottom_half = (y >= HALF_ARENA and x >= startx and x <= endx)
    return top_half or bottom_half


def edge_locations(edge):
    """Return the 14 tiles of an edge, in the SAME ORDER as GameMap.get_edges().
    Order matters: _idealness / _validate iterate end_points and use end_points[0]."""
    out = []
    if edge == TOP_RIGHT:
        for num in range(0, HALF_ARENA):
            out.append([HALF_ARENA + num, ARENA_SIZE - 1 - num])
    elif edge == TOP_LEFT:
        for num in range(0, HALF_ARENA):
            out.append([HALF_ARENA - 1 - num, ARENA_SIZE - 1 - num])
    elif edge == BOTTOM_LEFT:
        for num in range(0, HALF_ARENA):
            out.append([HALF_ARENA - 1 - num, num])
    elif edge == BOTTOM_RIGHT:
        for num in range(0, HALF_ARENA):
            out.append([HALF_ARENA + num, num])
    return out


def target_edge_for(start):
    """The target edge a unit spawned at ``start`` will path to (GameState.get_target_edge)."""
    x, y = start
    left = x < HALF_ARENA
    bottom = y < HALF_ARENA
    if left and bottom:
        return TOP_RIGHT
    if left and not bottom:
        return BOTTOM_RIGHT
    if not left and bottom:
        return TOP_LEFT
    return BOTTOM_LEFT


def _neighbors(x, y):
    # EXACT order from navigation._get_neighbors: up, down, right, left.
    return ((x, y + 1), (x, y - 1), (x + 1, y), (x - 1, y))


def _direction_from_endpoints(end_points):
    # navigation._get_direction_from_endpoints: uses end_points[0].
    px, py = end_points[0]
    dx = 1 if px >= HALF_ARENA else -1
    dy = 1 if py >= HALF_ARENA else -1
    return dx, dy


def _idealness(x, y, end_points, endpoint_set, dx, dy):
    if (x, y) in endpoint_set:
        return sys.maxsize
    ideal = 28 * (y if dy == 1 else (27 - y))
    ideal += (x if dx == 1 else (27 - x))
    return ideal


class _PathFinder(object):
    """One-shot pathfinder over a (blocked, in_bounds) board abstraction."""

    HORIZONTAL = 1
    VERTICAL = 2

    def __init__(self, blocked_fn, in_bounds_fn):
        self._blocked = blocked_fn
        self._in_bounds = in_bounds_fn
        # per-tile state, indexed [x][y]
        self.visited_ideal = [[False] * ARENA_SIZE for _ in range(ARENA_SIZE)]
        self.visited_valid = [[False] * ARENA_SIZE for _ in range(ARENA_SIZE)]
        self.pathlength = [[-1] * ARENA_SIZE for _ in range(ARENA_SIZE)]

    def _passable(self, x, y):
        return self._in_bounds(x, y) and not self._blocked(x, y)

    def navigate(self, start, end_points):
        start = [int(start[0]), int(start[1])]
        # blocked start => no path (mirrors navigate_multiple_endpoints returning None).
        if self._blocked(start[0], start[1]):
            return None
        endpoint_set = set((p[0], p[1]) for p in end_points)
        dx, dy = _direction_from_endpoints(end_points)
        most_ideal = self._idealness_search(start, end_points, endpoint_set, dx, dy)
        self._validate(most_ideal, end_points, endpoint_set)
        return self._get_path(start, end_points, dx, dy)

    def _idealness_search(self, start, end_points, endpoint_set, dx, dy):
        current = deque()
        current.append(start)
        best_idealness = _idealness(start[0], start[1], end_points, endpoint_set, dx, dy)
        self.visited_ideal[start[0]][start[1]] = True
        most_ideal = start

        while current:
            sx, sy = current.popleft()
            for nx, ny in _neighbors(sx, sy):
                if not self._in_bounds(nx, ny) or self._blocked(nx, ny):
                    continue
                cur_ideal = _idealness(nx, ny, end_points, endpoint_set, dx, dy)
                if cur_ideal > best_idealness:
                    best_idealness = cur_ideal
                    most_ideal = [nx, ny]
                if not self.visited_ideal[nx][ny]:
                    self.visited_ideal[nx][ny] = True
                    current.append([nx, ny])
        return most_ideal

    def _validate(self, ideal_tile, end_points, endpoint_set):
        current = deque()
        if (ideal_tile[0], ideal_tile[1]) in endpoint_set:
            for loc in end_points:
                lx, ly = loc
                current.append(loc)
                self.pathlength[lx][ly] = 0
                self.visited_valid[lx][ly] = True
        else:
            ix, iy = ideal_tile
            current.append(ideal_tile)
            self.pathlength[ix][iy] = 0
            self.visited_valid[ix][iy] = True

        while current:
            cx, cy = current.popleft()
            cur_len = self.pathlength[cx][cy]
            # gamelib navigation._validate expands neighbors only when the CURRENT
            # (dequeued) tile is itself unblocked (`not current_node.blocked`). A
            # blocked edge tile can be seeded at pathlength 0 (all end_points are
            # seeded, even blocked ones), but pathlength must NOT propagate out of
            # it -- otherwise a real tile adjacent to a blocked edge endpoint gets a
            # spuriously-low pathlength, corrupting the greedy walk into a dead-end
            # cycle (the parity hang).
            if self._blocked(cx, cy):
                continue
            for nx, ny in _neighbors(cx, cy):
                if not self._in_bounds(nx, ny) or self._blocked(nx, ny):
                    continue
                if not self.visited_valid[nx][ny]:
                    self.pathlength[nx][ny] = cur_len + 1
                    self.visited_valid[nx][ny] = True
                    current.append([nx, ny])

    def _get_path(self, start, end_points, dx, dy):
        path = [list(start)]
        current = list(start)
        move_direction = 0
        # Guard against a pathological unreachable start (pathlength never set): the
        # engine's while loop would spin, but our board always leaves start reachable
        # in its own pocket, so pathlength[start] >= 0 here.
        while self.pathlength[current[0]][current[1]] != 0:
            nxt = self._choose_next_move(current, move_direction, end_points, dx, dy)
            if current[0] == nxt[0]:
                move_direction = self.VERTICAL
            else:
                move_direction = self.HORIZONTAL
            path.append(nxt)
            current = nxt
        return path

    def _choose_next_move(self, current, prev_move, end_points, dx, dy):
        cx, cy = current
        ideal_neighbor = list(current)
        best_pathlength = self.pathlength[cx][cy]
        for nx, ny in _neighbors(cx, cy):
            if not self._in_bounds(nx, ny) or self._blocked(nx, ny):
                continue
            new_best = False
            cur_len = self.pathlength[nx][ny]
            # unreachable (never validated) neighbor -> pathlength -1; treated as
            # "better" numerically by the engine's < comparison. Mirror it exactly.
            if cur_len > best_pathlength:
                continue
            elif cur_len < best_pathlength:
                new_best = True
            if (not new_best and
                    not self._better_direction(current, [nx, ny], ideal_neighbor,
                                               prev_move, dx, dy)):
                continue
            ideal_neighbor = [nx, ny]
            best_pathlength = cur_len
        return ideal_neighbor

    def _better_direction(self, prev_tile, new_tile, prev_best, prev_move, dx, dy):
        # Verbatim port of navigation._better_direction.
        if prev_move == self.HORIZONTAL and not new_tile[0] == prev_best[0]:
            if prev_tile[1] == new_tile[1]:
                return False
            return True
        if prev_move == self.VERTICAL and not new_tile[1] == prev_best[1]:
            if prev_tile[0] == new_tile[0]:
                return False
            return True
        if prev_move == 0:
            if prev_tile[1] == new_tile[1]:
                return False
            return True
        # both moves on the same axis -> prefer step toward the target-edge direction.
        if new_tile[1] == prev_best[1]:  # both horizontal
            if dx == 1 and new_tile[0] > prev_best[0]:
                return True
            if dx == -1 and new_tile[0] < prev_best[0]:
                return True
            return False
        if new_tile[0] == prev_best[0]:  # both vertical
            if dy == 1 and new_tile[1] > prev_best[1]:
                return True
            if dy == -1 and new_tile[1] < prev_best[1]:
                return True
            return False
        return True


def find_path(blocked_fn, start, target_edge=None, in_bounds_fn=in_arena_bounds):
    """Return the path a unit at ``start`` would take.

    Args:
        blocked_fn:  ``(x, y) -> bool`` -- True if a stationary unit occupies the tile
                     (pending-removal tiles must be reported SOLID for sim consistency).
        start:       ``[x, y]`` spawn tile.
        target_edge: edge constant; induced from ``start`` if None.
        in_bounds_fn: ``(x, y) -> bool`` -- defaults to the diamond bound.

    Returns:
        list of ``[x, y]`` tiles (the last tile is an edge tile if reachable, else a
        self-destruct endpoint), or None if ``start`` itself is blocked.
    """
    if target_edge is None:
        target_edge = target_edge_for(start)
    end_points = edge_locations(target_edge)
    pf = _PathFinder(blocked_fn, in_bounds_fn)
    return pf.navigate(start, end_points)


def path_reaches_edge(path, target_edge):
    """True iff the final tile of ``path`` is on ``target_edge`` (i.e. a breach path,
    not a self-destruct path)."""
    if not path:
        return False
    last = path[-1]
    for e in edge_locations(target_edge):
        if e[0] == last[0] and e[1] == last[1]:
            return True
    return False
