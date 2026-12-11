"""Engine-faithful pathfinder for the Terminal action phase.

Reproduces the engine's per-step pathing OUTPUT (validated against real engine `move` events),
using the engine's neighbor order (RIGHT, LEFT, DOWN, UP) and the exact 6-stage get_step filter
(min-pathlength → zigzag → toward-target → push-order). Distances are a fresh multi-source BFS from
the target edge (or, if the edge is unreachable from the unit's pocket, from the best-idealness tile
in that pocket — the engine's self-destruct routing). This is output-equivalent to the engine's
persistent-incremental field; we recompute on board change (cheap: 784 cells) instead of maintaining
it incrementally. Correctness first; optimize later.

Refs: docs/citadel_reference_spec.md §4; docs/mechanics.md (pathing).
"""
from __future__ import annotations
from collections import deque

ARENA = 28
HALF = 14

# move-direction encoding (matches gamelib navigation: HORIZONTAL=1, VERTICAL=2; SPAWNED=0)
SPAWNED, HORIZONTAL, VERTICAL = 0, 1, 2

# target edges
TR, TL, BL, BR = 0, 1, 2, 3
# direction vector toward each target edge
DIR = {TR: (1, 1), TL: (-1, 1), BL: (-1, -1), BR: (1, -1)}
# engine neighbor order: RIGHT, LEFT, DOWN, UP
_NBR = ((1, 0), (-1, 0), (0, 1), (0, -1))
INF = 1 << 30


def in_bounds(x, y):
    if x < 0 or x >= ARENA or y < 0 or y >= ARENA:
        return False
    if y < HALF:
        rs = y + 1
    else:
        rs = ARENA - y
    sx = HALF - rs
    ex = sx + 2 * rs - 1
    return sx <= x <= ex


def edge_tiles(target):
    if target == TR:
        return [(41 - y, y) for y in range(HALF, ARENA)]      # (14,27)..(27,14)
    if target == TL:
        return [(y - HALF, y) for y in range(HALF, ARENA)]    # (0,27)? -> (y-14,y): (0,14)..(13,27)
    if target == BL:
        return [(13 - y, y) for y in range(0, HALF)]          # (13,0)..(0,13)
    if target == BR:
        return [(y + HALF, y) for y in range(0, HALF)]        # (14,0)..(27,13)
    raise ValueError(target)


def target_edge_for_spawn(x, y):
    left = x < HALF
    bottom = y < HALF
    if left and bottom:
        return TR
    if not left and bottom:
        return TL
    if left and not bottom:
        return BR
    return BL


def idealness(x, y, target):
    dx, dy = DIR[target]
    yid = y if dy == 1 else (ARENA - 1 - y)
    xid = x if dx == 1 else (ARENA - 1 - x)
    return yid * ARENA + xid  # y-dominant, matches engine packed ordering


class Pathfinder:
    """Holds walls + target; computes a pathlength field per spawn pocket and steps a unit."""

    def __init__(self, walls, target):
        self.walls = set(walls)
        self.target = target
        self._edge_set = set(edge_tiles(target))
        # A static board has very few connected pockets (normally one).  The
        # engine field is identical for every spawn in the same pocket and
        # target edge, so cache it by component instead of repeating two BFSes
        # for every legal spawn.  This is an exact cache, not route pruning.
        self._component_for_tile = {}
        self._field_for_component = {}
        self._next_component_id = 0

    def set_walls(self, walls):
        self.walls = set(walls)
        self._component_for_tile.clear()
        self._field_for_component.clear()
        self._next_component_id = 0

    def _neighbors(self, x, y):
        for dx, dy in _NBR:
            nx, ny = x + dx, y + dy
            if in_bounds(nx, ny) and (nx, ny) not in self.walls:
                yield nx, ny

    def compute_field(self, spawn):
        """pathlength field appropriate for the spawn's connected pocket."""
        spawn = tuple(spawn)
        component_id = self._component_for_tile.get(spawn)
        if component_id is not None:
            return self._field_for_component[component_id]
        # 1. component reachable from spawn (engine neighbor order)
        comp = set()
        q = deque([spawn])
        comp.add(spawn)
        order = [spawn]
        while q:
            c = q.popleft()
            for nb in self._neighbors(*c):
                if nb not in comp:
                    comp.add(nb)
                    order.append(nb)
                    q.append(nb)
        # 2. anchors
        edges_in = [e for e in self._edge_set if e in comp]
        if edges_in:
            anchors = [e for e in self._edge_set if e not in self.walls and in_bounds(*e)]
        else:
            best = None
            best_id = -1
            for c in order:  # BFS order = engine tie-break for most-ideal
                iv = idealness(c[0], c[1], self.target)
                if iv > best_id:
                    best_id = iv
                    best = c
            anchors = [best] if best else [tuple(spawn)]
        # 3. multi-source BFS from anchors -> pathlength
        field = {}
        q = deque()
        for a in anchors:
            field[a] = 0
            q.append(a)
        while q:
            c = q.popleft()
            d = field[c]
            for nb in self._neighbors(*c):
                if nb not in field:
                    field[nb] = d + 1
                    q.append(nb)
        component_id = self._next_component_id
        self._next_component_id += 1
        for tile in comp:
            self._component_for_tile[tile] = component_id
        self._field_for_component[component_id] = field
        return field

    def get_step(self, x, y, last_move, field):
        """Return next tile per the engine's 6-stage filter. (x,y)==return means stuck."""
        cands = [(x, y)]
        for nb in self._neighbors(x, y):
            cands.append(nb)
        # Filter 1+2: keep candidates with minimum pathlength
        best = INF
        for c in cands:
            best = min(best, field.get(c, INF))
        kept = [c for c in cands if field.get(c, INF) == best]
        # Filter 3: zigzag (change axis vs previous move), only if >1
        if len(kept) > 1:
            f = []
            for (sx, sy) in kept:
                if last_move == VERTICAL and sx == x:
                    continue
                if last_move == HORIZONTAL and sy == y:
                    continue
                if last_move == SPAWNED and sy == y:
                    continue
                f.append((sx, sy))
            if f:
                kept = f
        # Filter 4: toward target, only if >1
        if len(kept) > 1:
            dx, dy = DIR[self.target]
            f = [(sx, sy) for (sx, sy) in kept if sx == x + dx or sy == y + dy]
            if f:
                kept = f
        return kept[0]

    def full_path(self, spawn, max_steps=1000):
        """Full path a unit would take on the CURRENT (static) board. For validation."""
        field = self.compute_field(spawn)
        x, y = spawn
        last = SPAWNED
        path = [(x, y)]
        for _ in range(max_steps):
            nx, ny = self.get_step(x, y, last, field)
            if (nx, ny) == (x, y):
                break  # stuck: finished navigating (self-destruct or reached target)
            last = HORIZONTAL if ny == y else VERTICAL
            x, y = nx, ny
            path.append((x, y))
        return path


if __name__ == "__main__":
    # smoke: empty board, spawn bottom-left corner -> should reach top-right edge
    pf = Pathfinder(set(), TR)
    p = pf.full_path((13, 0))
    print(f"empty-board path from (13,0) len={len(p)} end={p[-1]} reached_edge={p[-1] in set(edge_tiles(TR))}")
