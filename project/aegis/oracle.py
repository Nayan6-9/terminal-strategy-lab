"""oracle.py -- custom single-lane action-phase frame simulator (DESIGN section 4.3).

A deterministic, stdlib, correctly-signed per-lane sim. Given the deploy-phase board
(pending-removal tiles treated SOLID), a spawn tile, a unit type and a count, it
predicts how many of our units breach and how much damage/SP we net -- using the EXACT
targeting chain (GAME_SPEC section 1.5) and the CORRECT per-turret damage (base turret
takes 3 frames to kill a 15-HP scout, upgraded turret 1 frame). This is the fix for the
old winner's "1 kill/turret/frame regardless of upgrade" over-count.

WHAT IT MODELS (DESIGN section 4.3):
  1. Exact pathing (pathing.find_path, recomputed as the board changes under SD).
  2. Per-frame enemy-turret damage to our column via the exact targeting chain + range
     test dist < attackRange + hit_radius, using each turret's actual (base/upg) damage.
  3. Unit movement by speed (scout 1 tile/frame, demo every 2, interceptor every 4).
  4. Breach on target-edge contact -> unit leaves the fight (exposure < full path).
  5. Our support shields applied on entry to a support's range.
  6. Self-destruct: non-edge endpoint with steps >= sd_steps -> SD hits adjacent
     structures (opens the first wall crack only).

WHAT IT IGNORES (covered by the +1-frame safety buffer):
  * mid-frame structure destruction beyond the first SD crack; reactive enemy
    interceptors at our exit chute; Q1 within-frame ordering (shield-vs-attack etc).

The safety-buffer launch rule: give every ENGAGED enemy turret one bonus frame of fire
before deciding to launch. This hedges the ignored factors with a single knob
(SAFETY_BUFFER_FRAMES).
"""

import math
import time

import pathing


class WaveResult(object):
    __slots__ = ("breaches", "enemy_hp_dealt", "my_sp_gain", "units_lost",
                 "units_spawned", "mp_spent", "reached_edge_any", "self_destructs")

    def __init__(self):
        self.breaches = 0
        self.enemy_hp_dealt = 0
        self.my_sp_gain = 0
        self.units_lost = 0
        self.units_spawned = 0
        self.mp_spent = 0.0
        self.reached_edge_any = False
        self.self_destructs = 0


class _SimStructure(object):
    """A mutable copy of an enemy structure for the sim (we only damage enemy
    structures via SD; enemy turrets are read-only shooters)."""
    __slots__ = ("x", "y", "unit_type", "upgraded", "hp", "attack_range",
                 "damage_walker", "is_turret", "is_support",
                 "shield_range", "shield_per_unit", "shield_ybonus", "alive")

    def __init__(self, x, y, unit_type, upgraded, hp, cfg):
        self.x = x
        self.y = y
        self.unit_type = unit_type
        self.upgraded = upgraded
        self.hp = hp
        self.alive = True
        self.is_turret = (unit_type == cfg.TURRET)
        self.is_support = (unit_type == cfg.SUPPORT)
        if self.is_turret:
            self.attack_range = cfg.turret_rng_up if upgraded else cfg.turret_rng
            self.damage_walker = cfg.turret_dmg_up if upgraded else cfg.turret_dmg
        else:
            self.attack_range = 0.0
            self.damage_walker = 0
        if self.is_support:
            self.shield_range = cfg.support_rng_up if upgraded else cfg.support_rng
            self.shield_per_unit = cfg.support_shield_up if upgraded else cfg.support_shield
            self.shield_ybonus = cfg.support_ybonus_up if upgraded else cfg.support_ybonus
        else:
            self.shield_range = 0.0
            self.shield_per_unit = 0
            self.shield_ybonus = 0


class _SimMobile(object):
    """One of OUR mobile units marching down the lane."""
    __slots__ = ("x", "y", "hp", "max_hp", "path", "path_idx", "steps_taken",
                 "alive", "breached", "shielded_by", "self_destructed")

    def __init__(self, start, hp, path):
        self.x = start[0]
        self.y = start[1]
        self.hp = hp
        self.max_hp = hp
        self.path = path
        self.path_idx = 0
        self.steps_taken = 0
        self.alive = True
        self.breached = False
        self.shielded_by = set()
        self.self_destructed = False


