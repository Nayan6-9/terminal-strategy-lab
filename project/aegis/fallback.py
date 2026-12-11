"""fallback.py -- pure heuristic turn (DESIGN section 6.3).

Used when the main strategy (or the Oracle) raises, and as the certified-attack routine
for DEGRADED mode (algo_strategy). It must NEVER raise: every call is wrapped so a
fallback exception still cannot prevent submit_turn(). It:

  * rebuilds the T0 skeleton on any dead skeleton tile (cheap, no sim),
  * runs the section-3 defense build queue (best-effort),
  * then -- on a ~BANK_TURNS cadence and iff MP >= BURST_FLOOR*cost -- dumps
    floor(MP / cost[PI]) scouts into the best GENUINELY-OPEN launch corridor. The old
    ``enemy_health < my_health`` gate is REMOVED: against a turtle we are usually behind
    or even on HP, so requiring an HP lead meant the fallback NEVER attacked (the loss
    pathology -- zero waves for a whole game). We attack on cadence regardless of HP.

Pathing IS used for the corridor check (a single find_path per candidate spawn) so we
never spawn into a self-destruct wall; still stdlib-only, no Oracle, no board iteration
beyond attempt_* calls + the corridor check.
"""

import gamelib

import pathing


# Skeleton tiles kept identical to DefensePlanner so fallback rebuilds the same frame
# (DESIGN2 sec 2 opening book: 3 throat + 2 flank turrets, flank-walled central funnel).
_SKELETON_TURRETS = [[11, 11], [13, 11], [16, 11], [3, 12], [24, 12]]
_SKELETON_WALLS = [[0, 13], [1, 13], [2, 13], [25, 13], [26, 13], [27, 13],
                   [7, 13], [8, 13], [19, 13], [20, 13],
                   [10, 12], [12, 12], [14, 12], [17, 12]]
_PRIMARY_CORNER_LEFT = [13, 0]
_PRIMARY_CORNER_RIGHT = [14, 0]
# Corner-plug walls whose removal can open an EDGE corridor for the exit-side spawn
# (mirror AttackPlanner.CORNER_PLUG_*): a [13,0] launch exits RIGHT, a [14,0] exits LEFT.
_CORNER_PLUG_LEFT = [[1, 13], [0, 13], [2, 13]]
_CORNER_PLUG_RIGHT = [[26, 13], [27, 13], [25, 13]]


def heuristic_turn(game_state, cfg, params, attack_side="left", board_reader=None):
    """Best-effort defensive turn. Returns nothing -- it mutates game_state's stacks
    via attempt_* calls. Guaranteed not to raise (all failures swallowed).

    ``board_reader`` (optional) carries the launch cadence across turns so the fallback
    fires on a ~BANK_TURNS rhythm rather than every turn (decay-optimal) and coordinates
    the corridor hold with the defense planner. Absent it, we fire every turn we can."""
    try:
        _rebuild_skeleton(game_state, cfg)
    except Exception as e:
        gamelib.debug_write("fallback: skeleton rebuild failed: {}".format(e))

    try:
        _defensive_fill(game_state, cfg)
    except Exception as e:
        gamelib.debug_write("fallback: defensive fill failed: {}".format(e))

    try:
        certified_attack(game_state, cfg, params, attack_side, board_reader)
    except Exception as e:
        gamelib.debug_write("fallback: certified attack failed: {}".format(e))


def _rebuild_skeleton(game_state, cfg):
    for loc in _SKELETON_TURRETS:
        game_state.attempt_spawn(cfg.TURRET, loc)
    for loc in _SKELETON_WALLS:
        game_state.attempt_spawn(cfg.WALL, loc)


def _defensive_fill(game_state, cfg):
    # spend leftover SP on corner-wall armor then extra funnel walls (cheap, robust).
    # NOTE: we do NOT upgrade turrets here -- upgrading shrinks range 4.5->3.5 and loses
    # demolisher parity (DESIGN2 3.1); the fallback stays range-safe.
    for loc in [[0, 13], [27, 13]]:
        u = game_state.contains_stationary_unit(loc)
        if u and u.player_index == 0 and not u.upgraded:
            game_state.attempt_upgrade(loc)
    for loc in [[9, 12], [18, 12], [4, 11], [23, 11]]:
        if not game_state.contains_stationary_unit(loc):
            game_state.attempt_spawn(cfg.WALL, loc)


