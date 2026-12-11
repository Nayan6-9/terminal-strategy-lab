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
from dataclasses import dataclass
import math
import sys
from pathlib import Path

_SIMDIR = Path(__file__).resolve().parent.parent / "simlib"
sys.path.insert(0, str(_SIMDIR))
from pathfinder import (  # noqa: E402
    Pathfinder, edge_tiles, target_edge_for_spawn, TR, TL, BL, BR,
)
from .adapter import DF, EI

_EDGE_CACHE = {e: set(edge_tiles(e)) for e in (TR, TL, BL, BR)}
_EPS = 1.0e-9
_MIDLINE = 14


@dataclass(frozen=True)
class PostBreachCoverage:
    """Coverage across every incoming spawn after zero or one frontline breach.

    ``worst`` and ``lower_quantile`` are per-mobile incoming damage.  They deliberately
    include a zero-damage route, which makes this a conservative signal for defense
    placement instead of an average over only defended lanes.
    """

    worst: float
    lower_quantile: float
    covered_routes: int
    route_count: int
    intact_worst: float


@dataclass(frozen=True)
class DemolisherRangeArb:
    """Config-derived first-contact estimate for one demolisher launch lane.

    ``safe_contact`` means the contacted turret itself cannot return fire at the
    first attack tile.  ``productive`` is deliberately broader: Terminal resolves
    the mobile volley before the contact turrets' deaths take effect, so a packet
    may buy durable HP debt (the Flint-C1 interaction) even at equal/base range.
    """

    target: object | None
    contact_index: int | None
    contact_distance: float | None
    pre_contact_exposure: float
    contact_exposure: float
    safe_contact: bool
    survivors: int
    post_contact_survivors: int
    target_hp: float
    target_material: float
    removable: bool
    productive: bool
    progress: float
    score: float


@dataclass(frozen=True)
class SafeLateralDwell:
    """Longest post-contact shelf run with targets and no DF retaliation."""

    steps: int
    target_material: float


def _number(value, default=0.0, lower=None):
    """Small local numeric guard so geometry helpers stay pure with malformed stats."""
    try:
        value = float(value)
    except (TypeError, ValueError):
        return float(default)
    if not math.isfinite(value):
        return float(default)
    if lower is not None and value < lower:
        return float(lower)
    return value


def _stat_number(stat, name, default=0.0, lower=0.0):
    return _number(getattr(stat, name, default), default, lower=lower)


def _is_owned_by(struct, player):
    """Specs in small geometry tests may omit ``pl``; treat that as caller-owned."""
    return getattr(struct, "pl", player) == player


def _spawn_tiles_for_player(player):
    return enemy_spawn_tiles() if player == 1 else my_spawn_tiles()


def _frontline_removals(structs, cfg, player):
    """Own structures close enough to the midpoint to alter an incoming route.

    The depth is the largest live turret range, rounded up.  It is a compact,
    config-derived frontier: removing a structure farther back cannot alter a route
    before it first enters the part of the board a turret can immediately defend.
    """
    max_range = 0.0
    for upgraded in (False, True):
        max_range = max(max_range,
                        _stat_number(cfg.stat(DF, upgraded), "attack_range"))
    depth = max(1, int(math.ceil(max_range)))
    if player == 1:
        is_frontline = lambda s: int(s.y) >= _MIDLINE - depth
    else:
        is_frontline = lambda s: int(s.y) <= (_MIDLINE - 1) + depth
    return sorted(
        (s for s in structs if _is_owned_by(s, player) and is_frontline(s)),
        key=lambda s: (abs(int(s.y) - _MIDLINE), int(s.x), int(s.y),
                       int(getattr(s, "t", -1)), int(bool(getattr(s, "up", False)))),
    )


