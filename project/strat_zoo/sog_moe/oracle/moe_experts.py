"""Concrete, config-revalidated macro experts for the SoG-MoE portfolio.

The catalog deliberately stores *intent*, not stale competition-config numbers.  ``revalidate``
turns that intent into legal lower-half coordinates, derives resource thresholds from the live
``SimConfig``, and checks the synthesized maze with the bundled action-phase simulator before it
is offered to the search.  Candidate construction still goes through ``resolve_my_plan``, so the
same live affordability and legality rules apply to simulation and the engine commit.
"""
from __future__ import annotations

from collections import Counter
import math
import sys
from pathlib import Path

_SIMDIR = Path(__file__).resolve().parent.parent / "simlib"
sys.path.insert(0, str(_SIMDIR))
from compiled_core import simulate_action_phase_rs  # noqa: E402
from pathfinder import HALF, in_bounds, edge_tiles, target_edge_for_spawn  # noqa: E402
from state import Mobile, Player, State, Structure  # noqa: E402

from .adapter import DF, EF, FF, PI, EI, SI, _affordable_pair
from . import lanes
from .safety import bounded_count, finite_number, mobile_cap


def _legal_build(x, y):
    return y >= 0 and y < HALF and in_bounds(int(x), int(y))


def _legal_builds(points):
    """Canonicalize a synthesized template to distinct, engine-legal lower-half tiles."""
    out, seen = [], set()
    for x, y in points:
        xy = (int(x), int(y))
        if xy in seen or not _legal_build(*xy):
            continue
        seen.add(xy)
        out.append(xy)
    return tuple(out)


def _lower_row(y):
    """All legal cells on a lower-half diamond row (not assumed rectangular)."""
    return tuple((x, y) for x in range(2 * HALF) if _legal_build(x, y))


def _nearest_edge(side, desired_y):
    tiles = edge_tiles(side)
    return min(tiles, key=lambda p: (abs(p[1] - desired_y), p[0]))


def _has_factory(cfg):
    """Factory is absent in this event, but detect it from the actual config, never a version tag."""
    raw = getattr(getattr(cfg, "cfg", None), "raw", {})
    for unit in raw.get("unitInformation", ()) if isinstance(raw, dict) else ():
        if not isinstance(unit, dict):
            continue
        text = " ".join(str(unit.get(k, "")) for k in ("shorthand", "unitCategory", "displayName", "name"))
        if "factory" in text.lower():
            return True
    return False


def _maze_reaches_with_fast_sim(cfg, walls):
    """Validate the generated maze using the same fast action-phase simulator as rollouts.

    The structure-only path check is insufficient for a maze: this probes an actual enemy scout
    from representative left and right top spawns.  A failure simply removes the maze from the
    admissible set; it can never create a self-trapping plan at runtime.
    """
    try:
        structs = [Structure(xy=xy, type_idx=FF, upgraded=False,
                             hp=cfg.full_hp(FF, False), uid=str(i + 1), player=1)
                   for i, xy in enumerate(walls)]
        for probe, spawn in enumerate((_nearest_edge(1, HALF), _nearest_edge(0, HALF))):
            mobile = Mobile(xy=spawn, type_idx=PI, hp=cfg.full_hp(PI, False), shield=0.0,
                            uid=str(1000 + probe), player=2, spawn_xy=spawn,
                            target_edge=target_edge_for_spawn(*spawn))
            state = State(turn=0, p1=Player(cfg.starting_hp, 0, 0),
                          p2=Player(cfg.starting_hp, 0, 0),
                          structures=[s for s in structs], mobiles=[mobile])
            state._trusted_core_input = True
            _post, summary, _meta = simulate_action_phase_rs(state, cfg, max_frames=200, safe=True)
            if int(summary.get("p2_breaches", 0)) != 1:
                return False
        return True
    except Exception:
        return False


