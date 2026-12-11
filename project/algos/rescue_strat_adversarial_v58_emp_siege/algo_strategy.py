#!/usr/bin/env python3
"""v5.6 plus a bounded, public-evidence anti-EMP-siege response.

The v5.6 range-safe hardener and offense are retained exactly.  A separate
type-4 action-frame ledger latches only after a wave can destroy one base
turret in a single volley.  Once latched, it adds a small base-only mirrored
screen and config-sized interceptors on the next deploy or a proved cadence.
"""
from __future__ import annotations

import importlib.util
import json
import math
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent


def _load_strategy(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load {}".format(path))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module.AlgoStrategy


V51Strategy = _load_strategy(
    "rescue_v54_frozen_v51",
    ROOT / "frozen_v51.py",
)
V52Strategy = _load_strategy(
    "rescue_v54_selected_v52",
    ROOT / "frozen_v52.py",
)


class AlgoStrategy(V51Strategy):
    """Keep v5.6 exact outside one material public EMP signature."""

    EDGE_CANNON_ROUTE_OFFENSE = True
    EDGE_CANNON_LATCH_DEADLINE = 12
    EDGE_CANNON_DISARM_THROUGH = 28
    EDGE_CANNON_MIN_WALLS = 24
    EDGE_CANNON_MIN_TURRETS = 10
    EDGE_CANNON_MIN_SUPPORTS = 2
    EDGE_CANNON_MIN_SCOUTS = 10

    # These are bounded evidence/history limits, not game-stat assumptions.
    # Unit damage, ranges, costs, and the front/corner geometry are read from
    # the live config and game map below.
    V56_PRESSURE_WINDOW = 14
    V56_REQUIRED_IN_ENVELOPE_WAVES = 2
    V56_REQUIRED_FRONTLINE_LOSSES = 2
    V56_MAX_UPGRADES = 6

    # Strategy bounds only.  Unit strength, costs, and the material-wave
    # threshold are derived from the supplied game config in on_game_start.
    V58_LEDGER_TURNS = 8
    V58_CADENCE_MIN = 8
    V58_CADENCE_MAX = 14
    V58_CADENCE_WINDOW = 1
    V58_SCREEN_CAP = 4
    V58_SCREEN_PER_TURN = 2
    V58_INTERCEPTOR_CAP = 5

    def on_game_start(self, config):
        super().on_game_start(config)
        units = config["unitInformation"]

        # v56 has no private-board predictor.  It consumes only the same
        # action-frame spawns/deaths that the base bot receives, then projects
        # the corresponding live public paths at the next deploy boundary.
        turret = next(unit for unit in units
                      if unit["shorthand"] == self.TURRET)
        turret_upgrade = turret.get("upgrade", {})
        self.v56_turret_index = next(
            index for index, unit in enumerate(units)
            if unit["shorthand"] == self.TURRET)
        self.v56_base_turret_range = float(
            turret.get("attackRange", 0) or 0)
        self.v56_upgrade_turret_range = float(
            turret_upgrade.get("attackRange", self.v56_base_turret_range)
            or self.v56_base_turret_range)
        self.v56_base_turret_damage = float(
            turret.get("attackDamageWalker", 0) or 0)
        self.v56_upgrade_turret_damage = float(
            turret_upgrade.get("attackDamageWalker", self.v56_base_turret_damage)
            or self.v56_base_turret_damage)
        self.v56_turret_upgrade_cost = float(
            turret_upgrade.get("cost1", turret.get("cost1", 0)) or 0)
        self.v56_enemy_attackers = {
            index for index, unit in enumerate(units)
            if (int(unit.get("unitCategory", 0)) == 1
                and float(unit.get("attackDamageTower", 0) or 0) > 0)
        }
        self.v56_enemy_attacker_ranges = {
            index: float(unit.get("attackRange", 0) or 0)
            for index, unit in enumerate(units)
            if index in self.v56_enemy_attackers
        }
        self.v56_attack_wave_ids = {}
        self.v56_frontline_loss_events = []
        self.v56_seen_loss_ids = set()
        self.v56_upgrades_total = 0
        self.v56_last_upgrade_turn = -99
        # These compact ledgers make the causal action auditable without
        # retaining an unbounded replay shadow in a long game.
        self.v56_upgrade_history = []
        self.v56_upgrade_rejections = []

        # Only the state required by the selected v5.2 regional rail and
        # no-range-loss upgrade guard is initialized here.  None of v5.2's
        # siege, route-blacklist, or general offense policy is imported.
        self.mobile_stats = {
            unit["shorthand"]: {
                "health": float(unit.get("startHealth", 1) or 1),
                "speed": float(unit.get("speed", 1) or 1),
                "range": float(unit.get("attackRange", 0) or 0),
                "tower_damage": float(unit.get("attackDamageTower", 0) or 0),
            }
            for unit in units if int(unit.get("unitCategory", 0)) == 1
        }
        self.turret_upgrade_range = float(
            units[2].get("upgrade", {}).get("attackRange", self.turret_range)
            or self.turret_range)
        base_turret_damage = float(units[2].get("attackDamageWalker", 1) or 1)
        self.persistent_leak_trigger = max(
            2, int(math.ceil(self.scout_health / base_turret_damage)))
        self.breach_region_counts = {"left": 0, "right": 0}
        self.predictive_region_reinforced = {"left": 0, "right": 0}
        self.predictive_region_placements = {"left": 0, "right": 0}
        self._enemy_route_cache = {}
        self.predictive_path_recomputations = 0
        self.predictive_path_transitions = []

        # The detector consumes only public action spawns, next-deploy MP, and
        # the live enemy board.  IDs merely deduplicate repeated action frames.
        self.edge_cannon_mode = False
        self.edge_cannon_ever_latched = False
        self.edge_cannon_invalidated = False
        self.edge_cannon_latched_turn = None
        self.edge_cannon_disarmed_turn = None
        self.edge_cannon_disarm_reason = None
        self.edge_cannon_spawn = None
        self.edge_cannon_mobile_waves = {}
        self.edge_cannon_finalized_turns = set()
        self.edge_cannon_evidence = []
        self.edge_cannon_seen_non_scout = False

        # This ledger is intentionally independent of the older generic
        # enemy-wave tables.  It consumes only public type-4 spawn events,
        # deduplicates IDs across action frames, and retains a fixed window.
        emp = units[4]
        interceptor = units[5]
        turret_health = float(turret.get("startHealth", 1) or 1)
        emp_tower_damage = float(emp.get("attackDamageTower", 0) or 0)
        self.v58_emp_index = 4
        self.v58_emp_range = float(emp.get("attackRange", 0) or 0)
        self.v58_emp_health = float(emp.get("startHealth", 1) or 1)
        self.v58_emp_tower_damage = emp_tower_damage
        self.v58_emp_cost = float(emp.get("cost2", 0) or 0)
        self.v58_interceptor_index = 5
        self.v58_interceptor_damage = float(
            interceptor.get("attackDamageWalker", 0) or 0)
        self.v58_interceptor_cost = float(interceptor.get("cost2", 0) or 0)
        self.v58_base_turret_cost = float(turret.get("cost1", 0) or 0)
        self.v58_material_emp_count = (
            int(math.ceil(turret_health / emp_tower_damage))
            if emp_tower_damage > 0 else sys.maxsize)
        self.v58_emp_wave_ids = {}
        self.v58_emp_ledger = []
        self.v58_emp_latched = False
        self.v58_emp_latched_turn = None
        self.v58_screen_cells = set()
        self.v58_protected_route_cells = set()
        self.v58_screen_builds_total = 0
        self.v58_screen_history = []
        self.v58_interceptor_history = []
        self.v58_response_signatures = set()

    @staticmethod
    def mirror_normalized_spawn(point):
        x, y = int(point[0]), int(point[1])
        return (min(x, 27 - x), y)

    @classmethod
    def center_adjacent_spawn(cls, point):
        return cls.mirror_normalized_spawn(point) == (13, 27)

    def _edge_wave(self, turn):
        return self.edge_cannon_mobile_waves.setdefault(int(turn), {
            "units": {},
        })

    def _observe_edge_cannon_frame(self, turn_string):
        try:
            frame = json.loads(turn_string)
            events = frame.get("events", {})
        except (TypeError, ValueError):
            return
        info = frame.get("turnInfo", ())
        action_turn = int(info[1]) if len(info) >= 2 else -1
        if action_turn < 0:
            return
        for spawn in events.get("spawn", ()):
            if len(spawn) < 4 or int(spawn[3]) != 2:
                continue
            unit_index = int(spawn[1])
            if unit_index not in (3, 4, 5):
                continue
            point = (int(spawn[0][0]), int(spawn[0][1]))
            uid = str(spawn[2])
            wave = self._edge_wave(action_turn)
            by_point = wave["units"].setdefault(unit_index, {})
            by_point.setdefault(point, set()).add(uid)
            if unit_index != 3:
                self.edge_cannon_seen_non_scout = True

        if not self.edge_cannon_mode or action_turn > self.EDGE_CANNON_DISARM_THROUGH:
            return
        wave = self.edge_cannon_mobile_waves.get(action_turn, {"units": {}})
        units = wave["units"]
        if any(unit_index != 3 for unit_index in units):
            self._disarm_edge_cannon(action_turn, "non_scout_wave")
            return
        scout_points = set(units.get(3, {}))
        if len(scout_points) > 1:
            self._disarm_edge_cannon(action_turn, "split_wave")
            return
        if scout_points:
            normalized = self.mirror_normalized_spawn(next(iter(scout_points)))
            if normalized != self.edge_cannon_spawn:
                self._disarm_edge_cannon(action_turn, "launch_change")

    def _disarm_edge_cannon(self, turn, reason):
        if not self.edge_cannon_mode:
            return
        self.edge_cannon_mode = False
        self.edge_cannon_invalidated = True
        self.edge_cannon_disarmed_turn = int(turn)
        self.edge_cannon_disarm_reason = str(reason)

    def _finalize_edge_wave(self, state, wave_turn, deploy_turn):
        wave = self.edge_cannon_mobile_waves[wave_turn]
        units = wave["units"]
        scout_points = set(units.get(3, {}))
        scout_count = sum(len(ids) for ids in units.get(3, {}).values())
        normalized = (self.mirror_normalized_spawn(next(iter(scout_points)))
                      if len(scout_points) == 1 else None)
        scout_only = bool(units) and set(units) == {3}
        next_deploy = int(deploy_turn) == int(wave_turn) + 1
        # Deploy frames are observed after the engine decays carried MP and
        # grants the new turn's public income.  Compare the reconstructed
        # post-wave carry, not the income-inflated deploy balance.  For the
        # frozen config, 5.5/5.6/5.7 at T3/T6/T9 means only 0.67/0.8/0.93 MP
        # survived the prior 11-scout waves.
        deploy_mp = float(state.get_resource(self.MP, 1))
        resources = self.config.get("resources", {})
        interval = max(1, int(resources.get("turnIntervalForBitSchedule", 10)))
        income = (float(resources.get("bitsPerRound", 0) or 0)
                  + float(resources.get("bitGrowthRate", 0) or 0)
                  * (int(deploy_turn) // interval))
        decay = float(resources.get("bitDecayPerRound", 0) or 0)
        retained_fraction = max(1e-9, 1.0 - decay)
        post_wave_mp = max(0.0, (deploy_mp - income) / retained_fraction)
        drained = next_deploy and post_wave_mp <= self.scout_mp_cost + 1e-9
        valid = (scout_only and len(scout_points) == 1
                 and scout_count >= self.EDGE_CANNON_MIN_SCOUTS
                 and normalized == (13, 27) and drained)
        observation = {
            "turn": int(wave_turn), "count": int(scout_count),
            "spawn": normalized, "scout_only": scout_only,
            "drained": drained, "next_deploy_mp": deploy_mp,
            "post_wave_mp": post_wave_mp,
        }
        if valid:
            previous = self.edge_cannon_evidence[-1] if self.edge_cannon_evidence else None
            continues = bool(
                previous and 2 <= wave_turn - previous["turn"] <= 4
                and previous["spawn"] == normalized)
            self.edge_cannon_evidence = (
                self.edge_cannon_evidence + [observation]
                if continues else [observation])
        else:
            self.edge_cannon_evidence = []

    def _edge_cannon_board_ready(self, state):
        return (
            self.enemy_unit_count(state, self.WALL) >= self.EDGE_CANNON_MIN_WALLS
            and self.enemy_unit_count(state, self.TURRET) >= self.EDGE_CANNON_MIN_TURRETS
            and self.enemy_unit_count(state, self.SUPPORT) >= self.EDGE_CANNON_MIN_SUPPORTS
        )

    def update_edge_cannon_mode(self, state):
        turn = int(state.turn_number)
        for wave_turn in sorted(self.edge_cannon_mobile_waves):
            if wave_turn >= turn or wave_turn in self.edge_cannon_finalized_turns:
                continue
            self._finalize_edge_wave(state, wave_turn, turn)
            self.edge_cannon_finalized_turns.add(wave_turn)

        if (self.edge_cannon_mode or self.edge_cannon_ever_latched
                or self.edge_cannon_invalidated
                or self.edge_cannon_seen_non_scout
                or turn > self.EDGE_CANNON_LATCH_DEADLINE
                or len(self.edge_cannon_evidence) < 3):
            return self.edge_cannon_mode
        if not self._edge_cannon_board_ready(state):
            return False
        recent = self.edge_cannon_evidence[-3:]
        if not all(2 <= recent[index]["turn"] - recent[index - 1]["turn"] <= 4
                   for index in (1, 2)):
            return False
        self.edge_cannon_mode = True
        self.edge_cannon_ever_latched = True
        self.edge_cannon_latched_turn = turn
        self.edge_cannon_spawn = recent[-1]["spawn"]
        return True

    def _v58_refresh_emp_ledger(self, action_turn):
        """Publish one bounded, deterministic row for the observed EMP turn."""
        by_spawn = []
        for (wave_turn, point), ids in sorted(self.v58_emp_wave_ids.items()):
            if wave_turn == int(action_turn) and ids:
                by_spawn.append({"point": tuple(point), "count": len(ids)})
        if not by_spawn:
            return
        total = sum(row["count"] for row in by_spawn)
        dominant = min(by_spawn, key=lambda row: (
            -row["count"], row["point"][1], row["point"][0]))
        row = {
            "turn": int(action_turn),
            "count": int(total),
            "spawn": dominant["point"],
            "spawns": tuple(by_spawn),
            "material": total >= self.v58_material_emp_count,
        }
        self.v58_emp_ledger = [
            old for old in self.v58_emp_ledger
            if old["turn"] != int(action_turn)
        ] + [row]
        self.v58_emp_ledger.sort(key=lambda old: old["turn"])
        self.v58_emp_ledger = self.v58_emp_ledger[-self.V58_LEDGER_TURNS:]
        retained = {old["turn"] for old in self.v58_emp_ledger}
        self.v58_emp_wave_ids = {
            key: ids for key, ids in self.v58_emp_wave_ids.items()
            if key[0] in retained
        }
        if row["material"] and not self.v58_emp_latched:
            self.v58_emp_latched = True
            self.v58_emp_latched_turn = int(action_turn)

    def on_action_frame(self, turn_string):
        super().on_action_frame(turn_string)
        self._observe_edge_cannon_frame(turn_string)

        try:
            frame = json.loads(turn_string)
            events = frame.get("events", {})
        except (TypeError, ValueError):
            return
        info = frame.get("turnInfo", ())
        action_turn = int(info[1]) if len(info) >= 2 else -1
        if action_turn < 0:
            return

        for spawn in events.get("spawn", ()):
            if len(spawn) < 4:
                continue
            unit_index, player = int(spawn[1]), int(spawn[3])
            if player == 2 and unit_index == self.v58_emp_index:
                point = (int(spawn[0][0]), int(spawn[0][1]))
                key = (action_turn, point)
                self.v58_emp_wave_ids.setdefault(key, set()).add(str(spawn[2]))
            if player != 2 or unit_index not in self.v56_enemy_attackers:
                continue
            point = (int(spawn[0][0]), int(spawn[0][1]))
            key = (action_turn, unit_index, point)
            self.v56_attack_wave_ids.setdefault(key, set()).add(str(spawn[2]))

        self._v58_refresh_emp_ledger(action_turn)

        for death in events.get("death", ()):
            if len(death) < 4:
                continue
            unit_index, player = int(death[1]), int(death[3])
            # A removal is voluntarily initiated, so it is not hostile
            # frontline attrition evidence.
            removed = len(death) >= 5 and bool(death[4])
            loss_id = (str(death[2]), player)
            if (player != 1 or unit_index != self.v56_turret_index
                    or removed or loss_id in self.v56_seen_loss_ids):
                continue
            self.v56_seen_loss_ids.add(loss_id)
            self.v56_frontline_loss_events.append({
                "turn": action_turn,
                "point": (int(death[0][0]), int(death[0][1])),
            })

        cutoff = action_turn - self.V56_PRESSURE_WINDOW
        self.v56_attack_wave_ids = {
            key: ids for key, ids in self.v56_attack_wave_ids.items()
            if key[0] >= cutoff
        }
        self.v56_frontline_loss_events = [
            row for row in self.v56_frontline_loss_events
            if row["turn"] >= cutoff
        ][-16:]

    def _v56_pressure_routes(self, state, turn):
        """Return recent public attacker paths in deterministic wave order."""
        cutoff = int(turn) - self.V56_PRESSURE_WINDOW
        routes = []
        for (wave_turn, unit_index, point), ids in sorted(self.v56_attack_wave_ids.items()):
            if wave_turn < cutoff or not ids or state.contains_stationary_unit(point):
                continue
            path = state.find_path_to_edge(list(point))
            if not path:
                continue
            routes.append({
                "turn": int(wave_turn), "unit_index": int(unit_index),
                "point": tuple(point), "count": len(ids),
                "path": tuple(tuple(tile) for tile in path),
            })
        return routes

    def _v58_material_rows(self):
        return [row for row in self.v58_emp_ledger if row["material"]]

    def _v58_emp_routes(self, state, row=None):
        """Project the latest observed EMP spawns and their exact mirrors."""
        rows = self._v58_material_rows()
        if row is None:
            row = rows[-1] if rows else None
        if row is None:
            return []
        points = set()
        for spawn in row["spawns"]:
            point = tuple(spawn["point"])
            points.add(point)
            points.add((state.game_map.ARENA_SIZE - 1 - point[0], point[1]))
        routes = []
        for point in sorted(points, key=lambda value: (value[1], value[0])):
            if (not state.game_map.in_arena_bounds(point)
                    or state.contains_stationary_unit(point)):
                continue
            path = state.find_path_to_edge(list(point))
            if not path:
                continue
            route = tuple(tuple(tile) for tile in path)
            routes.append({
                "point": point,
                "path": route,
                "endpoint": route[-1],
                "region": "left" if route[-1][0] < 14 else "right",
            })
        return routes

    def _v58_turret_on_emp_route(self, state, point):
        """Keep every turret covering the observed/mirrored siege base-only."""
        if not self.v58_emp_latched:
            return False
        if tuple(point) in self.v58_screen_cells:
            return True
        if any(state.game_map.distance_between_locations(point, tile)
               <= self.v56_base_turret_range
               for tile in self.v58_protected_route_cells):
            return True
        return any(
            any(state.game_map.distance_between_locations(point, tile)
                <= self.v56_base_turret_range for tile in route["path"])
            for route in self._v58_emp_routes(state)
        )

    def _v58_screen_candidates(self, state, route, selected):
        own_path = tuple(tile for tile in route["path"]
                         if tile[1] < state.game_map.HALF_ARENA)
        if not own_path:
            return []
        all_route_cells = set(self.v58_protected_route_cells)
        all_route_cells.update(
            tile for row in self._v58_emp_routes(state) for tile in row["path"])
        protected = set(self.reserved_path)
        protected.update(self.committed_retry_path)
        protected.update(self.reserved_launches)
        protected.update(self.support_tree)
        protected.update(self.spine_walls)
        protected.update(self.spine_turrets)
        protected.update(all_route_cells)
        protected.update(selected)
        candidates = []
        midpoint = (self.v56_base_turret_range
                    + self.v56_upgrade_turret_range) / 2.0
        for location in state.game_map:
            point = tuple(location)
            if (point[1] >= state.game_map.HALF_ARENA
                    or point in protected
                    or state.contains_stationary_unit(point)):
                continue
            distances = [state.game_map.distance_between_locations(point, tile)
                         for tile in own_path]
            annulus = [distance for distance in distances
                       if (self.v56_upgrade_turret_range < distance
                           <= self.v56_base_turret_range)]
            if not annulus:
                continue
            coverage = sum(distance <= self.v56_base_turret_range
                           for distance in distances)
            # Maximize the part of the route lost by an upgrade.  Stable ties
            # prefer high/base-front cells, then the relevant board side.
            side_x = point[0] if route["region"] == "left" else -point[0]
            score = (
                -len(annulus), -coverage,
                min(abs(distance - midpoint) for distance in annulus),
                -point[1], side_x, point[0],
            )
            candidates.append((score, point))
        return sorted(candidates)

    def _v58_build_emp_screen(self, state):
        """Build at most one base turret per mirrored route side this turn."""
        if (not self.v58_emp_latched
                or self.v58_screen_builds_total >= self.V58_SCREEN_CAP
                or state.get_resource(self.SP) < self.v58_base_turret_cost):
            return 0
        rows = self._v58_material_rows()
        routes = self._v58_emp_routes(state, rows[-1] if rows else None)
        self.v58_protected_route_cells.update(
            tile for route in routes for tile in route["path"])
        # A center-adjacent launch normally gives one left and one right route.
        # When several spawns map to one flank, keep only the stable best route
        # per flank so the response remains genuinely two-sided and bounded.
        by_region = {}
        for route in routes:
            by_region.setdefault(route["region"], []).append(route)
        ordered = []
        for region in ("left", "right"):
            family = by_region.get(region, ())
            if family:
                ordered.append(min(family, key=lambda row: (
                    row["point"][1], row["point"][0], len(row["path"]))))
        placed = 0
        selected = set()
        for route in ordered:
            if (placed >= self.V58_SCREEN_PER_TURN
                    or self.v58_screen_builds_total >= self.V58_SCREEN_CAP
                    or state.get_resource(self.SP) < self.v58_base_turret_cost):
                break
            candidates = self._v58_screen_candidates(state, route, selected)
            if not candidates:
                continue
            point = candidates[0][1]
            built = state.attempt_spawn(self.TURRET, point)
            if built:
                selected.add(point)
                self.v58_screen_cells.add(point)
                self.v58_screen_builds_total += int(built)
                placed += int(built)
                self.v58_screen_history.append({
                    "turn": int(state.turn_number), "point": point,
                    "region": route["region"], "spawn": route["point"],
                    "base_range": self.v56_base_turret_range,
                    "upgrade_range": self.v56_upgrade_turret_range,
                })
                self.v58_screen_history = self.v58_screen_history[-8:]
        return placed

    def _v56_front_or_corner(self, state, point):
        """Classify from the public board and cfg-derived base turret range."""
        range_cells = max(1, int(math.ceil(self.v56_base_turret_range)))
        front_y = state.game_map.HALF_ARENA - range_cells
        corner_width = range_cells
        return (point[1] >= front_y or point[0] < corner_width
                or point[0] >= state.game_map.ARENA_SIZE - corner_width)

    def _v56_route_overlap(self, state, point, routes):
        """Count inner-envelope waves and detect the protected range annulus."""
        inner = []
        annulus = []
        before_range = self.v56_base_turret_range
        after_range = self.v56_upgrade_turret_range
        for route in routes:
            distances = [state.game_map.distance_between_locations(point, tile)
                         for tile in route["path"]]
            if any(distance <= after_range for distance in distances):
                inner.append(route)
            # A hostile mobile attacker can exploit only the part of the lost
            # coverage that is also inside *its* config-derived attack range.
            # This allows a scout route that merely walks through the annulus,
            # while preserving base reach against a demolisher that can farm
            # from it.
            attacker_range = self.v56_enemy_attacker_ranges.get(
                route["unit_index"], 0.0)
            farm_range = min(before_range, attacker_range)
            if any(after_range < distance <= farm_range for distance in distances):
                annulus.append(route)
        return inner, annulus

    def _v56_frontline_losses(self, state, routes, turn):
        """Count recent hostile turret losses beside the currently threatened path."""
        cutoff = int(turn) - self.V56_PRESSURE_WINDOW
        losses = []
        for event in self.v56_frontline_loss_events:
            point = tuple(event["point"])
            if (event["turn"] < cutoff
                    or not self._v56_front_or_corner(state, point)):
                continue
            if any(any(state.game_map.distance_between_locations(point, tile)
                       <= self.v56_base_turret_range for tile in route["path"])
                   for route in routes):
                losses.append(event)
        return losses

    def _v56_record_rejection(self, turn, point, reason, **evidence):
        self.v56_upgrade_rejections.append({
            "turn": int(turn), "point": tuple(point), "reason": reason,
            **evidence,
        })
        self.v56_upgrade_rejections = self.v56_upgrade_rejections[-12:]

    def _v56_maybe_upgrade_turret(self, state, turn):
        """Place a single, range-safe damage upgrade under public pressure."""
        if (self.v56_last_upgrade_turn == int(turn)
                or self.v56_upgrades_total >= self.V56_MAX_UPGRADES
                or self.v56_upgrade_turret_damage <= self.v56_base_turret_damage
                or self.v56_upgrade_turret_range <= 0
                or state.get_resource(self.SP) < self.v56_turret_upgrade_cost):
            return 0
        routes = self._v56_pressure_routes(state, turn)
        if not routes:
            return 0
        losses = self._v56_frontline_losses(state, routes, turn)
        candidates = []
        for location in state.game_map:
            point = tuple(location)
            unit = state.contains_stationary_unit(point)
            if (not unit or unit.player_index != 0 or unit.unit_type != self.TURRET
                    or unit.upgraded):
                continue
            if self._v58_turret_on_emp_route(state, point):
                self._v56_record_rejection(
                    turn, point, "emp_siege_base_only")
                continue
            inner, annulus = self._v56_route_overlap(state, point, routes)
            if annulus:
                self._v56_record_rejection(
                    turn, point, "range_annulus", inner_waves=len(inner),
                    annulus_waves=len(annulus))
                continue
            if not inner:
                continue
            candidates.append({
                "point": point, "inner": inner,
                "front": self._v56_front_or_corner(state, point),
            })

        front = [row for row in candidates if row["front"]
                 and len(row["inner"]) >= self.V56_REQUIRED_IN_ENVELOPE_WAVES]
        # "Rear" is relative to the publicly destroyed frontline, rather
        # than an absolute y-band.  A turret one or two cells behind a lost
        # corner gun can still cover the path with the shorter upgraded range.
        rear_y = min((event["point"][1] for event in losses), default=-1)
        rear = [row for row in candidates if row["point"][1] < rear_y]
        chosen = None
        reason = None
        if front:
            # More independent public wave traversals win.  Ties favor the
            # closest coverage, then the stable board coordinate.
            chosen = min(front, key=lambda row: (
                -len(row["inner"]),
                min(state.game_map.distance_between_locations(
                    row["point"], tile)
                    for route in row["inner"] for tile in route["path"]),
                -row["point"][1], row["point"][0],
            ))
            reason = "repeated_front_or_corner_in_envelope"
        elif len(losses) >= self.V56_REQUIRED_FRONTLINE_LOSSES and rear:
            # Once the exposed line has been lost repeatedly, spend the same
            # upgrade behind it only if its short (upgraded) envelope still
            # covers the observed threat route.
            chosen = min(rear, key=lambda row: (
                -len(row["inner"]),
                min(state.game_map.distance_between_locations(
                    row["point"], tile)
                    for route in row["inner"] for tile in route["path"]),
                -row["point"][1], row["point"][0],
            ))
            reason = "rear_after_repeated_frontline_loss"
        if chosen is None:
            return 0

        upgraded = state.attempt_upgrade(chosen["point"])
        if upgraded:
            self.v56_last_upgrade_turn = int(turn)
            self.v56_upgrades_total += int(upgraded)
            self.v56_upgrade_history.append({
                "turn": int(turn), "point": chosen["point"], "reason": reason,
                "inner_waves": len(chosen["inner"]),
                "frontline_losses": len(losses),
                "base_range": self.v56_base_turret_range,
                "upgrade_range": self.v56_upgrade_turret_range,
                "base_damage": self.v56_base_turret_damage,
                "upgrade_damage": self.v56_upgrade_turret_damage,
                "upgrade_cost": self.v56_turret_upgrade_cost,
            })
            self.v56_upgrade_history = self.v56_upgrade_history[-12:]
        return upgraded

    def _v58_response_due(self, turn):
        material = self._v58_material_rows()
        if not material:
            return None
        latest = material[-1]
        if int(turn) == latest["turn"] + 1:
            return {
                "kind": "urgent", "wave": latest,
                "signature": ("urgent", latest["turn"]),
                "expected": latest["turn"] + 1,
            }
        if len(material) < 2:
            return None
        previous, latest = material[-2:]
        gap = latest["turn"] - previous["turn"]
        if not self.V58_CADENCE_MIN <= gap <= self.V58_CADENCE_MAX:
            return None
        expected = latest["turn"] + gap
        signature = ("cadence", previous["turn"], latest["turn"], expected)
        if abs(int(turn) - expected) > self.V58_CADENCE_WINDOW:
            return None
        return {
            "kind": "cadence", "wave": latest, "gap": gap,
            "signature": signature, "expected": expected,
        }

    def _v58_interceptors_needed(self, count):
        if self.v58_interceptor_damage <= 0:
            return 0
        return min(
            self.V58_INTERCEPTOR_CAP,
            int(math.ceil(float(count) * self.v58_emp_health
                          / self.v58_interceptor_damage)),
        )

    def _v58_lane_weights(self, state, wave):
        spawn_counts = {tuple(row["point"]): int(row["count"])
                        for row in wave["spawns"]}
        weights = {"left": 0, "right": 0}
        routes = self._v58_emp_routes(state, wave)
        for route in routes:
            point = tuple(route["point"])
            mirror = (state.game_map.ARENA_SIZE - 1 - point[0], point[1])
            weight = spawn_counts.get(point, spawn_counts.get(mirror, 0))
            weights[route["region"]] += int(weight)
        return {region: weight for region, weight in weights.items() if weight > 0}

    @staticmethod
    def _v58_split_count(total, weights):
        regions = [region for region in ("left", "right") if region in weights]
        if not regions or total <= 0:
            return {}
        if len(regions) == 1 or total == 1:
            return {regions[0]: total}
        allocations = {region: 1 for region in regions}
        remaining = total - len(regions)
        weight_total = float(sum(weights[region] for region in regions))
        quotas = {
            region: remaining * weights[region] / weight_total
            for region in regions
        }
        for region in regions:
            whole = int(math.floor(quotas[region]))
            allocations[region] += whole
            remaining -= whole
        for region in sorted(regions, key=lambda value: (
                -(quotas[value] - math.floor(quotas[value])),
                0 if value == "left" else 1)):
            if remaining <= 0:
                break
            allocations[region] += 1
            remaining -= 1
        return allocations

    def _v58_send_emp_interceptors(self, state, turn):
        response = self._v58_response_due(turn)
        if (response is None
                or response["signature"] in self.v58_response_signatures
                or self.v58_interceptor_cost <= 0):
            return None
        needed = self._v58_interceptors_needed(response["wave"]["count"])
        affordable = int(state.get_resource(self.MP) // self.v58_interceptor_cost)
        count = min(needed, affordable)
        if count <= 0:
            return 0
        weights = self._v58_lane_weights(state, response["wave"])
        allocations = self._v58_split_count(count, weights)
        launches = self.mobile_launches(state)
        deployed = 0
        emitted = []
        for region in ("left", "right"):
            lane_count = allocations.get(region, 0)
            if lane_count <= 0 or not launches:
                continue
            preferred_x = 10 if region == "left" else 17
            point = min(launches, key=lambda row: (
                abs(row[0] - preferred_x), abs(row[1] - 3),
                row[1], row[0]))
            sent = state.attempt_spawn(
                self.INTERCEPTOR, list(point), lane_count)
            if sent:
                deployed += int(sent)
                emitted.append({
                    "region": region, "point": tuple(point),
                    "count": int(sent),
                })
        if deployed:
            self.v58_response_signatures.add(response["signature"])
            self.v58_interceptor_history.append({
                "turn": int(turn), "kind": response["kind"],
                "wave_turn": response["wave"]["turn"],
                "wave_count": response["wave"]["count"],
                "expected": response["expected"],
                "needed": needed, "deployed": deployed,
                "allocations": tuple(emitted),
            })
            self.v58_interceptor_history = self.v58_interceptor_history[-8:]
        return deployed

    def maintain_spine(self, state):
        # After the latch only, the two base screen cells get first claim on a
        # bounded four-SP slice; v5.6's exact core repair follows unchanged.
        self._v58_build_emp_screen(state)
        return V51Strategy.maintain_spine(self, state)

    def send_predicted_interceptors(self, state, turn, prediction):
        sent = self._v58_send_emp_interceptors(state, turn)
        if sent is not None:
            return sent
        # Do not let v5.1's generic two-SI silent-attrition branch duplicate a
        # material EMP response on the following deploy.  Its no-signal and
        # sub-material behavior remains exact.
        recent = self._v58_material_rows()
        if (prediction and prediction.get("urgent")
                and recent and turn - recent[-1]["turn"] <= 2
                and ("urgent", recent[-1]["turn"])
                in self.v58_response_signatures):
            return 0
        return V51Strategy.send_predicted_interceptors(
            self, state, turn, prediction)

    def play_turn(self, state):
        self.update_edge_cannon_mode(state)
        return super().play_turn(state)

    # Selected v5.2 defensive behavior, dynamically active only after latch.
    @staticmethod
    def breach_region(point):
        return "left" if int(point[0]) < 14 else "right"

    @staticmethod
    def required_scouts_for_route(exposure, attacker_count, scout_health):
        return V52Strategy.required_scouts_for_route(
            exposure, attacker_count, scout_health)

    def read_corner_pressure(self):
        if self.edge_cannon_mode:
            return V52Strategy.read_corner_pressure(self)
        return V51Strategy.read_corner_pressure(self)

    def enemy_routes(self, state):
        return V52Strategy.enemy_routes(self, state)

    def enemy_route(self, state, point=None, region=None):
        if self.edge_cannon_mode:
            return V52Strategy.enemy_route(self, state, point, region)
        return V51Strategy.enemy_route(self, state, point)

    def predictive_family_bounded(self, state, opponent_mp, region=None, routes=None):
        return V52Strategy.predictive_family_bounded(
            self, state, opponent_mp, region, routes)

    def predictive_defense_due(self, state, prediction):
        if self.edge_cannon_mode:
            return V52Strategy.predictive_defense_due(self, state, prediction)
        opponent_mp = state.get_resource(self.MP, 1)
        pattern_due = bool(prediction and prediction.get("stationary_due"))
        bank_due = opponent_mp >= self.predictive_bank_mp and self.opponent_bank_armed
        return pattern_due or bank_due

    def build_predictive_route_trap(self, state, turn, prediction):
        """Preserve v5.4 rail behavior, then append the isolated v56 upgrade.

        ``play_turn`` has already selected the offense plan before this method
        is reached, and no offense method is overridden in v56.  This location
        therefore makes any new command a defense-only ``UP`` command.
        """
        if self.edge_cannon_mode:
            built = V52Strategy.build_predictive_route_trap(
                self, state, turn, prediction)
        else:
            built = V51Strategy.build_predictive_route_trap(
                self, state, turn, prediction)
        self._v56_maybe_upgrade_turret(state, turn)
        return built

    def turret_upgrade_preserves_coverage(self, state, point, routes=None):
        if self._v58_turret_on_emp_route(state, tuple(point)):
            return False
        return V52Strategy.turret_upgrade_preserves_coverage(
            self, state, point, routes)

    def harden_breached_route(self, state):
        """Keep v5.1's plug, but never bypass the range-loss guard.

        v5.1's otherwise identical breach hardener upgrades four nearby guns
        unconditionally.  That is unsafe in this config whenever a public
        demolisher can fire from the 3.5--4.5 annulus.  v5.2 retains the exact
        plug/build ordering and gates only those upgrades through
        ``turret_upgrade_preserves_coverage``; use it in both mode states.
        """
        return V52Strategy.harden_breached_route(self, state)

    # The offense ablation changes only v5.1's otherwise hard 24-scout cap.
    def plan_offense(self, state, turn):
        plan = V51Strategy.plan_offense(self, state, turn)
        if (plan is not None or not self.edge_cannon_mode
                or not self.EDGE_CANNON_ROUTE_OFFENSE
                or turn - self.last_attack_turn < 6):
            return plan
        option = self.choose_route(state, self.SCOUT)
        if option is None or not option["reaches_edge"]:
            return None
        needed = int(option["required_scouts"])
        if needed <= 24:
            return None
        scout_cost = max(1.0, float(self.cost[self.SCOUT][self.MP] or 1))
        affordable = int(state.get_resource(self.MP) // scout_cost)
        if affordable < needed:
            return None
        return {
            "unit": self.SCOUT, "option": option, "count": needed,
            "edge_cannon_route_sized": True,
        }

    def hedge_path_manipulation(self, state, turn, plan):
        if (self.edge_cannon_mode and plan is not None
                and plan.get("edge_cannon_route_sized")):
            return plan
        return V51Strategy.hedge_path_manipulation(self, state, turn, plan)


if __name__ == "__main__":
    AlgoStrategy().start()