# ------------------------------------------------------------------ certified attack
def certified_attack(game_state, cfg, params, attack_side="left", board_reader=None):
    """A SIMPLE, sim-free, never-empty attack routine (DESIGN2 4.5/4.6 certified path).

    Cadence: fire, then bank ~BANK_TURNS turns (decay-optimal 77% retention). No HP-lead
    gate -- we attack a turtle whether or not we are ahead. Each fire:
      * pick a spawn corner whose path GENUINELY reaches an edge on the current board;
      * if BOTH corners self-destruct (sealed box), RM the minimal pathing-verified
        corner-plug set so a corridor opens NEXT turn (and hold it open), then bank this
        turn (the wall is still solid this turn -- removal is gone-NEXT, DESIGN2 4.6);
      * else dump floor(MP / scout_cost) scouts into the open corridor.
    """
    mp = game_state.get_resource(game_state.MP, 0)
    scout_cost = cfg.cost[cfg.SCOUT][1]
    if scout_cost <= 0:
        return
    floor_mp = params.get("BURST_FLOOR", 3) * scout_cost
    if mp < floor_mp:
        return

    # cadence: bank BANK_TURNS turns after a launch (tracked on the board_reader if present).
    bank_turns = params.get("BANK_TURNS", 3)
    last_launch = getattr(board_reader, "_fb_last_launch_turn", -999) if board_reader else -999
    if (game_state.turn_number - last_launch) < bank_turns:
        return

    primary = _PRIMARY_CORNER_LEFT if attack_side == "left" else _PRIMARY_CORNER_RIGHT
    secondary = _PRIMARY_CORNER_RIGHT if attack_side == "left" else _PRIMARY_CORNER_LEFT

    # find an already-open corridor first.
    open_spawn = None
    for spawn in (primary, secondary):
        if _corridor_reaches_edge(game_state, spawn):
            open_spawn = spawn
            break

    if open_spawn is None:
        # both sealed -> RM the minimal plug that opens one; bank this turn (gone-NEXT).
        for spawn in (primary, secondary):
            walls = _corridor_open_plan(game_state, cfg, spawn)
            if walls:
                for w in walls:
                    game_state.attempt_remove(w)
                if board_reader is not None:
                    board_reader.hold_open_tiles = set((w[0], w[1]) for w in walls)
                return
        return  # nothing openable -> nothing to launch

    num = int(mp // scout_cost)
    if num >= 1:
        game_state.attempt_spawn(cfg.SCOUT, open_spawn, num)
        if board_reader is not None:
            board_reader._fb_last_launch_turn = game_state.turn_number
            board_reader.hold_open_tiles = set()  # release the hold -> defense re-plugs


def _blocked_snapshot(game_state):
    blocked = set()
    gm = game_state.game_map
    for loc in list(gm):
        x, y = loc
        for u in gm[x, y]:
            if u.stationary:
                blocked.add((x, y))
                break
    return blocked


def _corridor_reaches_edge(game_state, spawn):
    if game_state.contains_stationary_unit(spawn):
        return False
    blocked = _blocked_snapshot(game_state)
    te = pathing.target_edge_for(spawn)

    def bf(x, y):
        if not game_state.game_map.in_arena_bounds([x, y]):
            return True
        return (x, y) in blocked

    path = pathing.find_path(bf, spawn, te)
    return bool(path and pathing.path_reaches_edge(path, te))


def _exit_side_plug(spawn):
    te = pathing.target_edge_for(spawn)
    if te in (pathing.TOP_RIGHT, pathing.BOTTOM_RIGHT):
        return _CORNER_PLUG_RIGHT
    return _CORNER_PLUG_LEFT


def _corridor_open_plan(game_state, cfg, spawn):
    """Minimal ordered list of OUR corner-plug walls that pathing proves opens an edge
    corridor for ``spawn`` post-removal, or None. Mirrors AttackPlanner._corridor_open_plan."""
    blocked = _blocked_snapshot(game_state)
    te = pathing.target_edge_for(spawn)
    removable = []
    for wall in _exit_side_plug(spawn):
        u = game_state.contains_stationary_unit(wall)
        if not (u and u.player_index == 0 and u.unit_type == cfg.WALL
                and not getattr(u, "pending_removal", False)):
            continue
        removable.append(wall)
        test = set(blocked)
        for w in removable:
            test.discard((w[0], w[1]))

        def bf(x, y, bs=test):
            if not game_state.game_map.in_arena_bounds([x, y]):
                return True
            return (x, y) in bs

        path = pathing.find_path(bf, spawn, te)
        if path and pathing.path_reaches_edge(path, te):
            return list(removable)
    return None