def _coverage_for_structs(structs, cfg, player):
    coverage = []
    for struct in structs:
        if getattr(struct, "t", None) != DF or not _is_owned_by(struct, player):
            continue
        stat = cfg.stat(DF, bool(getattr(struct, "up", False)))
        damage = _stat_number(stat, "dmg_mobile")
        radius = _stat_number(stat, "attack_range")
        if damage <= 0.0 or radius <= 0.0:
            continue
        coverage.append((int(struct.x), int(struct.y), radius * radius + _EPS, damage))
    return coverage


def _path_damage_for_path(path, coverage):
    damage = 0.0
    for px, py in path:
        for tx, ty, radius2, turret_damage in coverage:
            if (px - tx) ** 2 + (py - ty) ** 2 <= radius2:
                damage += turret_damage
    return damage


def _mobile_pre_contact_damage(path, contact_index, coverage, speed):
    """Turret damage received before the first attack frame at ``contact_index``.

    Engine order is move, shield, then attack.  A speed-0.5 EI therefore spends
    one firing frame on its spawn tile and two firing frames on every intermediate
    tile; counting each path tile once materially understates its exposure.  This
    small deterministic loop mirrors movement buildup without simulating combat.
    The arrival/contact frame is excluded and priced separately by the caller.
    """
    contact_index = max(0, int(contact_index))
    if contact_index <= 0:
        return 0.0
    speed = _number(speed, 0.0, lower=0.0)
    if speed <= _EPS:
        return float("inf")
    lane = tuple(path)
    index = 0
    buildup = 0.0
    damage = 0.0
    # The board path and configured speeds are bounded, but retain a defensive
    # cap so malformed configs cannot turn route scoring into an infinite loop.
    frame_cap = max(8, len(lane) * int(math.ceil(1.0 / speed) + 2))
    for _frame in range(frame_cap):
        buildup += speed
        if buildup + _EPS >= 1.0 and index < contact_index:
            buildup -= 1.0
            index += 1
        if index >= contact_index:
            return damage
        damage += _path_damage_for_path(lane[index:index + 1], coverage)
    return float("inf")


def post_breach_coverage(structs, opponent_structs, cfg, player=1):
    """Measure incoming turret coverage on every legal route after one breach.

    Enumerates every legal opposing edge spawn for the requested player, first with
    the intact board and then with each own frontline structure removed alone.  The
    result is deterministic and bounded by the fixed board's spawn and structure
    tiles; it never samples paths or uses a game-state mutation.
    """
    own = tuple(structs)
    opponents = tuple(opponent_structs)
    removals = (None, *_frontline_removals(own, cfg, player))
    incoming_spawns = _spawn_tiles_for_player(player)
    route_damage = []
    intact_damage = []

    for removed in removals:
        walls = {
            (int(s.x), int(s.y))
            for s in own + opponents
            if s is not removed
        }
        coverage = _coverage_for_structs(
            (s for s in own if s is not removed), cfg, player)
        # Reuse the exact pathlength field for spawns in the same connected
        # pocket.  Pathfinder owns the component cache; one instance per target
        # edge avoids changing any route/tie semantics.
        pathfinders = {}
        for spawn in incoming_spawns:
            if spawn in walls:
                continue
            target = target_edge_for_spawn(spawn[0], spawn[1])
            pathfinder = pathfinders.get(target)
            if pathfinder is None:
                pathfinder = pathfinders[target] = Pathfinder(walls, target)
            path = pathfinder.full_path(spawn)
            if not path or path[-1] not in _EDGE_CACHE[target]:
                continue
            damage = _path_damage_for_path(path, coverage)
            route_damage.append(damage)
            if removed is None:
                intact_damage.append(damage)

    if not route_damage:
        return PostBreachCoverage(0.0, 0.0, 0, 0, 0.0)
    ranked = sorted(route_damage)
    lower_index = (len(ranked) - 1) // 4
    return PostBreachCoverage(
        worst=ranked[0],
        lower_quantile=ranked[lower_index],
        covered_routes=sum(damage > _EPS for damage in route_damage),
        route_count=len(route_damage),
        intact_worst=min(intact_damage) if intact_damage else 0.0,
    )


