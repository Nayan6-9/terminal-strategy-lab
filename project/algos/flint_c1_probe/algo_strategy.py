"""FLINT-C1 v4.10-PROBE — isolated test of 2 flank_flood fixes (algos/flint_c1 untouched).

Probe deltas vs v4.10: (1) Plan D gated on path damage < 25 (a path existing
!= survivable; ungated it bleeds every MP bank into the turret row and stops
Plan A demos); (2) [20,7]/[7,7] hoisted into the corners-first turret group
(covers the (6,7)/(19,5) slide band that flank plugs deflect floods onto).

Base: FLINT-C1 v4.10 — v4.8 shelf + minimal playbook (scout-lean, anti-scout ints).

Ranked 9-3 (flint_v4.7): 0-breach losses leaked (20,6)/(7,6); shelf gaps at
x=23-25 from T0 turrets on shelf tiles; timeout vs support-heaps.

Keep v4.7 offense (32-0 gate). Add only:
  1. Never park turrets on shelf tiles (even pre-wall_mode)
  2. Early [20,6]/[7,6] plugs after supports (not before)
  3. Rebuild/clear shelf blockers each wall-mode turn
  4. Faster non-wall scouts + siege if edge path sealed late
  5. Don't let interceptors eat demo MP
"""

from __future__ import annotations

import json
import traceback

import gamelib