class Layout:
    """Revalidated geometry, thresholds, and config capability flags for one live config."""

    def __init__(self, cfg):
        turret = cfg.stat(DF, False)
        wall = cfg.stat(FF, False)
        scout = cfg.stat(PI, False)
        demo = cfg.stat(EI, False)

        self.turret_range = finite_number(turret.attack_range, 0.0, lower=0.0)
        self.demo_range = finite_number(demo.attack_range, 0.0, lower=0.0)
        self.wall_hp = finite_number(wall.health, 0.0, lower=0.0)
        self.factory_available = _has_factory(cfg)

        # More demolisher outrange lets the line sit a little farther back.  The conversion is
        # board geometry, while the depth itself comes from the current unit ranges.
        outrange = max(0.0, self.demo_range - self.turret_range)
        line_depth = max(2, min(HALF - 3, int(math.ceil(outrange / max(0.5, self.turret_range * .75)))))
        self.siege_y = HALF - line_depth - 1
        self.siege_spawn_left = _nearest_edge(2, max(0, self.siege_y - 1))
        self.siege_spawn_right = _nearest_edge(3, max(0, self.siege_y - 1))
        # D4/O3's coupled legacy geometry is one edge step farther toward the corner than O1's
        # rear demo line: right opening -> left [4,9]-style launch, and vice versa.
        self.flanked_spawn_left = _nearest_edge(2, max(0, self.siege_y - 2))
        self.flanked_spawn_right = _nearest_edge(3, max(0, self.siege_y - 2))
        self.center_spawns = tuple(p for p in ((HALF - 1, 0), (HALF, 0)) if p in set(edge_tiles(2)) | set(edge_tiles(3)))

        # All MP/SP thresholds are expressed in current unit costs/income.  They are only
        # admission heuristics; the resolver still makes the authoritative affordability call.
        scout_cost = max(1e-9, finite_number(scout.cost_mp, 0.0, lower=0.0))
        demo_cost = max(1e-9, finite_number(demo.cost_mp, 0.0, lower=0.0))
        self.scout_wave_min = max(1, int(math.ceil(cfg.mp_income(0) / scout_cost)))
        self.demo_wave_min = max(1, int(math.ceil(cfg.mp_income(0) / demo_cost)))
        self.front_density_threshold = max(1, int(math.ceil(4.0 * self.turret_range)))
        self.reactive_turrets = max(1, int(math.ceil(max(1.0, self.wall_hp) / max(1.0, turret.dmg_mobile))))

        # D2: corner-anchored V.  The point of the V follows the current defensive reach instead
        # of assuming the old 3.5-tile turret range.
        point_y = max(3, min(HALF - 5, int(round(HALF - 1 - max(2.0, self.turret_range * 2.0)))))
        arm = []
        for y in range(HALF - 1, point_y - 1, -1):
            left = HALF - 1 - y
            arm.extend(((left, y), (2 * HALF - 1 - left, y)))
        self.funnel_walls = _legal_builds(arm)
        turret_tiles = []
        for x, y in self.funnel_walls:
            # One tile behind each arm wall, snapped through legality rather than assuming a
            # rectangle.  Sparse sampling keeps the early SP prefix useful.
            if (x + y) % 3 == 0:
                inward = x + 1 if x < HALF else x - 1
                turret_tiles.append((inward, max(0, y - 1)))
        self.funnel_turrets = _legal_builds(turret_tiles)

        # D1: a synthesized three-baffle serpentine.  Alternating live gaps force lateral travel
        # without sealing either spawn pocket.  Gap width expands only when the live wall HP makes
        # a single opening implausibly brittle; every result is then simulator-validated below.
        gap_width = max(1, min(3, int(math.ceil(max(1.0, demo.dmg_struct) / max(1.0, self.wall_hp)))))
        maze_rows = (max(3, self.siege_y), max(2, self.siege_y - 4), max(1, self.siege_y - 8))
        maze = []
        for n, y in enumerate(dict.fromkeys(maze_rows)):
            row = _lower_row(y)
            if not row:
                continue
            lo, hi = row[0][0], row[-1][0]
            if n % 2 == 0:
                gap_start = lo + max(1, (hi - lo) // 5)
            else:
                gap_start = hi - max(1, (hi - lo) // 5) - gap_width + 1
            gaps = set(range(gap_start, gap_start + gap_width))
            maze.extend((x, y) for x, _ in row if x not in gaps)
        self.maze_walls = _legal_builds(maze)
        self.maze_fast_valid = _maze_reaches_with_fast_sim(cfg, self.maze_walls)

        # O1's line uses every legal non-edge cell of the config-derived back row.  The open edge
        # remains the deploy stack, avoiding an accidental occupation of the legal spawn tile.
        my_edges = set(edge_tiles(2)) | set(edge_tiles(3))
        self.siege_walls = tuple(xy for xy in _lower_row(self.siege_y) if xy not in my_edges)


_LAYOUTS = {}


def revalidate(cfg):
    """Return geometry/thresholds recomputed from this live config (never legacy constants)."""
    key = id(cfg)
    layout = _LAYOUTS.get(key)
    if layout is None:
        layout = Layout(cfg)
        _LAYOUTS[key] = layout
    return layout


def _builds(unit, tiles):
    return [("build", unit, x, y) for x, y in tiles]


def _full_wave(board, unit, spawn, cap):
    stat = board.cfg.stat(unit, False)
    n = _affordable_pair(board.my_sp, board.my_mp, stat.cost_sp, stat.cost_mp, cap)
    return [("deploy", unit, spawn[0], spawn[1], n)] if n > 0 else []


def _least_damage_spawn(board, enemy_pred, candidates):
    walls = {(s.x, s.y) for s in board.my_structs}
    walls |= {(s.x, s.y) for s in (enemy_pred if enemy_pred is not None else board.opp_structs)}
    cov = lanes.turret_coverage(enemy_pred if enemy_pred is not None else board.opp_structs,
                                board.cfg, player=2)
    usable = [p for p in candidates if p not in walls]
    selected = lanes.least_damage_lane(walls, cov, usable)
    return selected[0] if selected is not None else candidates[0]


def _enemy_flank(board):
    """D4's exact catalog feature: wall=1, turret=6; return weak side and asymmetry."""
    weights = {FF: 1.0, DF: 6.0}
    left = sum(weights.get(s.t, 0.0) for s in board.opp_structs if s.x < HALF)
    right = sum(weights.get(s.t, 0.0) for s in board.opp_structs if s.x >= HALF)
    return ("left" if left <= right else "right"), abs(left - right)


def _adaptive_gap_ops(board, layout, open_flank=None):
    weak = open_flank or _enemy_flank(board)[0]
    # Config-filtered transcription of the adaptive-funnel archetype: a broad front wall with
    # an intentional weak-side aperture, six front turrets, a flank kill pocket, and shielded
    # inner turrets.  It is meaningfully different from D2's symmetric V and is re-opened only
    # through the gate's four-turn weak-flank reassessment.
    front = [(0, HALF - 1), (1, HALF - 1),
             *[(x, HALF - 1) for x in range(5, HALF - 2)],
             *[(x, HALF - 1) for x in range(HALF - 1, 2 * HALF - 5)],
             (2 * HALF - 2, HALF - 1), (2 * HALF - 1, HALF - 1)]
    # Enemy weak left means open our left-facing (x=4) exit, matching O3's right-side launch;
    # weak right opens x=23 and launches from the left.
    gap = (4, HALF - 1) if weak == "left" else (2 * HALF - 5, HALF - 1)
    seal_other = (2 * HALF - 5, HALF - 1) if weak == "left" else (4, HALF - 1)
    front = [xy for xy in front if xy != gap]
    front.append(seal_other)
    front_turrets = [(2, HALF - 1), (3, HALF - 1), (10, HALF - 1),
                     (17, HALF - 1), (24, HALF - 1), (25, HALF - 1)]
    flank_turrets = ([(2, 12), (3, 11), (3, 10)] if weak == "left"
                     else [(25, 12), (24, 11), (24, 10)])
    inner_turrets = [(17, 11), (6, 8), (10, 11), (15, 9), (12, 9), (15, 6), (12, 6)]
    supports = [(10, 10), (17, 10), (10, 8), (17, 8)]
    ops = [("rm", None, gap[0], gap[1])]
    ops += _builds(DF, _legal_builds(front_turrets + flank_turrets + inner_turrets))
    ops += _builds(FF, _legal_builds(front))
    ops += _builds(EF, _legal_builds(supports))
    # Upgrade inner shields and protected pocket turrets; resolver ignores unavailable upgrades.
    ops += [("upg", None, x, y) for x, y in _legal_builds(supports + flank_turrets)]
    return ops


def _reactive_ops(board, breaches, layout):
    """D3: most-common breach -> trace that enemy path -> high-y-first turret reinforcement."""
    if not breaches:
        return _builds(FF, layout.funnel_walls[: max(1, len(layout.funnel_walls) // 3)])
    common = Counter(tuple(p) for p in breaches).most_common(1)[0][0]
    walls = {(s.x, s.y) for s in board.my_structs} | {(s.x, s.y) for s in board.opp_structs}
    traces = []
    for spawn in lanes.enemy_spawn_tiles():
        if spawn in walls:
            continue
        path = lanes.scout_path(walls, spawn)
        distance = min((abs(x - common[0]) + abs(y - common[1]) for x, y in path), default=999)
        traces.append((distance, spawn, path))
    path = min(traces, key=lambda v: (v[0], v[1]))[2] if traces else []
    turrets, screens, seen = [], [], set(walls)
    for x, y in sorted(path, key=lambda p: (-p[1], p[0])):
        if y >= HALF or not _legal_build(x, y) or (x, y) in seen:
            continue
        turrets.append((x, y))
        seen.add((x, y))
        # A one-step-down screen is a path-aware, legal wall when it does not overwrite the
        # turret. It makes demolisher chip less able to erase the traced kill point.
        if _legal_build(x, y - 1) and (x, y - 1) not in seen:
            screens.append((x, y - 1))
            seen.add((x, y - 1))
        if len(turrets) >= layout.reactive_turrets:
            break
    return _builds(FF, screens) + _builds(DF, turrets)


def expert_rows(board, params, breaches, enemy_pred=None, open_flank=None):
    """Return labeled, real macro rows for every config-admissible expert.

    Labels intentionally start with the registered ExpertSet name.  This makes filtering exact
    and inspectable, rather than trying to infer a posture from an incidental action substring.
    """
    cfg, layout = board.cfg, revalidate(board.cfg)
    cap = mobile_cap(params)
    rows = []
    # O1 — wall line, then an all-affordable demolisher stack.
    rows.append(("siege+demolisher_line", _builds(FF, layout.siege_walls),
                 _full_wave(board, EI, layout.siege_spawn_right, cap)))
    # O2 — full scout wave from the current lower-damage center lane.
    scout_spawn = _least_damage_spawn(board, enemy_pred, layout.center_spawns)
    rows.append(("scout_rush+least_damage_wave", [], _full_wave(board, PI, scout_spawn, cap)))
    # O3/D4 coupling: defensive gap points at weak enemy flank; demolishers launch from opposite.
    weak = open_flank or _enemy_flank(board)[0]
    opposite = layout.flanked_spawn_right if weak == "left" else layout.flanked_spawn_left
    rows.append(("siege_flanked+gap_demo", _adaptive_gap_ops(board, layout, weak),
                 _full_wave(board, EI, opposite, cap)))
    # D1 — only admit the synthesized wall maze after the Rust/Python fast action simulator says
    # both representative enemy paths still reach their target edge.
    if layout.maze_fast_valid:
        rows.append(("maze+serpentine_demo", _builds(FF, layout.maze_walls),
                     _full_wave(board, EI, layout.siege_spawn_right, cap)))
    # D2 — V defense with a small scout pressure row, plus a hold row for early-turn stall.
    vops = _builds(FF, layout.funnel_walls) + _builds(DF, layout.funnel_turrets)
    rows.append(("funnel_v+hold", vops, []))
    rows.append(("funnel_v+scout_wave", vops, _full_wave(board, PI, scout_spawn, cap)))
    # D3 — breach counter/path trace/reinforce and a defensive intercept option.
    reactive = _reactive_ops(board, breaches, layout)
    interceptor = _full_wave(board, SI, layout.center_spawns[0], min(cap, max(1, layout.scout_wave_min)))
    rows.append(("reactive+path_reinforce", reactive, interceptor))
    # D4 — keep a hold and its coupled demolisher plan so G3 can distinguish waiting from firing.
    adaptive = _adaptive_gap_ops(board, layout, weak)
    rows.append(("adaptive_gap+hold", adaptive, []))
    rows.append(("adaptive_gap+opposite_demo", adaptive, _full_wave(board, EI, opposite, cap)))
    # E1 — intentional self-disabling stub.  There is no safe Factory type in the six-unit
    # adapter; when a live config exposes one, this stays a no-op until a Factory adapter is added.
    if layout.factory_available:
        rows.append(("economy+factory_unavailable_stub", [], []))
    return rows


def public_features(board, breaches):
    """Config-relative public-state features used by the gate and debug traces."""
    layout = revalidate(board.cfg)
    front = sum(1 for s in board.opp_structs if s.y in (HALF, HALF + 1) and s.t in (FF, DF))
    weak, asym = _enemy_flank(board)
    scout = board.cfg.stat(PI, False)
    demo = board.cfg.stat(EI, False)
    scout_aff = _affordable_pair(board.my_sp, board.my_mp, scout.cost_sp, scout.cost_mp, mobile_cap_dummy())
    demo_aff = _affordable_pair(board.my_sp, board.my_mp, demo.cost_sp, demo.cost_mp, mobile_cap_dummy())
    # Hidden enemy mobiles are not observable.  A single normal income tick is therefore not a
    # "rush" signal; use actual prior breaches, or an after-warmup MP bank large enough for three
    # config-sized waves.  This avoids pathological turn-zero reactive overbuilding.
    rush_cost = max(scout.cost_mp * 3.0 * layout.scout_wave_min,
                    board.cfg.mp_income(board.turn) * 3.0)
    repeated_breaches = max(Counter(tuple(p) for p in breaches).values(), default=0)
    # One or two probes are common even in a healthy game.  Declare a rush only after a repeated
    # same-lane breach signature, so D3 protects the important lane without consuming the entire
    # early-game portfolio in response to harmless scouting.
    rush = repeated_breaches >= 4 or (board.turn >= 4 and board.opp_mp >= rush_cost)
    return {
        "front_density": front, "front_threshold": layout.front_density_threshold,
        "weak_flank": weak, "flank_asymmetry": asym, "rush": rush,
        "repeat_breaches": repeated_breaches,
        "mp": round(float(board.my_mp), 2), "scout_affordable": scout_aff,
        "demo_affordable": demo_aff, "maze_valid": layout.maze_fast_valid,
        "factory": layout.factory_available,
    }


def mobile_cap_dummy():
    """A generous cap for a feature-only affordability probe; actual resolution uses params."""
    return 160