class Oracle(object):
    def __init__(self, cfg, params):
        self.cfg = cfg
        self.p = params
        self._deadline = None  # wall-clock guard (epoch ms)

    # ------------------------------------------------------------- board snapshot
    def snapshot_board(self, game_state):
        """Build the sim board from the live GameState. Enemy structures become
        _SimStructure (mutable). ``blocked`` set covers BOTH players' stationary units
        (pending-removal treated SOLID -- they are still on the map this turn)."""
        cfg = self.cfg
        gm = game_state.game_map
        enemy_structs = []
        blocked = set()
        for loc in list(gm):
            x, y = loc
            for unit in gm[x, y]:
                if unit.stationary:
                    blocked.add((x, y))
                    if unit.player_index == 1:
                        enemy_structs.append(_SimStructure(
                            x, y, unit.unit_type, unit.upgraded, unit.health, cfg))
        return blocked, enemy_structs

    def _blocked_fn(self, blocked_set):
        def bf(x, y):
            return (x, y) in blocked_set
        return bf

    # ---------------------------------------------------------------- main sim
    def simulate_wave(self, blocked_set, enemy_structs, spawn, unit_type, count,
                      our_supports=None, safety_buffer=0):
        """Simulate ``count`` units of ``unit_type`` launched from ``spawn``.

        Args:
            blocked_set:  set of (x,y) with stationary units (pending-removal SOLID).
            enemy_structs: list of _SimStructure (enemy turrets = shooters, supports
                           irrelevant, walls = SD targets). Fresh copies per call.
            spawn:        [x,y] spawn tile.
            unit_type:    shorthand.
            count:        number of units.
            our_supports: list of (x,y,upgraded) for OUR supports that shield the lane.
            safety_buffer: extra turret-fire frames per engaged turret (the hedge).

        Returns: WaveResult.
        """
        cfg = self.cfg
        res = WaveResult()
        res.units_spawned = count
        res.mp_spent = count * cfg.cost[unit_type][1]
        if count <= 0:
            return res

        target_edge = pathing.target_edge_for(spawn)
        bf = self._blocked_fn(blocked_set)
        path = pathing.find_path(bf, spawn, target_edge)
        if not path:
            # blocked spawn -> nothing happens
            return res

        reaches_edge = pathing.path_reaches_edge(path, target_edge)
        unit_hp = self._unit_hp(unit_type)
        speed = self._unit_speed(unit_type)
        move_period = self._move_period(speed)  # frames per tile step

        # all units share one path (single-lane); they occupy the column in a line.
        units = [_SimMobile(spawn, unit_hp, path) for _ in range(count)]

        # precompute enemy turrets (shooters) and their ranges
        turrets = [s for s in enemy_structs if s.is_turret and s.alive]

        # our supports as light shield emitters
        supports = our_supports or []

        # extra-fire accounting for the safety buffer: give each engaged turret
        # `safety_buffer` bonus frames by extending each unit's effective exposure.
        # We implement this by letting turrets fire `safety_buffer` extra frames on
        # the frame a unit would otherwise breach/exit.

        max_frames = self._max_frames(path, move_period, count)
        frame = 0
        alive_units = count
        # index of the lead unit's position along path is tracked per unit.
        while frame <= max_frames and alive_units > 0:
            # 1) SHIELDS on entry (apply once per support per unit)
            self._apply_shields(units, supports)
            # 2) enemy turret fire this frame (exact targeting chain)
            self._turret_fire(turrets, units, cfg)
            # recompute alive
            alive_units = sum(1 for u in units if u.alive and not u.breached
                              and not u.self_destructed)
            # 3) movement (only on move frames)
            if frame % move_period == 0:
                self._advance(units, path, target_edge, reaches_edge, cfg,
                              blocked_set, enemy_structs, res, bf, unit_type)
            alive_units = sum(1 for u in units if u.alive and not u.breached
                              and not u.self_destructed)
            frame += 1

        # safety buffer: charge each still-relevant engagement one extra fire round.
        if safety_buffer > 0:
            for _ in range(safety_buffer):
                self._turret_fire(turrets, units, cfg)

        # tally
        for u in units:
            if u.breached:
                res.breaches += 1
            elif not u.alive:
                res.units_lost += 1
        res.enemy_hp_dealt = res.breaches  # 1 HP per breach
        res.my_sp_gain = res.breaches * cfg.metal_for_breach
        res.reached_edge_any = res.breaches > 0
        return res

    # ------------------------------------------------------------- sub-steps
    def _apply_shields(self, units, supports):
        cfg = self.cfg
        for u in units:
            if not u.alive or u.breached:
                continue
            for si, (sx, sy, upg) in enumerate(supports):
                if si in u.shielded_by:
                    continue
                srange = cfg.support_rng_up if upg else cfg.support_rng
                d = math.sqrt((u.x - sx) ** 2 + (u.y - sy) ** 2)
                if d < srange + cfg.hit_radius:
                    if upg:
                        amt = cfg.support_shield_up + cfg.support_ybonus_up * u.y
                    else:
                        amt = cfg.support_shield
                    u.hp += amt
                    u.shielded_by.add(si)

    def _turret_fire(self, turrets, units, cfg):
        """Each enemy turret fires once this frame at its target (exact chain)."""
        live = [u for u in units if u.alive and not u.breached and not u.self_destructed]
        if not live:
            return
        for t in turrets:
            if not t.alive:
                continue
            target = self._select_target(t, live, cfg)
            if target is not None:
                target.hp -= t.damage_walker
                if target.hp <= 0:
                    target.alive = False
                    # rebuild live list lazily: cheap to just filter next turret
                    live = [u for u in live if u.alive]
                    if not live:
                        break

    def _select_target(self, turret, live_units, cfg):
        """Exact targeting chain (GAME_SPEC section 1.5) for an ENEMY turret (player 2)
        firing at OUR mobile units. Priority:
            in-range -> (mobile>stationary N/A, all our units mobile) -> nearest ->
            lowest HP -> least-advanced (enemy attacker prefers HIGHER y = closest to
            their own top edge) -> furthest from x-center.
        Range test: dist < attackRange + hit_radius (Euclidean)."""
        best = None
        best_dist = float("inf")
        best_hp = float("inf")
        best_y = -1  # enemy attacker prefers HIGHER y (least-advanced into their half)
        best_xdist = -1.0
        rng = turret.attack_range + cfg.hit_radius
        for u in live_units:
            d = math.sqrt((turret.x - u.x) ** 2 + (turret.y - u.y) ** 2)
            if d >= rng:
                continue
            take = False
            if best is None:
                take = True
            else:
                if d < best_dist:
                    take = True
                elif d > best_dist:
                    continue
                elif u.hp < best_hp:
                    take = True
                elif u.hp > best_hp:
                    continue
                elif u.y > best_y:  # enemy prefers higher-y (least advanced)
                    take = True
                elif u.y < best_y:
                    continue
                else:
                    xd = abs(13.5 - u.x)
                    if xd > best_xdist:
                        take = True
                    else:
                        continue
            if take:
                best = u
                best_dist = d
                best_hp = u.hp
                best_y = u.y
                best_xdist = abs(13.5 - u.x)
        return best

    def _advance(self, units, path, target_edge, reaches_edge, cfg,
                 blocked_set, enemy_structs, res, bf, unit_type):
        for u in units:
            if not u.alive or u.breached or u.self_destructed:
                continue
            nxt = u.path_idx + 1
            if nxt < len(u.path):
                u.path_idx = nxt
                u.x, u.y = u.path[nxt][0], u.path[nxt][1]
                u.steps_taken += 1
                # breach if we stepped onto an edge tile of the target edge
                if reaches_edge and self._on_edge(u.x, u.y, target_edge):
                    u.breached = True
            else:
                # reached path endpoint. If it's not an edge -> self-destruct.
                if not reaches_edge:
                    if u.steps_taken >= cfg.sd_steps:
                        u.self_destructed = True
                        res.self_destructs += 1
                        self._self_destruct(u, enemy_structs, cfg, res, unit_type)
                    else:
                        # blocked early, no SD -> just dies inert
                        u.alive = False
                else:
                    # endpoint is an edge tile already counted as breach above
                    u.breached = True

    def _self_destruct(self, unit, enemy_structs, cfg, res, unit_type):
        """Model SD hitting adjacent enemy structures (opens the first wall crack).

        sd_dmg is keyed by shorthand: use the EXACT SD magnitude of the wave's unit type
        (scout 15, demo 5, interceptor 40) -- not the max over all types (which would
        over-count SD for a scout/demo wave)."""
        sd = cfg.sd_dmg.get(unit_type, 0)
        rng = cfg.sd_range + cfg.hit_radius
        for s in enemy_structs:
            if not s.alive:
                continue
            d = math.sqrt((s.x - unit.x) ** 2 + (s.y - unit.y) ** 2)
            if d < rng:
                s.hp -= sd
                if s.hp <= 0:
                    s.alive = False

    def _on_edge(self, x, y, edge):
        for e in pathing.edge_locations(edge):
            if e[0] == x and e[1] == y:
                return True
        return False

    # ------------------------------------------------------------- helpers
    def _unit_hp(self, unit_type):
        cfg = self.cfg
        if unit_type == cfg.SCOUT:
            return cfg.scout_hp
        if unit_type == cfg.DEMOLISHER:
            return cfg.demo_hp
        if unit_type == cfg.INTERCEPTOR:
            return cfg.intcp_hp
        return cfg.scout_hp

    def _unit_speed(self, unit_type):
        cfg = self.cfg
        if unit_type == cfg.SCOUT:
            return cfg.scout_speed
        if unit_type == cfg.DEMOLISHER:
            return cfg.demo_speed
        if unit_type == cfg.INTERCEPTOR:
            return cfg.intcp_speed
        return cfg.scout_speed

    def _move_period(self, speed):
        """Frames per tile: a unit moves once every 1/speed frames. speed 1->1,
        0.5->2, 0.25->4."""
        if speed <= 0:
            return 1
        return max(1, int(round(1.0 / speed)))

    def _max_frames(self, path, move_period, count):
        # worst case: full path length in moves * period + buffer for the trailing
        # unit in the column (they queue up), + a small pad.
        return (len(path) + count) * move_period + move_period + 2

    # ------------------------------------------------------------- Q-DEF
    def q_def_predict(self, blocked_set, enemy_mix):
        """Role-swapped prediction: given the enemy's last-observed mix (list of
        (shorthand, [x,y] spawn)), return the set of tiles their next wave occupies
        earliest (a chokepoint) so we can place interceptors there.

        Cheap: just path each observed enemy spawn to ITS target edge and return the
        early tiles of the path. Returns a list of [x,y] chokepoint candidates ordered
        by how early they appear on enemy paths (deduped)."""
        bf = self._blocked_fn(blocked_set)
        tile_first_frame = {}
        for sh, spawn in enemy_mix:
            # enemy paths from their spawn to their target edge (same geometry fn).
            te = pathing.target_edge_for(spawn)
            path = pathing.find_path(bf, spawn, te)
            if not path:
                continue
            speed = self._unit_speed(sh)
            period = self._move_period(speed)
            for i, tile in enumerate(path):
                frame = i * period
                key = (int(tile[0]), int(tile[1]))
                if key not in tile_first_frame or frame < tile_first_frame[key]:
                    tile_first_frame[key] = frame
        # order tiles by earliest frame; return only OUR-side tiles (y < 14) so we can
        # actually intercept before they breach us.
        ours = [(f, xy) for xy, f in tile_first_frame.items() if xy[1] < 14]
        ours.sort(key=lambda t: (t[0], t[1]))
        return [list(xy) for _f, xy in ours]

    # ------------------------------------------------------------- wall-clock guard
    def set_deadline(self, budget_ms):
        self._deadline = time.time() * 1000.0 + budget_ms

    def past_deadline(self):
        if self._deadline is None:
            return False
        return (time.time() * 1000.0) >= self._deadline
