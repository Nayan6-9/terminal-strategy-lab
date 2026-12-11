import json
import math

import gamelib


class AlgoStrategy(gamelib.AlgoCore):
    """A deterministic, route-aware rush bot with a deliberately small policy."""

    def on_game_start(self, config):
        self.config = config
        units = config["unitInformation"]
        self.WALL, self.SUPPORT, self.TURRET = [units[i]["shorthand"] for i in range(3)]
        self.SCOUT, self.DEMOLISHER, self.INTERCEPTOR = [units[i]["shorthand"] for i in range(3, 6)]
        self.SP, self.MP = 0, 1
        self.cost = {
            unit["shorthand"]: (unit.get("cost1", 0) or 0, unit.get("cost2", 0) or 0)
            for unit in units
        }
        self.scout_health = float(units[3].get("startHealth", 1) or 1)
        self.demo_range = float(units[4].get("attackRange", 4.5) or 4.5)
        self.spine_walls = [(0, 13), (27, 13)]
        self.spine_turrets = (
            [(3, 12), (24, 12), (25, 12), (26, 12)]
            + [(x, 13) for x in range(2, 13)]
            + [(x, 13) for x in range(24, 27)]
        )
        self.support_tree = [(13, 2), (14, 2), (12, 3), (15, 3), (11, 4), (16, 4)]
        self.launches = [(13, 0), (14, 0), (11, 2), (16, 2)]
        self.route_value = {tuple(point): 0 for point in self.launches}
        self.own_scores = 0
        self.enemy_breaches = []
        self.handled_breaches = 0
        self.last_attack = None
        self.last_attack_turn = -99
        self.score_at_launch = 0
        self.scout_failures = 0
        self.demo_failures = 0
        self.next_scout_min = 10
        self.last_failed_route = None
        self.demo_opened = False
        self.last_success_turn = -99
        self.corner_hits = {"left": 0, "right": 0}
        self.breach_counts = {}
        self.fresh_breaches = []
        self.seen_enemy_mobile_ids = set()
        self.enemy_wave_turns = {3: [], 4: []}
        self.enemy_wave_turn_seen = set()
        self.enemy_wave_ids = {3: {}, 4: {}}
        self.own_structure_loss_turns = []
        self.enemy_breach_turn_counts = {}
        self.seen_breach_events = set()
        self.seen_death_events = set()
        self.last_enemy_breach_x = None
        self.reserved_path = set()

    def on_turn(self, turn_state):
        game_state = gamelib.GameState(self.config, turn_state)
        game_state.suppress_warnings(True)
        try:
            self.play_turn(game_state)
        except Exception as error:
            gamelib.debug_write("rescue_strat_fast recovered: {}".format(error))
        finally:
            game_state.submit_turn()

    def play_turn(self, state):
        turn = state.turn_number
        if turn == 0:
            # This is exactly 40 SP under the supplied live config: 2 upgraded
            # walls (4) plus eighteen 2-SP turrets (36). No information units.
            self.build_opening_spine(state)
            return

        self.settle_previous_attack(turn)
        new_breaches = self.read_corner_pressure()
        self.send_predicted_interceptors(state, turn)
        offense_plan = None if new_breaches >= 4 else self.plan_offense(state, turn)
        self.reserved_path = set()
        if offense_plan is not None:
            self.reserved_path = {tuple(tile) for tile in offense_plan["option"]["path"]}
        self.maintain_spine(state)
        # A support every third turn is worth more than another isolated gun;
        # otherwise extend corner depth before spending surplus on support.
        if new_breaches:
            self.harden_breached_route(state)
            self.add_edge_defense(state)
            self.add_support(state)
        elif turn % 3 == 2:
            self.add_support(state)
            self.add_edge_defense(state)
        else:
            self.add_edge_defense(state)
            self.add_support(state)
        if offense_plan is not None:
            self.deploy(state, offense_plan["unit"], offense_plan["option"],
                        offense_plan["count"], turn)

    def build_opening_spine(self, state):
        state.attempt_spawn(self.WALL, self.spine_walls)
        state.attempt_upgrade(self.spine_walls)
        state.attempt_spawn(self.TURRET, self.spine_turrets)

    def maintain_spine(self, state):
        # Rebuild only holes; this preserves the T0 geometry rather than adding
        # opportunistic structures across paths.
        for point in self.spine_walls:
            if not state.contains_stationary_unit(point):
                if tuple(point) not in self.reserved_path:
                    state.attempt_spawn(self.WALL, point)
            state.attempt_upgrade(point)
        for point in self.spine_turrets:
            if (not state.contains_stationary_unit(point)
                    and tuple(point) not in self.reserved_path):
                state.attempt_spawn(self.TURRET, point)

    def read_corner_pressure(self):
        fresh = self.enemy_breaches[self.handled_breaches:]
        self.handled_breaches = len(self.enemy_breaches)
        self.fresh_breaches = fresh
        for point in fresh:
            key = tuple(point)
            self.breach_counts[key] = self.breach_counts.get(key, 0) + 1
            self.last_enemy_breach_x = point[0]
            if point[0] <= 3:
                self.corner_hits["left"] += 1
            elif point[0] >= 24:
                self.corner_hits["right"] += 1
        return len(fresh)

    def add_edge_defense(self, state):
        # Tucked a few cells in from the bottom edge, these answer corner routes
        # without blocking any of the four launch points.
        trees = {
            "left": [(1, 12), (2, 12), (2, 11), (3, 11)],
            "right": [(26, 12), (25, 11), (24, 11), (23, 11)],
        }
        tower_cost = self.cost[self.TURRET][self.SP]

        # A breach at an interior edge cell is more informative than a generic
        # left/right label.  Put depth immediately above that exact route; this
        # catches waves exiting around (10,3)/(17,3), which the corner-only
        # response otherwise ignores completely.
        for x, y in reversed(self.fresh_breaches[-6:]):
            if x <= 3 or x >= 24:
                continue
            candidates = ((x, min(12, y + 2)),
                          (max(0, x - 1), min(12, y + 3)),
                          (min(27, x + 1), min(12, y + 3)))
            for point in candidates:
                if state.get_resource(self.SP) < tower_cost:
                    break
                if (tuple(point) not in self.reserved_path
                        and not state.contains_stationary_unit(point)):
                    state.attempt_spawn(self.TURRET, point)
                    break
        side_order = ("left", "right") if state.turn_number % 2 else ("right", "left")
        side_order = sorted(side_order, key=lambda side: -self.corner_hits[side])
        for side in side_order:
            placed = 0
            for point in trees[side]:
                limit = 2 if self.corner_hits[side] else 1
                if placed == limit or state.get_resource(self.SP) < tower_cost:
                    break
                if (tuple(point) not in self.reserved_path
                        and not state.contains_stationary_unit(point)):
                    placed += state.attempt_spawn(self.TURRET, point)
            if placed and not self.corner_hits[side]:
                break

    def add_support(self, state):
        # One support per turn makes the central tree grow only from surplus SP.
        reserve = self.cost[self.TURRET][self.SP]
        support_cost = self.cost[self.SUPPORT][self.SP]
        if state.get_resource(self.SP) < reserve + support_cost:
            return
        for point in self.support_tree:
            if (tuple(point) not in self.reserved_path
                    and not state.contains_stationary_unit(point)):
                state.attempt_spawn(self.SUPPORT, point)
                return

    def settle_previous_attack(self, turn):
        if self.last_attack is None or turn <= self.last_attack["turn"]:
            return
        attack = self.last_attack
        point = attack["point"]
        breaches = max(0, self.own_scores - self.score_at_launch)
        count = max(1, attack["count"])
        if attack["unit"] == self.SCOUT:
            rate = float(breaches) / count
            if rate >= 0.20:
                self.route_value[point] = min(2, self.route_value[point] + 1)
                self.scout_failures = 0
                self.demo_failures = 0
                self.next_scout_min = 10
                self.last_failed_route = None
                self.demo_opened = False
                self.last_success_turn = turn
            elif rate >= 0.05:
                # A partially productive ram is evidence for the corridor, but
                # not permission to follow it with a smaller dribble.
                self.route_value[point] = min(2, self.route_value[point] + 1)
                self.next_scout_min = min(24, max(20, count + 2))
                self.last_failed_route = dict(attack["metrics"], count=count)
                self.demo_opened = False
            else:
                self.route_value[point] = max(-2, self.route_value[point] - 1)
                self.scout_failures += 1
                self.next_scout_min = min(
                    24, max(16, count + 4, int(math.ceil(1.25 * count))))
                self.last_failed_route = dict(attack["metrics"], count=count)
                self.demo_opened = False
                # Two failed EMPs do not permanently disable the counter.  A
                # later failed ram starts one fresh, bounded clear cycle.
                if self.demo_failures >= 2:
                    self.demo_failures = 0
        else:
            structural_success = attack["structure_kills"] >= 2
            if breaches or structural_success:
                self.route_value[point] = min(2, self.route_value[point] + 1)
                self.demo_failures = 0
                self.demo_opened = True
            else:
                self.route_value[point] = max(-2, self.route_value[point] - 1)
                self.demo_failures += 1
                self.demo_opened = False
        self.last_attack = None

    def route_options(self, state, unit_type):
        options = []
        for point in self.launches:
            point_list = list(point)
            # Route geometry must not depend on the amount of MP currently in
            # the bank; affordability is checked only when deploying.
            if state.contains_stationary_unit(point_list):
                continue
            path = state.find_path_to_edge(point_list)
            if not path:
                continue
            exposure = 0.0
            attackers = set()
            for tile in path:
                for attacker in state.get_attackers(tile, 0):
                    exposure += float(attacker.damage_i)
                    attackers.add((attacker.x, attacker.y, attacker.unit_type))

            target_edge = state.get_target_edge(point_list)
            edge = {tuple(tile) for tile in state.game_map.get_edge_locations(target_edge)}
            endpoint = tuple(path[-1])
            reaches_edge = endpoint in edge

            contacts = {}
            range_sq = self.demo_range * self.demo_range
            for location in state.game_map:
                for target in state.game_map[location]:
                    if target.player_index != 1 or not target.stationary:
                        continue
                    if any((location[0] - tile[0]) ** 2 + (location[1] - tile[1]) ** 2 <= range_sq
                           for tile in path):
                        contacts[(location[0], location[1])] = target
            soft = [target for target in contacts.values()
                    if target.unit_type in (self.WALL, self.SUPPORT)]
            target_value = sum(float(target.cost[self.SP]) for target in contacts.values())
            soft_value = sum(float(target.cost[self.SP]) for target in soft)
            required = max(
                10,
                len(attackers) + 8,
                int(math.ceil(exposure / (2.0 * self.scout_health))) + 3,
            )
            options.append({
                "point": tuple(point),
                "path": path,
                "endpoint": endpoint,
                "corridor": tuple(tuple(tile) for tile in path[-12:]),
                "reaches_edge": reaches_edge,
                "exposure": exposure,
                "unique_attackers": len(attackers),
                "required_scouts": required,
                "contacts": len(contacts),
                "soft_contacts": len(soft),
                "target_value": target_value,
                "soft_value": soft_value,
            })
        return options

    def choose_route(self, state, unit_type, for_demo=False):
        options = self.route_options(state, unit_type)
        if not options:
            return None
        edge_routes = [option for option in options if option["reaches_edge"]]
        if edge_routes:
            options = edge_routes

        # A side launch is not a distinct adaptation when it merges into the
        # same terminal corridor as an apex launch.  Canonicalize first and
        # keep the geometrically dominant representative independent of route
        # history.
        canonical = {}
        for option in options:
            key = option["endpoint"]
            incumbent = canonical.get(key)
            geometry = (option["exposure"], option["unique_attackers"],
                        option["point"][1], len(option["path"]), option["point"][0])
            if incumbent is None:
                canonical[key] = option
                continue
            incumbent_geometry = (
                incumbent["exposure"], incumbent["unique_attackers"],
                incumbent["point"][1], len(incumbent["path"]), incumbent["point"][0])
            if geometry < incumbent_geometry:
                canonical[key] = option
        options = list(canonical.values())

        if for_demo:
            soft_options = [option for option in options if option["soft_contacts"] >= 4]
            if not soft_options:
                return min(options, key=lambda option: (
                    option["exposure"], option["unique_attackers"],
                    option["point"][1], option["point"][0]))
            minimum_exposure = min(option["exposure"] for option in soft_options)
            budget = 1.5 * minimum_exposure + 50.0
            safe = [option for option in soft_options if option["exposure"] <= budget]
            best_soft_value = max(option["soft_value"] for option in safe)
            safe = [option for option in safe if option["soft_value"] == best_soft_value]
            return min(safe, key=lambda option: (
                option["exposure"], option["unique_attackers"],
                -option["soft_contacts"], -option["target_value"],
                option["point"][1], option["point"][0]))

        def scout_key(option):
            return (
                option["required_scouts"], option["exposure"],
                option["unique_attackers"],
                -self.route_value[option["point"]],
                option["point"][1], len(option["path"]), option["point"][0],
            )

        best = min(options, key=scout_key)
        failed = self.last_failed_route
        if failed and best["corridor"] == failed["corridor"]:
            # Retarget only to a genuinely different corridor whose current
            # geometry is close.  The old rule changed spawn unconditionally,
            # even when both spawns merged into the same kill corridor or the
            # alternative was dramatically more dangerous.
            alternatives = [
                option for option in options
                if option["corridor"] != failed["corridor"]
                and option["required_scouts"] <= best["required_scouts"] + 2
                and option["exposure"] <= best["exposure"] * 1.25 + 1.0
            ]
            if alternatives:
                best = min(alternatives, key=scout_key)
        return best

    def enemy_unit_count(self, state, unit_type):
        return sum(1 for location in state.game_map for unit in state.game_map[location]
                   if unit.player_index == 1 and unit.unit_type == unit_type)

    def harden_breached_route(self, state):
        """Turn a catastrophic/repeated exit coordinate into an actual plug."""
        current = {}
        for point in self.fresh_breaches:
            key = tuple(point)
            current[key] = current.get(key, 0) + 1
        turret_cost = self.cost[self.TURRET][self.SP]
        for (x, y), hits in sorted(current.items(), key=lambda item: (-item[1], item[0])):
            if hits < 4 and self.breach_counts.get((x, y), 0) < 8:
                continue

            # Exact boundary cells matter.  The previous response built only
            # two or three cells above the exit, leaving the same path open.
            if x >= 14:
                plug = ((x, y), (x - 1, y - 1), (x + 1, y + 1))
            else:
                plug = ((x, y), (x + 1, y - 1), (x - 1, y + 1))
            for point in plug:
                if state.get_resource(self.SP) < turret_cost:
                    break
                if (point[1] < 0 or point[1] >= 14
                        or not state.game_map.in_arena_bounds(point)
                        or tuple(point) in self.reserved_path):
                    continue
                if not state.contains_stationary_unit(point):
                    state.attempt_spawn(self.TURRET, point)

            # Four nearby upgraded turrets are a bounded response to a wave
            # that already proved the base five-damage cap insufficient.
            nearby = []
            for location in state.game_map:
                if location[1] >= 14:
                    continue
                unit = state.contains_stationary_unit(location)
                if (unit and unit.player_index == 0 and unit.unit_type == self.TURRET
                        and not unit.upgraded
                        and state.game_map.distance_between_locations(location, (x, y)) <= 3.5):
                    nearby.append((state.game_map.distance_between_locations(location, (x, y)),
                                   tuple(location)))
            for _distance, point in sorted(nearby)[:4]:
                state.attempt_upgrade(point)

    def send_predicted_interceptors(self, state, turn):
        """Reserve MP on the exact cadence turn of a substantial repeat wave."""
        # This MP spend is reserved for a proved catastrophic wave.  A looser
        # three-breach trigger regressed the widened field by answering normal
        # pressure with five interceptors instead of preserving the attack bank.
        dangerous = [wave_turn for wave_turn, count in self.enemy_breach_turn_counts.items()
                     if count >= 12]
        if not dangerous:
            return 0
        due = False
        thresholds = {3: 8, 4: 6}
        for unit_index, waves in self.enemy_wave_ids.items():
            turns = sorted(turn for turn, ids in waves.items()
                           if len(ids) >= thresholds[unit_index])
            if len(turns) < 2:
                continue
            previous, latest = turns[-2], turns[-1]
            gap = latest - previous
            if gap < 2 or gap > 10:
                continue
            if (turn == latest + gap
                    and turn - max(dangerous) <= gap + 1):
                due = True
                break
        if not due:
            return 0
        cost = self.cost[self.INTERCEPTOR][self.MP]
        count = min(5, int(state.get_resource(self.MP) // cost))
        if count < 2:
            return 0
        point = (10, 3) if self.last_enemy_breach_x is not None and self.last_enemy_breach_x < 14 \
            else (17, 3)
        # The starter kit represents edge locations as lists; passing a tuple
        # makes can_spawn reject an otherwise-valid mobile edge coordinate.
        return state.attempt_spawn(self.INTERCEPTOR, list(point), count)

    def plan_offense(self, state, turn):
        scout_cost = self.cost[self.SCOUT][self.MP]
        demo_cost = self.cost[self.DEMOLISHER][self.MP]
        mp = state.get_resource(self.MP)
        if turn == 1:
            # The ten-game ranked batch made the old unconditional eight-scout
            # wave 3/10.  Probe only a genuinely light opening; otherwise keep
            # all MP for the first sized assault.
            enemy_turrets = self.enemy_unit_count(state, self.TURRET)
            if enemy_turrets > 3 or len(self.seen_enemy_mobile_ids) >= 2:
                return None
            option = self.choose_route(state, self.SCOUT)
            if option is not None and mp >= 8 * scout_cost:
                return {"unit": self.SCOUT, "option": option, "count": 8}
            return None

        if turn - self.last_attack_turn < 2:
            return None

        option = self.choose_route(state, self.SCOUT)
        if option is None:
            return None

        demo_option = self.choose_route(state, self.DEMOLISHER, for_demo=True)
        affordable_demos = int(mp // demo_cost)
        soft_clear = demo_option is not None and demo_option["soft_contacts"] >= 4
        over_scout_cap = option["required_scouts"] > 24
        wants_demo = soft_clear and (self.scout_failures >= 1 or over_scout_cap)
        if wants_demo and not self.demo_opened and self.demo_failures < 2:
            if turn - self.last_attack_turn >= 3 and affordable_demos >= 6:
                return {"unit": self.DEMOLISHER, "option": demo_option,
                        "count": min(10, affordable_demos)}
            # This was the ranked-v1 fall-through bug: while waiting for the
            # EMP cooldown, the policy spent the bank on another 24 scouts.
            return None

        needed = option["required_scouts"]
        if not option["reaches_edge"]:
            needed = max(16, needed)
        needed = max(needed, self.next_scout_min)

        failed = self.last_failed_route
        globally_improved = False
        if failed:
            globally_improved = (
                option["exposure"] <= 0.75 * failed["exposure"]
                or option["unique_attackers"] <= failed["unique_attackers"] - 2)
        if failed and option["corridor"] == failed["corridor"]:
            improved = (option["exposure"] <= 0.75 * failed["exposure"]
                        or option["unique_attackers"] <= failed["unique_attackers"] - 2
                        or option["endpoint"] != failed["endpoint"])
            if not improved:
                needed = max(needed, self.next_scout_min)
                if failed["count"] >= 24:
                    return None
        if (failed and failed["count"] >= 24 and not globally_improved
                and turn - self.last_attack_turn < 6):
            return None

        affordable_scouts = int(mp // scout_cost)
        if needed <= 24 and affordable_scouts >= needed:
            return {"unit": self.SCOUT, "option": option,
                    "count": min(24, affordable_scouts)}
        return None

    def deploy(self, state, unit_type, option, count, turn):
        point = list(option["point"])
        deployed = state.attempt_spawn(unit_type, point, count)
        if deployed:
            metrics = {
                "endpoint": option["endpoint"],
                "corridor": option["corridor"],
                "exposure": option["exposure"],
                "unique_attackers": option["unique_attackers"],
            }
            self.last_attack = {
                "turn": turn, "point": tuple(point), "unit": unit_type,
                "count": deployed, "metrics": metrics, "structure_kills": 0,
            }
            self.last_attack_turn = turn
            self.score_at_launch = self.own_scores
            if unit_type == self.SCOUT:
                self.demo_opened = False

    def on_action_frame(self, turn_string):
        try:
            frame = json.loads(turn_string)
            events = frame.get("events", {})
        except (TypeError, ValueError):
            return
        turn_info = frame.get("turnInfo", [])
        action_turn = int(turn_info[1]) if len(turn_info) >= 2 else -1
        for spawn in events.get("spawn", []):
            if len(spawn) < 4:
                continue
            if int(spawn[1]) == 5 and int(spawn[3]) == 2:
                self.seen_enemy_mobile_ids.add(str(spawn[2]))
            unit_index, player = int(spawn[1]), int(spawn[3])
            wave_key = (action_turn, unit_index)
            if (player == 2 and unit_index in self.enemy_wave_turns
                    and wave_key not in self.enemy_wave_turn_seen):
                self.enemy_wave_turn_seen.add(wave_key)
                self.enemy_wave_turns[unit_index].append(action_turn)
            if player == 2 and unit_index in self.enemy_wave_ids:
                waves = self.enemy_wave_ids[unit_index]
                waves.setdefault(action_turn, set()).add(str(spawn[2]))
        for death in events.get("death", []):
            if len(death) < 4:
                continue
            death_key = (str(death[2]), int(death[3]))
            if death_key in self.seen_death_events:
                continue
            self.seen_death_events.add(death_key)
            removed = len(death) >= 5 and bool(death[4])
            if (self.last_attack is not None and int(death[3]) == 2
                    and int(death[1]) < 3 and not removed):
                self.last_attack["structure_kills"] += 1
            if (int(death[3]) == 1 and int(death[1]) < 3 and not removed
                    and (not self.own_structure_loss_turns
                         or self.own_structure_loss_turns[-1] != action_turn)):
                self.own_structure_loss_turns.append(action_turn)
        for breach in events.get("breach", []):
            if len(breach) < 5:
                continue
            breach_key = (str(breach[3]), int(breach[4]))
            if breach_key in self.seen_breach_events:
                continue
            self.seen_breach_events.add(breach_key)
            if breach[4] == 1:
                self.own_scores += 1
            else:
                point = (int(breach[0][0]), int(breach[0][1]))
                self.enemy_breaches.append(point)
                self.last_enemy_breach_x = point[0]
                self.enemy_breach_turn_counts[action_turn] = (
                    self.enemy_breach_turn_counts.get(action_turn, 0) + 1)


if __name__ == "__main__":
    AlgoStrategy().start()