def demolisher_range_arb(spawn, path, opponent_structs, cfg, count=1,
                         shield_per_unit=0.0):
    """Conservatively score an EI lane by its earliest stationary contact.

    ``path`` is the exact static path selected by the caller.  Before a demolisher can
    attack a stationary target, it must survive every turret step before that contact.
    A turret target is safe only when its own live range is *strictly* shorter than the
    EI's first-contact distance.  An unsafe contact can still be productive when the
    first volley either removes the target or deals at least 40% durable HP debt and
    leaves a survivor.  ``shield_per_unit`` is the settled/config-priced shield
    collected from at most two path-aligned supports before contact.  The latter
    is the observed Flint-C1 shelf interaction; it is not mislabeled as a safe
    range farm.
    """
    del spawn  # The path already includes the caller's selected legal spawn.
    lane = tuple((int(tile[0]), int(tile[1])) for tile in path)
    targets = tuple(opponent_structs)
    demolisher = cfg.stat(EI, False)
    # A moving EI fires only at its configured attack range.  Self-destruct
    # radius applies after a stuck/death interaction and cannot fabricate a
    # longer horizontal shooting shelf.
    contact_range = _stat_number(demolisher, "attack_range")
    damage_per_unit = _stat_number(demolisher, "dmg_struct")
    unit_hp = _stat_number(demolisher, "health")
    unit_durability = unit_hp + _number(
        shield_per_unit, 0.0, lower=0.0)
    unit_count = max(0, int(_number(count, 0.0, lower=0.0)))

    target = None
    contact_index = None
    contact_distance2 = None
    radius2 = contact_range * contact_range + _EPS
    for index, (px, py) in enumerate(lane):
        contacts = []
        for struct in targets:
            dx = px - int(struct.x)
            dy = py - int(struct.y)
            distance2 = dx * dx + dy * dy
            if distance2 <= radius2:
                stat = cfg.stat(int(getattr(struct, "t", -1)),
                                bool(getattr(struct, "up", False)))
                configured_hp = _stat_number(stat, "health")
                live_hp = _number(getattr(struct, "hp", configured_hp),
                                  configured_hp, lower=0.0)
                # Match the engine's stationary-target ordering as far as the
                # live adapter exposes it: distance, live HP, distance from the
                # attacker's home edge, centrality, then stable construction id.
                contacts.append((
                    distance2, live_hp, abs(int(struct.y)),
                    -abs(int(struct.x) - 13.5),
                    -int(getattr(struct, "hint", 0)), struct,
                ))
        if contacts:
            contact_distance2, _, _, _, _, target = min(contacts)
            contact_index = index
            break

    if target is None or contact_index is None or contact_distance2 is None:
        return DemolisherRangeArb(None, None, None, 0.0, 0.0, False, 0, 0,
                                  0.0, 0.0, False, False, 0.0, 0.0)

    # Include only movement before the first attack opportunity.  This makes the
    # exposure independently inspectable; target-turret safety handles the arrival
    # step, where an equal-or-longer target range is intentionally rejected.
    incoming = []
    for struct in targets:
        if getattr(struct, "t", None) != DF:
            continue
        stat = cfg.stat(DF, bool(getattr(struct, "up", False)))
        turret_damage = _stat_number(stat, "dmg_mobile")
        turret_range = _stat_number(stat, "attack_range")
        if turret_damage > 0.0 and turret_range > 0.0:
            incoming.append((int(struct.x), int(struct.y), turret_range * turret_range + _EPS,
                             turret_damage))
    speed = _stat_number(demolisher, "speed")
    exposure = _mobile_pre_contact_damage(
        lane, contact_index, incoming, speed)
    losses = (int(math.ceil(exposure / unit_durability))
              if unit_durability > _EPS else unit_count)
    survivors = max(0, unit_count - losses)
    contact_exposure = _path_damage_for_path(
        lane[contact_index:contact_index + 1], incoming)
    contact_losses = (int(math.ceil(contact_exposure / unit_durability))
                      if unit_durability > _EPS else survivors)
    post_contact_survivors = max(0, survivors - contact_losses)

    contact_distance = math.sqrt(contact_distance2)
    target_out_ranged = True
    if getattr(target, "t", None) == DF:
        target_range = _stat_number(
            cfg.stat(DF, bool(getattr(target, "up", False))), "attack_range")
        target_out_ranged = target_range + _EPS < contact_distance
    # FF/EF contact is not automatically safe: another hostile Destructor may
    # cover the tile.  Safe means zero retaliation from the complete live DF
    # field, including the contacted target when it is itself a Destructor.
    safe_contact = target_out_ranged and contact_exposure <= _EPS

    target_stat = cfg.stat(getattr(target, "t"), bool(getattr(target, "up", False)))
    configured_hp = _stat_number(target_stat, "health")
    live_hp = _number(getattr(target, "hp", configured_hp), configured_hp, lower=0.0)
    target_hp = live_hp if live_hp > _EPS else configured_hp
    target_material = _stat_number(target_stat, "cost_sp")
    can_fire = survivors > 0 and damage_per_unit > _EPS and target_hp > _EPS
    raw_progress = (survivors * damage_per_unit / target_hp) if can_fire else 0.0
    removable = can_fire and raw_progress + _EPS >= 1.0
    productive_debt = (raw_progress + _EPS >= 0.40
                       and post_contact_survivors > 0)
    productive = can_fire and (safe_contact or removable or productive_debt)
    progress = min(1.0, raw_progress) if productive else 0.0
    # Safe farms deserve full credit.  Contact trades retain credit for durable
    # target debt but are discounted by the fraction of the packet expected to
    # survive the first return volley.
    survival_fraction = (float(post_contact_survivors) / survivors
                         if survivors > 0 else 0.0)
    contact_discount = 1.0 if safe_contact else max(0.25, survival_fraction)
    score = target_material * progress * contact_discount if productive else 0.0
    return DemolisherRangeArb(
        target, contact_index, contact_distance, exposure, contact_exposure,
        safe_contact, survivors, post_contact_survivors, target_hp,
        target_material, removable, productive, progress, score)


