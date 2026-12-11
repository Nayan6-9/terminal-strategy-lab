import json
import math

import gamelib

from counterplay import (
    CounterContext,
    CounterplayModel,
    DEMO_SETTLE,
    HOLD_REARM,
    INTERCEPTOR_SCREEN,
    REGIONAL_TURRET_RAIL,
    RESPONSE_IDS,
    SCREEN_DOOR_AVOIDANCE,
    SHIELDED_PROBE,
    WaveObservation,
    lane_family,
)


# The default is the only gameplay policy.  The experiment preparer may copy
# this isolated package and replace this literal with one component ablation;
# it never changes the v53 baseline or the checked-in mixed behavior.
MIXED_PUSH_MODE = "mixed"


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
        self.demo_mp_cost = float(self.cost[self.DEMOLISHER][self.MP] or 1)
        self.predictive_bank_mp = 16.0 * self.scout_mp_cost
        self.predictive_rearm_mp = 8.0 * self.scout_mp_cost
        self.mobile_stats = {
            unit["shorthand"]: {
                "health": float(unit.get("startHealth", 1) or 1),
                "speed": float(unit.get("speed", 1) or 1),
                "range": float(unit.get("attackRange", 0) or 0),
                "tower_damage": float(unit.get("attackDamageTower", 0) or 0),
            }
            for unit in units if int(unit.get("unitCategory", 0)) == 1
        }
        # The mixed package is deliberately derived from the active config.
        # Its small EMP screen is enough to be a real leading component, but
        # cannot turn an affordable bank into an unbounded demolisher spam.
        demo_stats = self.mobile_stats[self.DEMOLISHER]
        screen_units = int(math.ceil(
            self.scout_health / max(1.0, demo_stats["tower_damage"])))
        self.mixed_screen_count = max(1, min(4, screen_units))
        self.mixed_min_soft_contacts = max(
            4, int(math.ceil(demo_stats["range"])))
        self.mixed_exposure_cap = max(
            2.0 * self.scout_health,
            self.mixed_screen_count * (demo_stats["health"] + self.scout_health),
        )
        self.mixed_retry_cooldown = max(
            3, int(math.ceil(1.0 / max(demo_stats["speed"], 0.01))))
        self.turret_range = float(units[2].get("attackRange", 0) or 0)
        self.turret_upgrade_range = float(
            units[2].get("upgrade", {}).get("attackRange", self.turret_range)
            or self.turret_range)
        self.base_turret_damage = float(
            units[2].get("attackDamageWalker", 1) or 1)
        self.persistent_leak_trigger = max(
            2, int(math.ceil(self.scout_health / self.base_turret_damage)))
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
        self.support_upgrade_range = float(
            support_upgrade.get("shieldRange", units[1].get("shieldRange", 0)) or 0)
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
        self.demo_route_failures = {}
        self.demo_route_blacklist = set()
        self.demo_route_progress = {}
        self.mixed_route_failures = {}
        self.mixed_route_blacklist = set()
        self.mixed_last_settlement_turn = -99
        self.last_success_turn = -99
        self.corner_hits = {"left": 0, "right": 0}
        self.breach_counts = {}
        self.breach_region_counts = {"left": 0, "right": 0}
        self.predictive_region_reinforced = {"left": 0, "right": 0}
        self.predictive_region_placements = {"left": 0, "right": 0}
        self.fresh_breaches = []
        self.seen_enemy_mobile_ids = set()
        self.enemy_wave_turns = {3: [], 4: [], 5: []}
        self.enemy_wave_turn_seen = set()
        self.enemy_wave_ids = {3: {}, 4: {}, 5: {}}
        self.enemy_spawn_ids = {}
        self.enemy_uid_wave = {}
        self.enemy_wave_breach_ids = {}
        self.enemy_wave_motifs = {}
        self.enemy_wave_motif_key = {}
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
        self.attacked_structure_turns = {}
        self._enemy_route_cache = {}
        self._route_option_cache = {}
        self.route_option_compute_count = 0
        self.predictive_path_recomputations = 0
        self.predictive_path_transitions = []
        self.unit_by_index = {
            index: unit["shorthand"] for index, unit in enumerate(units)
        }
        # v5.3's reverse-engineering layer is deliberately bounded and
        # deterministic.  It observes only completed public waves, predicts
        # before incorporating the next wave, and can select only controller
        # primitives that already exist in this policy.
        self.counterplay_model = CounterplayModel(
            max_motifs=32,
            max_transitions=128,
            max_response_entries=96,
            decay=0.94,
            min_transition_observations=2.0,
            order2_min_observations=4.0,
            min_response_observations=2.0,
            max_learned_influence=0.45,
        )
        self.counterplay_observed_turns = set()
        self.counterplay_pending_responses = []
        self.counterplay_decisions = []
        self.counterplay_prediction = None
        self.counterplay_choice = HOLD_REARM
        self.counterplay_recent_scout_waves = []
        self.bank_rail_hold_through = -99
        self.early_scout_race_until = -99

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

    def completed_enemy_wave_observations(self, current_turn):
        """Yield each previously completed public enemy wave exactly once.

        Action frames already deduplicate unit ids.  We aggregate simultaneous
        spawns into one turn-level observation so a split wave cannot receive
        extra evidence merely by using two launch cells.
        """
        turns = sorted({key[0] for key in self.enemy_spawn_ids
                        if key[0] < current_turn
                        and key[0] not in self.counterplay_observed_turns})
        for wave_turn in turns:
            keys = sorted(key for key in self.enemy_spawn_ids
                          if key[0] == wave_turn)
            if not keys:
                continue
            mix = {}
            wave_cost = 0.0
            primary = None
            primary_count = -1
            breach_ids = set()
            for key in keys:
                _turn, unit_index, point = key
                count = len(self.enemy_spawn_ids.get(key, ()))
                shorthand = self.unit_by_index.get(unit_index, str(unit_index))
                mix[shorthand] = mix.get(shorthand, 0) + count
                wave_cost += count * float(self.cost.get(
                    shorthand, (0.0, 0.0))[self.MP] or 0.0)
                breach_ids.update(self.enemy_wave_breach_ids.get(key, ()))
                candidate = (count, -unit_index, -point[1], -point[0])
                incumbent = (primary_count, -99, -99, -99)
                if primary is None or candidate > incumbent:
                    primary = key
                    primary_count = count
            if primary is None:
                continue
            yield WaveObservation.create(
                turn=wave_turn,
                unit_mix=mix,
                spawn=tuple(primary[2]),
                wave_cost=wave_cost,
                breaches=len(breach_ids),
            )

    def update_early_scout_race(self, observation):
        """Detect a public early damage race without opponent-name fingerprints.

        One damaging wave may delay only speculative bank rails for two turns.
        The longer regime requires two nearby 8+ scout waves and real breach
        proof; once confirmed, continued nearby scout waves refresh it.  This
        prevents harmless 11/0, 11/0 bait from changing the offense policy.
        """
        scout_name = str(self.SCOUT).lower()
        scouts = sum(count for unit, count in observation.unit_mix
                     if unit == scout_name)
        if scouts < 8:
            return
        row = {
            "turn": int(observation.turn),
            "count": int(scouts),
            "breaches": max(0, int(observation.breaches)),
        }
        self.counterplay_recent_scout_waves.append(row)
        self.counterplay_recent_scout_waves = self.counterplay_recent_scout_waves[-4:]
        if row["turn"] <= 5 and row["breaches"] >= 4:
            self.bank_rail_hold_through = max(
                self.bank_rail_hold_through, row["turn"] + 2)
        if len(self.counterplay_recent_scout_waves) < 2:
            return
        previous = self.counterplay_recent_scout_waves[-2]
        gap = row["turn"] - previous["turn"]
        confirmed = (1 <= gap <= 4
                     and previous["breaches"] + row["breaches"] >= 4)
        refreshing = (1 <= gap <= 4
                      and row["turn"] <= self.early_scout_race_until)
        if confirmed or refreshing:
            self.early_scout_race_until = max(
                self.early_scout_race_until, row["turn"] + 12)

    def settle_counterplay_responses(self, observation, actual_motif):
        pending = []
        for row in self.counterplay_pending_responses:
            if observation.turn <= row["turn"]:
                pending.append(row)
                continue
            self.counterplay_model.record_response_outcome(
                row["motif"], row["response_id"],
                public_cost=row["public_cost"],
                subsequent_breaches=observation.breaches,
                route_changed=(bool(row["corridor"])
                               and actual_motif.corridor_family
                               != row["corridor"]),
                succeeded=observation.breaches == 0,
            )
        self.counterplay_pending_responses = pending[-8:]

    def update_counterplay(self, current_turn):
        """Prequential update: predict first, learn only after the wave ends."""
        for observation in self.completed_enemy_wave_observations(current_turn):
            actual_motif = self.counterplay_model.encode(observation)
            self.settle_counterplay_responses(observation, actual_motif)
            self.update_early_scout_race(observation)
            self.counterplay_model.observe_wave(observation)
            self.counterplay_observed_turns.add(observation.turn)
        if len(self.counterplay_observed_turns) > 64:
            self.counterplay_observed_turns = set(
                sorted(self.counterplay_observed_turns)[-64:])
        self.counterplay_prediction = self.counterplay_model.predict_next(
            current_turn=current_turn)

    def counterplay_legacy_prediction(self, turn):
        """Translate a mature learned motif into the existing safe primitives."""
        learned = self.counterplay_prediction
        if (learned is None or learned.evidence < 2.0
                or learned.confidence < 0.20
                or learned.predicted_turn is None):
            return None
        low, high = learned.turn_window
        if turn < low - 1 or turn > high:
            return None
        rows = sorted(self.enemy_spawn_ids, reverse=True)
        exact = [key for key in rows
                 if lane_family(key[2]) == learned.spawn_family]
        if exact:
            point = tuple(exact[0][2])
        else:
            side = learned.spawn_family.split("_", 1)[0]
            side_rows = [key for key in rows
                         if lane_family(key[2]).startswith(side + "_")]
            if not side_rows:
                return None
            point = tuple(side_rows[0][2])
        return {
            "point": point,
            "expected": learned.predicted_turn,
            "breaches": 0,
            "observed_count": int(round(learned.evidence)),
            "stationary_due": turn in (learned.predicted_turn - 1,
                                         learned.predicted_turn),
            "mobile_due": (low <= turn <= high
                           and learned.confidence >= 0.28),
            "long_gap_confirmed": learned.evidence >= 3.0,
            "counterplay": True,
            "confidence": learned.confidence,
        }

    def arbitrate_counterplay(self, state, turn, legacy_prediction):
        learned_prediction = self.counterplay_legacy_prediction(turn)
        learned = self.counterplay_prediction
        imminent = bool(learned_prediction)
        context = CounterContext(
            motif=self.counterplay_model.last_motif,
            prediction=learned,
            imminent=imminent,
            bank_armed=self.opponent_bank_armed,
            screen_door_risk=(turn - self.last_enemy_demo_turn <= 2
                              and turn - self.last_structure_loss_turn <= 2),
            offense_stalled=(self.consecutive_nonprogress >= 1
                             or self.last_validation_failed),
        )
        ranked = self.counterplay_model.rank_counter_options(RESPONSE_IDS, context)
        self.counterplay_choice = ranked[0].response_id if ranked else HOLD_REARM
        self.counterplay_decisions.append({
            "turn": turn,
            "choice": self.counterplay_choice,
            "prediction_confidence": 0.0 if learned is None else learned.confidence,
            "prediction_evidence": 0.0 if learned is None else learned.evidence,
        })
        self.counterplay_decisions = self.counterplay_decisions[-32:]

        # Existing urgent/cadence proof has priority.  Learned evidence only
        # fills a blind spot; HOLD_REARM rejects a lane-local learned guess
        # when the transition model itself reports substantial lane switching.
        if legacy_prediction is not None:
            return legacy_prediction
        if learned_prediction is None:
            return None
        if (self.counterplay_choice == HOLD_REARM and learned is not None
                and learned.lane_switch_uncertainty >= 0.35):
            return None
        if self.counterplay_choice == INTERCEPTOR_SCREEN:
            learned_prediction["mobile_due"] = True
        return learned_prediction

    def remember_counterplay_response(self, response_id, turn, public_cost=None):
        motif = self.counterplay_model.last_motif
        if motif is None or response_id not in RESPONSE_IDS:
            return
        if any(row["turn"] == turn and row["response_id"] == response_id
               for row in self.counterplay_pending_responses):
            return
        corridor = (self.counterplay_prediction.corridor_family
                    if self.counterplay_prediction is not None else "")
        self.counterplay_pending_responses.append({
            "turn": int(turn),
            "motif": motif,
            "response_id": response_id,
            "corridor": corridor,
            "public_cost": dict(public_cost or {}),
        })
        self.counterplay_pending_responses = self.counterplay_pending_responses[-8:]

    def early_scout_race_active(self, turn):
        return int(turn) <= self.early_scout_race_until

    def suppress_discretionary_rail(self, turn, prediction):
        if prediction and (prediction.get("urgent")
                           or prediction.get("stationary_due")):
            return False
        return (turn <= self.bank_rail_hold_through
                or self.early_scout_race_active(turn))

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
        self.update_counterplay(turn)
        prediction = self.arbitrate_counterplay(
            state, turn, self.predict_enemy_wave(state, turn))
        interceptor_count = self.send_predicted_interceptors(
            state, turn, prediction)
        if interceptor_count:
            self.remember_counterplay_response(
                INTERCEPTOR_SCREEN, turn,
                {"mp": interceptor_count
                 * float(self.cost[self.INTERCEPTOR][self.MP] or 0.0)})
        offense_plan = (None if (new_breaches >= 4 or repeated_exits
                                 or self.path_change_due(turn))
                        else self.plan_offense(state, turn))
        offense_plan = self.hedge_path_manipulation(state, turn, offense_plan)
        self.reserved_path = set()
        if offense_plan is not None:
            self.reserved_path = {tuple(tile) for tile in offense_plan["option"]["path"]}
        self.maintain_spine(state)
        shield_coverage = self.prepare_push_shields(state, offense_plan)
        if (offense_plan is not None
                and (offense_plan.get("shielded_retry")
                     or offense_plan.get("siege_followup"))
                and shield_coverage < 2):
            offense_plan = None
        # A proved same-lane cadence gets its rail before generic growth, while
        # actual breach repair always keeps first claim on SP.  This prevents a
        # repeated zero-breach wave from quietly eroding the same corridor
        # until the first ten-unit leak, without starving emergency hardening.
        predictive_built = 0
        rail_suppressed = self.suppress_discretionary_rail(turn, prediction)
        if (not new_breaches and not rail_suppressed
                and self.predictive_defense_due(state, prediction)):
            predictive_built = self.build_predictive_route_trap(
                state, turn, prediction)
        if new_breaches:
            self.harden_breached_route(state)
            self.add_edge_defense(state)
            self.add_support(state)
        else:
            if (not predictive_built and prediction is not None
                    and prediction.get("stationary_due")):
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
        if not predictive_built and not rail_suppressed:
            predictive_built = self.build_predictive_route_trap(
                state, turn, prediction)
        if predictive_built:
            self.remember_counterplay_response(
                REGIONAL_TURRET_RAIL, turn,
                {"sp": predictive_built
                 * float(self.cost[self.TURRET][self.SP] or 0.0)})
        if offense_plan is not None:
            if offense_plan.get("mixed_push"):
                deployed = self.deploy_mixed(state, offense_plan, turn)
            else:
                deployed = self.deploy(state, offense_plan["unit"], offense_plan["option"],
                                       offense_plan["count"], turn)
            if deployed and offense_plan.get("validation_volley"):
                self.last_attack["validation_volley"] = True
            if deployed and offense_plan.get("shielded_retry"):
                self.shielded_retry_used = True
            if deployed and offense_plan.get("rebuilt_demo_validation"):
                self.rebuilt_demo_retry = None
            if deployed and offense_plan.get("mixed_push"):
                components = (self.last_attack or {}).get("components", ())
                demo_mp = sum(row["count"] * self.demo_mp_cost for row in components
                              if row.get("unit") == self.DEMOLISHER)
                scout_mp = sum(row["count"] * self.scout_mp_cost for row in components
                               if row.get("unit") == self.SCOUT)
                if demo_mp:
                    self.remember_counterplay_response(
                        DEMO_SETTLE, turn, {"mp": demo_mp})
                if scout_mp:
                    self.remember_counterplay_response(
                        SHIELDED_PROBE, turn, {"mp": scout_mp})
            elif deployed and offense_plan["unit"] == self.DEMOLISHER:
                self.remember_counterplay_response(
                    DEMO_SETTLE, turn,
                    {"mp": deployed
                     * float(self.cost[self.DEMOLISHER][self.MP] or 0.0)})
            elif deployed and (offense_plan.get("shielded_retry")
                               or offense_plan.get("validation_volley")):
                self.remember_counterplay_response(
                    SHIELDED_PROBE, turn,
                    {"mp": deployed
                     * float(self.cost[self.SCOUT][self.MP] or 0.0)})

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
                if (not self.is_reserved(point)
                        and not self.rebuild_restores_enemy_demo_geometry(
                            state, point)):
                    state.attempt_spawn(self.WALL, point)
            state.attempt_upgrade(point)
        for point in self.spine_turrets:
            if (not state.contains_stationary_unit(point)
                    and not self.is_reserved(point)):
                state.attempt_spawn(self.TURRET, point)

    @staticmethod
    def breach_region(point):
        """Aggregate alternating exits into the flank corridor they expose."""
        return "left" if int(point[0]) < 14 else "right"

    def rebuild_restores_enemy_demo_geometry(self, state, point):
        """Delay a just-destroyed wall if it recreates the demo's target rail."""
        destroyed_turn = self.attacked_structure_turns.get(tuple(point), -99)
        demo_speed = max(self.mobile_stats[self.DEMOLISHER]["speed"], 0.01)
        settlement_horizon = max(1, int(math.ceil(1.0 / demo_speed)))
        if (state.turn_number - destroyed_turn > settlement_horizon
                or state.turn_number - self.last_enemy_demo_turn > settlement_horizon
                or self.last_enemy_demo_point is None):
            return False
        route = self.enemy_route(state, self.last_enemy_demo_point)
        if route is None:
            return False
        demo_range = self.mobile_stats[self.DEMOLISHER]["range"]
        return any(state.game_map.distance_between_locations(point, tile) <= demo_range
                   for tile in route["path"])

    def read_corner_pressure(self):
        fresh = self.enemy_breaches[self.handled_breaches:]
        self.handled_breaches = len(self.enemy_breaches)
        self.fresh_breaches = fresh
        for point in fresh:
            key = tuple(point)
            self.breach_counts[key] = self.breach_counts.get(key, 0) + 1
            region = self.breach_region(key)
            self.breach_region_counts[region] += 1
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

    def support_intersects_path(self, state, point, path, shield_range):
        return any(
            state.game_map.distance_between_locations(point, tile) <= shield_range
            for tile in path)

    def upgradeable_supports(self, state, path=None):
        supports = []
        for location in state.game_map:
            point = tuple(location)
            unit = state.contains_stationary_unit(location)
            if (unit and unit.player_index == 0 and unit.unit_type == self.SUPPORT
                    and not unit.upgraded
                    and (path is None or self.support_intersects_path(
                        state, point, path, self.support_upgrade_range))):
                supports.append(point)
        return sorted(supports, key=lambda point: (point[1], point[0]))

    def upgraded_supports_on_path(self, state, path):
        supports = []
        for location in state.game_map:
            point = tuple(location)
            unit = state.contains_stationary_unit(location)
            if (unit and unit.player_index == 0 and unit.unit_type == self.SUPPORT
                    and unit.upgraded and self.support_intersects_path(
                        state, point, path, float(unit.shieldRange or 0))):
                supports.append(point)
        return supports

    def prepare_push_shields(self, state, offense_plan):
        """Upgrade at most two supports for a proved siege/retry, not every bank."""
        if (offense_plan is None or offense_plan["unit"] != self.SCOUT
                or not (offense_plan.get("shielded_retry")
                        or offense_plan.get("siege_followup"))):
            return 0
        reserve = self.cost[self.TURRET][self.SP]
        path = tuple(tuple(tile) for tile in offense_plan["option"]["path"])
        covered = len(self.upgraded_supports_on_path(state, path))
        for point in self.upgradeable_supports(state, path):
            if (covered >= 2
                    or state.get_resource(self.SP) < reserve + self.support_upgrade_cost):
                break
            covered += state.attempt_upgrade(point)
        return covered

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
            metrics["rebuild_detected"] = self.last_attack.get("structure_kills", 0) >= 1
            metrics["settlement_observed_turn"] = int(state.turn_number)
            return
        old_exposure = float(metrics.get(
            "settlement_scout_exposure", metrics.get("exposure", current["exposure"])))
        old_required = int(metrics.get(
            "settlement_scout_required", metrics.get(
                "required_scouts", current["required_scouts"])))
        exposure_improved = current["exposure"] <= 0.75 * old_exposure
        required_improved = current["required_scouts"] < old_required
        attackers_improved = current["unique_attackers"] <= int(
            metrics.get("settlement_scout_attackers", metrics.get(
                "unique_attackers", current["unique_attackers"]))) - 2

        # Debt is measured only on launch-frozen targets.  Repathing cannot
        # substitute a different cheap contact, and a missing target counts as
        # its full launch HP only after the provisional rebuild observation.
        frozen_health = metrics.get("contact_health", ())
        debt_gain = 0.0
        missing_contacts = []
        for frozen_point, old_health in frozen_health:
            unit = state.contains_stationary_unit(frozen_point)
            current_health = (float(unit.health) if unit and unit.player_index == 1
                              else 0.0)
            if current_health == 0.0:
                missing_contacts.append(tuple(frozen_point))
            debt_gain += max(0.0, float(old_health) - current_health)
        launched_unit = self.last_attack.get("unit", self.DEMOLISHER)
        material_debt = 2.0 * self.mobile_stats[launched_unit]["tower_damage"]
        target_debt_improved = debt_gain + 1e-6 >= material_debt
        persistent = (required_improved or exposure_improved
                      or attackers_improved or target_debt_improved)
        if (self.last_attack.get("structure_kills", 0) >= 1
                and "provisional_missing_contacts" not in metrics
                and missing_contacts):
            metrics["provisional_missing_contacts"] = tuple(missing_contacts)
        rebuilt_missing = any(
            (lambda unit: bool(unit and unit.player_index == 1))(
                state.contains_stationary_unit(frozen_point))
            for frozen_point in metrics.get("provisional_missing_contacts", ()))
        if rebuilt_missing and not (
                required_improved or exposure_improved or attackers_improved):
            persistent = False
        metrics["persistent_progress"] = 1.0 if persistent else 0.0
        metrics["net_board_delta"] = debt_gain
        metrics["same_route_required_improved"] = required_improved
        metrics["same_route_exposure_improved"] = exposure_improved
        metrics["persistent_target_debt_improved"] = target_debt_improved
        metrics["rebuild_detected"] = bool(
            self.last_attack.get("structure_kills", 0) >= 1
            and (not persistent or rebuilt_missing))
        metrics["settlement_observed_turn"] = int(state.turn_number)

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
        route_proof = bool(
            metrics.get("same_route_required_improved")
            or metrics.get("same_route_exposure_improved")
            or metrics.get("persistent_target_debt_improved"))
        durable_progress = (not rebuild_detected and
                            (route_proof or persistent > 0.0 or net_delta > 0.0))

        # A contact missing at the first deploy after a demolisher wave is
        # provisional: the opponent has not yet had a full deploy to rebuild
        # it.  Keep the original launch baseline and remeasure one turn later.
        if (attack["unit"] == self.DEMOLISHER and durable_progress
                and attack.get("structure_kills", 0) > 0
                and metrics.get("settlement_observed_turn") == turn
                and "provisional_turn" not in attack
                and turn == attack["turn"] + 1):
            attack["provisional_turn"] = turn
            return
        if attack.get("mixed_push"):
            components = attack.get("components", ())
            scout_count = max(1, next((
                int(row["count"]) for row in components
                if row.get("unit") == self.SCOUT), attack["count"]))
            breach_rate = float(breaches) / scout_count
            route_key = attack.get("route_key", self.route_signature({
                "point": attack["point"], "corridor": metrics.get("corridor", ()),
            }))
            complete = bool(attack.get("mixed_complete", False))
            succeeded = complete and (breach_rate >= 0.20 or durable_progress)
            self.mixed_last_settlement_turn = turn
            if succeeded:
                self.route_value[point] = min(2, self.route_value[point] + 1)
                self.mixed_route_failures.pop(route_key, None)
                self.scout_failures = 0
                self.demo_failures = 0
                self.consecutive_nonprogress = 0
                self.next_scout_min = 10
                self.last_failed_route = None
                self.last_success_turn = turn
            else:
                # One failed same-turn package is sufficient evidence.  This
                # is intentionally a mixed-policy blacklist, so ordinary
                # scout liveness can still seek a genuinely different route.
                self.mixed_route_failures[route_key] = (
                    self.mixed_route_failures.get(route_key, 0) + 1)
                self.mixed_route_blacklist.add(route_key)
                self.route_value[point] = max(-2, self.route_value[point] - 1)
                self.scout_failures += 1
                self.consecutive_nonprogress += 1
                self.next_scout_min = min(
                    24, max(self.next_scout_min, scout_count + 2))
                self.last_failed_route = dict(metrics, count=scout_count)
            self.demo_opened = False
            self.demo_opened_point = None
            self.demo_opened_turn = -99
            self.demo_opened_path = ()
            self.last_attack = None
            return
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
            # Raw contact deaths and breaches are cheap to rebuild/exploit and
            # are not a clear without same-route geometry or target debt.
            route_key = self.route_signature({
                "point": attack["point"],
                "corridor": metrics.get("corridor", ()),
            })
            was_retry = (self.demo_route_failures.get(route_key, 0) >= 1
                         or self.demo_failures >= 1)
            if durable_progress:
                self.route_value[point] = min(2, self.route_value[point] + 1)
                self.demo_failures = 0
                self.demo_route_failures.pop(route_key, None)
                self.demo_route_blacklist.discard(route_key)
                self.demo_route_progress[route_key] = (
                    self.demo_route_progress.get(route_key, 0) + 1)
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
                route_failures = self.demo_route_failures.get(route_key, 0) + 1
                self.demo_route_failures[route_key] = route_failures
                if route_failures >= 2:
                    self.demo_route_blacklist.add(route_key)
                    self.demo_route_progress.pop(route_key, None)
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

    @staticmethod
    def required_scouts_for_route(exposure, attacker_count, scout_health):
        return max(
            10,
            int(attacker_count) + 8,
            int(math.ceil(float(exposure) / (2.0 * float(scout_health)))) + 3,
        )

    def route_options(self, state, unit_type):
        board = []
        for location in state.game_map:
            unit = state.contains_stationary_unit(location)
            if unit:
                board.append((int(location[0]), int(location[1]),
                              unit.unit_type, int(unit.player_index),
                              bool(unit.upgraded), round(float(unit.health), 3),
                              bool(unit.pending_removal)))
        cache_key = (unit_type, tuple(board))
        cached = self._route_option_cache.pop(cache_key, None)
        if cached is not None:
            self._route_option_cache[cache_key] = cached
            return [dict(row) for row in cached]
        self.route_option_compute_count += 1
        options = []
        mobile = self.mobile_stats[unit_type]
        move_exposure = 1.0 / max(float(mobile["speed"]), 0.01)
        attack_range = float(mobile["range"])
        tower_damage = max(float(mobile["tower_damage"]), 0.01)
        mobile_health = max(float(mobile["health"]), 0.01)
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
                    exposure += float(attacker.damage_i) * move_exposure
                    attackers.add((attacker.x, attacker.y, attacker.unit_type))

            target_edge = state.get_target_edge(point_list)
            edge = {tuple(tile) for tile in state.game_map.get_edge_locations(target_edge)}
            endpoint = tuple(path[-1])
            reaches_edge = endpoint in edge

            contacts = {}
            range_sq = attack_range * attack_range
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
            target_hp = sum(float(target.health) for target in contacts.values())
            target_debt = sum(max(0.0, float(target.max_health) - float(target.health))
                              for target in contacts.values())
            contact_health = tuple(sorted(
                (point, float(target.health)) for point, target in contacts.items()))
            target_work = sum(float(target.health) / tower_damage
                              for target in contacts.values())
            required = self.required_scouts_for_route(
                exposure, len(attackers), mobile_health)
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
                "target_hp": target_hp,
                "target_debt": target_debt,
                "contact_health": contact_health,
                "target_work": target_work,
                "mobile_range": attack_range,
                "mobile_speed": float(mobile["speed"]),
                "mobile_tower_damage": tower_damage,
            })
        if len(self._route_option_cache) >= 8:
            self._route_option_cache.pop(next(iter(self._route_option_cache)))
        self._route_option_cache[cache_key] = tuple(dict(row) for row in options)
        return [dict(row) for row in options]

    @staticmethod
    def route_signature(option):
        # The launch is the stable identity across opponent rebuilds; a rebuilt
        # wall may alter the tail corridor without making it a new demo loop.
        return (tuple(option["point"]),)

    def choose_route(self, state, unit_type, for_demo=False):
        options = self.route_options(state, unit_type)
        options = [option for option in options
                   if self.route_signature(option) not in self.demo_route_blacklist]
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
            upgrade_routes = self.enemy_routes(state) if nearby else ()
            for _distance, point in sorted(nearby)[:4]:
                if self.turret_upgrade_preserves_coverage(
                        state, point, upgrade_routes):
                    state.attempt_upgrade(point)

    def turret_upgrade_preserves_coverage(self, state, point, routes=None):
        """Reject damage upgrades that shorten any currently covered route."""
        unit = state.contains_stationary_unit(point)
        if not unit or unit.unit_type != self.TURRET:
            return False
        before_range = float(unit.attackRange or self.turret_range)
        after_range = self.turret_upgrade_range
        if after_range >= before_range:
            return True
        for route in routes if routes is not None else self.enemy_routes(state):
            before = sum(state.game_map.distance_between_locations(point, tile)
                         <= before_range for tile in route["path"])
            after = sum(state.game_map.distance_between_locations(point, tile)
                        <= after_range for tile in route["path"])
            if after < before:
                return False
        return True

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
            spawn_region = "left" if latest["point"][0] < 14 else "right"
            motif_confirmed = any(
                key[0] == 3 and key[1] == spawn_region
                and row["observations"] >= 3 and row["breaches"] > 0
                for key, row in self.enemy_wave_motifs.items())
            long_gap_confirmed = long_gap_confirmed or motif_confirmed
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

    def enemy_routes(self, state):
        """Project every live enemy scout path with cfg-derived exposure."""
        occupancy = []
        for location in state.game_map:
            unit = state.contains_stationary_unit(location)
            if unit:
                occupancy.append((int(location[0]), int(location[1]),
                                  unit.unit_type, int(unit.player_index),
                                  bool(unit.upgraded)))
        signature = tuple(occupancy)
        cached = self._enemy_route_cache.pop(signature, None)
        if cached is not None:
            self._enemy_route_cache[signature] = cached
            return cached
        routes = []
        edges = (state.game_map.get_edge_locations(state.game_map.TOP_LEFT)
                 + state.game_map.get_edge_locations(state.game_map.TOP_RIGHT))
        move_exposure = 1.0 / max(self.mobile_stats[self.SCOUT]["speed"], 0.01)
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
                    exposure += float(attacker.damage_i) * move_exposure
                    attackers.add((attacker.x, attacker.y, attacker.unit_type))
            routes.append({"point": tuple(spawn), "path": path,
                           "endpoint": tuple(path[-1]),
                           "region": self.breach_region(path[-1]),
                           "exposure": exposure, "attackers": len(attackers),
                           "required_scouts": self.required_scouts_for_route(
                               exposure, len(attackers), self.scout_health)})
        if len(self._enemy_route_cache) >= 8:
            self._enemy_route_cache.pop(next(iter(self._enemy_route_cache)))
        self._enemy_route_cache[signature] = routes
        return routes

    def enemy_route(self, state, point=None, region=None):
        """Project the observed lane, or the weakest route in one flank."""
        if point is not None and not state.contains_stationary_unit(point):
            path = state.find_path_to_edge(list(point))
            if path:
                exposure = sum(
                    float(attacker.damage_i)
                    for tile in path for attacker in state.get_attackers(tile, 1))
                return {"point": tuple(point), "path": path,
                        "endpoint": tuple(path[-1]),
                        "region": self.breach_region(path[-1]),
                        "exposure": exposure}
        routes = self.enemy_routes(state)
        if region is not None:
            routes = [route for route in routes if route["region"] == region]
        if not routes:
            return None
        return min(routes, key=lambda row: (
            row["exposure"], row["attackers"],
            row["point"][1], row["point"][0]))

    def predictive_defense_due(self, state, prediction):
        opponent_mp = state.get_resource(self.MP, 1)
        if opponent_mp < self.predictive_rearm_mp:
            self.opponent_bank_armed = True
        bank_due = (opponent_mp >= self.predictive_bank_mp
                    and self.opponent_bank_armed
                    and not self.predictive_family_bounded(state, opponent_mp))
        pattern_due = bool(prediction and prediction.get("stationary_due"))
        region_due = any(
            self.breach_region_counts[region]
            - self.predictive_region_reinforced[region]
            >= self.persistent_leak_trigger
            for region in self.breach_region_counts)
        return bank_due or pattern_due or region_due

    def predictive_family_bounded(self, state, opponent_mp, region=None, routes=None):
        routes = self.enemy_routes(state) if routes is None else routes
        if region is not None:
            routes = [route for route in routes if route["region"] == region]
        if not routes:
            return True
        threat_units = max(1, int(opponent_mp // self.scout_mp_cost))
        return min(route["required_scouts"] for route in routes) > threat_units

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
        pattern_due = bool(prediction and prediction.get("stationary_due"))
        bank_due = (opponent_mp >= self.predictive_bank_mp
                    and self.opponent_bank_armed
                    and not self.predictive_family_bounded(state, opponent_mp))
        due_regions = [
            region for region in ("left", "right")
            if (self.breach_region_counts[region]
                - self.predictive_region_reinforced[region]
                >= self.persistent_leak_trigger)
        ]
        region = (max(due_regions, key=lambda row: self.breach_region_counts[row])
                  if due_regions else None)
        if pattern_due:
            region = None
        if not pattern_due and not bank_due and region is None:
            return 0

        protected = set(self.reserved_path)
        protected.update(self.committed_retry_path)
        protected.update(self.reserved_launches)
        protected.update(self.support_tree)
        protected.update(self.spine_walls)
        protected.update(self.spine_turrets)
        tower_cost = self.cost[self.TURRET][self.SP]
        if tower_cost <= 0:
            return 0
        affordable = int(state.get_resource(self.SP) // tower_cost)
        banked_scouts = max(1, int(opponent_mp // self.scout_mp_cost))
        bank_budget = int(math.ceil(
            float(banked_scouts) / self.persistent_leak_trigger))
        region_budget = max(
            (int((self.breach_region_counts[row]
                  - self.predictive_region_reinforced[row])
                 // self.persistent_leak_trigger) for row in due_regions),
            default=0)
        placement_budget = min(affordable, max(1, bank_budget, region_budget))
        if prediction is not None and prediction.get("urgent"):
            placement_budget = min(placement_budget, 1)
        placed = 0
        selected = []
        observed_point = prediction.get("point") if pattern_due else None
        all_family = self.enemy_routes(state)
        family = ([row for row in all_family if row["region"] == region]
                  if region is not None else all_family)
        route = (self.enemy_route(state, observed_point) if observed_point is not None
                 else min(family, key=lambda row: (
                     row["exposure"], row["attackers"],
                     row["point"][1], row["point"][0])) if family else None)
        range_sq = self.turret_range * self.turret_range
        spacing_sq = (0.75 * self.turret_range) ** 2
        while placed < placement_budget and state.get_resource(self.SP) >= tower_cost:
            if route is None:
                break
            own_half = [tuple(tile) for tile in route["path"]
                        if tile[1] < state.game_map.HALF_ARENA]
            if not own_half:
                break
            family_paths = sorted({
                tuple(tuple(tile) for tile in row["path"]
                      if tile[1] < state.game_map.HALF_ARENA)
                for row in family
            })
            path_cells = {tile for path in family_paths for tile in path}

            candidates = []
            for x in range(state.game_map.ARENA_SIZE):
                for y in range(state.game_map.HALF_ARENA):
                    point = (x, y)
                    if (not state.game_map.in_arena_bounds(point)
                            or point in protected or point in path_cells
                            or point in selected
                            or state.contains_stationary_unit(point)):
                        continue
                    route_distance_sq = min(
                        (point[0] - tile[0]) ** 2 + (point[1] - tile[1]) ** 2
                        for tile in own_half)
                    if route_distance_sq > range_sq:
                        continue
                    spacing = min(((point[0] - old[0]) ** 2
                                   + (point[1] - old[1]) ** 2
                                   for old in selected), default=81.0)
                    if selected and spacing < spacing_sq:
                        continue
                    coverage_by_route = [sum(
                        (point[0] - tile[0]) ** 2 + (point[1] - tile[1]) ** 2
                        <= range_sq for tile in path)
                        for path in family_paths]
                    worst_coverage = min(coverage_by_route, default=0)
                    coverage = sum(coverage_by_route)
                    chosen_coverage = sum(
                        (point[0] - tile[0]) ** 2 + (point[1] - tile[1]) ** 2
                        <= range_sq for tile in own_half)
                    path_clearance = min(
                        ((point[0] - tile[0]) ** 2 + (point[1] - tile[1]) ** 2
                         for tile in protected), default=81.0)
                    candidates.append((
                        (-worst_coverage, -chosen_coverage, -coverage,
                         -path_clearance, route_distance_sq,
                         -point[1], point[0]),
                        point,
                    ))
            if not candidates:
                break
            point = min(candidates)[1]
            before_path = tuple(tuple(tile) for tile in route["path"])
            built = state.attempt_spawn(self.TURRET, point)
            placed += built
            self.predictive_turrets_built += built
            if built:
                selected.append(point)
                self.predictive_rail_cells.add(tuple(point))
                all_family = self.enemy_routes(state)
                family = ([row for row in all_family if row["region"] == region]
                          if region is not None else all_family)
                route = (self.enemy_route(state, observed_point)
                         if observed_point is not None
                         else min(family, key=lambda row: (
                             row["exposure"], row["attackers"],
                             row["point"][1], row["point"][0])) if family else None)
                self.predictive_path_recomputations += 1
                after_path = (tuple(tuple(tile) for tile in route["path"])
                              if route is not None else ())
                self.predictive_path_transitions.append((before_path, after_path))
            else:
                break
        if placed:
            self.last_predictive_trap_turn = turn
            if region is not None:
                self.predictive_region_placements[region] += placed
                if (self.predictive_region_placements[region]
                        >= self.persistent_leak_trigger
                        and self.predictive_family_bounded(
                            state, opponent_mp, region, all_family)):
                    self.predictive_region_reinforced[region] = (
                        self.breach_region_counts[region])
                    self.predictive_region_placements[region] = 0
            if bank_due and self.predictive_family_bounded(
                    state, opponent_mp, region, all_family):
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
        if self.early_scout_race_active(turn):
            return (turn >= 80 or self.consecutive_nonprogress >= 2
                    or (bank >= 24 and self.last_failed_route is not None
                        and turn - self.last_attack_turn >= 6))
        options = [row for row in self.route_options(state, self.SCOUT)
                   if self.route_signature(row) not in self.demo_route_blacklist]
        feasible = bool(options) and bank >= min(
            max(self.next_scout_min, row["required_scouts"]) for row in options)
        return (turn >= 80 or self.consecutive_nonprogress >= 2
                or (feasible and turn - self.last_attack_turn >= 6))

    def path_change_due(self, turn):
        """Veto the one deploy predicted by three consistent remove pulses."""
        rows = self.enemy_structure_remove_turns
        if len(rows) < 3 or turn != rows[-1] + 1:
            return False
        first_gap = rows[-2] - rows[-3]
        second_gap = rows[-1] - rows[-2]
        return 2 <= second_gap <= 6 and first_gap == second_gap

    @staticmethod
    def same_route(first, second):
        """Require a genuinely shared spawn *and* path for a mixed package."""
        return (tuple(first["point"]) == tuple(second["point"])
                and tuple(tuple(tile) for tile in first["path"])
                == tuple(tuple(tile) for tile in second["path"]))

    def mixed_push_plan(self, state, turn):
        """Return one bounded EMP-screen/scout package, or no mixed action.

        This is intentionally a narrow post-failure experiment.  It may only
        consume one legal, shared route with enough soft stationary contacts,
        bounded live exposure, and MP for both components.  A failed package
        blacklists that route for this policy at settlement, so it cannot turn
        a tempting curtain into repeated same-turn donations.
        """
        if self.last_attack is not None:
            return None
        if turn - self.last_attack_turn < self.mixed_retry_cooldown:
            return None
        if not (self.scout_failures >= 1 or self.consecutive_nonprogress >= 1):
            return None

        legal = set(self.mobile_launches(state))
        scouts = self.route_options(state, self.SCOUT)
        demos = self.route_options(state, self.DEMOLISHER)
        candidates = []
        for scout in scouts:
            route_key = self.route_signature(scout)
            if (route_key in self.mixed_route_blacklist
                    or tuple(scout["point"]) not in legal
                    or not scout["reaches_edge"]):
                continue
            for demo in demos:
                if not self.same_route(scout, demo):
                    continue
                if (demo["soft_contacts"] < self.mixed_min_soft_contacts
                        or scout["soft_contacts"] < self.mixed_min_soft_contacts
                        or max(scout["exposure"], demo["exposure"])
                        > self.mixed_exposure_cap):
                    continue
                scout_count = max(self.next_scout_min, scout["required_scouts"])
                combined_mp = (
                    self.mixed_screen_count * self.demo_mp_cost
                    + scout_count * self.scout_mp_cost)
                if state.get_resource(self.MP) + 1e-6 < combined_mp:
                    continue
                candidates.append((
                    -demo["soft_value"], max(scout["exposure"], demo["exposure"]),
                    scout_count, scout["unique_attackers"], scout["point"],
                    scout, demo, combined_mp,
                ))
        if not candidates:
            return None
        _key, _exposure, scout_count, _attackers, _point, scout, demo, combined_mp = min(
            candidates, key=lambda row: row[:5])
        if MIXED_PUSH_MODE == "pure_scout":
            return {
                "unit": self.SCOUT, "option": scout, "count": scout_count,
                "mixed_control_variant": MIXED_PUSH_MODE,
            }
        if MIXED_PUSH_MODE == "pure_demo":
            return {
                "unit": self.DEMOLISHER, "option": demo,
                "count": self.mixed_screen_count,
                "mixed_control_variant": MIXED_PUSH_MODE,
            }
        return {
            "unit": self.SCOUT,
            "option": scout,
            "count": scout_count,
            "mixed_push": True,
            "demo_option": demo,
            "demo_count": self.mixed_screen_count,
            "combined_mp": combined_mp,
        }

    def hedge_path_manipulation(self, state, turn, plan):
        """Stage scout commitments when simultaneous rebuild risk is public."""
        if (plan is None or plan["unit"] != self.SCOUT or plan["count"] < 12
                or plan.get("shielded_retry") or plan.get("siege_followup")
                or plan.get("mixed_push") or plan.get("mixed_control_variant")):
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
        options = [row for row in options
                   if self.route_signature(row) not in self.demo_route_blacklist]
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
        demo_options = [
            row for row in demo_options
            if (row["soft_contacts"] >= 4
                and row["exposure"] <= (
                    affordable_demos
                    * self.mobile_stats[self.DEMOLISHER]["health"])
                and self.route_signature(row) not in self.demo_route_blacklist)
        ]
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
        if self.early_scout_race_active(turn) and affordable >= 24:
            count = 12 if failed and rebuild_capacity else 24
            return {"unit": self.SCOUT, "option": options[0], "count": count,
                    "forced_liquidation": True,
                    "validation_volley": count < 24}
        needed = max(self.next_scout_min, options[0]["required_scouts"])
        if affordable >= needed:
            count = min(needed, affordable)
            if failed and rebuild_capacity:
                count = min(12, count)
            return {"unit": self.SCOUT, "option": options[0], "count": count,
                    "forced_liquidation": True,
                    "validation_volley": count < needed}
        if turn >= 80 and affordable >= 10:
            count = min(affordable, max(10, min(
                row["required_scouts"] for row in options)))
            if failed and rebuild_capacity:
                count = min(12, count)
            return {"unit": self.SCOUT, "option": options[0],
                    "count": count, "forced_liquidation": True,
                    "validation_volley": count < needed}
        if affordable_demos >= 6 and demo_options:
            return {"unit": self.DEMOLISHER, "option": demo_options[0],
                    "count": min(10, affordable_demos), "forced_liquidation": True}
        return None

    def plan_offense(self, state, turn):
        scout_cost = self.cost[self.SCOUT][self.MP]
        demo_cost = self.cost[self.DEMOLISHER][self.MP]
        mp = state.get_resource(self.MP)
        if self.last_attack is not None:
            return None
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

        # Three durable same-route demo settlements arm the scout conversion.
        # This deliberately works for edge-reaching paths too; earlier policy
        # only converted interior clears.  The selected path itself must have
        # two supports capable of providing the upgraded shield.
        if self.demo_opened and turn - self.demo_opened_turn <= 8:
            same_spawn = next((
                row for row in self.route_options(state, self.SCOUT)
                if row["point"] == self.demo_opened_point), None)
            if same_spawn is not None:
                route_key = self.route_signature(same_spawn)
                path = same_spawn["path"]
                shields = (len(self.upgraded_supports_on_path(state, path))
                           + len(self.upgradeable_supports(state, path)))
                affordable_scouts = int(mp // scout_cost)
                followup_count = max(12, same_spawn["required_scouts"])
                if (self.demo_route_progress.get(route_key, 0) >= 3
                        and shields >= 2
                        and affordable_scouts >= followup_count):
                    return {"unit": self.SCOUT, "option": same_spawn,
                            "count": followup_count,
                            "siege_followup": True}

        # Liveness is a first-class policy rule.  Once two sized attacks have
        # made no durable progress, or the match is already in liquidation
        # territory, do not let a tempting demolisher branch shrink a 50+ MP
        # bank into another ten-unit experiment.  The forced planner searches
        # the full live launch edge and emits one route-sized commitment.
        if self.should_force_offense(state, turn):
            forced = self.forced_offense_plan(state, turn)
            if forced is not None:
                return forced

        # Isolated experiment: after a real non-progress signal, a curtain
        # with one shared, safe route can receive an EMP screen and a
        # route-sized scout conversion in the *same* deploy turn.  The helper
        # rejects all ordinary/zero-soft/high-exposure states, and the normal
        # pure-unit policy remains the control for every rejected state.
        mixed = self.mixed_push_plan(state, turn)
        if mixed is not None:
            return mixed

        demo_option = self.choose_route(state, self.DEMOLISHER, for_demo=True)
        affordable_demos = int(mp // demo_cost)
        soft_clear = demo_option is not None and demo_option["soft_contacts"] >= 6
        demo_loop_failures = (self.demo_route_failures.get(
            self.route_signature(demo_option), 0) if demo_option is not None else 0)
        affordable_scouts = int(mp // scout_cost)
        over_scout_cap = (option["required_scouts"] > 24
                          if self.early_scout_race_active(turn)
                          else option["required_scouts"] > affordable_scouts)

        if self.demo_opened and 0 < turn - self.demo_opened_turn <= 8:
            same_demo = next((
                row for row in self.route_options(state, self.DEMOLISHER)
                if (row["point"] == self.demo_opened_point
                    and self.route_signature(row) not in self.demo_route_blacklist)),
                None)
            if same_demo is not None:
                route_key = self.route_signature(same_demo)
                progress = self.demo_route_progress.get(route_key, 0)
                if (0 < progress < 3 and same_demo["contacts"] > 0
                        and turn - self.last_attack_turn >= 3
                        and affordable_demos >= 1):
                    return {"unit": self.DEMOLISHER, "option": same_demo,
                            "count": min(10, affordable_demos),
                            "productive_siege": True}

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
                if (soft_clear and demo_loop_failures < 2
                        and turn - self.last_attack_turn >= 3
                        and affordable_demos >= 6):
                    return {"unit": self.DEMOLISHER, "option": demo_option,
                            "count": min(8, affordable_demos)}
                # Two failed clears can leave a genuinely breakable curtain
                # classified as interior forever.  Permit one full, shielded
                # ram only when the route still exposes many soft targets and
                # two existing supports can fund the interaction.  The live
                # zero-soft and four-soft donations cannot enter this branch.
                option_failures = self.demo_route_failures.get(
                    self.route_signature(option), 0)
                if (option_failures >= 2 and option["soft_contacts"] >= 6
                        and affordable_scouts >= option["required_scouts"]
                        and not self.shielded_retry_used
                        and (len(self.upgraded_supports_on_path(state, option["path"]))
                             + len(self.upgradeable_supports(
                                 state, option["path"])) >= 2)):
                    return {"unit": self.SCOUT, "option": option,
                            "count": option["required_scouts"],
                            "shielded_retry": True}
                if self.should_force_offense(state, turn):
                    return self.forced_offense_plan(state, turn)
                return None

        wants_demo = soft_clear and (self.scout_failures >= 1 or over_scout_cap)
        if wants_demo and not self.demo_opened and demo_loop_failures < 2:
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
            available_shields = (
                len(self.upgraded_supports_on_path(state, option["path"]))
                + len(self.upgradeable_supports(state, option["path"])))
            if self.shielded_retry_used or available_shields < 2:
                if self.should_force_offense(state, turn):
                    return self.forced_offense_plan(state, turn)
                return None
            shielded_retry = True

        if affordable_scouts >= needed:
            return {"unit": self.SCOUT, "option": option,
                    "count": (min(24, affordable_scouts)
                              if self.early_scout_race_active(turn) else needed),
                    "shielded_retry": shielded_retry}
        if self.should_force_offense(state, turn):
            return self.forced_offense_plan(state, turn)
        return None

    def deploy_mixed(self, state, plan, turn):
        """Deploy the EMP screen before its scout conversion and retain both facts."""
        scout = plan["option"]
        demo = plan["demo_option"]
        demo_count = int(plan["demo_count"])
        scout_count = int(plan["count"])
        point = list(scout["point"])
        combined_mp = demo_count * self.demo_mp_cost + scout_count * self.scout_mp_cost
        # Plan-time affordability is rechecked at the action boundary.  The
        # can_spawn checks make an unexpected path/legality mutation a no-op
        # rather than an accidental one-component attack.
        if (not self.same_route(scout, demo)
                or demo["soft_contacts"] < self.mixed_min_soft_contacts
                or scout["soft_contacts"] < self.mixed_min_soft_contacts
                or max(scout["exposure"], demo["exposure"])
                > self.mixed_exposure_cap
                or state.get_resource(self.MP) + 1e-6 < combined_mp
                or not state.can_spawn(self.DEMOLISHER, point, demo_count)
                or not state.can_spawn(self.SCOUT, point, scout_count)):
            return 0
        demos = state.attempt_spawn(self.DEMOLISHER, point, demo_count)
        scouts = state.attempt_spawn(self.SCOUT, point, scout_count)
        if not (demos or scouts):
            return 0
        metrics = {
            "endpoint": scout["endpoint"],
            "corridor": scout["corridor"],
            "exposure": scout["exposure"],
            "unique_attackers": scout["unique_attackers"],
            "reaches_edge": scout["reaches_edge"],
            "soft_contacts": demo["soft_contacts"],
            "contacts": demo["contacts"],
            "target_value": demo["target_value"],
            "target_hp": demo["target_hp"],
            "target_debt": demo["target_debt"],
            "target_work": demo["target_work"],
            "contact_health": demo["contact_health"],
            "required_scouts": scout["required_scouts"],
            "contact_points": demo["contact_points"],
            "path": tuple(tuple(tile) for tile in scout["path"]),
            "settlement_scout_exposure": scout["exposure"],
            "settlement_scout_required": scout["required_scouts"],
            "settlement_scout_attackers": scout["unique_attackers"],
            "mixed_demo_exposure": demo["exposure"],
            "mixed_combined_mp": combined_mp,
        }
        components = (
            {"unit": self.DEMOLISHER, "count": demos,
             "mp": demos * self.demo_mp_cost},
            {"unit": self.SCOUT, "count": scouts,
             "mp": scouts * self.scout_mp_cost},
        )
        self.last_attack = {
            "turn": turn, "point": tuple(point), "unit": self.SCOUT,
            "count": max(1, scouts), "metrics": metrics, "structure_kills": 0,
            "mixed_push": True,
            "mixed_complete": demos == demo_count and scouts == scout_count,
            "route_key": self.route_signature(scout),
            "components": components,
        }
        self.last_attack_turn = turn
        self.score_at_launch = self.own_scores
        self.demo_opened = False
        self.demo_opened_point = None
        self.demo_opened_turn = -99
        self.demo_opened_path = ()
        return demos + scouts

    def deploy(self, state, unit_type, option, count, turn):
        point = list(option["point"])
        deployed = state.attempt_spawn(unit_type, point, count)
        if deployed:
            settlement_scout = option
            if unit_type == self.DEMOLISHER:
                settlement_scout = next((
                    row for row in self.route_options(state, self.SCOUT)
                    if row["point"] == option["point"]), option)
            metrics = {
                "endpoint": option["endpoint"],
                "corridor": option["corridor"],
                "exposure": option["exposure"],
                "unique_attackers": option["unique_attackers"],
                "reaches_edge": option["reaches_edge"],
                "soft_contacts": option["soft_contacts"],
                "contacts": option["contacts"],
                "target_value": option["target_value"],
                "target_hp": option["target_hp"],
                "target_debt": option["target_debt"],
                "target_work": option["target_work"],
                "contact_health": option["contact_health"],
                "required_scouts": option["required_scouts"],
                "contact_points": option["contact_points"],
                "path": tuple(tuple(tile) for tile in option["path"]),
                "settlement_scout_exposure": settlement_scout["exposure"],
                "settlement_scout_required": settlement_scout["required_scouts"],
                "settlement_scout_attackers": settlement_scout["unique_attackers"],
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

    def record_enemy_wave_motif(self, wave_key):
        """Compress repeated wave history into a small deterministic motif map."""
        turn, unit_index, point = wave_key
        count = len(self.enemy_spawn_ids.get(wave_key, ()))
        region = "left" if point[0] < 14 else "right"
        prior_turns = [row["last_turn"] for key, row in self.enemy_wave_motifs.items()
                       if key[0] == unit_index and key[1] == region
                       and row["last_turn"] < turn]
        gap = turn - max(prior_turns) if prior_turns else 0
        cadence_bucket = min(5, int(math.ceil(gap / 2.0))) if gap else 0
        count_bucket = min(6, int(math.ceil(count / 4.0)))
        motif_key = (unit_index, region, count_bucket, cadence_bucket)
        old_key = self.enemy_wave_motif_key.get(wave_key)
        if old_key is not None and old_key != motif_key:
            old = self.enemy_wave_motifs.get(old_key)
            if old and old["last_turn"] == turn and old["observations"] <= 1:
                self.enemy_wave_motifs.pop(old_key, None)
        row = self.enemy_wave_motifs.setdefault(motif_key, {
            "observations": 0, "last_turn": turn, "max_count": 0,
            "breaches": 0,
        })
        if row["last_turn"] != turn:
            row["observations"] += 1
            row["breaches"] = 0
        elif row["observations"] == 0:
            row["observations"] = 1
        row["last_turn"] = turn
        row["max_count"] = max(row["max_count"], count)
        self.enemy_wave_motif_key[wave_key] = motif_key
        while len(self.enemy_wave_motifs) > 24:
            evict = min(self.enemy_wave_motifs, key=lambda key: (
                self.enemy_wave_motifs[key]["last_turn"], key))
            self.enemy_wave_motifs.pop(evict, None)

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
                self.record_enemy_wave_motif(key)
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
            if int(death[3]) == 1 and int(death[1]) < 3 and not removed:
                self.attacked_structure_turns[death_point] = action_turn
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
                    motif_key = self.enemy_wave_motif_key.get(wave_key)
                    if motif_key in self.enemy_wave_motifs:
                        self.enemy_wave_motifs[motif_key]["breaches"] = len(
                            self.enemy_wave_breach_ids[wave_key])


if __name__ == "__main__":
    AlgoStrategy().start()
