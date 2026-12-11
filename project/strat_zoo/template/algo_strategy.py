"""A deterministic, config-relative base template for Terminal hand heuristics.

Fork this directory, tune params.json, and replace only the policy methods you need.
The engine supplies a fresh GameState every turn; persistent information comes only from
the compact telemetry fields maintained in on_action_frame.
"""

import json
import math
import os
import time
import traceback

import gamelib


class AlgoStrategy(gamelib.AlgoCore):
    """Four-stage hand policy: observe, protect, invest, then commit a cannon."""

    def __init__(self):
        super().__init__()
        self.params = self._load_params()
        self.config = None
        self._turn_started = 0.0
        self.turn_budget_s = 1.0
        self.current_enemy_mobile = 0
        self.current_enemy_scouts = 0
        self.current_enemy_side = [0, 0]
        self.last_enemy_mobile = 0
        self.last_enemy_scouts = 0
        self.last_enemy_side = [0, 0]
        self.pending_breaches = []
        self.recent_breaches = []
        self.waves_fired = 0
        self.gate_open_side = None
        self.gate_open_turn = -10**9
        self.defense_bias = 0.0
        self.half_arena = None
        self.mode = "opening"

    @staticmethod
    def _load_params():
        here = os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(here, "params.json"), "r", encoding="utf-8") as handle:
            return json.load(handle)

    def on_game_start(self, config):
        self.config = config
        units = config["unitInformation"]
        global WALL, SUPPORT, TURRET, SCOUT, DEMOLISHER, INTERCEPTOR, SP, MP
        WALL, SUPPORT, TURRET = (units[i]["shorthand"] for i in range(3))
        SCOUT, DEMOLISHER, INTERCEPTOR = (units[i]["shorthand"] for i in range(3, 6))
        SP, MP = 0, 1
        self.unit_index = {
            WALL: 0, SUPPORT: 1, TURRET: 2,
            SCOUT: 3, DEMOLISHER: 4, INTERCEPTOR: 5,
        }
        timing = config.get("timingAndReplay", {})
        soft_seconds = float(timing.get("waitTimeBotSoft", 15000)) / 1000.0
        self.turn_budget_s = min(
            soft_seconds * float(self.params["safety"]["soft_budget_fraction"]),
            float(self.params["safety"]["absolute_budget_seconds"]),
        )
        self.defense_bias = self._config_defense_bias()

    # ---- engine safety -------------------------------------------------

    def on_turn(self, turn_state):
        """Never let a heuristic failure prevent a legal submit."""
        self._turn_started = time.monotonic()
        game_state = None
        try:
            game_state = gamelib.GameState(self.config, turn_state)
            game_state.suppress_warnings(True)
            self._roll_telemetry()
            self.strategy(game_state)
        except Exception:
            gamelib.debug_write("[hand-template] strategy error:\n" + traceback.format_exc())
        finally:
            if game_state is not None:
                try:
                    game_state.submit_turn()
                except Exception:
                    # There is no valid recovery if GameState itself is unavailable. Do not re-raise.
                    pass
                elapsed_ms = (time.monotonic() - self._turn_started) * 1000.0
                gamelib.debug_write("[{}] mode={} dt={:.3f}ms".format(
                    self.params["safety"]["label"], self.mode, elapsed_ms
                ))

    def _time_ok(self):
        return (time.monotonic() - self._turn_started) < self.turn_budget_s

    def _roll_telemetry(self):
        self.last_enemy_mobile = self.current_enemy_mobile
        self.last_enemy_scouts = self.current_enemy_scouts
        self.last_enemy_side = list(self.current_enemy_side)
        self.recent_breaches = self.pending_breaches[-self.params["reactive"]["history_limit"]:]
        self.current_enemy_mobile = 0
        self.current_enemy_scouts = 0
        self.current_enemy_side = [0, 0]
        self.pending_breaches = []

    # ---- config-derived signals --------------------------------------

    def _unit_value(self, unit_index, name, upgrade=False, default=0.0):
        record = self.config["unitInformation"][unit_index]
        if upgrade:
            record = record.get("upgrade", {})
        try:
            return float(record.get(name, default))
        except (TypeError, ValueError):
            return float(default)

    def _config_defense_bias(self):
        """Economic static-defense pressure, adapted from hard5 without fixed stats."""
        knobs = self.params["defense_bias"]
        if not knobs.get("enabled", True):
            return 0.0
        scout_hp = max(self._unit_value(3, "startHealth"), 0.01)
        scout_cost = max(self._unit_value(3, "cost2"), 0.01)
        scout_struct_dmg = max(self._unit_value(3, "attackDamageTower"), 0.01)
        scout_range = max(self._unit_value(3, "attackRange"), 0.01)
        sp_income = max(float(self.config.get("resources", {}).get("coresPerRound", 0.0)), 0.01)
        mp_income = max(float(self.config.get("resources", {}).get("bitsPerRound", 0.0)), 0.01)
        mobile_afford = max(mp_income / scout_cost, 0.01)

        def afford(index, upgraded):
            return (sp_income / max(self._unit_value(index, "cost1", upgraded), 0.01)) / mobile_afford

        turret_pressure = 0.0
        wall_pressure = 0.0
        for upgraded in (False, True):
            turret_pressure += (
                self._unit_value(2, "attackDamageWalker", upgraded)
                * max(self._unit_value(2, "attackRange", upgraded), 0.01)
                / scout_hp
                * afford(2, upgraded)
            )
            wall_pressure += (
                self._unit_value(0, "startHealth", upgraded)
                / (scout_struct_dmg * scout_range)
                * afford(0, upgraded)
            )
        turret_pressure *= 0.5
        wall_pressure *= 0.5
        t_excess = max(0.0, turret_pressure / max(float(knobs["turret_neutral"]), 0.01) - 1.0)
        w_excess = max(0.0, wall_pressure / max(float(knobs["wall_neutral"]), 0.01) - 1.0)
        raw = float(knobs["turret_weight"]) * t_excess + float(knobs["wall_weight"]) * w_excess
        return max(0.0, min(float(knobs["max_bias"]), raw))

    def _mp_income(self, turn_number):
        resources = self.config.get("resources", {})
        base = max(float(resources.get("bitsPerRound", 0.0)), 0.0)
        growth = max(float(resources.get("bitGrowthRate", 0.0)), 0.0)
        interval = max(int(resources.get("turnIntervalForBitSchedule", 1)), 1)
        return base + growth * (max(int(turn_number), 0) // interval)

    def _support_value(self, location, upgraded):
        base = self.config["unitInformation"][1]
        record = base.get("upgrade", {}) if upgraded else base
        shield = float(record.get("shieldPerUnit", base.get("shieldPerUnit", 0.0)))
        bonus = float(record.get("shieldBonusPerY", base.get("shieldBonusPerY", 0.0)))
        shield_range = float(record.get("shieldRange", base.get("shieldRange", 0.0)))
        return max(0.0, shield + bonus * location[1]) * max(0.0, shield_range)

    # ---- map-relative geometry ---------------------------------------

    @staticmethod
    def _mirror(location, size):
        return [size - 1 - location[0], location[1]]

    def _valid_our_location(self, game_state, location):
        return (
            game_state.game_map.in_arena_bounds(location)
            and location[1] < game_state.HALF_ARENA
        )

    def geometry(self, game_state):
        """Return all structure locations from the live arena dimensions, never literals."""
        half = game_state.HALF_ARENA
        size = game_state.ARENA_SIZE
        knobs = self.params["geometry"]
        base_range = max(self._unit_value(2, "attackRange"), 0.0)
        anchor_offset = max(
            1,
            min(int(knobs["anchor_range_cap"]), int(math.sqrt(max(0.0, base_range * base_range - 1.0)))),
        )

        def paired(points):
            result = []
            for point in points:
                result.extend((point, self._mirror(point, size)))
            return result

        left_seal = [[x, half - 1] for x in range(int(knobs["edge_seal_count"]))]
        inner_corner = [[1 + index, half - 2 - index] for index in range(int(knobs["inner_corner_pairs"]))]
        # The two arms turn a direct route into a long V around defended corner anchors.
        early_arm = [
            [half + int(knobs["early_arm_start_x_offset"]) + index,
             half + int(knobs["early_arm_start_y_offset"]) - index]
            for index in range(int(knobs["early_arm_length"]))
        ]
        late_arm = [
            [half + int(knobs["late_arm_start_x_offset"]) + index,
             half + int(knobs["late_arm_start_y_offset"]) - index]
            for index in range(int(knobs["late_arm_length"]))
        ]
        anchors = [[anchor_offset, half + int(knobs["anchor_y_offset"])]]
        core = [[half + int(dx), half + int(dy)] for dx, dy in knobs["core_offsets"]]
        shoulders = [[anchor_offset + index, half + int(knobs["shoulder_y_offset"])]
                     for index in range(1, int(knobs["shoulder_count"]) + 1)]
        centers = [[half + int(dx), half + int(dy)] for dx, dy in knobs["center_offsets"]]
        supports = [[half + int(dx), int(y)] for dx, y in knobs["support_locations"]]
        geometry = {
            "seals": paired(left_seal),
            "inner_corners": paired(inner_corner),
            "early_arm": paired(early_arm),
            "late_arm": paired(late_arm),
            "anchors": paired(anchors),
            "core": paired(core),
            "shoulders": paired(shoulders),
            "centers": paired(centers),
            "supports": paired(supports),
            "gates": paired([inner_corner[-1]]),
            "sally_ports": paired([[anchor_offset + 2, half - 5]]),
        }
        if knobs.get("fortress_style", "symmetric_v") == "edge_cannon":
            # An edge-to-edge asymmetric maze is the high-pressure cannon variant. It is
            # expressed entirely from the live half-size and leaves fixed sally ports open.
            edge_maze = [[size - 1, half - 1], [size - 2, half - 1]]
            edge_maze += [[x, x - half] for x in range(half + 3, size - 3)]
            edge_maze += [[half + 2, 3], [half + 1, 3]]
            edge_maze += [[x, half + 3 - x] for x in range(half - 8, half + 1)]
            edge_maze += [[2, half - 3], [1, half - 2], [0, half - 1]]
            turret_ladder = [[3, half - 4], [4, half - 4], [6, half - 4], [4, half - 5],
                              [7, half - 5], [size - 3, half - 3], [size - 2, half - 2],
                              [5, half - 6], [6, half - 7], [7, half - 8], [size - 3, half - 2]]
            geometry["wall_order"] = edge_maze
            geometry["turret_order"] = turret_ladder
        return geometry

    # ---- safe construction primitives --------------------------------

    def _stationary_at(self, game_state, location):
        if not self._valid_our_location(game_state, location):
            return None
        try:
            unit = game_state.contains_stationary_unit(location)
            return unit if unit else None
        except Exception:
            return None

    def _sp_available(self, game_state, unit_type, upgrade=False, reserve=0.0):
        try:
            cost = float(game_state.type_cost(unit_type, upgrade)[SP])
            return game_state.get_resource(SP) + 1e-9 >= cost + reserve
        except Exception:
            return False

    def _spawn_many(self, game_state, unit_type, locations, reserve=0.0):
        for location in locations:
            if not self._time_ok():
                return
            if not self._valid_our_location(game_state, location):
                continue
            if self._stationary_at(game_state, location) is not None:
                continue
            if not self._sp_available(game_state, unit_type, reserve=reserve):
                return
            game_state.attempt_spawn(unit_type, location)

    def _upgrade_many(self, game_state, locations, reserve=0.0):
        for location in locations:
            if not self._time_ok():
                return
            unit = self._stationary_at(game_state, location)
            if unit is None or getattr(unit, "upgraded", False):
                continue
            if not self._sp_available(game_state, unit.unit_type, upgrade=True, reserve=reserve):
                return
            game_state.attempt_upgrade(location)

    def _upgrade_pair(self, game_state, pair, reserve=0.0):
        """Upgrade a mirrored pair together, or save until the pair is affordable."""
        units = [self._stationary_at(game_state, location) for location in pair]
        if any(unit is None for unit in units):
            return True
        pending = [(location, unit) for location, unit in zip(pair, units) if not getattr(unit, "upgraded", False)]
        if not pending:
            return True
        needed = sum(float(game_state.type_cost(unit.unit_type, upgrade=True)[SP]) for _, unit in pending)
        if game_state.get_resource(SP) + 1e-9 < needed + reserve:
            return False
        for location, _unit in pending:
            game_state.attempt_upgrade(location)
        return True

    # ---- observation, repair, and defense ----------------------------

    def _enemy_frontier(self, game_state):
        """Return config-cost-weighted stationary investment by opponent flank."""
        half = game_state.HALF_ARENA
        strength = [0.0, 0.0]
        turrets = [0, 0]
        for location in game_state.game_map:
            for unit in game_state.game_map[location]:
                if not getattr(unit, "stationary", False) or getattr(unit, "player_index", -1) != 1:
                    continue
                side = 0 if location[0] < half else 1
                try:
                    value = float(unit.cost[SP])
                except (AttributeError, IndexError, TypeError, ValueError):
                    value = 0.0
                if getattr(unit, "upgraded", False):
                    value *= float(self.params["lanes"]["upgraded_structure_multiplier"])
                strength[side] += value
                if unit.unit_type == TURRET:
                    turrets[side] += 1
        return strength, turrets

    def _repair_and_patch(self, game_state, geo, reserve):
        repair = self.params["repair"]
        expected = (
            geo["seals"] + geo["inner_corners"] + geo["early_arm"] + geo["late_arm"]
            + geo["anchors"] + geo["core"] + geo["shoulders"] + geo["centers"]
        )
        for location in expected:
            if not self._time_ok():
                return
            unit = self._stationary_at(game_state, location)
            if unit is None or unit.unit_type not in (WALL, TURRET):
                continue
            health = max(float(getattr(unit, "health", 0.0)), 0.0)
            max_health = max(float(getattr(unit, "max_health", 1.0)), 1.0)
            if health / max_health < float(repair["replace_below_fraction"]):
                game_state.attempt_remove(location)

        depth = max(1, int(round(
            float(self.params["reactive"]["turret_depth_range_multiplier"])
            * self._unit_value(2, "attackRange")
        )))
        half = game_state.HALF_ARENA
        size = game_state.ARENA_SIZE
        inset = int(self.params["reactive"]["inset_from_breach"])
        patches = 0
        for breach in self.recent_breaches:
            if patches >= int(self.params["reactive"]["max_patches_per_turn"]):
                break
            x = int(breach[0])
            toward_center = 1 if x < half else -1
            primary = [max(0, min(size - 1, x + toward_center * inset)), half - depth]
            for location in (primary, [primary[0], max(0, primary[1] - 1)]):
                if not self._valid_our_location(game_state, location):
                    continue
                before = self._stationary_at(game_state, location)
                if before is None and self._sp_available(game_state, TURRET, reserve=reserve):
                    game_state.attempt_spawn(TURRET, location)
                    patches += 1
                unit = self._stationary_at(game_state, location)
                if unit is not None and unit.unit_type == TURRET:
                    self._upgrade_many(game_state, [location], reserve=reserve)
                if patches >= int(self.params["reactive"]["max_patches_per_turn"]):
                    break

    def _rush_active(self, game_state):
        rush = self.params["rush"]
        enemy_mp = float(game_state.get_resource(MP, 1))
        trigger = max(
            float(rush["enemy_scout_equivalent"]) * float(game_state.type_cost(SCOUT)[MP]),
            float(rush["income_trigger_turns"]) * self._mp_income(game_state.turn_number),
        )
        return (
            enemy_mp >= trigger
            or self.last_enemy_mobile >= int(rush["recent_mobile_trigger"])
            or len(self.recent_breaches) >= int(rush["breach_trigger"])
        )

    def _interceptor_screen(self, game_state, geo, active):
        if not active or not self._time_ok():
            return
        half = game_state.HALF_ARENA
        left, right = geo["sally_ports"]
        # A detected enemy-side imbalance sends the screen to that matching flank first.
        sites = [left, right]
        if self.last_enemy_side[0] > self.last_enemy_side[1]:
            sites.reverse()
        interceptor_cost = max(float(game_state.type_cost(INTERCEPTOR)[MP]), 0.01)
        affordable = int(game_state.number_affordable(INTERCEPTOR))
        count = min(
            affordable,
            int(self.params["rush"]["max_interceptors"]),
            max(1, int(math.ceil(
                float(self.params["rush"]["counter_enemy_mp_fraction"])
                * float(game_state.get_resource(MP, 1)) / interceptor_cost
            ))),
        )
        for index in range(count):
            game_state.attempt_spawn(INTERCEPTOR, sites[index % len(sites)])

    def _build_fortress(self, game_state, geo, reserve, rush_active):
        """Wall funnel first, then fill its kill zones from the edge inward."""
        if "wall_order" in geo:
            self._spawn_many(game_state, WALL, geo["wall_order"], reserve)
            if any(self._stationary_at(game_state, location) is None for location in geo["wall_order"]):
                return
            self._spawn_many(game_state, TURRET, geo["turret_order"], reserve)
            self._spawn_many(game_state, TURRET, geo["anchors"] + geo["core"], reserve)
            if game_state.turn_number >= int(self.params["economy"]["upgrade_defense_after_turn"]):
                self._upgrade_many(game_state, geo["turret_order"][:4], reserve)
            return
        inner_corners = list(geo["inner_corners"])
        if self.gate_open_side is not None:
            open_gate = tuple(geo["gates"][self.gate_open_side])
            inner_corners = [location for location in inner_corners if tuple(location) != open_gate]
        funnel_walls = geo["seals"] + inner_corners + geo["early_arm"] + geo["late_arm"]
        self._spawn_many(game_state, WALL, funnel_walls, reserve)
        if any(self._stationary_at(game_state, location) is None for location in funnel_walls):
            return

        self._spawn_many(game_state, TURRET, geo["shoulders"], reserve)
        self._spawn_many(game_state, TURRET, geo["anchors"], reserve)
        self._spawn_many(game_state, TURRET, geo["core"], reserve)
        self._spawn_many(game_state, TURRET, geo["centers"], reserve)
        if game_state.turn_number >= int(self.params["economy"]["upgrade_defense_after_turn"]):
            if not self._upgrade_pair(game_state, geo["anchors"], reserve):
                return
        if rush_active or self.recent_breaches:
            if not self._upgrade_pair(game_state, geo["core"], reserve):
                return
            for pair_start in range(0, len(geo["shoulders"]), 2):
                if not self._upgrade_pair(game_state, geo["shoulders"][pair_start:pair_start + 2], reserve):
                    return

    def _grow_economy(self, game_state, geo, reserve, rush_active):
        if rush_active or game_state.turn_number < int(self.params["economy"]["start_turn"]):
            return
        for location in geo["supports"]:
            if self._support_value(location, False) <= 0.0 and self._support_value(location, True) <= 0.0:
                continue
            self._spawn_many(game_state, SUPPORT, [location], reserve)
        if game_state.turn_number >= int(self.params["economy"]["upgrade_support_after_turn"]):
            for pair_start in range(0, len(geo["supports"]), 2):
                pair = geo["supports"][pair_start:pair_start + 2]
                if all(
                    self._support_value(location, True)
                    >= self._support_value(location, False) * float(self.params["economy"]["support_upgrade_min_efficiency"])
                    for location in pair
                ):
                    self._upgrade_pair(game_state, pair, reserve)

    # ---- actual-path lane choice and committed offense ----------------

    def _candidate_spawns(self, game_state):
        half = game_state.HALF_ARENA
        return [[half - 1, 0], [half, 0], [half - 4, 3], [half + 3, 3]]

    def _best_lane(self, game_state, frontier):
        """Rank a handful of legal spawns by real engine paths and live attacker damage."""
        best = None
        half = game_state.HALF_ARENA
        turret_fallback = self._unit_value(2, "attackDamageWalker")
        for spawn in self._candidate_spawns(game_state):
            if not self._time_ok() or not self._valid_our_location(game_state, spawn):
                continue
            if self._stationary_at(game_state, spawn) is not None:
                continue
            try:
                path = game_state.find_path_to_edge(spawn)
            except Exception:
                continue
            if not path:
                continue
            danger = 0.0
            for point in path:
                for attacker in game_state.get_attackers(point, 0):
                    damage = getattr(attacker, "damage_i", turret_fallback)
                    danger += max(float(damage), 0.0)
            side = 0 if path[-1][0] < half else 1
            score = danger + float(self.params["lanes"]["frontier_weight"]) * frontier[side]
            candidate = (score, danger, side, spawn, path)
            if best is None or candidate[:4] < best[:4]:
                best = candidate
        return best

    def _cannon_threshold(self, game_state):
        scout_cost = max(float(game_state.type_cost(SCOUT)[MP]), 0.01)
        base = max(
            float(self.params["offense"]["minimum_scouts"]) * scout_cost,
            float(self.params["offense"]["income_bank_turns"]) * self._mp_income(game_state.turn_number),
        )
        escalated = base + self.waves_fired * float(self.params["offense"]["bank_escalation_income_turns"]) * self._mp_income(game_state.turn_number)
        max_bank = float(self.params["offense"]["max_income_bank_turns"]) * self._mp_income(game_state.turn_number)
        cap = float(self.config.get("resources", {}).get("maxBits", escalated))
        return min(cap, max(base, min(escalated, max_bank)) * (1.0 + self.defense_bias * float(self.params["defense_bias"]["bank_multiplier"])))

    def _prepare_or_fire_cannon(self, game_state, geo, frontier, turrets, rush_active):
        if not self._time_ok():
            self.mode = "deadline_hold"
            return
        offense = self.params["offense"]
        if game_state.turn_number < int(offense["start_turn"]):
            self.mode = "opening"
            return
        lane = self._best_lane(game_state, frontier)
        if lane is None:
            self.mode = "no_lane"
            return
        _, _danger, side, spawn, _path = lane
        mp = float(game_state.get_resource(MP))
        if mp + 1e-9 < self._cannon_threshold(game_state):
            self.mode = "bank"
            return
        # A weak temporary arc wall is removed first; a delayed gate avoids a dribble into
        # the old route while retaining the permanent corner seals.
        if self.params["gate"]["enabled"]:
            if self.gate_open_side != side:
                gate = geo["gates"][side]
                game_state.attempt_remove(gate)
                self.gate_open_side = side
                self.gate_open_turn = game_state.turn_number
                self.mode = "gate_prepare"
                return
            removal_turns = int(max(0.0, self._unit_value(0, "turnsRequiredToRemove")))
            prepare_turns = max(int(self.params["gate"]["prepare_turns"]), removal_turns)
            if game_state.turn_number < self.gate_open_turn + prepare_turns:
                self.mode = "gate_wait"
                return
        scout_cost = max(float(game_state.type_cost(SCOUT)[MP]), 0.01)
        reserve = float(offense["mp_reserve_interceptor_equivalent"]) * float(game_state.type_cost(INTERCEPTOR)[MP])
        affordable_scouts = int(max(0.0, mp - reserve) // scout_cost)
        affordable_scouts = min(affordable_scouts, int(offense["max_scouts_per_cannon"]))
        if affordable_scouts < int(offense["minimum_scouts"]):
            self.mode = "bank"
            return
        dense_enemy = turrets[side] >= int(offense["demolisher_turret_trigger"])
        if dense_enemy and game_state.number_affordable(DEMOLISHER) > 0:
            breakers = min(int(offense["max_demolishers"]), game_state.number_affordable(DEMOLISHER))
            game_state.attempt_spawn(DEMOLISHER, spawn, breakers)
        game_state.attempt_spawn(SCOUT, spawn, affordable_scouts)
        self.waves_fired += 1
        self.gate_open_side = None
        self.mode = "cannon"

    # ---- one turn of policy -------------------------------------------

    def strategy(self, game_state):
        self.half_arena = game_state.HALF_ARENA
        geo = self.geometry(game_state)
        frontier, turrets = self._enemy_frontier(game_state)
        rush_active = self._rush_active(game_state)
        self.mode = "rush_fortify" if rush_active else "fortify"
        reserve = (
            float(self.params["repair"]["sp_reserve_wall_equivalent"]) * float(game_state.type_cost(WALL)[SP])
            if (rush_active or self.recent_breaches) else 0.0
        )
        self._repair_and_patch(game_state, geo, reserve)
        invest_now = (
            not rush_active
            and game_state.turn_number >= int(self.params["economy"]["first_support_after_turn"])
            and any(self._stationary_at(game_state, location) is None for location in geo["supports"])
        )
        if invest_now:
            self._grow_economy(game_state, geo, reserve, rush_active)
        self._build_fortress(game_state, geo, reserve, rush_active)
        self._interceptor_screen(game_state, geo, rush_active)
        if not invest_now:
            self._grow_economy(game_state, geo, reserve, rush_active)
        self._prepare_or_fire_cannon(game_state, geo, frontier, turrets, rush_active)

    # ---- action-frame telemetry ---------------------------------------

    def on_action_frame(self, turn_string):
        try:
            state = json.loads(turn_string)
            events = state.get("events", {})
            for breach in events.get("breach", []):
                if len(breach) >= 5 and int(breach[4]) == 2:
                    location = breach[0]
                    self.pending_breaches.append([int(location[0]), int(location[1])])
            for spawn in events.get("spawn", []):
                if len(spawn) < 4 or int(spawn[3]) != 2:
                    continue
                unit_index = int(spawn[1])
                mobile_indices = (
                    self.unit_index[SCOUT],
                    self.unit_index[DEMOLISHER],
                    self.unit_index[INTERCEPTOR],
                )
                if unit_index not in mobile_indices:
                    continue
                self.current_enemy_mobile += 1
                if unit_index == self.unit_index[SCOUT]:
                    self.current_enemy_scouts += 1
                location = spawn[0]
                if self.half_arena is not None:
                    side = 0 if int(location[0]) < self.half_arena else 1
                    self.current_enemy_side[side] += 1
        except Exception:
            pass


if __name__ == "__main__":
    AlgoStrategy().start()
