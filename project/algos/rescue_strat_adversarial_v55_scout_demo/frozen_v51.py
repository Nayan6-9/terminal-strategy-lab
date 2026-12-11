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
        self.scout_mp_cost = float(self.cost[self.SCOUT][self.MP] or 1)
        self.predictive_bank_mp = 16.0 * self.scout_mp_cost
        self.predictive_rearm_mp = 8.0 * self.scout_mp_cost
        self.demo_range = float(units[4].get("attackRange", 4.5) or 4.5)
        self.turret_range = float(units[2].get("attackRange", 4.5) or 4.5)
        self.spine_walls = [(0, 13), (27, 13)]
        self.spine_turrets = (
            [(3, 12), (24, 12), (25, 12), (26, 12)]
            + [(x, 13) for x in range(2, 13)]
            + [(x, 13) for x in range(24, 27)]
        )
        self.support_tree = [(13, 2), (14, 2), (12, 3), (15, 3), (11, 4), (16, 4)]
        support_upgrade = units[1].get("upgrade", {})
        self.support_upgrade_cost = float(
            support_upgrade.get("cost1", units[1].get("cost1", 0)) or 0)
        # Mobile edges are generated from the live map.  Keeping only a
        # hand-picked quartet here made an otherwise legal launch space
        # disappear after a defended corridor stalled.
        self.launches = ()
        self.route_value = {}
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
        self.demo_opened_point = None
        self.demo_opened_turn = -99
        self.demo_opened_path = ()
        self.rebuilt_demo_retry = None
        self.last_success_turn = -99
        self.corner_hits = {"left": 0, "right": 0}
        self.breach_counts = {}
        self.fresh_breaches = []
        self.seen_enemy_mobile_ids = set()
        self.enemy_wave_turns = {3: [], 4: []}
        self.enemy_wave_turn_seen = set()
        self.enemy_wave_ids = {3: {}, 4: {}}
        self.enemy_spawn_ids = {}
        self.enemy_uid_wave = {}
        self.enemy_wave_breach_ids = {}
        self.own_structure_loss_turns = []
        self.enemy_breach_turn_counts = {}
        self.seen_breach_events = set()
        self.seen_death_events = set()
        self.last_enemy_breach_x = None
        self.reserved_path = set()
        self.committed_retry_path = set()
        self.opponent_bank_armed = True
        self.last_predictive_trap_turn = -99
        self.predictive_turrets_built = 0
        self.predictive_rail_cells = set()
        self.shielded_retry_used = False
        self.partial_attack_streak = 0
        self.last_partial_turn = -99
        self.reserved_launches = set()
        self.enemy_mobile_pressure = []
        self.last_enemy_demo_turn = -99
        self.last_enemy_demo_point = None
        self.last_structure_loss_turn = -99
        self.consecutive_nonprogress = 0
        self.last_validation_failed = False
        self.last_enemy_structure_remove_turn = -99
        self.enemy_structure_remove_turns = []
        self.last_urgent_interceptor_turn = {}
        self.unit_by_index = {
            index: unit["shorthand"] for index, unit in enumerate(units)
        }

    def observe_deploy_frame(self, turn_state):
        """Remember public remove pulses visible at the next deploy boundary."""
        try:
            frame = json.loads(turn_state)
        except (TypeError, ValueError):
            return
        info = frame.get("turnInfo", ())
        turn = int(info[1]) if len(info) >= 2 else -1
        for death in frame.get("events", {}).get("death", ()):
            if (len(death) >= 5 and int(death[3]) == 2
                    and int(death[1]) < 3 and bool(death[4])):
                self.last_enemy_structure_remove_turn = turn
                if (not self.enemy_structure_remove_turns
                        or self.enemy_structure_remove_turns[-1] != turn):
                    self.enemy_structure_remove_turns.append(turn)
                    self.enemy_structure_remove_turns = self.enemy_structure_remove_turns[-8:]

    def on_turn(self, turn_state):
        self.observe_deploy_frame(turn_state)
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
            self.reserved_launches = set(self.response_launches(state))
            self.build_opening_spine(state)
            return

        # Preserve a diverse response portfolio, not the entire spawn edge.
        # Reserving every edge cell removed several of the strongest defensive
        # placements and turned a v4 control win into a catastrophic loss.
        self.reserved_launches = set(self.response_launches(state))
        self.annotate_previous_attack_progress(state)
        self.settle_previous_attack(turn)
        new_breaches = self.read_corner_pressure()
        # The exact exit is also a legal launch cell.  Building directly on it
        # can harden one defense while silently poisoning our future offense;
        # answer beside/above it and keep the exit itself available this turn.
        legal_launches = set(self.mobile_launches(state))
        repeated_exits = {
            tuple(point) for point in self.fresh_breaches
            if self.breach_counts.get(tuple(point), 0) >= 8
        }
        # A fresh exit remains a response launch on the acute turn.  Once the
        # same coordinate has leaked eight units, however, it stops outranking
        # an exact plug; otherwise the threshold in harden_breached_route is
        # unreachable for portfolio cells such as (10, 3).
        self.reserved_launches.difference_update(repeated_exits)
        self.reserved_launches.update(
            tuple(point) for point in self.fresh_breaches
            if (tuple(point) in legal_launches
                and tuple(point) not in repeated_exits))
        self.refresh_committed_retry_path(state, turn)
        prediction = self.predict_enemy_wave(state, turn)
        self.send_predicted_interceptors(state, turn, prediction)
        offense_plan = (None if (new_breaches >= 4 or repeated_exits
                                 or self.path_change_due(turn))
                        else self.plan_offense(state, turn))
        offense_plan = self.hedge_path_manipulation(state, turn, offense_plan)
        self.reserved_path = set()
        if offense_plan is not None:
            self.reserved_path = {tuple(tile) for tile in offense_plan["option"]["path"]}
        self.maintain_spine(state)
        shield_upgrades = self.prepare_push_shields(state, offense_plan)
        if (offense_plan is not None and offense_plan.get("shielded_retry")
                and shield_upgrades < 2):
            offense_plan = None
        # A proved same-lane cadence gets its rail before generic growth, while
        # actual breach repair always keeps first claim on SP.  This prevents a
        # repeated zero-breach wave from quietly eroding the same corridor
        # until the first ten-unit leak, without starving emergency hardening.
        predictive_built = 0
        if new_breaches:
            self.harden_breached_route(state)
            self.add_edge_defense(state)
            self.add_support(state)
        else:
            if prediction is not None and prediction.get("stationary_due"):
                predictive_built = self.build_predictive_route_trap(
                    state, turn, prediction)
            # A support every third turn is worth more than another isolated
            # gun; otherwise extend corner depth before spending surplus.
            if turn % 3 == 2:
                self.add_support(state)
                self.add_edge_defense(state)
            else:
                self.add_edge_defense(state)
                self.add_support(state)
        if not predictive_built:
            self.build_predictive_route_trap(state, turn, prediction)
        if offense_plan is not None:
            deployed = self.deploy(state, offense_plan["unit"], offense_plan["option"],
                                   offense_plan["count"], turn)
            if deployed and offense_plan.get("validation_volley"):
                self.last_attack["validation_volley"] = True
            if deployed and offense_plan.get("shielded_retry"):
                self.shielded_retry_used = True
            if deployed and offense_plan.get("rebuilt_demo_validation"):
                self.rebuilt_demo_retry = None

    def build_opening_spine(self, state):
        state.attempt_spawn(self.WALL, self.spine_walls)
        state.attempt_upgrade(self.spine_walls)
        state.attempt_spawn(self.TURRET, self.spine_turrets)

    def mobile_launches(self, state):
        """Return every currently legal bottom-edge spawn in stable order."""
        game_map = state.game_map
        points = (game_map.get_edge_locations(game_map.BOTTOM_LEFT)
                  + game_map.get_edge_locations(game_map.BOTTOM_RIGHT))
        return tuple(sorted(
            (tuple(point) for point in points
             if not state.contains_stationary_unit(point)),
            key=lambda point: (point[1], point[0]),
        ))

    def response_launches(self, state):
        """Keep central offense and two lane-matched interceptor cells open."""
        legal = set(self.mobile_launches(state))
        preferred = ((13, 0), (14, 0), (11, 2), (16, 2), (10, 3), (17, 3))
        return tuple(point for point in preferred if point in legal)

    def is_reserved(self, point):
        return tuple(point) in self.reserved_launches or tuple(point) in self.reserved_path

    def is_generic_reserved(self, point):
        """Protect a proved retry corridor from optional growth only."""
        return self.is_reserved(point) or tuple(point) in self.committed_retry_path

    def refresh_committed_retry_path(self, state, turn):
        """Keep only the own-half demo corridor until its scout retry expires.

        This reservation deliberately does not flow through ``is_reserved``:
        spine rebuild and acute breach hardening retain their v5 precedence.
        Optional edge/support growth and predictive rails consult the narrower
        generic reservation instead.
        """
        active_demo = (self.demo_opened and self.demo_opened_path
                       and turn - self.demo_opened_turn <= 8)
        pending = self.rebuilt_demo_retry
        active_rebuild = bool(
            pending and turn - int(pending.get("turn", -99)) <= 8)
        if not active_demo and not active_rebuild:
            self.committed_retry_path = set()
            return
        path = self.demo_opened_path if active_demo else pending["path"]
        self.committed_retry_path = {
            tuple(tile) for tile in path
            if tile[1] < state.game_map.HALF_ARENA
        }

    def maintain_spine(self, state):
        # Rebuild only holes; this preserves the T0 geometry rather than adding
        # opportunistic structures across paths.
        for point in self.spine_walls:
            if not state.contains_stationary_unit(point):
                if not self.is_reserved(point):
                    state.attempt_spawn(self.WALL, point)
            state.attempt_upgrade(point)
        for point in self.spine_turrets:
            if (not state.contains_stationary_unit(point)
                    and not self.is_reserved(point)):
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
                if (not self.is_generic_reserved(point)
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
                if (not self.is_generic_reserved(point)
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
            if (not self.is_generic_reserved(point)
                    and not state.contains_stationary_unit(point)):
                state.attempt_spawn(self.SUPPORT, point)
                return

    def upgradeable_supports(self, state):
        supports = []
        for point in self.support_tree:
            unit = state.contains_stationary_unit(point)
            if (unit and unit.player_index == 0 and unit.unit_type == self.SUPPORT
                    and not unit.upgraded):
                supports.append(point)
        return supports

    def prepare_push_shields(self, state, offense_plan):
        """Upgrade at most two supports for a proved siege/retry, not every bank."""
        if (offense_plan is None or offense_plan["unit"] != self.SCOUT
                or not (offense_plan.get("shielded_retry")
                        or offense_plan.get("siege_followup"))):
            return 0
        reserve = self.cost[self.TURRET][self.SP]
        upgraded = 0
        for point in self.upgradeable_supports(state):
            if (upgraded >= 2
                    or state.get_resource(self.SP) < reserve + self.support_upgrade_cost):
                break
            upgraded += state.attempt_upgrade(point)
        return upgraded

    def annotate_previous_attack_progress(self, state):
        """Measure what persisted until the next deploy, after any rebuild."""
        if self.last_attack is None:
            return
        metrics = self.last_attack.get("metrics", {})
        point = tuple(self.last_attack.get("point", ()))
        current = next((row for row in self.route_options(state, self.SCOUT)
                        if tuple(row["point"]) == point), None)
        if current is None:
            metrics["persistent_progress"] = 0.0
            metrics["net_board_delta"] = 0.0
            metrics["rebuild_detected"] = self.last_attack.get("structure_kills", 0) >= 2
            return
        old_contacts = int(metrics.get("contacts", len(metrics.get("contact_points", ()))))
        contact_delta = old_contacts - int(current.get("contacts", old_contacts))
        exposure_improved = current["exposure"] <= 0.75 * float(
            metrics.get("exposure", current["exposure"]))
        attackers_improved = current["unique_attackers"] <= int(
            metrics.get("unique_attackers", current["unique_attackers"])) - 2
        edge_opened = (current["reaches_edge"] and
                       not bool(metrics.get("reaches_edge", current["reaches_edge"])))
        persistent = edge_opened or exposure_improved or attackers_improved or contact_delta >= 2
        metrics["persistent_progress"] = 1.0 if persistent else 0.0
        metrics["net_board_delta"] = float(max(0, contact_delta))
        metrics["rebuild_detected"] = bool(
            self.last_attack.get("structure_kills", 0) >= 2 and not persistent)

    def settle_previous_attack(self, turn):
        if self.last_attack is None or turn <= self.last_attack["turn"]:
            return
        attack = self.last_attack
        point = attack["point"]
        self.route_value.setdefault(point, 0)
        breaches = max(0, self.own_scores - self.score_at_launch)
        count = max(1, attack["count"])
        metrics = attack.get("metrics", {})
        persistent = float(metrics.get("persistent_progress", 0.0) or 0.0)
        net_delta = float(metrics.get("net_board_delta", 0.0) or 0.0)
        rebuild_detected = bool(metrics.get("rebuild_detected", False))
        durable_progress = (not rebuild_detected and
                            (persistent > 0.0 or net_delta > 0.0))
        if attack["unit"] == self.SCOUT:
            self.demo_opened_point = None
            self.demo_opened_turn = -99
            self.demo_opened_path = ()
            rate = float(breaches) / count
            reaches_edge = bool(metrics.get("reaches_edge", True))
            if rate >= 0.20:
                self.route_value[point] = min(2, self.route_value[point] + 1)
                self.scout_failures = 0
                self.demo_failures = 0
                self.partial_attack_streak = 0
                self.consecutive_nonprogress = 0
                self.next_scout_min = 10
                self.last_failed_route = None
                self.demo_opened = False
                self.last_success_turn = turn
                self.shielded_retry_used = False
                self.last_validation_failed = False
            elif durable_progress and not reaches_edge:
                # Only persistent geometric improvement counts as a clear.
                self.route_value[point] = min(2, self.route_value[point] + 1)
                self.scout_failures = 0
                self.partial_attack_streak = 0
                self.consecutive_nonprogress = 0
                self.next_scout_min = 12
                self.last_failed_route = dict(metrics, count=count)
                self.demo_opened = False
                self.last_success_turn = turn
                self.last_validation_failed = False
            elif rate >= 0.05:
                self.last_partial_turn = turn
                self.next_scout_min = min(24, max(20, count + 2))
                self.last_failed_route = dict(metrics, count=count)
                self.demo_opened = False
                if count < 20:
                    # One breach from the first 15--19 scout wave is weak lane
                    # evidence, not proof that EMP must fire immediately.  The
                    # old blanket failure rule moved a known winning clear four
                    # turns early and flipped jpaulson_edge5 2-0 to 0-2.
                    self.route_value[point] = min(2, self.route_value[point] + 1)
                    self.partial_attack_streak = 0
                else:
                    # A low-yield sized wave is non-progress.
                    self.route_value[point] = max(-2, self.route_value[point] - 1)
                    self.scout_failures += 1
                    self.partial_attack_streak += 1
                    self.consecutive_nonprogress += 1
                if attack.get("validation_volley"):
                    self.last_validation_failed = True
            else:
                self.route_value[point] = max(-2, self.route_value[point] - 1)
                self.scout_failures += 1
                self.partial_attack_streak = 0
                self.consecutive_nonprogress += 1
                self.next_scout_min = min(
                    24, max(16, count + 4, int(math.ceil(1.25 * count))))
                self.last_failed_route = dict(metrics, count=count)
                self.demo_opened = False
                if attack.get("validation_volley"):
                    self.last_validation_failed = True
        else:
            # Raw contact deaths are cheap to rebuild and are not progress.
            was_retry = self.demo_failures >= 1
            if breaches or durable_progress:
                self.route_value[point] = min(2, self.route_value[point] + 1)
                self.demo_failures = 0
                self.consecutive_nonprogress = 0
                self.demo_opened = True
                self.demo_opened_point = attack["point"]
                self.demo_opened_turn = attack["turn"]
                self.demo_opened_path = tuple(metrics.get("path", ()))
                self.next_scout_min = 12
                self.last_failed_route = None
                self.shielded_retry_used = False
                self.last_validation_failed = False
            else:
                self.route_value[point] = max(-2, self.route_value[point] - 1)
                self.demo_failures += 1
                self.consecutive_nonprogress += 1
                self.last_failed_route = dict(metrics, count=count)
                self.demo_opened = False
                self.demo_opened_point = None
                self.demo_opened_turn = -99
                self.demo_opened_path = ()
                if was_retry and rebuild_detected:
                    # A rebuilt-contact retry remains failure evidence.  Keep
                    # exactly its spawn/path for one bounded scout validation;
                    # never promote the raw kills to a clear.
                    self.rebuilt_demo_retry = {
                        "turn": attack["turn"],
                        "point": tuple(attack["point"]),
                        "path": tuple(tuple(tile) for tile in metrics.get("path", ())),
                    }
        self.last_attack = None

    def route_options(self, state, unit_type):
        options = []
        for point in self.mobile_launches(state):
            self.route_value.setdefault(tuple(point), 0)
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
                "contact_points": tuple(sorted(contacts)),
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
            soft_options = [option for option in options if option["soft_contacts"] >= 6]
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
                -self.route_value.get(option["point"], 0),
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
                        or self.is_reserved(point)):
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

    def predict_enemy_wave(self, state, turn):
        """Return cadence evidence or an urgent silent-attrition warning."""
        if (turn - self.last_enemy_demo_turn <= 2
                and turn - self.last_structure_loss_turn <= 2):
            return {
                "point": self.last_enemy_demo_point,
                "breaches": 0,
                "stationary_due": True,
                "mobile_due": True,
                "armed": True,
                "urgent": True,
                "unit_index": 4,
            }
        old_keys = sorted(self.enemy_spawn_ids)[:-32]
        for key in old_keys:
            self.enemy_spawn_ids.pop(key, None)
            self.enemy_wave_breach_ids.pop(key, None)
        live_keys = set(self.enemy_spawn_ids)
        self.enemy_uid_wave = {
            uid: key for uid, key in self.enemy_uid_wave.items() if key in live_keys
        }
        groups = {}
        for key, ids in self.enemy_spawn_ids.items():
            wave_turn, unit_index, point = key
            if unit_index != 3 or len(ids) < 8:
                continue
            breaches = len(self.enemy_wave_breach_ids.get(key, ()))
            groups.setdefault(point, []).append({
                "turn": wave_turn, "point": point,
                "count": len(ids), "breaches": breaches,
            })
        candidates = []
        for rows in groups.values():
            rows.sort(key=lambda row: row["turn"])
            if len(rows) < 2:
                continue
            previous, latest = rows[-2], rows[-1]
            gap = latest["turn"] - previous["turn"]
            if gap < 2 or gap > 10:
                continue
            if previous["breaches"] + latest["breaches"] == 0:
                # Harmless repetition is cheap bait.  Reinforcement remains
                # bank-triggered until this lane produces actual breach proof.
                continue
            expected = latest["turn"] + gap
            if turn not in (expected - 1, expected):
                continue
            long_gap_confirmed = False
            if len(rows) >= 3:
                prior_gap = previous["turn"] - rows[-3]["turn"]
                long_gap_confirmed = abs(prior_gap - gap) <= 1
            candidates.append({
                "point": latest["point"], "gap": gap,
                "expected": expected,
                "breaches": previous["breaches"] + latest["breaches"],
                "observed_count": previous["count"] + latest["count"],
                "stationary_due": turn == expected - 1,
                # A two-sample 5--10 turn period is cheap to spoof.  It may
                # justify persistent defense, but MP is committed only for a
                # short horizon or a third consistent observation.
                "mobile_due": (turn == expected
                               and (gap <= 4 or long_gap_confirmed)),
                "long_gap_confirmed": long_gap_confirmed,
            })
        if not candidates:
            return None
        return max(candidates, key=lambda row: (
            row["breaches"], row["expected"], row["point"][1], row["point"][0]))

    def enemy_route(self, state, point=None):
        """Project the observed lane, or our currently weakest enemy route."""
        if point is not None and not state.contains_stationary_unit(point):
            path = state.find_path_to_edge(list(point))
            if path:
                return {"point": tuple(point), "path": path}
        routes = []
        edges = (state.game_map.get_edge_locations(state.game_map.TOP_LEFT)
                 + state.game_map.get_edge_locations(state.game_map.TOP_RIGHT))
        for spawn in edges:
            if state.contains_stationary_unit(spawn):
                continue
            path = state.find_path_to_edge(spawn)
            if not path:
                continue
            exposure = 0.0
            attackers = set()
            for tile in path:
                for attacker in state.get_attackers(tile, 1):
                    exposure += float(attacker.damage_i)
                    attackers.add((attacker.x, attacker.y, attacker.unit_type))
            routes.append({"point": tuple(spawn), "path": path,
                           "exposure": exposure, "attackers": len(attackers)})
        if not routes:
            return None
        return min(routes, key=lambda row: (
            row["exposure"], row["attackers"],
            row["point"][1], row["point"][0]))

    def build_predictive_route_trap(self, state, turn, prediction):
        """Place a persistent three-turret rail beside a forecast scout path.

        Building *on* the current enemy path does reduce one captured wave, but
        it also changes pathing and can create a better funnel for the next
        attack.  It additionally poisoned our own selected attack corridor in
        a direct CFR control.  Protect every live launch cell and the route we
        actually committed to this turn; do not reserve the union of every
        hypothetical path, which leaves no legal counterplay cell at all.
        """
        opponent_mp = state.get_resource(self.MP, 1)
        if opponent_mp < self.predictive_rearm_mp:
            self.opponent_bank_armed = True
        pattern_due = prediction is not None and prediction["stationary_due"]
        bank_due = opponent_mp >= self.predictive_bank_mp and self.opponent_bank_armed
        if (not pattern_due and not bank_due) or self.predictive_turrets_built >= 9:
            return 0
        route = self.enemy_route(state, prediction["point"] if pattern_due else None)
        if route is None:
            return 0
        own_half = [tuple(tile) for tile in route["path"]
                    if tile[1] < state.game_map.HALF_ARENA]
        if not own_half:
            return 0

        protected = set(self.reserved_path)
        protected.update(self.committed_retry_path)
        protected.update(self.reserved_launches)
        protected.update(self.support_tree)
        protected.update(self.spine_walls)
        protected.update(self.spine_turrets)
        path_cells = set(own_half)
        anchors = [own_half[index] for index in (1, 5, 9, 13, 17)
                   if index < len(own_half)]
        tower_cost = self.cost[self.TURRET][self.SP]
        placed = 0
        selected = []
        for anchor in anchors:
            if (placed >= 3 or self.predictive_turrets_built >= 9
                    or state.get_resource(self.SP) < tower_cost):
                break

            candidates = []
            for x in range(state.game_map.ARENA_SIZE):
                for y in range(state.game_map.HALF_ARENA):
                    point = (x, y)
                    if (not state.game_map.in_arena_bounds(point)
                            or point in protected or point in path_cells
                            or point in selected
                            or state.contains_stationary_unit(point)):
                        continue
                    anchor_distance = state.game_map.distance_between_locations(
                        anchor, point)
                    if anchor_distance > self.turret_range:
                        continue
                    spacing = min(
                        (state.game_map.distance_between_locations(point, old)
                         for old in selected), default=9.0)
                    if selected and spacing < 3.5:
                        continue
                    coverage = sum(
                        state.game_map.distance_between_locations(point, tile)
                        <= self.turret_range for tile in own_half)
                    path_clearance = min(
                        (state.game_map.distance_between_locations(point, tile)
                         for tile in protected), default=9.0)
                    candidates.append((
                        (-coverage, -path_clearance, anchor_distance,
                         -point[1], point[0]),
                        point,
                    ))
            if not candidates:
                continue
            point = min(candidates)[1]
            built = state.attempt_spawn(self.TURRET, point)
            placed += built
            self.predictive_turrets_built += built
            if built:
                selected.append(point)
                self.predictive_rail_cells.add(tuple(point))
        if placed:
            self.last_predictive_trap_turn = turn
            if bank_due:
                self.opponent_bank_armed = False
        return placed

    def send_predicted_interceptors(self, state, turn, prediction):
        """Use a currently legal launch for cadence or silent siege pressure."""
        urgent = bool(prediction and prediction.get("urgent"))
        if (prediction is None or not prediction.get("mobile_due")
                or (not urgent and prediction.get("breaches", 0) < 12)
                or (not urgent and
                    state.get_resource(self.MP, 1) < self.predictive_rearm_mp)):
            return 0
        signature = None
        if urgent:
            point = prediction.get("point")
            signature = ("silent_attrition", tuple(point) if point is not None else None)
            if turn - self.last_urgent_interceptor_turn.get(signature, -99) < 4:
                return 0
        cost = self.cost[self.INTERCEPTOR][self.MP]
        cap = 2 if urgent else 5
        count = min(cap, int(state.get_resource(self.MP) // cost))
        if count < 2:
            return 0
        route = self.enemy_route(state, prediction.get("point"))
        endpoint_x = route["path"][-1][0] if route is not None else self.last_enemy_breach_x
        preferred_x = 10 if endpoint_x is not None and endpoint_x < 14 else 17
        launches = self.mobile_launches(state)
        if not launches:
            return 0
        point = min(launches, key=lambda row: (
            abs(row[0] - preferred_x), abs(row[1] - 3), row[1], row[0]))
        deployed = state.attempt_spawn(self.INTERCEPTOR, list(point), count)
        if urgent and deployed:
            self.last_urgent_interceptor_turn[signature] = turn
        return deployed

    def should_force_offense(self, state, turn):
        scout_cost = max(1.0, float(self.cost[self.SCOUT][self.MP] or 1))
        bank = int(state.get_resource(self.MP) // scout_cost)
        return (turn >= 80 or self.consecutive_nonprogress >= 2
                or (bank >= 24 and self.last_failed_route is not None
                    and turn - self.last_attack_turn >= 6))

    def path_change_due(self, turn):
        """Veto the one deploy predicted by three consistent remove pulses."""
        rows = self.enemy_structure_remove_turns
        if len(rows) < 3 or turn != rows[-1] + 1:
            return False
        first_gap = rows[-2] - rows[-3]
        second_gap = rows[-1] - rows[-2]
        return 2 <= second_gap <= 6 and first_gap == second_gap

    def hedge_path_manipulation(self, state, turn, plan):
        """Stage scout commitments when simultaneous rebuild risk is public."""
        if (plan is None or plan["unit"] != self.SCOUT or plan["count"] < 12
                or plan.get("shielded_retry") or plan.get("siege_followup")):
            return plan
        wall_cost = max(1.0, float(self.cost[self.WALL][self.SP] or 1))
        turret_cost = max(1.0, float(self.cost[self.TURRET][self.SP] or 1))
        opponent_sp = state.get_resource(self.SP, 1)
        stale_rebuild_risk = (
            plan["count"] >= 20 and self.last_failed_route is not None
            and opponent_sp >= max(4.0 * wall_cost, 2.0 * turret_cost))
        if not stale_rebuild_risk:
            return plan
        staged = dict(plan)
        staged["count"] = min(12, plan["count"])
        staged["validation_volley"] = True
        staged["rebuild_probe"] = stale_rebuild_risk
        return staged

    def forced_offense_plan(self, state, turn):
        """Bounded escape: expand the action space and liquidate a stuck bank."""
        options = self.route_options(state, self.SCOUT)
        if not options:
            return None
        failed = self.last_failed_route or {}
        options.sort(key=lambda row: (
            row["corridor"] == failed.get("corridor"),
            not row["reaches_edge"], row["required_scouts"], row["exposure"],
            row["unique_attackers"], row["point"][1], row["point"][0]))
        scout_cost = max(1.0, float(self.cost[self.SCOUT][self.MP] or 1))
        affordable = int(state.get_resource(self.MP) // scout_cost)
        demo_cost = max(1.0, float(self.cost[self.DEMOLISHER][self.MP] or 1))
        affordable_demos = int(state.get_resource(self.MP) // demo_cost)
        demo_options = self.route_options(state, self.DEMOLISHER)
        demo_options = [row for row in demo_options if row["contacts"] > 0]
        demo_options.sort(key=lambda row: (
            -row["target_value"], row["exposure"], row["point"][1], row["point"][0]))
        if self.last_validation_failed and affordable_demos >= 6 and demo_options:
            return {"unit": self.DEMOLISHER, "option": demo_options[0],
                    "count": min(10, affordable_demos),
                    "forced_liquidation": True, "post_validation_clear": True}
        wall_cost = max(1.0, float(self.cost[self.WALL][self.SP] or 1))
        turret_cost = max(1.0, float(self.cost[self.TURRET][self.SP] or 1))
        rebuild_capacity = state.get_resource(self.SP, 1) >= max(
            4.0 * wall_cost, 2.0 * turret_cost)
        if affordable >= 24:
            count = 12 if failed and rebuild_capacity else 24
            return {"unit": self.SCOUT, "option": options[0], "count": count,
                    "forced_liquidation": True,
                    "validation_volley": count < 24}
        if turn >= 80 and affordable >= 10:
            count = min(24, affordable)
            if failed and rebuild_capacity:
                count = min(12, count)
            return {"unit": self.SCOUT, "option": options[0],
                    "count": count, "forced_liquidation": True,
                    "validation_volley": count < min(24, affordable)}
        if affordable_demos >= 6 and demo_options:
            return {"unit": self.DEMOLISHER, "option": demo_options[0],
                    "count": min(10, affordable_demos), "forced_liquidation": True}
        return None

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

        if self.demo_opened and turn - self.demo_opened_turn > 8:
            self.demo_opened = False
            self.demo_opened_point = None
            self.demo_opened_turn = -99
            self.demo_opened_path = ()

        option = self.choose_route(state, self.SCOUT)
        if option is None:
            return None

        pending = self.rebuilt_demo_retry
        if pending and turn - pending["turn"] <= 8:
            same_spawn = next((row for row in self.route_options(state, self.SCOUT)
                               if row["point"] == pending["point"]), None)
            affordable_scouts = int(mp // scout_cost)
            if same_spawn is not None and affordable_scouts >= 12:
                return {
                    "unit": self.SCOUT, "option": same_spawn, "count": 12,
                    "rebuilt_demo_validation": True,
                }

        # Liveness is a first-class policy rule.  Once two sized attacks have
        # made no durable progress, or the match is already in liquidation
        # territory, do not let a tempting demolisher branch shrink a 50+ MP
        # bank into another ten-unit experiment.  The forced planner searches
        # the full live launch edge and emits one bounded 24-scout commitment.
        if self.should_force_offense(state, turn):
            forced = self.forced_offense_plan(state, turn)
            if forced is not None and (
                    turn >= 80 or self.consecutive_nonprogress >= 2):
                return forced

        demo_option = self.choose_route(state, self.DEMOLISHER, for_demo=True)
        affordable_demos = int(mp // demo_cost)
        soft_clear = demo_option is not None and demo_option["soft_contacts"] >= 6
        over_scout_cap = option["required_scouts"] > 24

        if not option["reaches_edge"]:
            clean_interior = (option["soft_contacts"] >= 4
                              and option["exposure"] <= 2.0 * self.scout_health)
            if not clean_interior:
                cleared_option = None
                if self.demo_opened and self.demo_opened_point is not None:
                    cleared_option = next((row for row in self.route_options(state, self.SCOUT)
                                           if row["point"] == self.demo_opened_point), None)
                old_prefix = self.demo_opened_path[:8]
                current_prefix = (tuple(tuple(tile) for tile in cleared_option["path"][:8])
                                  if cleared_option is not None else ())
                if (cleared_option is not None
                        and turn - self.demo_opened_turn <= 8
                        and old_prefix and current_prefix == old_prefix
                        and not cleared_option["reaches_edge"]
                        and cleared_option["soft_contacts"] >= 4):
                    affordable_scouts = int(mp // scout_cost)
                    if affordable_scouts >= 12:
                        return {"unit": self.SCOUT, "option": cleared_option,
                                "count": 12, "siege_followup": True}
                    return None
                if (soft_clear and self.demo_failures < 2
                        and turn - self.last_attack_turn >= 3
                        and affordable_demos >= 6):
                    return {"unit": self.DEMOLISHER, "option": demo_option,
                            "count": min(8, affordable_demos)}
                # Two failed clears can leave a genuinely breakable curtain
                # classified as interior forever.  Permit one full, shielded
                # ram only when the route still exposes many soft targets and
                # two existing supports can fund the interaction.  The live
                # zero-soft and four-soft donations cannot enter this branch.
                affordable_scouts = int(mp // scout_cost)
                if (self.demo_failures >= 2 and option["soft_contacts"] >= 6
                        and affordable_scouts >= 24
                        and not self.shielded_retry_used
                        and len(self.upgradeable_supports(state)) >= 2):
                    return {"unit": self.SCOUT, "option": option,
                            "count": 24, "shielded_retry": True}
                if self.should_force_offense(state, turn):
                    return self.forced_offense_plan(state, turn)
                return None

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
                    if self.should_force_offense(state, turn):
                        return self.forced_offense_plan(state, turn)
                    return None
        if (failed and failed["count"] >= 24 and not globally_improved
                and turn - self.last_attack_turn < 6):
            return None

        shielded_retry = False
        if failed and failed["count"] >= 20 and not globally_improved:
            if self.shielded_retry_used or len(self.upgradeable_supports(state)) < 2:
                if self.should_force_offense(state, turn):
                    return self.forced_offense_plan(state, turn)
                return None
            shielded_retry = True

        affordable_scouts = int(mp // scout_cost)
        if needed <= 24 and affordable_scouts >= needed:
            return {"unit": self.SCOUT, "option": option,
                    "count": min(24, affordable_scouts),
                    "shielded_retry": shielded_retry}
        if self.should_force_offense(state, turn):
            return self.forced_offense_plan(state, turn)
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
                "reaches_edge": option["reaches_edge"],
                "soft_contacts": option["soft_contacts"],
                "contacts": option["contacts"],
                "target_value": option["target_value"],
                "contact_points": option["contact_points"],
                "path": tuple(tuple(tile) for tile in option["path"]),
            }
            self.last_attack = {
                "turn": turn, "point": tuple(point), "unit": unit_type,
                "count": deployed, "metrics": metrics, "structure_kills": 0,
            }
            self.last_attack_turn = turn
            self.score_at_launch = self.own_scores
            if unit_type == self.SCOUT:
                self.demo_opened = False
                self.demo_opened_point = None
                self.demo_opened_turn = -99
                self.demo_opened_path = ()
        return deployed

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
            if player == 2 and unit_index == 4:
                self.last_enemy_demo_turn = action_turn
                self.last_enemy_demo_point = (
                    int(spawn[0][0]), int(spawn[0][1]))
            wave_key = (action_turn, unit_index)
            if (player == 2 and unit_index in self.enemy_wave_turns
                    and wave_key not in self.enemy_wave_turn_seen):
                self.enemy_wave_turn_seen.add(wave_key)
                self.enemy_wave_turns[unit_index].append(action_turn)
            if player == 2 and unit_index in self.enemy_wave_ids:
                waves = self.enemy_wave_ids[unit_index]
                waves.setdefault(action_turn, set()).add(str(spawn[2]))
                point = (int(spawn[0][0]), int(spawn[0][1]))
                key = (action_turn, unit_index, point)
                self.enemy_spawn_ids.setdefault(key, set()).add(str(spawn[2]))
                self.enemy_uid_wave[str(spawn[2])] = key
        for death in events.get("death", []):
            if len(death) < 4:
                continue
            death_key = (str(death[2]), int(death[3]))
            if death_key in self.seen_death_events:
                continue
            self.seen_death_events.add(death_key)
            removed = len(death) >= 5 and bool(death[4])
            death_point = (int(death[0][0]), int(death[0][1]))
            if int(death[3]) == 1 and death_point in self.predictive_rail_cells:
                self.predictive_rail_cells.discard(death_point)
                self.predictive_turrets_built = max(
                    0, self.predictive_turrets_built - 1)
            attack_contacts = (self.last_attack or {}).get("metrics", {}).get(
                "contact_points", ())
            if (self.last_attack is not None and int(death[3]) == 2
                    and int(death[1]) < 3 and not removed
                    and death_point in attack_contacts):
                self.last_attack["structure_kills"] += 1
            if (int(death[3]) == 1 and int(death[1]) < 3 and not removed
                    and (not self.own_structure_loss_turns
                         or self.own_structure_loss_turns[-1] != action_turn)):
                self.own_structure_loss_turns.append(action_turn)
                self.last_structure_loss_turn = action_turn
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
                wave_key = self.enemy_uid_wave.get(str(breach[3]))
                if wave_key is not None:
                    self.enemy_wave_breach_ids.setdefault(wave_key, set()).add(
                        str(breach[3]))


if __name__ == "__main__":
    AlgoStrategy().start()
