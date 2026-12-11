"""Least-damage-lane finder (search_v2, improvements #1 + #6).

Mirrors the elite `least_damage_spawn_location` / `full_sim` lane pickers (horizon3, accel,
demen): for a mobile spawned at an edge tile, walk its STATIC path via the vendored engine-faithful
pathfinder and sum the turret damage it would take (every turret whose range covers a path tile
fires once per step). The min-damage lane that actually REACHES the target edge is the seam an
adaptive attacker (or our own offense) would pick.

Config-relative: turret ranges/damage read from the live SimConfig. Geometry bottom-relative;
enemy spawns on the two top edges (TL/TR), we spawn on the two bottom edges (BL/BR).
"""
from __future__ import annotations
import sys
from pathlib import Path

_SIMDIR = Path(__file__).resolve().parent.parent / "simlib"
sys.path.insert(0, str(_SIMDIR))
from pathfinder import (  # noqa: E402
    Pathfinder, edge_tiles, target_edge_for_spawn, TR, TL, BL, BR,
)
from .adapter import DF

_EDGE_CACHE = {e: set(edge_tiles(e)) for e in (TR, TL, BL, BR)}


def enemy_spawn_tiles():
    """Enemy (top player) edge spawn tiles, nearest-to-us (low y) first."""
    tiles = list(edge_tiles(TL)) + list(edge_tiles(TR))
    # de-dup preserving order; sort by ascending y so short lanes come first
    seen = set()
    out = []
    for t in sorted(tiles, key=lambda z: (z[1], z[0])):
        if t not in seen:
            seen.add(t)
            out.append(t)
    return out


def my_spawn_tiles():
    """My (bottom player) edge spawn tiles, nearest-to-enemy exit (low y) first."""
    tiles = list(edge_tiles(BL)) + list(edge_tiles(BR))
    seen = set()
    out = []
    for t in sorted(tiles, key=lambda z: (z[1], z[0])):
        if t not in seen:
            seen.add(t)
            out.append(t)
    return out


def turret_coverage(structs, cfg, player):
    """List of (x, y, range^2, dmg_mobile) for `player`'s turrets (they shoot enemy mobiles)."""
    cov = []
    for s in structs:
        if s.t != DF or s.pl != player:
            continue
        st = cfg.stat(DF, s.up)
        if st.dmg_mobile <= 0:
            continue
        cov.append((s.x, s.y, st.attack_range * st.attack_range + 1e-9, float(st.dmg_mobile)))
    return cov


def path_damage(walls, cov, spawn):
    """Damage a single mobile takes on its static path from `spawn`. Returns (dmg, reached, plen)."""
    target = target_edge_for_spawn(spawn[0], spawn[1])
    pf = Pathfinder(walls, target)
    path = pf.full_path(spawn)
    reached = path[-1] in _EDGE_CACHE[target]
    dmg = 0.0
    for (px, py) in path:
        for (tx, ty, r2, d) in cov:
            dx = px - tx
            dy = py - ty
            if dx * dx + dy * dy <= r2:
                dmg += d
    return dmg, reached, len(path)


def least_damage_lane(walls, cov, spawn_tiles):
    """Return (tile, dmg, reached, plen) of the min-turret-damage lane that reaches the edge.

    Prefers lanes that reach the target edge (a self-destruct lane scores nothing); among those,
    minimum path damage; tie-break longer path (more structure damage dealt en route)."""
    best = None
    best_key = None
    for t in spawn_tiles:
        if t in walls:
            continue
        dmg, reached, plen = path_damage(walls, cov, t)
        key = (0 if reached else 1, round(dmg, 3), -plen)
        if best_key is None or key < best_key:
            best_key = key
            best = (t, dmg, reached, plen)
    return best


def scout_path(walls, spawn):
    """The static path OUR scouts take from `spawn` across `walls` (search_v4 cannon corridor)."""
    target = target_edge_for_spawn(spawn[0], spawn[1])
    pf = Pathfinder(walls, target)
    return pf.full_path(spawn)


def path_has_stationary_target(walls, spawn, targets, attack_range):
    """True when a static mobile path enters attack range of a live enemy structure."""
    attack_range = max(0.0, float(attack_range))
    if attack_range <= 0.0:
        return False
    live_targets = [s for s in targets
                    if float(getattr(s, "hp", 0.0)) > 0.0
                    and not bool(getattr(s, "rm", False))]
    if not live_targets:
        return False
    r2 = attack_range * attack_range + 1.0e-9
    for px, py in scout_path(walls, spawn):
        for target in live_targets:
            dx = px - int(target.x)
            dy = py - int(target.y)
            if dx * dx + dy * dy <= r2:
                return True
    return False


def productive_stationary_lane(walls, cov, spawn_tiles, targets, attack_range):
    """Least-damage legal lane from which a structure-damaging mobile can acquire a target."""
    best = None
    best_key = None
    for tile in spawn_tiles:
        if tile in walls or not path_has_stationary_target(
                walls, tile, targets, attack_range):
            continue
        damage, reached, path_len = path_damage(walls, cov, tile)
        key = (round(damage, 3), 0 if reached else 1, -path_len, tile)
        if best_key is None or key < best_key:
            best_key = key
            best = (tile, damage, reached, path_len)
    return best


def support_corridor_tiles(walls, path, n, shield_range, max_y=13):
    """Pick up to n legal EMPTY tiles in OUR half (y<14) beside the wave's early path, NOT on the
    path (so a placed support never reroutes the wave), each within shield_range of a path tile the
    scout occupies. Placing them progressively down the corridor lets each support shield the wave
    once (shields carry forward), so N supports ≈ +N*shield_per_unit effective scout hp — a cheap,
    lane-aligned SHIELD for the banked cannon (owenz's disposable-support / jpaulson's diagonal)."""
    from pathfinder import in_bounds  # pathfinder is on sys.path via this module's header import
    path_set = set(path)
    chosen = []
    chosen_set = set()
    r2 = shield_range * shield_range + 1e-9
    # side offsets tried per path tile (kept small so the support stays in shield range of the path)
    OFFS = ((0, 1), (1, 0), (-1, 0), (1, 1), (-1, 1), (0, 2), (2, 0), (-2, 0))
    for (px, py) in path:
        if py > max_y:            # only shield inside our own half near the launch corridor
            break
        for (dx, dy) in OFFS:
            tx, ty = px + dx, py + dy
            if ty >= 14 or ty < 0 or not in_bounds(tx, ty):
                continue
            if (tx, ty) in walls or (tx, ty) in path_set or (tx, ty) in chosen_set:
                continue
            if (tx - px) ** 2 + (ty - py) ** 2 > r2:
                continue
            chosen.append((tx, ty))
            chosen_set.add((tx, ty))
            break
        if len(chosen) >= n:
            break
    return chosen