class AlgoStrategy(gamelib.AlgoCore):
    CORNER_WALLS = [[0, 13], [1, 13], [26, 13], [27, 13], [2, 13], [25, 13]]
    FLANK_WALLS = [[20, 6], [21, 6], [19, 6], [7, 6], [8, 6]]

    DEF_TURRETS = [
        # Corners first — ranked scout floods melt these before flanks
        [1, 12], [2, 12], [26, 12], [25, 12],
        [3, 12], [24, 12], [2, 11], [25, 11],
        [20, 7], [7, 7],  # slide-band cover: floods deflected off the plugs land (19,5)/(6,7)
        [4, 12], [23, 12], [5, 12], [22, 12], [6, 12], [21, 12],
        [3, 11], [4, 11], [5, 11], [24, 11],
        # Throat
        [7, 12], [8, 12], [9, 12], [10, 12], [11, 12], [12, 12],
        [15, 12], [16, 12], [17, 12], [18, 12], [19, 12], [20, 12],
        [7, 11], [9, 11], [11, 11],
        # Mid-flank depth — ranked (20,6)/(7,6)/(19,5)
        [20, 8], [21, 8], [19, 8], [20, 7], [21, 7], [19, 9], [21, 9],
        [18, 8], [20, 6], [19, 6], [7, 8], [8, 8], [6, 8], [7, 7], [7, 6], [6, 7],
    ]

    SHELF_WALLS = [[x, 11] for x in range(25, 13, -1)]
    SHELF_SET = {(x, 11) for x in range(14, 26)}
    SUPPORTS = [[23, 9], [22, 9], [21, 9], [22, 8], [21, 8], [20, 9]]
    DEMO_SPAWNS = [[24, 10], [23, 10]]
    SAFE_LAUNCHES = [[13, 0], [14, 0], [16, 2], [11, 2]]

    BANK_DEMO = 3
    BANK_SCOUT = 2
    MIN_DEMOS = 4
    MIN_SCOUTS = 8
    FORCE_MP = 14
    INTERCEPTOR_CAP = 3
    INTERCEPTOR_WINDOW = 3
    TURRET_WALL_THRESH = 10

    def __init__(self):
        super().__init__()
        self.scored_on = []
        self.last_attack_turn = -99
        self.last_breach_turn = -99
        self.last_score_turn = -99
        self._scored_len = 0
        self._our_scores = 0
        self._our_scores_seen = 0
        self._enemy_edges = None
        self._wall_mode = False
        self._siege_mode = False
        self._demo_waves = 0
        self._demo_waves_at_score = 0

    def on_game_start(self, config):
        self.config = config
        ui = config["unitInformation"]
        self.WALL = ui[0]["shorthand"]
        self.SUPPORT = ui[1]["shorthand"]
        self.TURRET = ui[2]["shorthand"]
        self.SCOUT = ui[3]["shorthand"]
        self.DEMOLISHER = ui[4]["shorthand"]
        self.INTERCEPTOR = ui[5]["shorthand"]
        self.turret_dmg = float(ui[2].get("attackDamageWalker", 5))
        self.turret_dmg_up = float(ui[2].get("upgrade", {}).get("attackDamageWalker", 16))
        self.scout_cost = float(ui[3].get("cost2", 1))
        self.demo_cost = float(ui[4].get("cost2", 2))
        self.int_cost = float(ui[5].get("cost2", 1))
        gamelib.debug_write("FLINT-C1 v4.10-probe")

    def on_turn(self, turn_state):
        gs = gamelib.GameState(self.config, turn_state)
        gs.suppress_warnings(True)
        try:
            if len(self.scored_on) > self._scored_len:
                self.last_breach_turn = max(0, gs.turn_number - 1)
                self._scored_len = len(self.scored_on)
            if self._our_scores > self._our_scores_seen:
                self.last_score_turn = max(0, gs.turn_number - 1)
                self._our_scores_seen = self._our_scores
                self._demo_waves_at_score = self._demo_waves

            enemy_turrets, sealed = self._scan_enemy(gs)
            if enemy_turrets >= self.TURRET_WALL_THRESH:
                self._wall_mode = True
            elif enemy_turrets < 5:
                self._wall_mode = False

            # Late sealed support-heaps → treat as siege (don't wait forever)
            if sealed and gs.turn_number >= 6 and self._enemy_structure_count(gs) >= 16:
                self._siege_mode = True
            elif not sealed and enemy_turrets < 5:
                self._siege_mode = False

            wall_mode = self._wall_mode
            siege = wall_mode or self._siege_mode

            for loc in self.CORNER_WALLS:
                gs.attempt_spawn(self.WALL, loc)
                gs.attempt_upgrade(loc)

            if siege:
                self._build_shelf(gs)
                for loc in self.SUPPORTS:
                    gs.attempt_spawn(self.SUPPORT, loc)
                    gs.attempt_upgrade(loc)
            else:
                self._clear_shelf_blockers(gs)

            # Flank plugs AFTER supports so offense isn't starved
            for loc in self.FLANK_WALLS:
                gs.attempt_spawn(self.WALL, loc)
                gs.attempt_upgrade(loc)

            for loc in self.DEF_TURRETS:
                if self._is_shelf_tile(loc):
                    continue
                if siege and loc[1] == 10 and loc[0] >= 14:
                    continue
                gs.attempt_spawn(self.TURRET, loc)
            for loc in self.DEF_TURRETS:
                if self._is_shelf_tile(loc):
                    continue
                gs.attempt_upgrade(loc)

            self._reactive(gs, siege)
            self._attack(gs, siege, enemy_turrets, sealed)
        except Exception:
            gamelib.debug_write("FLINT error:\n" + traceback.format_exc())
            try:
                for loc in self.DEF_TURRETS[:8]:
                    if not self._is_shelf_tile(loc):
                        gs.attempt_spawn(self.TURRET, loc)
                sp = self._demo_spawn(gs)
                if sp:
                    gs.attempt_spawn(self.DEMOLISHER, sp, 1000)
            except Exception:
                pass
        finally:
            try:
                gs.submit_turn()
            except Exception as e:
                gamelib.debug_write("FLINT submit failed: {}".format(e))

    def on_action_frame(self, turn_string):
        if "breach" not in turn_string:
            return
        try:
            state = json.loads(turn_string)
            for breach in state.get("events", {}).get("breach", ()):
                if len(breach) < 5:
                    continue
                loc = breach[0]
                if breach[4] == 2:
                    self.scored_on.append([int(loc[0]), int(loc[1])])
                elif breach[4] == 1:
                    self._our_scores += 1
        except Exception:
            pass

    def _is_shelf_tile(self, loc):
        return (loc[0], loc[1]) in self.SHELF_SET

    def _clear_shelf_blockers(self, gs):
        for loc in self.SHELF_WALLS:
            if not gs.game_map.in_arena_bounds(loc):
                continue
            if not gs.contains_stationary_unit(loc):
                continue
            cell = gs.game_map[loc[0], loc[1]]
            if not cell:
                continue
            u = cell[0]
            if u.player_index == 0 and u.unit_type != self.WALL:
                gs.attempt_remove(loc)

    def _build_shelf(self, gs):
        self._clear_shelf_blockers(gs)
        for loc in self.SHELF_WALLS:
            if not gs.game_map.in_arena_bounds(loc):
                continue
            if gs.contains_stationary_unit(loc):
                continue
            gs.attempt_spawn(self.WALL, loc)

    def _shelf_ready(self, gs):
        missing = 0
        for loc in self.SHELF_WALLS:
            if not gs.game_map.in_arena_bounds(loc):
                continue
            if not gs.contains_stationary_unit(loc):
                missing += 1
        return missing <= 1

    def _reactive(self, gs, siege):
        seen = set()
        for loc in reversed(self.scored_on[-40:]):
            key = (loc[0], loc[1])
            if key in seen:
                continue
            seen.add(key)
            x, y = loc[0], loc[1]
            if x <= 5:
                cands = [[1, 12], [2, 12], [3, 12], [0, 13], [1, 13], [2, 13], [2, 11], [4, 12]]
            elif x >= 22:
                cands = [[26, 12], [25, 12], [24, 12], [27, 13], [26, 13], [25, 13], [25, 11], [23, 12]]
            elif x <= 8 and y <= 9:
                cands = [
                    [1, 12], [2, 12], [7, 6], [8, 6], [6, 7], [7, 7], [7, 8], [6, 8],
                ]
            elif x >= 19 and y <= 9:
                cands = [
                    [26, 12], [25, 12], [20, 6], [21, 6], [19, 6], [20, 7], [20, 8], [19, 8],
                ]
            else:
                cands = [[x, 12], [x - 1, 12], [x + 1, 12], [x, 8], [x, 7], [x, 6]]
            for c in cands:
                if not gs.game_map.in_arena_bounds(c) or c[1] > 13:
                    continue
                if self._is_shelf_tile(c):
                    continue
                if siege and c[1] == 10 and c[0] >= 14:
                    continue
                if c in self.FLANK_WALLS or c in self.CORNER_WALLS:
                    if gs.attempt_spawn(self.WALL, c):
                        gs.attempt_upgrade(c)
                        break
                if gs.attempt_spawn(self.TURRET, c):
                    gs.attempt_upgrade(c)
                    break

        if gs.turn_number - self.last_breach_turn <= self.INTERCEPTOR_WINDOW and self.scored_on:
            # Keep demo bank intact while sieging
            reserve = self.MIN_DEMOS * self.demo_cost if siege else 4
            last = self.scored_on[-1]
            # True corners only (not y<=8 flanks — that paused demos and killed shelf)
            corner = last[0] <= 5 or last[0] >= 22
            cap = 8 if corner else self.INTERCEPTOR_CAP
            pads = []
            edge = self._nearest_edge(gs, last)
            if edge is not None:
                pads.append(edge)
            if corner and last[0] <= 5:
                pads.extend([[3, 10], [4, 9], [5, 8], [2, 11], [4, 10]])
            elif corner and last[0] >= 22:
                pads.extend([[24, 10], [23, 9], [22, 8], [25, 11], [23, 10]])
            spawned = 0
            for pad in pads:
                if spawned >= cap:
                    break
                if not gs.game_map.in_arena_bounds(pad):
                    continue
                while spawned < cap:
                    if gs.get_resource(gs.MP) < self.int_cost + reserve:
                        return
                    if not gs.can_spawn(self.INTERCEPTOR, pad):
                        break
                    if gs.attempt_spawn(self.INTERCEPTOR, pad):
                        spawned += 1
                    else:
                        break

    def _attack(self, gs, siege, enemy_turrets, sealed):
        mp = gs.get_resource(gs.MP)
        dead_shelf = (
            self._demo_waves - self._demo_waves_at_score >= 2
            and (self.last_score_turn < 0 or gs.turn_number - self.last_score_turn >= 8)
        )

        # Plan D — dead demo waves: try a scout lane before pouring more demos.
        # Gated on path damage: a lane that exists but crosses live turrets is
        # a suicide bleed that also starves Plan A's demo screens.
        if dead_shelf:
            spawn = self._best_scout_spawn(gs)
            if spawn is not None and mp >= 6 * self.scout_cost:
                path = gs.find_path_to_edge(spawn)
                if path and self._path_damage(gs, path) < 25:
                    gs.attempt_spawn(self.SCOUT, spawn, 1000)
                    self.last_attack_turn = gs.turn_number
                    return

        # Plan A — shelf snipe (never pause this for flank leaks)
        if siege and (enemy_turrets >= 6 or sealed or self._siege_mode):
            if not self._shelf_ready(gs) and gs.turn_number < 5:
                return
            if gs.turn_number - self.last_attack_turn < self.BANK_DEMO and mp < self.FORCE_MP:
                return
            if mp < self.MIN_DEMOS * self.demo_cost:
                return
            spawn = self._demo_spawn(gs)
            if spawn is None:
                return
            gs.attempt_spawn(self.DEMOLISHER, spawn, 1000)
            self.last_attack_turn = gs.turn_number
            self._demo_waves += 1
            return

        # Plan B — scout race (leaner demos on soft lanes)
        if gs.turn_number - self.last_attack_turn < self.BANK_SCOUT and mp < self.FORCE_MP:
            return
        if mp < 6 * self.scout_cost:
            return
        spawn = self._best_scout_spawn(gs)
        if spawn is None:
            if gs.turn_number >= 6:
                self._siege_mode = True
                self._build_shelf(gs)
                dspawn = self._demo_spawn(gs)
                if dspawn and mp >= self.MIN_DEMOS * self.demo_cost:
                    gs.attempt_spawn(self.DEMOLISHER, dspawn, 1000)
                    self.last_attack_turn = gs.turn_number
                    self._demo_waves += 1
            return

        path = gs.find_path_to_edge(spawn)
        path_dmg = self._path_damage(gs, path) if path else 0
        stalling = gs.turn_number >= 20 and (self.last_score_turn < 0 or gs.turn_number - self.last_score_turn > 12)
        # Prefer pure scouts; only splash demos if lane is very hot
        if (path_dmg >= 30 or stalling) and mp >= self.demo_cost + 6:
            dspawn = self._demo_spawn(gs) or spawn
            demo_n = min(2, int((mp - 6) // self.demo_cost))
            if demo_n > 0:
                gs.attempt_spawn(self.DEMOLISHER, dspawn, demo_n)
        gs.attempt_spawn(self.SCOUT, spawn, 1000)
        self.last_attack_turn = gs.turn_number

    def _demo_spawn(self, gs):
        for loc in self.DEMO_SPAWNS:
            if gs.can_spawn(self.DEMOLISHER, loc):
                return loc
        return None

    def _best_scout_spawn(self, gs):
        best, best_dmg = None, None
        for loc in self.SAFE_LAUNCHES:
            if not gs.can_spawn(self.SCOUT, loc):
                continue
            path = gs.find_path_to_edge(loc)
            if not path or len(path) < 4 or not self._path_reaches_enemy_edge(path):
                continue
            dmg = self._path_damage(gs, path)
            if best is None or dmg < best_dmg:
                best, best_dmg = loc, dmg
        return best

    def _path_damage(self, gs, path):
        total = 0.0
        for tile in path[::3]:
            for atk in gs.get_attackers(tile, 0):
                total += self.turret_dmg_up if atk.upgraded else self.turret_dmg
        return total

    def _path_reaches_enemy_edge(self, path):
        if not path:
            return False
        return (path[-1][0], path[-1][1]) in (self._enemy_edges or set())

    def _ensure_edges(self, gs):
        if self._enemy_edges is None:
            tiles = gs.game_map.get_edge_locations(gs.game_map.TOP_LEFT) + \
                    gs.game_map.get_edge_locations(gs.game_map.TOP_RIGHT)
            self._enemy_edges = set((t[0], t[1]) for t in tiles)

    def _any_edge_path(self, gs):
        for loc in self.SAFE_LAUNCHES:
            if gs.contains_stationary_unit(loc):
                continue
            path = gs.find_path_to_edge(loc)
            if path and self._path_reaches_enemy_edge(path):
                return True
        return False

    def _enemy_structure_count(self, gs):
        n = 0
        for x in range(28):
            for y in range(14, 28):
                if not gs.game_map.in_arena_bounds([x, y]):
                    continue
                cell = gs.game_map[x, y]
                if not cell:
                    continue
                for u in cell:
                    if u.player_index == 1:
                        n += 1
                        break
        return n

    def _scan_enemy(self, gs):
        self._ensure_edges(gs)
        turrets = 0
        for x in range(28):
            for y in (14, 15):
                if not gs.game_map.in_arena_bounds([x, y]):
                    continue
                cell = gs.game_map[x, y]
                if not cell:
                    continue
                for u in cell:
                    if u.player_index == 1 and u.unit_type == self.TURRET:
                        turrets += 1
                        break
        return turrets, not self._any_edge_path(gs)

    def _nearest_edge(self, gs, tile):
        edges = (gs.game_map.get_edge_locations(gs.game_map.BOTTOM_LEFT)
                 + gs.game_map.get_edge_locations(gs.game_map.BOTTOM_RIGHT))
        best, best_d = None, 1e18
        for e in edges:
            if not gs.can_spawn(self.INTERCEPTOR, e):
                continue
            d = (e[0] - tile[0]) ** 2 + (e[1] - tile[1]) ** 2
            if d < best_d:
                best, best_d = e, d
        return best


if __name__ == "__main__":
    AlgoStrategy().start()