def demolisher_safe_lateral_dwell(path, opponent_structs, cfg, start_index=0,
                                  attackers=1, contact_attackers=None,
                                  destroyed_at_contact=()):
    """Measure productive sideways shelf travel after first EI contact.

    A counted tile must be reached by a lateral step, have at least one live
    stationary target inside the EI's configured attack range, and lie outside
    every *live* hostile Destructor's configured retaliation range.  Target HP
    is carried across the contact residence and every lateral residence.  This
    matters for speed-0.5 EIs: a target that survives one volley can still die
    on the second attack frame before the packet takes its next path step.

    ``contact_attackers`` is the packet alive for the arrival-frame volley;
    ``attackers`` is the conservative survivor count for later frames.  Target
    selection mirrors the vendored engine's stationary ordering.  The caller
    may additionally exclude a target already known removed at contact.  The
    run stops immediately when any condition fails, so geometry near a dead
    structure cannot masquerade as sustained damage.
    """
    lane = tuple((int(x), int(y)) for x, y in path)
    if len(lane) < 2:
        return SafeLateralDwell(0, 0.0)
    demolisher = cfg.stat(EI, False)
    reach = _stat_number(demolisher, "attack_range")
    speed = _stat_number(demolisher, "speed")
    damage = _stat_number(demolisher, "dmg_struct")
    later_count = max(0, int(_number(attackers, 0.0, lower=0.0)))
    arrival_count = (later_count if contact_attackers is None else
                     max(0, int(_number(
                         contact_attackers, 0.0, lower=0.0))))
    if (reach <= _EPS or speed <= _EPS or damage <= _EPS
            or later_count <= 0):
        return SafeLateralDwell(0, 0.0)
    reach2 = reach * reach + _EPS
    # This deliberately rounds up.  Fractional speeds such as 0.75 can spend
    # fewer frames on some cells depending on prior buildup; extra damage only
    # shortens the credited shelf and therefore cannot fabricate productivity.
    frames_per_tile = max(1, int(math.ceil(1.0 / speed)))
    destroyed = {(int(tile[0]), int(tile[1]))
                 for tile in destroyed_at_contact}
    targets = []
    for order, struct in enumerate(opponent_structs):
        x, y = int(struct.x), int(struct.y)
        if (x, y) in destroyed:
            continue
        unit = int(getattr(struct, "t", -1))
        upgraded = bool(getattr(struct, "up", False))
        stat = cfg.stat(unit, upgraded)
        configured = _stat_number(stat, "health")
        hp = _number(getattr(struct, "hp", configured),
                     configured, lower=0.0)
        if hp <= _EPS:
            continue
        targets.append({
            "struct": struct,
            "x": x,
            "y": y,
            "unit": unit,
            "upgraded": upgraded,
            "hp": hp,
            "material": _stat_number(stat, "cost_sp"),
            "order": order,
        })

    def in_range(px, py):
        return [target for target in targets
                if target["hp"] > _EPS
                and ((px - target["x"]) ** 2
                     + (py - target["y"]) ** 2 <= reach2)]

    def target_key(target, px, py):
        # Player 1 attacks upward, so its home edge is y=0.  ``hint`` is the
        # adapter's stable construction id; input order is the final fallback.
        distance2 = ((px - target["x"]) ** 2
                     + (py - target["y"]) ** 2)
        stable_id = int(getattr(
            target["struct"], "hint", target["order"]))
        return (distance2, target["hp"], abs(target["y"]),
                -abs(target["x"] - 13.5), -stable_id,
                target["order"])

    def fire_frames(px, py, count, frames):
        for _frame in range(max(0, int(frames))):
            for _attacker in range(max(0, int(count))):
                available = in_range(px, py)
                if not available:
                    break
                selected = min(
                    available, key=lambda target: target_key(
                        target, px, py))
                selected["hp"] = max(0.0, selected["hp"] - damage)

    def retaliated(px, py):
        for target in targets:
            if target["hp"] <= _EPS or target["unit"] != DF:
                continue
            stat = cfg.stat(DF, target["upgraded"])
            turret_damage = _stat_number(stat, "dmg_mobile")
            radius = _stat_number(stat, "attack_range")
            if (turret_damage > 0.0 and radius > 0.0
                    and ((px - target["x"]) ** 2
                         + (py - target["y"]) ** 2
                         <= radius * radius + _EPS)):
                return True
        return False

    contact_index = max(0, min(len(lane) - 1, int(start_index)))
    cx, cy = lane[contact_index]
    if retaliated(cx, cy):
        return SafeLateralDwell(0, 0.0)
    # Arrival-frame attackers still fire even when contact retaliation kills
    # them in that frame.  Only the known survivors fire during the remaining
    # residence frames.
    fire_frames(cx, cy, arrival_count, 1)
    fire_frames(cx, cy, later_count, frames_per_tile - 1)
    begin = max(1, contact_index + 1)
    run = 0
    run_targets = set()
    best_steps = 0
    best_material = 0.0
    for index in range(begin, len(lane)):
        px, py = lane[index]
        qx, qy = lane[index - 1]
        lateral = abs(px - qx) > abs(py - qy)
        available = in_range(px, py)
        if not lateral or not available or retaliated(px, py):
            break
        run += 1
        for target in available:
            run_targets.add(target["order"])
        material = sum(target["material"] for target in targets
                       if target["order"] in run_targets)
        if (run, material) > (best_steps, best_material):
            best_steps, best_material = run, material
        fire_frames(px, py, later_count, frames_per_tile)
    return SafeLateralDwell(best_steps, best_material)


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
