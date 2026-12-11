"""Teammate tactical heuristics with deterministic terminal-route memory.

The exact v92 opening, defense, flood, and offense catalogue is retained.  Action
choice is a transparent live-board route utility with settled terminal evidence;
it has no opponent columns, payoff matrix, regret updates, or random sampling.
"""
from __future__ import annotations

import json
import os
import math
import signal
import sys
import time
import traceback
from itertools import combinations
from pathlib import Path

import gamelib

from oracle.adapter import (Board, DF, EF, EI, FF, PI, SI, MOBILES, MSpec, MY_EDGE,
                            SCOUT_SEAL_CRACK_MIN, apply_ops_live,
                            attack_path_length, build_state, read_board, resolve_my_plan)
from oracle.attrition import OwnStationaryAttritionMemory
from oracle import lanes
from oracle.enumerator import (Candidate, _best_offense_lane, enumerate_candidates,
                               fortress_plan, fortress_tiles, set_fortress_mode,
                               sp_overflow_plan, supported_demolisher_siege)
from oracle.flood import (confirmed_signature, cumulative_structure_investment,
                           interceptor_screen_count, lane_defense_ops,
                           least_damage_enemy_lane, scout_dominant_mobile_history,
                           screen_tiles, wave_estimate)
from oracle.terminal_routes import TerminalRouteMemory
from oracle.params import Params
from oracle.safety import bounded_count, finite_number, mobile_cap

sys.path.insert(0, str(Path(__file__).resolve().parent / "simlib"))
from compiled_core import backend as sim_backend, core_available, simulate_action_phase_rs  # noqa: E402
from config_sim import SimConfig  # noqa: E402


class _TurnDeadline(RuntimeError):
    _terminal_deadline = True


def _bounded_int(value, default, low, high):
    try:
        value = int(value)
    except (TypeError, ValueError, OverflowError):
        value = default
    return max(low, min(high, value))


class AlgoStrategy(gamelib.AlgoCore):
    ELITE_DOOR_TILES = frozenset(((8, 12), (8, 13)))

    def __init__(self):
        super().__init__()
        self.seed = _bounded_int(os.environ.get("TERMINAL_SEED", 1337), 1337, 0, 2**31 - 1)
        self.scored_on = []
        self.waves_fired = 0
        # Observable-strategy latch for the replay-proven Edge5 response.  Once a balanced
        # four-sector scout formation has been seen, our own attacks may temporarily destroy a
        # sector turret; that must not make the candidate family oscillate on and off.
        self._edge5_expert_mode = False
        # This is a CFR row/column feature, never a hard-coded takeover.  The copied hard5
        # sawtooth state gates the expensive specialist macro to the cannon family only.
        self.jpaulson_mode = False
        self.jpaulson_armed = False
        self._opp_mp_prev = None
        self._opp_dumps = 0
        self._jp_next_cannon_mp = None
        # Independent of the dense-fortress Edge5 detector: a pure scout flooder has a
        # tiny cumulative stationary footprint and repeats all-scout dumps.
        self.scout_flood_mode = False
        self._flood_mode_until = -1
        self._opp_scout_spawns = {}
        self._opp_demo_spawns = {}
        self._opp_mobile_spawns = {}
        self._opp_mobile_spawn_ids = {}
        self._opp_scout_path_tiles = {}
        self._reserved_screen_edges = set()
        self._reserved_attack_corridor = set()
        # Replay-derived two-cell cannon door.  The persistent controller owns
        # the time dimension; candidate rows may not improvise a different gap.
        self._elite_door_armed = False
        self._elite_door_close_next = False
        self._elite_door_post_fire_conversion_used = False
        self._elite_door_last_fire_turn = -10000
        self._elite_door_route_key = None
        self._elite_door_spawn = None
        self._selected_removal_ignores = {}
        self._enemy_breach_counts = {}
        self._enemy_breach_turns = {}
        self._reinforcement_armed_tiles = set()
        self._enemy_breach_by_turn = {}
        self._enemy_breach_ids = {}
        self._our_si_spawns = {}
        self._our_mobile_spawns = {}
        self._our_mobile_spawn_ids = {}
        self._our_demo_spawn_tiles = {}
        self._our_scout_spawn_tiles = {}
        self._our_mobile_deaths = {}
        self._our_mobile_death_ids = {}
        self._our_breach_by_turn = {}
        self._our_breach_ids = {}
        self._our_breach_locations = {}
        self._our_self_destructs = {}
        self._our_self_destruct_ids = {}
        self._our_si_attack_turns = set()
        self._scout_recommit_target = 0
        self._last_scout_failure_checked = -1
        self._allin_scout_failures = 0
        self._allin_failed_size = 0
        self._last_demo_siege_turn = -10000
        self._demo_sieges_committed = 0
        self._demo_failure_streak = 0
        self._demo_failure_last_checked = -1
        self._demo_depth_latched = False
        self._demo_route_shelf_side = None
        self._route_shelf_sides = set()
        self._current_board_scout_debug = {}
        self._attrition_since = 0
        # Corner-crunch steering: None until a corner breach latches a bait
        # side ("left"/"right"); the bait corner window is then never
        # strengthened while a kill-box grows just below it.
        self._crunch_bait_side = None
        # v91 castle relayout: latched dense turret-wall archetype detection.
        # Once True the fortress layout switches to the central-concentration
        # castle plan for the rest of the game (state-based, never oscillates).
        self._castle_mode = False
        self._mobile_screen_retired = False
        self._flood_screen_due = False
        self._flood_estimate = None
        self._flood_lane = (13, 27)
        self._flood_path = []
        self._dense_demo_threshold = None
        self._dense_demo_defense_mode = False
        self._adaptive_frontier_key = None
        self._adaptive_frontier_crosses = 0
        self._last_enemy_breach_turn = -10000
        # Same-turn alpha-strike tell: enemy self-removals of healthy stationary
        # structures resolve at the start of the launch turn, one action phase
        # before the telegraphed wave arrives.
        self._alpha_removal_tiles = []
        self._opp_struct_last_hp = {}
        self._alpha_tell_turn = -1
        self._alpha_tell_tiles = []
        self._ready = False
        self.turn_budget_s = 8.0
        self.hard_turn_s = 35.0
        self._alarm_after_s = 33.0
        self._turn_times = []
        self.route_memory = None
        self.attrition_memory = None

    def on_game_start(self, config):
        self.config = config
        try:
            self.params = Params.load()
            # Retain the teammate's existing timing/catalogue knobs without
            # retaining its former strategic selector.
            self.policy_config = dict(self.params.raw.get("cfr", {}))
            self.seed = _bounded_int(
                os.environ.get("TERMINAL_SEED", self.policy_config.get("seed", self.seed)),
                self.seed, 0, 2**31 - 1)
            self.simcfg = SimConfig(raw=config)
            self.refinement_enabled = str(os.environ.get(
                "TERMINAL_REFINEMENT", "0")).lower() in ("1", "true", "yes", "on")
            self.route_memory = TerminalRouteMemory(self.simcfg)
            self.attrition_memory = OwnStationaryAttritionMemory(self.simcfg)
            self._dense_demo_threshold = None
            self._dense_demo_defense_mode = False
            self._edge5_expert_mode = False
            self._castle_mode = False
            set_fortress_mode("funnel")
            self._adaptive_frontier_key = None
            self._opp_scout_spawns = {}
            self._opp_demo_spawns = {}
            self._opp_mobile_spawns = {}
            self._opp_mobile_spawn_ids = {}
            self._opp_scout_path_tiles = {}
            self._reserved_screen_edges = set()
            self._reserved_attack_corridor = set()
            self._elite_door_armed = False
            self._elite_door_close_next = False
            self._elite_door_post_fire_conversion_used = False
            self._elite_door_last_fire_turn = -10000
            self._elite_door_route_key = None
            self._elite_door_spawn = None
            self._selected_removal_ignores = {}
            self._enemy_breach_counts = {}
            self._enemy_breach_turns = {}
            self._reinforcement_armed_tiles = set()
            self._enemy_breach_by_turn = {}
            self._enemy_breach_ids = {}
            self._our_si_spawns = {}
            self._our_mobile_spawns = {}
            self._our_mobile_spawn_ids = {}
            self._our_demo_spawn_tiles = {}
            self._our_scout_spawn_tiles = {}
            self._our_mobile_deaths = {}
            self._our_mobile_death_ids = {}
            self._our_breach_by_turn = {}
            self._our_breach_ids = {}
            self._our_breach_locations = {}
            self._our_self_destructs = {}
            self._our_self_destruct_ids = {}
            self._our_si_attack_turns = set()
            self.waves_fired = 0
            self._scout_recommit_target = 0
            self._last_scout_failure_checked = -1
            self._allin_scout_failures = 0
            self._allin_failed_size = 0
            self._last_demo_siege_turn = -10000
            self._demo_sieges_committed = 0
            self._demo_failure_streak = 0
            self._demo_failure_last_checked = -1
            self._demo_depth_latched = False
            self._demo_route_shelf_side = None
            self._route_shelf_sides = set()
            self._current_board_scout_debug = {}
            self._mobile_screen_retired = False
            self._adaptive_frontier_crosses = 0
            self._last_enemy_breach_turn = -10000
            shorthands = [u.get("shorthand") for u in config.get("unitInformation", [])]
            if len(shorthands) < 6 or any(not x for x in shorthands[:6]):
                raise ValueError("config must define the six Terminal unit shorthands")
            self.sh_wall, self.sh_support, self.sh_turret = shorthands[:3]
            self.sh_scout = shorthands[PI]

            timing = config.get("timingAndReplay", {})
            soft_s = finite_number(timing.get("waitTimeBotSoft", 15000), 15000,
                                   lower=0.0) / 1000.0
            self.hard_turn_s = max(0.05, finite_number(
                timing.get("waitTimeBotMax", 35000), 35000, lower=50.0) / 1000.0)
            requested = finite_number(self.policy_config.get("turn_budget_s", 8.0), 8.0,
                                      lower=0.05, upper=self.hard_turn_s)
            soft_cap = max(0.05, soft_s * finite_number(
                self.policy_config.get("soft_budget_frac", 0.60), 0.60,
                lower=0.05, upper=1.0))
            reserve = finite_number(self.params.safety.get("submit_reserve_s", 1.0), 1.0,
                                    lower=0.05, upper=self.hard_turn_s)
            self.turn_budget_s = min(requested, soft_cap, max(0.05, self.hard_turn_s - reserve))
            env_budget = os.environ.get("TERMINAL_TURN_BUDGET_S")
            if env_budget:
                self.turn_budget_s = min(self.turn_budget_s, finite_number(
                    env_budget, self.turn_budget_s, lower=0.05, upper=self.turn_budget_s))
            alarm_reserve = finite_number(self.params.safety.get("alarm_reserve_s", 2.0), 2.0,
                                          lower=0.05, upper=self.hard_turn_s)
            self._alarm_after_s = max(0.05, self.hard_turn_s - alarm_reserve)

            # Load the Rust backend before the first deploy deadline.
            core_available()
            self._backend = sim_backend()
            self._ready = True
            gamelib.debug_write(f"[route] backend={self._backend} budget={self.turn_budget_s:.2f}s")
        except Exception:
            self._ready = False
            gamelib.debug_write("[route] startup failure:\n" + traceback.format_exc()[:1500])

    # ---- hard never-forfeit boundary -------------------------------------
    def on_turn(self, turn_state):
        t0 = time.monotonic()
        game_state = None
        note = "fallback"
        alarm_state = self._arm_turn_alarm()
        try:
            self._record_turn_start_removals(turn_state)
            game_state = gamelib.GameState(self.config, turn_state)
            game_state.suppress_warnings(True)
            self._sanitize_live_state_numbers(game_state)
            if not self._ready:
                raise RuntimeError("CFR setup was incomplete")
            note = self.search_turn(game_state, t0)
        except _TurnDeadline:
            note = "hard-deadline-fallback"
            try:
                if game_state is not None:
                    self.safe_fallback(game_state)
            except Exception:
                pass
        except Exception:
            note = "error-fallback"
            gamelib.debug_write("[route] turn failure:\n" + traceback.format_exc()[:1500])
            try:
                if game_state is not None:
                    self.safe_fallback(game_state)
            except Exception:
                pass
        except BaseException as exc:
            # PyO3 PanicException derives directly from BaseException.  Preserve process-control
            # exceptions, but keep a simulator panic inside the never-forfeit boundary.
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            note = "base-error-fallback"
            gamelib.debug_write("[route] nonstandard turn failure:\n" + traceback.format_exc()[:1500])
            try:
                if game_state is not None:
                    self.safe_fallback(game_state)
            except Exception:
                pass
        finally:
            self._disarm_turn_alarm(alarm_state)
        self._submit_safely(game_state)
        elapsed = time.monotonic() - t0
        self._turn_times.append(elapsed)
        try:
            gamelib.debug_write(f"[route] t={game_state.turn_number if game_state else '?'} "
                                f"{note} dt={elapsed * 1000:.0f}ms")
        except Exception:
            pass

    def _arm_turn_alarm(self):
        if not hasattr(signal, "setitimer") or not hasattr(signal, "SIGALRM"):
            return None
        try:
            old_handler = signal.getsignal(signal.SIGALRM)
            old_timer = signal.getitimer(signal.ITIMER_REAL)

            def _fire(_signum, _frame):
                raise _TurnDeadline("hard deadline reserve")

            signal.signal(signal.SIGALRM, _fire)
            signal.setitimer(signal.ITIMER_REAL, self._alarm_after_s)
            return old_handler, old_timer
        except (ValueError, OSError):
            return None

    @staticmethod
    def _disarm_turn_alarm(alarm_state):
        if alarm_state is None:
            return
        try:
            signal.setitimer(signal.ITIMER_REAL, 0.0)
            old_handler, old_timer = alarm_state
            signal.signal(signal.SIGALRM, old_handler)
            if old_timer[0] > 0:
                signal.setitimer(signal.ITIMER_REAL, old_timer[0], old_timer[1])
        except (ValueError, OSError):
            pass

    @staticmethod
    def _submit_safely(game_state):
        try:
            build = getattr(game_state, "_build_stack", []) if game_state is not None else []
            deploy = getattr(game_state, "_deploy_stack", []) if game_state is not None else []
            payload = json.dumps(build, separators=(",", ":")) + "\n" + \
                json.dumps(deploy, separators=(",", ":")) + "\n"
        except Exception:
            payload = "[]\n[]\n"
        try:
            sys.stdout.write(payload)
            sys.stdout.flush()
        except Exception:
            pass

    @staticmethod
    def _sanitize_live_state_numbers(game_state):
        try:
            for resources in game_state._player_resources:
                resources["SP"] = finite_number(resources.get("SP", 0.0), 0.0, lower=0.0)
                resources["MP"] = finite_number(resources.get("MP", 0.0), 0.0, lower=0.0)
        except Exception:
            pass

    # ---- deterministic heuristic policy with terminal-route memory ------
    def search_turn(self, game_state, t0):
        deadline = t0 + self.turn_budget_s

        def should_stop():
            return time.monotonic() >= deadline

        board = read_board(game_state, self.simcfg)
        self._update_demo_outcomes(board)
        # Coverage depends on the opponent's live structures.  Candidate layouts
        # repeat heavily within one turn, but carrying this cache across turns
        # would score a rebuilt or breached board with stale geometry.
        self._defense_coverage_cache = {}
        self._route_metrics_cache = {}
        if should_stop():
            self.safe_fallback(game_state)
            return "deadline-before-board"
        if self.route_memory is None:
            self.route_memory = TerminalRouteMemory(self.simcfg)
        self.route_memory.settle(board, self._our_breach_locations)
        self._update_own_attrition(board)
        self._update_jpaulson_detection(board)
        self._update_flood_detection(board)
        self._update_alpha_tell(board)
        # Preserve the established funnel opening.  The v92 castle relayout was
        # a matrix-row variant; it is never enabled as a strategic selector here.
        self._castle_mode = False
        set_fortress_mode("funnel")
        candidates = self._candidates(board, board.opp_structs)
        if not candidates or should_stop():
            self.safe_fallback(game_state)
            return "deadline-before-candidates"
        preps = []
        kept = []
        for candidate in candidates:
            if should_stop():
                break
            preps.append(resolve_my_plan(board, candidate.defense_ops, candidate.offense_ops,
                                         max_mobiles=mobile_cap(self.params)))
            kept.append(candidate)
        candidates = kept
        if not preps or should_stop():
            self.safe_fallback(game_state)
            return "deadline-before-prep"
        chosen, route_keys, selection = self._select_route_policy(board, candidates, preps)
        if chosen is None:
            self.safe_fallback(game_state)
            return "no-legal-heuristic-plan"
        apply_ops_live(game_state, preps[chosen].ops)
        typed_attempts = []
        committed_routes = self._prepared_route_metrics(board, preps[chosen])
        for row in committed_routes:
            if len(row) < 9:
                continue
            typed_attempts.append((row[0], row[5], row[8], row[7],
                                   row[9] if len(row) >= 10 else 0.0))
        if typed_attempts:
            self.route_memory.commit_typed(board, typed_attempts)
        else:
            self.route_memory.commit(board, route_keys)
        immediate_source = getattr(
            candidates[chosen], "immediate_probe_source", None)
        if (immediate_source is not None
                and any(op[0] == "deploy" and op[1] == PI
                        and len(op) >= 5 and 1 <= int(op[4]) <= 2
                        for op in preps[chosen].ops)):
            self.route_memory.consume_immediate_probe(
                immediate_source, board.turn)
        if any(row[5] == EI and row[8] >= 4 and row[6] > 0.0
               for row in committed_routes if len(row) >= 9):
            self._last_demo_siege_turn = int(board.turn)
            self._demo_sieges_committed += 1
        self._remember_selected_removals(board, preps[chosen])
        self._record_corridor_choice(candidates[chosen], preps[chosen])
        # Every substantial committed wave raises the escalating bank threshold
        # (jpaulson-style commit-don't-dribble): the next wave must be bigger.
        if preps[chosen].n_mobiles >= 8:
            self.waves_fired += 1
        deploys = [f"{op[1]}@{op[2]},{op[3]}x{op[4]}" for op in preps[chosen].ops
                   if op[0] == "deploy"]
        return (f"{candidates[chosen].label} policy={selection} "
                f"routes={len(route_keys)} mob={preps[chosen].n_mobiles} "
                f"deploy={','.join(deploys) or '-'}")

    def _prepared_route_metrics(self, board, prep):
        """Score resolved attacks from current-board, config-derived facts.

        ``resolve_my_plan`` is the live legality authority.  In particular, it
        permits a finite mass scout seal-crack (or a demolisher siege) when our
        half has a route but the enemy has sealed its target edge.  That attack
        has no current scoring egress, yet it is an intentional, legal way to
        remove the seal.  Do not erase it merely because its first action phase
        ends in structure contact rather than a breach.
        """
        cache = getattr(self, "_route_metrics_cache", None)
        signature = getattr(prep, "sig", None)
        if cache is not None and signature is not None and signature in cache:
            return cache[signature]
        if self.route_memory is None:
            self.route_memory = TerminalRouteMemory(board.cfg)
        occupied = {(int(s.x), int(s.y)) for s in prep.structs}
        occupied.update((int(s.x), int(s.y)) for s in board.opp_structs)
        own_occupied = {(int(s.x), int(s.y)) for s in prep.structs}
        coverage = lanes.turret_coverage(board.opp_structs, board.cfg, player=2)
        supports = [struct for struct in prep.structs if int(struct.t) == EF]
        routes = []
        for op in prep.ops:
            if (op[0] != "deploy" or op[1] not in (PI, EI)
                    or len(op) < 5 or int(op[4]) <= 0):
                continue
            spawn = (int(op[2]), int(op[3]))
            full_path = lanes.scout_path(occupied, spawn)
            if not full_path:
                continue
            has_scoring_egress = attack_path_length(occupied, spawn) is not None
            if has_scoring_egress:
                path = full_path
            else:
                # The deploy is present in ``prep.ops`` only when the resolver
                # accepted the configured siege exception.  Its friendly path
                # gives the stable terminal identity; the full path below still
                # measures contact exposure against the actual wall.
                if attack_path_length(own_occupied, spawn) is None:
                    continue
                path = lanes.scout_path(own_occupied, spawn)
            key = self.route_memory.key_for_path(path)
            if key is None or any(key == route[0] for route in routes):
                continue
            damage, _reached, _length = lanes.path_damage(occupied, coverage, spawn)
            count = int(op[4])
            contact_probe = None
            support_path = full_path
            if int(op[1]) == EI:
                # Shield received after first contact cannot make that contact
                # survivable.  Find the geometry first, then admit at most the
                # two supports that actually touch the route by that frame.
                contact_probe = lanes.demolisher_range_arb(
                    spawn, full_path, board.opp_structs, board.cfg,
                    count=count, shield_per_unit=0.0)
                if contact_probe.contact_index is not None:
                    support_path = full_path[:contact_probe.contact_index + 1]
            support_rows = []
            for support in supports:
                stat = board.cfg.stat(EF, bool(support.up))
                shield_range = finite_number(getattr(stat, "shield_range", 0.0),
                                              0.0, lower=0.0)
                if shield_range <= 0.0:
                    continue
                range2 = shield_range * shield_range + 1.0e-9
                first_index = next((index for index, (x, y) in enumerate(support_path)
                                    if ((int(support.x) - x) ** 2
                                        + (int(support.y) - y) ** 2 <= range2)), None)
                if first_index is None:
                    continue
                amount = finite_number(getattr(stat, "shield_per_unit", 0.0),
                                       0.0, lower=0.0)
                amount += finite_number(getattr(stat, "shield_bonus_per_y", 0.0),
                                        0.0, lower=0.0) * int(support.y)
                if amount > 0.0:
                    support_rows.append((-amount, first_index, int(support.x),
                                         int(support.y), amount))
            support_rows.sort()
            shield = sum(row[4] for row in support_rows[:2])
            hp = finite_number(board.cfg.full_hp(int(op[1]), False), 0.0, lower=0.0)
            durability = max(1.0e-9, hp + shield)
            arb = None
            if int(op[1]) == EI:
                arb = lanes.demolisher_range_arb(
                    spawn, full_path, board.opp_structs, board.cfg, count=count,
                    shield_per_unit=shield)
            if has_scoring_egress:
                feasibility = max(0.0, 1.0 - damage / durability)
                target_value = self.route_memory.snapshot(board, key).material
                route_value = (count * feasibility
                               * (target_value + self.route_memory.material_unit)
                               / self.route_memory.material_unit)
                if feasibility <= 0.0 and int(op[1]) == EI:
                    # A dense live killbox can make immediate breach
                    # feasibility zero even though a priced demolisher cannon
                    # can still remove a reachable stationary target.  Admit
                    # only that structural-siege case; scouts remain at zero
                    # and therefore cannot become a blind dump.
                    stat = board.cfg.stat(EI, False)
                    contact_damage = max(
                        finite_number(getattr(stat, "dmg_struct", 0.0),
                                      0.0, lower=0.0),
                        finite_number(getattr(stat, "self_destruct_struct", 0.0),
                                      0.0, lower=0.0))
                    contact_range = max(
                        finite_number(getattr(stat, "attack_range", 0.0),
                                      0.0, lower=0.0),
                        finite_number(getattr(stat, "self_destruct_range", 0.0),
                                      0.0, lower=0.0))
                    contact_value = 0.0
                    contact_hps = []
                    contact_range2 = contact_range * contact_range + 1.0e-9
                    if contact_damage > 0.0 and contact_range > 0.0:
                        for struct in board.opp_structs:
                            sx, sy = int(struct.x), int(struct.y)
                            if not any((sx - px) ** 2 + (sy - py) ** 2 <= contact_range2
                                       for px, py in full_path):
                                continue
                            stat_struct = board.cfg.stat(int(struct.t), bool(struct.up))
                            contact_value += finite_number(
                                getattr(stat_struct, "cost_sp", 0.0), 0.0, lower=0.0)
                            contact_hps.append(finite_number(
                                board.cfg.full_hp(int(struct.t), bool(struct.up)),
                                0.0, lower=0.0))
                    siege_power = count * contact_damage
                    smallest_target = min(contact_hps, default=0.0)
                    if smallest_target > 0.0 and siege_power + 1.0e-9 >= smallest_target:
                        feasibility = min(1.0, siege_power / smallest_target)
                        target_value = contact_value
                        exposure_discount = 1.0 + damage / durability
                        route_value = (siege_power * feasibility
                                       * (contact_value + self.route_memory.material_unit)
                                       / self.route_memory.material_unit / exposure_discount)
            else:
                # A legal siege is assessed by its config-reported stationary
                # damage at the blocking tail, discounted by real turret
                # exposure.  This uses no replay coordinate or opponent model.
                stat = board.cfg.stat(int(op[1]), False)
                contact_damage = max(
                    finite_number(getattr(stat, "dmg_struct", 0.0), 0.0, lower=0.0),
                    finite_number(getattr(stat, "self_destruct_struct", 0.0),
                                  0.0, lower=0.0))
                contact_tail = full_path[-self.route_memory.tail_length:]
                contact_value = 0.0
                contact_hp = 0.0
                radius2 = self.route_memory.influence_radius ** 2 + 1.0e-9
                for struct in board.opp_structs:
                    sx, sy = int(struct.x), int(struct.y)
                    if not any((sx - px) ** 2 + (sy - py) ** 2 <= radius2
                               for px, py in contact_tail):
                        continue
                    stat_struct = board.cfg.stat(int(struct.t), bool(struct.up))
                    contact_value += finite_number(
                        getattr(stat_struct, "cost_sp", 0.0), 0.0, lower=0.0)
                    contact_hp += finite_number(
                        board.cfg.full_hp(int(struct.t), bool(struct.up)), 0.0, lower=0.0)
                siege_power = count * contact_damage
                feasibility = min(1.0, siege_power / max(1.0, contact_hp))
                exposure_discount = 1.0 + damage / durability
                target_value = contact_value
                route_value = (siege_power * feasibility
                               * (contact_value + self.route_memory.material_unit)
                               / self.route_memory.material_unit / exposure_discount)
            # Demolishers are admitted only for a real first-contact range
            # interaction that can clear the first blocking segment.  A scout
            # path's survivability is not evidence for a slower 5-HP EI packet.
            arb_score = 0.0
            safe_lateral_dwell = 0
            safe_lateral_material = 0.0
            if int(op[1]) == EI:
                if arb is None or not arb.productive:
                    route_value = 0.0
                    feasibility = 0.0
                else:
                    arb_score = float(arb.score)
                    route_value += arb_score * max(1.0, float(count))
                    feasibility = max(feasibility, float(arb.progress))
                    dwell = (lanes.demolisher_safe_lateral_dwell(
                        full_path, board.opp_structs, board.cfg,
                        start_index=arb.contact_index or 0,
                        attackers=arb.post_contact_survivors,
                        contact_attackers=arb.survivors)
                             if arb.post_contact_survivors > 0
                             else lanes.SafeLateralDwell(0, 0.0))
                    safe_lateral_dwell = int(dwell.steps)
                    safe_lateral_material = float(dwell.target_material)
            routes.append((key, route_value, feasibility, damage, target_value,
                           int(op[1]), arb_score, bool(has_scoring_egress),
                           int(count), float(shield), safe_lateral_dwell,
                           safe_lateral_material,
                           bool(arb.safe_contact) if arb is not None else False))
        if cache is not None and signature is not None:
            cache[signature] = routes
        return routes

    def _defense_utility(self, board, prep):
        """Lexicographic live-path coverage, then firepower; walls have no HP prize."""
        signature = tuple(sorted(
            (int(s.x), int(s.y), int(s.t), bool(s.up)) for s in prep.structs))
        cache = getattr(self, "_defense_coverage_cache", None)
        if cache is None:
            cache = self._defense_coverage_cache = {}
        coverage = cache.get(signature)
        if coverage is None:
            coverage = lanes.post_breach_coverage(
                prep.structs, board.opp_structs, board.cfg, player=1)
            cache[signature] = coverage
        firepower = 0.0
        wall_count = 0
        for struct in prep.structs:
            stat = board.cfg.stat(int(struct.t), bool(struct.up))
            if int(struct.t) == DF:
                firepower += (finite_number(getattr(stat, "dmg_mobile", 0.0),
                                            0.0, lower=0.0)
                              * finite_number(getattr(stat, "attack_range", 0.0),
                                              0.0, lower=0.0))
            elif int(struct.t) == EF:
                firepower += 0.1 * (
                    finite_number(getattr(stat, "shield_per_unit", 0.0),
                                  0.0, lower=0.0)
                    * finite_number(getattr(stat, "shield_range", 0.0),
                                    0.0, lower=0.0))
            elif int(struct.t) == FF:
                wall_count += 1
        route_fraction = (float(coverage.covered_routes) / coverage.route_count
                          if coverage.route_count else 0.0)
        return (float(coverage.worst), float(coverage.lower_quantile),
                route_fraction, firepower, -wall_count)

    def _select_route_policy(self, board, candidates, preps):
        """Use catalogue order, except for settled terminal-route evidence.

        Candidate construction remains the teammate's proven flood/opening/
        defense/offense controller.  Selection ranks only live, observable route
        facts: current breach feasibility, turret exposure, and terminal
        structure material.  It makes no rollout, threat-column, payoff-matrix,
        regret update, sampling, or castle-mode choice.
        """
        exact_scouts = []
        for index, (candidate, prep) in enumerate(zip(candidates, preps)):
            breaches = bounded_count(
                getattr(candidate, "late_scoring_breaches", 0), 4096)
            if (breaches > 0 and prep.n_mobiles > 0
                    and any(op[0] == "deploy" and op[1] == PI
                            for op in prep.ops)):
                exact_scouts.append((
                    breaches,
                    bounded_count(getattr(
                        candidate, "late_scoring_frames", 10000), 10000),
                    candidate.label, index))
        if exact_scouts:
            _breaches, _frames, _label, index = min(
                exact_scouts, key=lambda row: (-row[0], row[1], row[2]))
            routes = self._prepared_route_metrics(board, preps[index])
            return index, [route[0] for route in routes], "current-board-breach"

        attacks = []
        releases = []
        defenses = []
        for index, (candidate, prep) in enumerate(zip(candidates, preps)):
            routes = self._prepared_route_metrics(board, prep)
            keys = [route[0] for route in routes]
            requests_attack = any(op[0] == "deploy" and op[1] in (PI, EI)
                                  for op in prep.ops)
            # A route without target-edge egress cannot bypass the existing
            # corridor guard merely because its catalogue entry comes first.
            if requests_attack and not keys:
                continue
            if any(self.route_memory.is_blocked(
                    board, route[0], unit=route[5], count=route[8],
                    shield_per_unit=(route[9] if len(route) >= 10 else 0.0))
                   for route in routes):
                continue
            if keys:
                route_score = sum(route[1] for route in routes)
                feasibility = sum(route[2] for route in routes)
                exposure = sum(route[3] for route in routes)
                confirmed = any(self.route_memory.prefers(board, key) for key in keys)
                demo_arb = sum(route[6] for route in routes
                               if len(route) >= 7 and route[5] == EI)
                demo_dwell = sum(route[10] for route in routes
                                 if len(route) >= 11 and route[5] == EI)
                demo_dwell_material = sum(route[11] for route in routes
                                          if len(route) >= 12 and route[5] == EI)
                demo_routes = [route for route in routes if route[5] == EI]
                if (demo_routes
                        and not all((len(route) >= 13 and bool(route[12]))
                                    or (len(route) >= 11 and route[10] > 0)
                                    for route in demo_routes)):
                    # Equal-range contact which trades the complete packet for
                    # a rebuilt front gun is not range arbitrage.  Admit only
                    # an out-of-range first contact or a real safe lateral
                    # firing shelf.
                    continue
                if confirmed:
                    # A settled breach is evidence with the same scale as the
                    # live utility, so it persists without a magic label weight.
                    route_score += sum(route[1] for route in routes
                                       if self.route_memory.prefers(board, route[0]))
                if feasibility > 0.0:
                    immediate_source = getattr(
                        candidate, "immediate_probe_source", None)
                    immediate_probe = bool(
                        immediate_source is not None
                        and any(
                            route[5] == PI and route[8] <= 2
                            and self.route_memory.conversion_state(
                                board, route[0],
                                has_scoring_egress=route[7]) == "probe"
                            for route in routes))
                    attacks.append((immediate_probe, demo_arb > 0.0,
                                    demo_dwell, demo_dwell_material,
                                    demo_arb, route_score,
                                    feasibility, exposure,
                                    tuple((key.spawn, key.endpoint, key.path)
                                          for key in keys),
                                    candidate.label, index, keys, confirmed))
            elif (getattr(candidate, "corridor_release_tiles", None)
                  and any(op[0] == "rm" for op in prep.ops)):
                # The teammate corridor controller intentionally creates a
                # one-turn, no-mobile demolition commitment when own structures
                # block every legal launch.  It must outrank passive defense so
                # the following attack can actually use the opened corridor.
                release_tiles = tuple(sorted(
                    (int(x), int(y))
                    for x, y in candidate.corridor_release_tiles))
                releases.append((len(release_tiles), candidate.label, index, keys))
            elif not requests_attack:
                signature = tuple(sorted(
                    (int(s.x), int(s.y), int(s.t), bool(s.up))
                    for s in prep.structs))
                defenses.append((signature, candidate.label, index, keys, prep))
        if attacks:
            # A genuine first-contact demolisher range farm is the primary
            # offense.  Scouts only win this ordering after a prior clear/probe
            # has made them a conversion row.
            (_is_probe, _is_demo, _dwell, _dwell_material, _arb, _score,
             _feasible, _exposure, _identity,
             _label, index, keys, confirmed) = min(
                attacks, key=lambda item: (
                    -int(item[0]), -int(item[1]), -item[2], -item[3],
                    -item[4], -item[5], -item[6], item[7], item[8], item[9]))
            return index, keys, ("confirmed-terminal-route" if confirmed
                                 else ("immediate-ei-probe" if _is_probe
                                       else "live-terminal-utility"))
        if releases:
            _count, _label, index, keys = min(
                releases, key=lambda item: (-item[0], item[1]))
            return index, keys, "corridor-release"
        if defenses:
            signatures = {row[0] for row in defenses}
            if len(signatures) == 1:
                _signature, _label, index, keys, _prep = min(
                    defenses, key=lambda item: item[1])
            else:
                scored = [(self._defense_utility(board, row[4]),
                           row[1], row[2], row[3]) for row in defenses]
                _utility, _label, index, keys = min(
                    scored, key=lambda item: (
                        tuple(-value for value in item[0]), item[1]))
            return index, keys, "defensive-heuristic"
        return None, [], "no-legal-route"

    def _cannon_threshold(self, turn, cfg=None, escalated=True):
        cfg = cfg if cfg is not None else self.simcfg
        income = finite_number(cfg.mp_income(turn), 0.0, lower=0.0)
        o = self.params.offense
        multiplier = finite_number(o.get("cannon_base_income_mult", 2.4), 2.4, lower=0.0)
        if escalated:
            # Commit-don't-dribble escalation: each fired wave raises the next bar.
            # Callers pass escalated=False against an open (unsealed) opponent where
            # the proven mid-size corridor-siege timing must not be delayed; against
            # a sealed fortress only escalating commits ever score (phi fell to a
            # 21 -> 26 -> 43 scout sequence, all previous small waves bounced).
            multiplier += self.waves_fired * finite_number(
                o.get("cannon_escalation_income_mult", 0.0), 0.0, lower=0.0)
        multiplier = min(multiplier, finite_number(o.get("cannon_max_income_mult", multiplier),
                                                    multiplier, lower=0.0))
        try:
            return min(income * multiplier, cfg.cfg.mp_cap)
        except Exception:
            return income * multiplier

    def _enemy_edge_sealed(self, board):
        """True when no open friendly edge tile has a scoring path (full enemy seal)."""
        occupied = set(board.occupied)
        for spawn in sorted(MY_EDGE):
            if spawn in occupied:
                continue
            if attack_path_length(occupied, spawn) is not None:
                return False
        return True

    # ---- v91 castle relayout (dense turret-wall archetype) ----------------
    # Detector calibration (measured from gate replays, 2026-07-17):
    #   dwei_mew1   : turrets cross 41 by t11, reach 51; walls stay at 2.
    #   dwei_phi_2  : turrets CAP at 39 for the whole game; walls stay at 2.
    #   mirror v85  : max 22 turrets, 28+ walls.   lostkids_2l: 10 turrets, 42 walls.
    #   jpaulson_edge5: 11 turrets, 26 walls.  practice_turret_wall: 22 turrets, 24 walls.
    #   online archetype A (mew-family): 50-59 turrets, near-zero walls.
    #   online archetype B (fortress economy): 46-75 turrets, few walls.
    # So >=41 turrets separates the dense-wall family from every wave-capable
    # gate opponent (phi's ceiling is 39 — the misfire that lost phi 0-2 in a
    # previous SP-diversion experiment is structurally excluded), and the
    # walls<=12 guard keeps any wall-heavy builder (our own mirror family) out.
    CASTLE_MIN_TURRETS = 41
    CASTLE_MAX_WALLS = 12


    def _shield_tour_row(self, candidates, board):
        """Offer the banked wave from the launch tile that collects the most shield.

        Economy fact (user-measured online): we spent 45% of SP on supports
        vs the wall-family's 11%, yet their 5-support waves carried 2-6x our
        shield — grants accrue per path tile in range, their scouts tour
        their own half, ours cross within a few tiles of launch.  This row
        re-launches the full bank from the spawn whose static path passes
        the most of OUR OWN supports before crossing; the exact sim prices
        the realized shield like any other row.
        """
        if not candidates:
            return
        scout_cost = finite_number(board.cfg.stat(PI, False).cost_mp, 0.0,
                                   lower=0.0)
        if scout_cost <= 0.0:
            return
        affordable = min(mobile_cap(self.params),
                         int(finite_number(board.my_mp, 0.0, lower=0.0)
                             // scout_cost))
        if affordable < 20:
            return
        supports = [s for s in board.my_structs if s.t == EF]
        if len(supports) < 3:
            return
        walls = {(s.x, s.y) for s in board.my_structs}
        walls.update((s.x, s.y) for s in board.opp_structs)
        best = None
        best_key = None
        for spawn in lanes.my_spawn_tiles():
            if (int(spawn[0]), int(spawn[1])) in walls:
                continue
            try:
                path = lanes.scout_path(walls, spawn)
            except Exception:
                continue
            if not path:
                continue
            own_half = [(int(x), int(y)) for x, y in path if int(y) <= 13]
            collected = 0.0
            for s in supports:
                stat = board.cfg.stat(EF, s.up)
                r2 = (finite_number(stat.shield_range, 3.5, lower=0.5) ** 2
                      + 1.0e-9)
                if any((s.x - px) ** 2 + (s.y - py) ** 2 <= r2
                       for px, py in own_half):
                    collected += (finite_number(stat.shield_per_unit, 0.0,
                                                lower=0.0)
                                  + finite_number(stat.shield_bonus_per_y,
                                                  0.0, lower=0.0) * s.y)
            key = (-collected, len(path), int(spawn[0]), int(spawn[1]))
            if best_key is None or key < best_key:
                best_key = key
                best = (int(spawn[0]), int(spawn[1]))
        if best is None or -best_key[0] <= 0.0:
            return
        base = next((c for c in candidates if c.label == "fortress+hold"),
                    candidates[0])
        wave = [("deploy", PI, best[0], best[1], affordable)]
        candidates.insert(1, Candidate(list(base.defense_ops), wave,
                                       "shield_tour"))

    def _post_wave_support_window(self, board):
        """True in the 1-2 turns after an enemy scout wave (the safe SP slot).

        Right after a mew-class crunch fires, the corner is guaranteed quiet for
        ~5-6 turns, so a prophylactic rebuild can be deferred one turn to fund
        support upgrades.  Only used while castle mode is latched."""
        latest = -10
        for t, row in self._opp_mobile_spawns.items():
            if int(t) >= int(board.turn):
                continue
            n_scout = bounded_count(row.get(PI, 0), 4096)
            n_other = (bounded_count(row.get(EI, 0), 4096)
                       + bounded_count(row.get(SI, 0), 4096))
            if n_scout >= 8 and n_scout >= 2 * max(1, n_other):
                latest = max(latest, int(t))
        return int(board.turn) - latest in (1, 2)

    def _strike_window_wave_row(self, candidates, board):
        """Point 4 (handoff §0.4): a disciplined big shielded wave fired into the
        post-wave strike window vs latched (castle) wall opponents.

        The win vs a mew-class bot is out-PENETRATION, not out-defence (§5g):
        26+ scouts carrying 600+ shield scored 7-8 breaches in real games (§5h),
        and the best moment is the turn right AFTER its wave — its bank is spent
        and its struck corner has 3 fresh UNUPGRADED turrets (§5).  So this admits
        an all-in wave from the max-shield launch tile, but ONLY when the full
        bank (>=26 scouts) AND the shield floor (>=600 total, estimated from the
        supports in range of that launch path) are met AND we are in that window.
        Ordinary row, priced by the exact matrix; never forced.  (The launch-tile
        shield scan mirrors _shield_tour_row deliberately — kept separate so this
        discipline row cannot perturb that gated-green row.)"""
        if not (self._castle_mode and int(board.turn) >= 20 and candidates):
            return
        scout_cost = finite_number(board.cfg.stat(PI, False).cost_mp, 0.0,
                                   lower=0.0)
        if scout_cost <= 0.0:
            return
        affordable = min(mobile_cap(self.params),
                         int(finite_number(board.my_mp, 0.0, lower=0.0)
                             // scout_cost))
        if affordable < 26:
            return
        # Strike window: the turn (or one after) an enemy scout wave fired.
        waves = []
        for t, row in self._opp_mobile_spawns.items():
            if int(t) >= int(board.turn):
                continue
            n_scout = bounded_count(row.get(PI, 0), 4096)
            n_other = (bounded_count(row.get(EI, 0), 4096)
                       + bounded_count(row.get(SI, 0), 4096))
            if n_scout >= 8 and n_scout >= 2 * max(1, n_other):
                waves.append(int(t))
        if not waves or int(board.turn) - max(waves) not in (1, 2):
            return
        supports = [s for s in board.my_structs if s.t == EF]
        if len(supports) < 3:
            return
        walls = {(s.x, s.y) for s in board.my_structs}
        walls.update((s.x, s.y) for s in board.opp_structs)
        best = None
        best_key = None
        for spawn in lanes.my_spawn_tiles():
            if (int(spawn[0]), int(spawn[1])) in walls:
                continue
            try:
                path = lanes.scout_path(walls, spawn)
            except Exception:
                continue
            if not path:
                continue
            own_half = [(int(x), int(y)) for x, y in path if int(y) <= 13]
            collected = 0.0
            for s in supports:
                stat = board.cfg.stat(EF, s.up)
                r2 = (finite_number(stat.shield_range, 3.5, lower=0.5) ** 2
                      + 1.0e-9)
                if any((s.x - px) ** 2 + (s.y - py) ** 2 <= r2
                       for px, py in own_half):
                    collected += (finite_number(stat.shield_per_unit, 0.0,
                                                lower=0.0)
                                  + finite_number(stat.shield_bonus_per_y,
                                                  0.0, lower=0.0) * s.y)
            key = (-collected, len(path), int(spawn[0]), int(spawn[1]))
            if best_key is None or key < best_key:
                best_key = key
                best = (int(spawn[0]), int(spawn[1]), collected)
        if best is None:
            return
        total_shield = best[2] * affordable
        n_sup = sum(1 for s in board.my_structs if s.t == EF)
        n_up = sum(1 for s in board.my_structs if s.t == EF and s.up)
        gamelib.debug_write(
            f"[route] strike_diag t={int(board.turn)} scouts={affordable} "
            f"sup={n_sup}(up{n_up}) per_scout={best[2]:.1f} total~{total_shield:.0f} "
            f"sp={finite_number(board.my_sp,0.0):.0f}")
        if total_shield < 600.0:
            return
        base = next((c for c in candidates if c.label == "fortress+hold"),
                    candidates[0])
        wave = [("deploy", PI, best[0], best[1], affordable)]
        candidates.insert(1, Candidate(list(base.defense_ops), wave,
                                       "strike_window_wave"))
        gamelib.debug_write(
            f"[route] strike_window t={int(board.turn)} scouts={affordable} "
            f"shield~{total_shield:.0f} from ({best[0]},{best[1]})")

    def _update_castle_mode(self, board):
        """Latch the castle layout on a dense turret-wall archetype. Never unlatch."""
        if self._castle_mode:
            set_fortress_mode("castle")  # defensive: module state follows the latch
            return
        turrets = sum(1 for s in board.opp_structs if s.t == DF)
        walls = sum(1 for s in board.opp_structs if s.t == FF)
        if turrets >= self.CASTLE_MIN_TURRETS and walls <= self.CASTLE_MAX_WALLS:
            self._castle_mode = True
            set_fortress_mode("castle")
            gamelib.debug_write(
                f"[cfr2] castle mode latched t={int(board.turn)} "
                f"(enemy turrets={turrets} walls={walls})")

    def _castle_support_ramp(self, board, enemy_pred, cap=14):
        """Corridor-aware support farm: convert the SP the castle saves into shield mass.

        Tiles come from lanes.support_corridor_tiles beside the CURRENT best launch
        path (never raw diagonal appends — those sealed our own launch corridor,
        handoff §5h).  Appended LAST to every row so fortress and reinforcement
        spend first; built supports accumulate turn over turn toward the 600+
        shield floor that makes 26+ scout waves penetrate dense walls.

        ``cap`` bounds the total support count (new + existing).  Castle mode
        uses the full 14; the unlatched big-sink passes a smaller cap so the
        cluster never grows past what a single launch path can actually
        collect (handoff §5k support-blob bug)."""
        my_supports = sum(1 for s in board.my_structs if s.t == EF)
        if my_supports >= cap:
            return []
        try:
            walls = {(int(s.x), int(s.y)) for s in board.my_structs}
            walls |= fortress_tiles()
            src = enemy_pred if enemy_pred is not None else board.opp_structs
            for s in src:
                walls.add((int(s.x), int(s.y)))
            main, _alt = _best_offense_lane(board, enemy_pred)
            spawn = (int(main[0]), int(main[1]))
            if spawn in walls:
                return []
            path = lanes.scout_path(walls, spawn)
            if not path:
                return []
            srng = finite_number(self.simcfg.stat(EF, False).shield_range, 3.5,
                                 lower=1.0)
            corr = lanes.support_corridor_tiles(walls, path, cap - my_supports, srng)
        except Exception:
            return []
        ops = []
        for (x, y) in corr:
            ops.append(("build", EF, int(x), int(y)))
            ops.append(("upg", None, int(x), int(y)))
        # existing base supports still get their upgrade (shield 2 -> 4 + y-bonus)
        # (upgrade-first reordering was tried: died t30 vs v91b's t70 — same
        # family as v91d, any queue-jump during corner-critical turns is fatal)
        for s in board.my_structs:
            if s.t == EF and not s.up:
                ops.append(("upg", None, int(s.x), int(s.y)))
        return ops

    def _blob_guarded_overflow(self, board, overflow):
        """Strip only the harmful placements from the SP sink (user a/b/c framing).

        The fixed sp_overflow_plan diagonal is zoo-tuned — phi builds and WINS on
        it, and replacing it wholesale with corridor-aware tiles loses phi 0-2 t80
        (it closes phi ~10 turns slower, the game drags, phi grows past 41 turrets
        and castle latches).  But ONLINE the same diagonal built a soft off-lane
        cluster that (c) reroutes the enemy's least-damage lane into a weaker area,
        where the cluster is then farmed (user's screenshot).  So keep the tuned
        tiles but drop exactly that harm: only a support whose placement hands the
        enemy a lane that NEWLY REACHES our edge (a breach corner that did not
        exist before) is removed.  Where the harm exists (online) it is trimmed;
        where it does not (the zoo — the diagonal sits off the corner-crunch
        descent lane and the enemy already reaches) nothing is dropped and the
        line stays byte-identical.

        (a) uselessness and (b) sealing our OWN launch corridor are deliberately
        NOT handled here: (b) is already enforced precisely, per-row, by the
        _protect_attack_corridors pass that runs after this append (a cruder
        best-lane strip here dropped 2 genuinely-useful supports in phi at t53 and
        turned the win into a loss), and (a) uselessness is not a loss-causing harm
        — the tuned diagonal shields phi's waves and is worth keeping.  Runs only
        when big_sink_due fires."""
        support_tiles = {(int(op[2]), int(op[3])) for op in overflow
                         if op[0] == "build" and op[1] == EF}
        if not support_tiles:
            return overflow
        drop = set()
        try:
            base_walls = {(int(s.x), int(s.y)) for s in board.my_structs}
            base_walls |= fortress_tiles()
            for s in board.opp_structs:
                base_walls.add((int(s.x), int(s.y)))
            # (c) enemy reroute — only an UNAMBIGUOUS harm counts: the cluster
            # opens a lane that newly REACHES our edge (a breach corner that did
            # not exist before).  A mere damage dip is NOT dropped: adding walls
            # reroutes the enemy around them, which can incidentally dodge a
            # turret and lower path-damage, but those supports' shield value
            # outweighs the minor dodge.  reached-flip fires only when the cluster
            # genuinely hands the enemy a new breach — the online blob's failure.
            cov = lanes.turret_coverage(board.my_structs, board.cfg, player=1)
            spawns = lanes.enemy_spawn_tiles()
            base_lane = lanes.least_damage_lane(base_walls, cov, spawns)
            with_walls = base_walls | support_tiles
            new_lane = lanes.least_damage_lane(with_walls, cov, spawns)
            # Reroute harm = the cluster opens a lane that newly REACHES our edge
            # (adding walls rarely does this, but corner interactions can), OR
            # rerouted the enemy's best lane to take MEANINGFULLY less turret
            # damage (>=3 dmg, ~one turret shot) by dodging around the cluster —
            # the "reroutes into a weaker area" case.  A sub-3 micro-dip is left
            # alone so a genuinely useful support is never dropped for it.
            reroute = (base_lane is not None and new_lane is not None
                       and ((new_lane[2] and not base_lane[2])
                            or (new_lane[2]
                                and new_lane[1] < base_lane[1] - 3.0)))
            if reroute:
                nspawn = (int(new_lane[0][0]), int(new_lane[0][1]))
                if nspawn not in with_walls:
                    npath = lanes.scout_path(with_walls, nspawn) or []
                    nset = {(int(x), int(y)) for x, y in npath}
                    for t in support_tiles:
                        if any(abs(t[0] - px) + abs(t[1] - py) <= 1
                               for px, py in nset):
                            drop.add(t)
        except Exception:
            return overflow
        if not drop:
            return overflow
        gamelib.debug_write(
            f"[route] blob guard t={int(board.turn)} dropped={len(drop)} "
            f"of {len(support_tiles)} supports")
        return [op for op in overflow if (int(op[2]), int(op[3])) not in drop]

    def _candidates(self, board, enemy_structs):
        cap = _bounded_int(self.policy_config.get("n_candidates", 20), 20, 4, 24)
        old_cap = self.params.enumeration.get("max_candidates", cap)
        old_bank_suppress = self.params.offense.get("bank_suppress_pokes", True)
        self.params.enumeration["max_candidates"] = max(1, cap - 1)
        refinement = bool(getattr(self, "refinement_enabled", False))
        profile = self._observed_mobile_history(board)
        demo_dominant = self._demo_dominant_history(profile)
        # The imported Edge5 specialist is intentionally not dispatched here.
        # Its defense queues twenty-nine walls and nine supports before the
        # normal four-wall/two-support cap or launch-corridor guard can run, and
        # its all-in scout row bypasses the proved-route probe gate.  Keeping
        # the detector for replay forensics is harmless; letting it replace the
        # turret rail is not a legal policy in this branch.
        # Keep the specialist portfolio disjoint.  Two replay-supported regimes admit the
        # demolisher cannon: an open, support-heavy turret field, or genuinely *banked* sparse
        # demolisher waves.  Per-turn demolisher dribbles stay on the verified baseline policy.
        turrets = sum(1 for s in board.opp_structs if s.t == DF)
        supports = sum(1 for s in board.opp_structs if s.t == EF)
        walls = sum(1 for s in board.opp_structs if s.t == FF)
        open_support_fortress = supports >= 4 and turrets >= 4 and walls <= 4
        banked_demo_cannons = demo_dominant and self._banked_demo_cannon_history(board)
        dense_demo = (refinement and self._dense_demo_mode(board, demo_dominant)
                      and (open_support_fortress or banked_demo_cannons))
        cannon_threshold = self._cannon_threshold(
            board.turn, escalated=self._enemy_edge_sealed(board))
        if dense_demo:
            income = finite_number(self.simcfg.mp_income(board.turn), 0.0, lower=0.0)
            # Latch the savings target when the formation is first recognized.  Recomputing a
            # high multiple from the ever-growing MP income creates a moving goalpost: decay can
            # leave the bank one or two MP short forever.  The normal threshold may still grow,
            # but only at its much lower general-purpose rate.
            if self._dense_demo_threshold is None:
                multiplier = 3.2 if demo_dominant else 3.0
                self._dense_demo_threshold = max(cannon_threshold, income * multiplier)
            cannon_threshold = max(cannon_threshold, self._dense_demo_threshold)
        # Between detected Edge5 waves, preserving our own large scout bank is inferior to the
        # hard5-style demolisher counterpoke that establishes an HP lead.  This is intentionally
        # scoped to the armed archetype; the baseline CFR policy retains its verified banking
        # discipline against the wider field.
        if (self._anti_jpaulson_active()
                and self.params.jpaulson.get("allow_counterpokes", True)
                and not (refinement and demo_dominant)):
            self.params.offense["bank_suppress_pokes"] = False
        try:
            raw = enumerate_candidates(board, self.params, self.scored_on,
                                       self.simcfg.stat(1, False).shield_per_unit > 0
                                       or self.simcfg.stat(1, True).shield_per_unit > 0,
                                       enemy_structs, cannon_threshold)
        finally:
            self.params.enumeration["max_candidates"] = old_cap
            self.params.offense["bank_suppress_pokes"] = old_bank_suppress
        candidates = [Candidate(list(c.defense_ops), list(c.offense_ops), c.label)
                      for c in raw[:max(1, cap - 1)]]
        # This branch is deliberately not a matrix game.  The two elite replays
        # establish one coherent defensive posture, so "empty", "anchor", and
        # the legacy no-upgrade row may not silently substitute a different
        # opening.  Every tactical row inherits the exact rail first; a row may
        # only append a genuinely additional reaction.  This is what makes the
        # endpoint upgrades, aligned support, and two-cell door the runtime
        # strategy rather than an optional catalogue entry.
        rail = list(fortress_plan())
        rail_set = set(rail)
        for candidate in candidates:
            extras = [op for op in candidate.defense_ops if op not in rail_set]
            candidate.defense_ops = rail + extras
        # A route shelf still requires an actual breach, but settled structure
        # damage is itself evidence and may reinforce before HP is lost.
        structural_shelf = self._demo_route_shelf_ops(board)
        attrition = (list(structural_shelf)
                     + [op for op in self._attrition_reinforcement_ops(board)
                        if op not in structural_shelf])
        if attrition:
            for candidate in candidates:
                tail = [op for op in candidate.defense_ops
                        if op not in attrition]
                candidate.defense_ops = list(attrition) + tail
                candidate.label += ("+structural_demo_shelf"
                                    if structural_shelf
                                    else "+attrition_reinforcement")
        # The elite replay expands a second cannon row, but a fixed fill order
        # can leave a visibly damaged front gun unsupported for several turns.
        # Hand-play reproduced that failure: an x=11 turret sat at 21/75 HP
        # while unrelated edge depth was built.  Reorder (do not enlarge) the
        # existing rail queue so at most two low-health front cells receive a
        # base-range gun directly behind them before generic depth expansion.
        # The front row must already be complete, so this cannot steal SP from
        # the exact 40-SP opening or turn a partially built rail into holes.
        damage_cover = self._front_damage_cover_ops(board)
        if damage_cover:
            for candidate in candidates:
                tail = [op for op in candidate.defense_ops
                        if op not in damage_cover]
                # Repeated-loss repairs stay ahead of ordinary low-HP cover.
                prefix = list(attrition)
                prefix.extend(op for op in damage_cover if op not in prefix)
                tail = [op for op in tail if op not in prefix]
                candidate.defense_ops = prefix + tail
                candidate.label += "+front_damage_cover"
        if dense_demo and int(board.turn) > 2:
            # Generic one-ply interceptor rows are systematically overvalued because surviving
            # mobiles have no MP opportunity cost in the inherited score.  Interceptors remain
            # available through the observed-wave screen and the guarded legacy cannon response;
            # remove only the unconditional every-turn patrol rows.
            no_patrol = [c for c in candidates
                         if not any(op[0] == "deploy" and op[1] == SI
                                    for op in c.offense_ops)]
            if no_patrol:
                candidates = no_patrol
        if (dense_demo and not self._scout_defense_stable(board)
                and self._adaptive_scout_reserve_due(board, profile)):
            # Once a previously observed scout wave is rebuilding, do not spend the bank on a
            # low-value counterpoke.  The actual interceptor screen is still delayed until the
            # cadence/frontier trigger below; this is reservation, not premature deployment.
            passive = [c for c in candidates if not c.offense_ops]
            if passive:
                candidates = passive
        if dense_demo and demo_dominant:
            # Against a demonstrated dense fortress, the generic scout/demo dribbles are exactly
            # the dominated actions this refinement is meant to remove.  Preserve all passive
            # defense choices while banking, then admit only the full, lane-refined cannon rows
            # below.  An adaptive scout screen may still be prefixed later when independently due.
            passive = [c for c in candidates if not c.offense_ops]
            if passive:
                candidates = passive
        if self._damaging_scout_cadence_reserve_due(board, profile):
            # After a recurring scout wave has demonstrably breached, preserve enough MP for the
            # next learned recurrence instead of trusting one-ply offensive value between waves.
            passive = [c for c in candidates if not c.offense_ops]
            if passive:
                candidates = passive
        # Behavioral evidence expands the scored policy instead of replacing it.
        # Large-scout frontier defense is useful across stationary formations.
        screen = self._adaptive_scout_screen_candidate(board, profile)

        if dense_demo:
            # Candidate refinement happens before plan resolution and simulation.  These rows are
            # therefore judged by the same exact matrix as every ordinary macro rather than being
            # applied as an unscored post-selection override.
            if dense_demo and board.my_mp + 1.0e-9 >= cannon_threshold:
                # A single best-looking lane is still a coarse macro.  Refine it into nearby
                # all-main, all-alternate, and split cannons and let the exact matrix distinguish
                # them on the realized board.
                demos = self._dense_demo_candidates(board, enemy_structs)
                candidates[0:0] = demos
        if screen is not None:
            for candidate in candidates:
                candidate.offense_ops = (list(screen.offense_ops)
                                         + list(candidate.offense_ops))
                candidate.label += "+cadence_screen"
            candidates.insert(0, screen)
        demo_screen = self._adaptive_demo_screen_candidate(board)
        if demo_screen is not None:
            for candidate in candidates:
                candidate.offense_ops = (list(demo_screen.offense_ops)
                                         + list(candidate.offense_ops))
                candidate.label += "+continuous_demo_screen"
            candidates.insert(0, demo_screen)

        # The interceptor counter remains an ordinary row rather than an irreversible
        # hard5-style takeover.  It is introduced only after the observable dense-upgrade
        # signature that makes this expensive, specialized macro relevant; otherwise the
        # one-ply evaluator values unused interceptors too highly (resource_weight is tuned
        # to zero in the inherited value function).
        if self._jpaulson_cannon_imminent(board):
            anti = self._anti_jpaulson_candidate(board)
            seen = {(tuple(c.defense_ops), tuple(c.offense_ops)) for c in candidates}
            if (tuple(anti.defense_ops), tuple(anti.offense_ops)) not in seen:
                # Retain the specialist if a future threat set expands beyond the rollout cap.
                candidates.insert(0, anti)
        # A confirmed flood only changes the current, imminent-wave turn.  A
        # latched inter-wave turn is the normal CFR candidate set.
        if self._flood_screen_due:
            self._apply_flood_counter(candidates, board)
        # Turret upgrades are admitted only by the breach-local reinforcement
        # rule below.  The old blanket filter suppressed *all* upgrades merely
        # because base guns one-shot demolishers; that also threw away the
        # 16-damage scout kill breakpoint on routes where 3.5 range still covers.
        reinforcement = self._breach_reinforcement_ops(board)
        if (reinforcement and self._castle_mode
                and sum(1 for s in board.my_structs if s.t == EF and s.up) < 5
                and self._post_wave_support_window(board)):
            # Post-wave SP window (V91 §6.1a + user standoff-economy directive):
            # in the 1-2 turns right AFTER mew's wave the struck corner is
            # guaranteed safe for ~5-6 turns, so the prophylactic corner REBUILD
            # (new turret positions + upgrades) can wait ONE turn while the freed
            # 6-9 SP flows to the shield-support UPGRADES the fortress plan wants
            # next.  Diagnostic: vs mew we sit at 4 supports UPGRADED 0 (~230
            # shield vs the 600 floor) because this prefixed churn eats the SP
            # first every turn; 4 UPGRADED supports ≈ 570.  REPAIRS ("rm" of
            # damaged pieces) are KEPT so the corner still recovers from the wave
            # it just took — this differs from the falsified v91c diet (which cut
            # the load-bearing turrets outright) and v91d (which diverted BEFORE
            # waves); here we defer only rebuilds, only in the safe post-wave slot.
            reinforcement = [op for op in reinforcement if op[0] == "rm"]
        if reinforcement:
            for candidate in candidates:
                candidate.defense_ops = list(reinforcement) + list(candidate.defense_ops)
        # v91 NOTE — falsified SP-reallocation levers, do NOT retry (each lost
        # earlier than v91b's t70 line vs dwei_mew1):
        #   v91a: sacrificial 1sp corners + mid-map keep       -> dead t24 (-4/30)
        #   v91c: reinforcement diet (drop unplanned clusters) -> dead t30 (-1/30)
        #   v91d: quiet-turn support promotion (breach age>=3) -> dead t24 (0/30)
        # The ~5sp/turn income vs a 6-turn crunch cadence has ZERO slack: every
        # reallocation away from the corner castle re-opens the mid-game waves.
        if self._reserved_screen_edges:
            for candidate in candidates:
                candidate.defense_ops = self._reserve_mobile_screen_tiles(
                    candidate.defense_ops, board)
        # Never keep a demonstrated leak deliberately weak.  The inherited
        # crunch-bait controller suppressed work at the repeatedly breached
        # corner; the live opponent simply kept attacking it and grew from
        # three to twelve breaches.  Recurrent damage now receives ordinary
        # structural reinforcement below, with no opponent-choice prediction.
        self._crunch_bait_side = "off"
        if self._castle_mode:
            # All structural surplus becomes shield mass, via corridor-aware
            # tiles only (raw sp_overflow diagonals can seal the launch pocket).
            castle_ramp = self._castle_support_ramp(board, enemy_structs)
            if castle_ramp:
                for candidate in candidates:
                    candidate.defense_ops = (list(candidate.defense_ops)
                                             + list(castle_ramp))
        if not self._castle_mode:
            # Preserve v6's proven base-range depth and operation ordering.
            # Global repair/support reordering was explicitly falsified by the
            # captured full-match action streams.
            overflow = self._blob_guarded_overflow(board, sp_overflow_plan())
            overflow = self._reserve_mature_demo_support_sp(board, overflow)
            for candidate in candidates:
                candidate.defense_ops = list(candidate.defense_ops) + overflow
            self._reserve_mature_demo_support_budget(candidates, board)
        if (int(board.turn) == self._alpha_tell_turn
                and not self._flood_screen_due):
            # Before corridor protection so any patch that would seal a chosen
            # attack route is stripped per-row by the existing logic.
            self._apply_alpha_tell_defense(candidates, board)
            self._alpha_tell_dampen_rows(candidates, board)
        # INTERCEPTORS are useless (user-directed, all opponents): speed 0.25-0.5
        # << a scout wave's 1.0 so they never engage the crunch, and they move off
        # the breach — every MP on them is MP not banked for a scout strike.  Strip
        # every interceptor deploy so that MP banks for offense.  Demolishers are
        # KEPT (gauntlet scout-wave flattening + chipping non-insta-repair walls).
        for candidate in candidates:
            if any(op[0] == "deploy" and op[1] == SI
                   for op in candidate.offense_ops):
                candidate.offense_ops = [
                    op for op in candidate.offense_ops
                    if not (op[0] == "deploy" and op[1] == SI)]
        # Apply the Flint cadence to every demolisher source, not only the
        # injected range-arbitrage row.  Otherwise a legacy demo_lane row can
        # dribble the same MP inside the three-turn bank window and silently
        # defeat the intended all-affordable siege.
        demo_elapsed = int(board.turn) - int(getattr(
            self, "_last_demo_siege_turn", -10000))
        if (demo_elapsed < 3
                and finite_number(board.my_mp, 0.0, lower=0.0) < 14.0):
            for candidate in candidates:
                before = len(candidate.offense_ops)
                candidate.offense_ops = [
                    op for op in candidate.offense_ops
                    if not (op[0] == "deploy" and op[1] == EI)
                ]
                if len(candidate.offense_ops) != before:
                    candidate.label += "+demo_bank"
        if self._castle_mode:
            self._shield_tour_row(candidates, board)
            self._strike_window_wave_row(candidates, board)
        self._inject_supported_demo_siege(candidates, board)
        self._cap_stationary_plan(candidates, board)
        self._protect_attack_corridors(candidates, board)
        # Corridor repair may move an EI packet to Flint's edge shelf
        # (including [24,10]); shield the final route, not its stale catalogue
        # spawn.  support_corridor_tiles never places on the live path.
        self._stage_demo_supports(candidates, board)
        self._cap_stationary_plan(candidates, board)
        self._apply_scout_probe_gate(candidates, board)
        self._inject_immediate_route_probe(candidates, board)
        self._inject_current_board_scout(candidates, board)
        return candidates[:cap]

    def _update_demo_outcomes(self, board):
        """Retire a demonstrably suicidal EI plan after its first full failure.

        The live loss launched fourteen full packets into a rebuilt front.  All
        130 EIs died and none breached.  Existing telemetry already records
        spawns, deaths, self-destructs, and breaches, so consume that evidence
        directly rather than inferring success from a static route score.
        """
        latest = int(getattr(self, "_demo_failure_last_checked", -1))
        for turn in sorted(getattr(self, "_our_mobile_spawns", {})):
            if int(turn) <= latest or int(turn) >= int(board.turn):
                continue
            spawned = bounded_count(
                self._our_mobile_spawns[turn].get(EI, 0), 4096)
            if spawned < 4:
                latest = max(latest, int(turn))
                continue
            breached = bounded_count(
                self._our_breach_by_turn.get(turn, {}).get(EI, 0), 4096)
            died = bounded_count(
                self._our_mobile_deaths.get(turn, {}).get(EI, 0), 4096)
            self_destructed = bounded_count(
                self._our_self_destructs.get(turn, {}).get(EI, 0), 4096)
            if breached <= 0 and died + self_destructed >= spawned:
                self._demo_failure_streak = min(
                    16, int(getattr(self, "_demo_failure_streak", 0)) + 1)
            else:
                self._demo_failure_streak = 0
            latest = max(latest, int(turn))
        self._demo_failure_last_checked = latest

    def _inject_current_board_scout(self, candidates, board):
        """Release scouts only when they breach the exact current board.

        This is intentionally not an opponent forecast.  No future wave,
        cadence, removal, or rebuild is invented.  The complete affordable PI
        packet must score in the bundled action simulator against the board and
        legal defense actions visible now.
        """
        # This used to be gated on a failed EI wave or turn 60.  That made the
        # entire offense unreachable when strict range-arbitrage correctly
        # rejected every EI route: the live bot spoiled 296.4 MP, deployed no
        # mobile unit, and died on turn 47.  Exact current-board proof is the
        # gate.  It is valid from the first post-opening turn; no failed packet
        # or late-game clock is required before looking for a real breach.
        if not candidates or int(board.turn) < 1:
            return None
        cost = finite_number(
            getattr(board.cfg.stat(PI, False), "cost_mp", 0.0),
            0.0, lower=0.0)
        if cost <= 0.0:
            return None
        affordable = min(mobile_cap(self.params), int(
            finite_number(board.my_mp, 0.0, lower=0.0) // cost))
        if affordable < 4:
            return None
        defenses = []
        seen = set()
        for candidate in candidates:
            defense = list(candidate.defense_ops)
            signature = tuple(defense)
            if signature in seen:
                continue
            seen.add(signature)
            defenses.append(defense)
        best = None
        for defense_index, defense in enumerate(defenses):
            for x, y in sorted(MY_EDGE):
                prep = resolve_my_plan(
                    board, defense,
                    [("deploy", PI, int(x), int(y), affordable)],
                    max_mobiles=mobile_cap(self.params))
                if prep.n_mobiles != affordable:
                    continue
                routes = [route for route in self._prepared_route_metrics(
                    board, prep) if route[5] == PI]
                if (not routes or any(self.route_memory.is_blocked(
                        board, route[0], unit=PI, count=route[8],
                        shield_per_unit=route[9]) for route in routes)):
                    continue
                state = build_state(
                    board.turn, prep, board.my_hp, board.opp_hp,
                    board.opp_structs, [], board.opp_sp, board.opp_mp)
                _post, summary, _meta = simulate_action_phase_rs(
                    state, board.cfg, max_frames=400, safe=True)
                breaches = bounded_count(summary.get("p1_breaches", 0), 4096)
                frames = bounded_count(summary.get("frames", 10000), 10000)
                key = (-breaches, frames, defense_index, int(x), int(y))
                if best is None or key < best[0]:
                    best = (key, defense, (int(x), int(y)), breaches, frames)
        self._current_board_scout_debug = {
            "turn": int(board.turn), "affordable": affordable,
            "best_breaches": 0 if best is None else int(best[3]),
        }
        if best is None or best[3] <= 0:
            return None
        _key, defense, spawn, breaches, frames = best
        row = Candidate(
            list(defense),
            [("deploy", PI, spawn[0], spawn[1], affordable)],
            "current_board_scout_breach")
        row.late_scoring_breaches = int(breaches)
        row.late_scoring_frames = int(frames)
        self._current_board_scout_debug.update({
            "best_breaches": int(breaches), "spawn": list(spawn)})
        candidates.insert(0, row)
        return row

    def _inject_supported_demo_siege(self, candidates, board):
        """Offer the all-affordable productive EI packet on Flint cadence."""
        if not candidates:
            return
        cost = finite_number(
            board.cfg.stat(EI, False).cost_mp, 0.0, lower=0.0)
        if cost <= 0.0:
            return
        affordable = min(mobile_cap(self.params), int(
            finite_number(board.my_mp, 0.0, lower=0.0) // cost))
        if affordable < 4:
            return
        elapsed = int(board.turn) - int(getattr(
            self, "_last_demo_siege_turn", -10000))
        if elapsed < 3 and finite_number(
                board.my_mp, 0.0, lower=0.0) < 14.0:
            return
        siege = supported_demolisher_siege(board, affordable, max_supports=2)
        if siege is None:
            return

        source = next((candidate for candidate in candidates
                       if not candidate.offense_ops), candidates[0])
        live_path = set(siege.path)
        defense = [
            op for op in source.defense_ops
            if not (op[0] == "build" and len(op) >= 4
                    and (int(op[2]), int(op[3])) in live_path)
        ]
        spawn = siege.spawn
        row = Candidate(
            defense,
            [("deploy", EI, int(spawn[0]), int(spawn[1]), affordable)],
            "supported_range_arb_siege",
        )
        candidates.insert(0, row)

    @staticmethod
    def _enemy_breach_total_for(memory):
        return sum(
            bounded_count(count, 4096)
            for by_type in memory.values()
            for count in by_type.values())

    def _enemy_breach_total(self):
        """Return settled enemy breaches observed in this match."""
        return self._enemy_breach_total_for(
            getattr(self, "_enemy_breach_counts", {}))

    @staticmethod
    def _front_core_tiles():
        """Exact scoring-edge structures from the active fortress plan.

        The second rail is deliberately absent.  It is optional depth, not a
        prerequisite for calling the scoring edge repaired.
        """
        builds = [op for op in fortress_plan()
                  if op[0] == "build" and op[1] in (FF, DF)]
        front_y = max((int(op[3]) for op in builds), default=13)
        ordered = []
        for op in builds:
            tile = (int(op[2]), int(op[3]))
            if int(op[3]) == front_y and tile not in ordered:
                ordered.append(tile)
        return front_y, tuple(ordered)

    def _front_repair_facts(self, board):
        """Return maturity, missing tiles, damaged tiles, and recent breach.

        Maturity prevents an empty turn-zero board from being classified as a
        damaged rail.  Once roughly half the intended edge exists, every new
        absence is repair debt rather than ordinary optional construction.
        """
        front_y, core = self._front_core_tiles()
        by_tile = {
            (int(s.x), int(s.y)): s for s in board.my_structs
            if not bool(getattr(s, "rm", False))
        }
        present = [tile for tile in core if tile in by_tile]
        maturity_floor = max(4, int(math.ceil(0.45 * len(core))))
        mature = bool(core) and len(present) >= min(len(core), maturity_floor)
        door_active = bool(
            getattr(self, "_elite_door_armed", False)
            or getattr(self, "_elite_door_close_next", False)
            or set(self.ELITE_DOOR_TILES)
            & set(getattr(self, "_reserved_attack_corridor", set())))
        missing = [tile for tile in core
                   if tile not in by_tile
                   and not (door_active and tile in self.ELITE_DOOR_TILES)]
        damaged = []
        for tile in present:
            struct = by_tile[tile]
            unit = int(struct.t)
            full = finite_number(
                board.cfg.full_hp(unit, bool(getattr(struct, "up", False))),
                0.0, lower=0.0)
            hp = finite_number(getattr(struct, "hp", 0.0), 0.0, lower=0.0)
            if full > 0.0 and hp <= 0.55 * full:
                damaged.append(tile)
        recent_breach = (
            int(board.turn)
            - int(getattr(self, "_last_enemy_breach_turn", -10000)) <= 2)
        return front_y, core, mature, missing, damaged, recent_breach

    def _sp_repair_pressure(self, board):
        """Whether optional SP must yield to the live scoring-edge rail."""
        _front_y, _core, mature, missing, damaged, recent = (
            self._front_repair_facts(board))
        return bool(mature and (missing or damaged or recent))

    def _front_repair_ops(self, board):
        """Rebuild absent scoring-edge cells in fortress order."""
        _front_y, core, mature, missing, _damaged, _recent = (
            self._front_repair_facts(board))
        if not mature:
            return []
        missing_set = set(missing)
        build_by_tile = {
            (int(op[2]), int(op[3])): op for op in fortress_plan()
            if op[0] == "build" and (int(op[2]), int(op[3])) in missing_set
        }
        front_ops = [build_by_tile[tile] for tile in core
                     if tile in build_by_tile]
        return front_ops

    def _supports_sp_safe(self, board):
        """Admit support spending only behind a complete, quiet front rail."""
        _front_y, core, _mature, missing, damaged, recent = (
            self._front_repair_facts(board))
        if not core or missing or damaged or recent:
            return False
        supports = [s for s in board.my_structs
                    if int(s.t) == EF and not bool(getattr(s, "rm", False))]
        _base, _up, build_cost, upgrade_cost = self._support_prices(board)
        if any(not bool(getattr(s, "up", False)) for s in supports):
            required = upgrade_cost
        elif len(supports) < 2:
            required = build_cost + upgrade_cost
        else:
            return True
        turret_cost = finite_number(
            getattr(board.cfg.stat(DF, False), "cost_sp", 0.0),
            0.0, lower=0.0)
        # Keep two base-gun purchases after the support action.  Counts are a
        # strategy reserve; every economic value comes from the live config.
        reserve = 2.0 * turret_cost
        return (finite_number(board.my_sp, 0.0, lower=0.0) + 1.0e-9
                >= required + reserve)

    def _apply_sp_repair_discipline(self, candidates, board):
        """Prioritize missing scoring-edge structures without reshaping v6.

        Static gun depth remains intact: full-match handplay falsified both a
        no-rear policy and a compact shelf.  The inherited support controller
        already caps the board at two Encryptors, reserves their live config
        price only around a mature demolisher packet, and upgrades before a
        second purchase.  A second global support gate changed the proven
        build order from sparse route-covering anchors into a dense y=12 rail
        and was therefore removed after exact full-match failures.
        """
        repairs = self._front_repair_ops(board)
        pressure = self._sp_repair_pressure(board)

        for candidate in candidates:
            filtered = list(candidate.defense_ops)

            if repairs:
                repair_set = set(repairs)
                filtered = list(repairs) + [op for op in filtered
                                            if op not in repair_set]
                candidate.label += "+front_repair_priority"
            if pressure:
                candidate.label += "+sp_repair_hold"
            candidate.defense_ops = filtered

    def _upgrade_free_walls(self, candidates, board):
        """Upgrade every retained wall after higher-priority front repair.

        In this config an omitted upgrade ``cost1`` inherits the base wall
        price, so this is a live-priced one-SP action rather than a free one.
        The 40->120 HP exchange is still efficient enough to make it the
        default for the tiny retained wall budget; it must simply remain after
        missing scoring-edge turrets in the candidate order.
        """
        existing = {
            (int(s.x), int(s.y)) for s in board.my_structs
            if int(s.t) == FF and not bool(getattr(s, "up", False))
            and not bool(getattr(s, "rm", False))
        }
        for candidate in candidates:
            removals = {
                (int(op[2]), int(op[3])) for op in candidate.defense_ops
                if op[0] == "rm" and len(op) >= 4
            }
            already = {
                (int(op[2]), int(op[3])) for op in candidate.defense_ops
                if op[0] == "upg" and len(op) >= 4
            }
            suffix = [("upg", None, x, y) for x, y in sorted(existing)
                      if (x, y) not in removals and (x, y) not in already]
            rebuilt = []
            for op in candidate.defense_ops:
                rebuilt.append(op)
                if op[0] != "build" or len(op) < 4 or int(op[1]) != FF:
                    continue
                tile = (int(op[2]), int(op[3]))
                if tile not in already:
                    rebuilt.append(("upg", None, tile[0], tile[1]))
                    already.add(tile)
            candidate.defense_ops = rebuilt + suffix

    def _cap_stationary_plan(self, candidates, board):
        """Enforce the turret rail's four-wall/two-support structural budget."""
        routing_walls = {
            (int(op[2]), int(op[3])) for op in fortress_plan()
            if op[0] == "build" and op[1] == FF
        }
        existing_supports = sorted(
            (int(s.x), int(s.y)) for s in board.my_structs if int(s.t) == EF)
        keep_existing_supports = set(existing_supports[:2])
        existing_types = {(int(s.x), int(s.y)): int(s.t) for s in board.my_structs}
        for candidate in candidates:
            support_slots = max(0, 2 - len(keep_existing_supports))
            chosen_supports = set()
            types = dict(existing_types)
            kept = []
            for op in candidate.defense_ops:
                if len(op) < 4:
                    kept.append(op)
                    continue
                tile = (int(op[2]), int(op[3]))
                if op[0] == "build":
                    unit = int(op[1])
                    if unit == FF and tile not in routing_walls:
                        continue
                    if unit == EF and tile not in keep_existing_supports:
                        if tile not in chosen_supports:
                            if len(chosen_supports) >= support_slots:
                                continue
                            chosen_supports.add(tile)
                    types[tile] = unit
                    kept.append(op)
                    continue
                if op[0] == "upg":
                    unit = types.get(tile)
                    if unit == FF and tile not in routing_walls:
                        continue
                    if unit == EF and (tile not in keep_existing_supports
                                       and tile not in chosen_supports):
                        continue
                kept.append(op)
            candidate.defense_ops = kept

    @staticmethod
    def _support_prices(board):
        """Return the live support variants and their action costs."""
        support_base = board.cfg.stat(EF, False)
        support_up = board.cfg.stat(EF, True)
        build_cost = finite_number(
            getattr(support_base, "cost_sp", 0.0), 0.0, lower=0.0)
        try:
            upgrade_cost = finite_number(
                support_base.upgrade_cost(), 0.0, lower=0.0)
        except (AttributeError, TypeError):
            # SimConfig has ``upgrade_cost``.  This keeps direct config doubles
            # honest by deriving the same action cost from their two variants.
            upgrade_cost = max(0.0, finite_number(
                getattr(support_up, "cost_sp", 0.0), 0.0, lower=0.0) - build_cost)
        return support_base, support_up, build_cost, upgrade_cost

    @staticmethod
    def _mature_turret_rail(board):
        """True only after every configured fortress core gun is on the board."""
        core_guns = sum(
            1 for op in fortress_plan() if op[0] == "build" and op[1] == DF)
        built_guns = sum(1 for s in board.my_structs if int(s.t) == DF)
        return core_guns > 0 and built_guns >= core_guns

    def _demo_support_era(self, board):
        """Whether 6+ EMP packets require an upgraded aligned Encryptor.

        Two committed packets are the normal within-match transition.  Turn
        eight is the state-derived backstop: replay fixtures and resumed engine
        processes begin with empty Python memory, but a genuinely late board
        must not be treated as an opening merely because those counters were
        not observed by this process.
        """
        return (int(board.turn) >= 8
                or int(getattr(self, "_demo_sieges_committed", 0)) >= 2)

    def _reserve_mature_demo_support_sp(self, board, overflow):
        """Bank one live-priced support pair during a post-siege EI cooldown.

        ``overflow`` is assembled separately from the core rail and all breach
        repair/rebuild actions.  Removing only its optional Destructor builds
        preserves the defensive queue while allowing the next mature demolisher
        packet to spend its shield support before deploying.
        """
        if not overflow or not self._demo_support_era(board):
            return overflow
        elapsed = int(board.turn) - int(getattr(
            self, "_last_demo_siege_turn", -10000))
        # The turn immediately before the three-turn cadence is the safe
        # reservation point.  If income is still short afterward, keep the
        # reservation rather than immediately returning to overflow spend.
        if elapsed < 2:
            return overflow
        existing = [s for s in board.my_structs if int(s.t) == EF]
        if len(existing) >= 2:
            return overflow
        _support_base, _support_up, build_cost, upgrade_cost = self._support_prices(board)
        if build_cost <= 0.0 or upgrade_cost <= 0.0:
            return overflow
        if existing and not all(bool(getattr(s, "up", False)) for s in existing):
            required = upgrade_cost
        else:
            required = build_cost + upgrade_cost
        if finite_number(board.my_sp, 0.0, lower=0.0) + 1.0e-9 >= required:
            return overflow
        overflow_tiles = {
            (int(op[2]), int(op[3])) for op in sp_overflow_plan()
            if op[0] == "build" and op[1] == DF
        }
        return [op for op in overflow
                if not (op[0] == "build" and op[1] == DF
                        and (int(op[2]), int(op[3])) in overflow_tiles)]

    def _reserve_mature_demo_support_budget(self, candidates, board):
        """Defer non-core rail growth on the final cooldown before a mature siege.

        The enumerator's ``anchor`` and ``base_range`` rows can contain their own
        optional Destructor builds, independently of ``sp_overflow_plan``.  A
        reserve applied only to the explicit overflow therefore looked correct
        in unit tests but still spent the bank in live play.  Preserve routing
        walls, every configured core-gun rebuild, removals, and all non-build
        reactions; defer only extra Destructor builds while the configured
        support build+upgrade pair is still unaffordable.
        """
        if (not candidates or not self._demo_support_era(board)
                or bool(getattr(self, "_demo_depth_latched", False))
                or int(getattr(self, "_demo_failure_streak", 0)) >= 1):
            return
        elapsed = int(board.turn) - int(getattr(
            self, "_last_demo_siege_turn", -10000))
        if elapsed < 2:
            return
        existing = [s for s in board.my_structs if int(s.t) == EF]
        if any(bool(getattr(s, "up", False)) for s in existing):
            return
        _support_base, _support_up, build_cost, upgrade_cost = self._support_prices(board)
        if build_cost <= 0.0 or upgrade_cost <= 0.0:
            return
        core_guns = {
            (int(op[2]), int(op[3])) for op in fortress_plan()
            if op[0] == "build" and op[1] == DF
        }
        for candidate in candidates:
            before = len(candidate.defense_ops)
            candidate.defense_ops = [
                op for op in candidate.defense_ops
                if not (op[0] == "build" and op[1] == DF
                        and (int(op[2]), int(op[3])) not in core_guns)
            ]
            if len(candidate.defense_ops) != before:
                candidate.label += "+support_reserve"

    def _stage_demo_supports(self, candidates, board):
        """Sequence the two-support EI shield package against the live SP budget.

        A fresh Encryptor is useful only when its configured upgrade really fits
        this action phase.  In particular, a mature packet must not buy a second
        base Encryptor before its aligned first one has received the upgrade that
        makes the shield package worthwhile.  This function is the sole owner
        of support actions for a demolisher row, so no candidate can prepend a
        support purchase ahead of a mandatory turret rebuild.
        """
        existing = sorted(
            (s for s in board.my_structs if int(s.t) == EF),
            key=lambda s: (int(s.x), int(s.y)),
        )
        if not self._demo_support_era(board):
            return

        support_base, support_up, build_cost, upgrade_cost = self._support_prices(board)
        base_range = finite_number(
            getattr(support_base, "shield_range", 0.0), 0.0, lower=0.0)
        upgraded_range = finite_number(
            getattr(support_up, "shield_range", 0.0), 0.0, lower=0.0)
        upgrade_meaningful = any(
            getattr(support_up, field, 0.0) != getattr(support_base, field, 0.0)
            for field in ("health", "dmg_mobile", "dmg_struct", "attack_range",
                          "shield_range", "shield_per_unit", "shield_bonus_per_y")
        )
        if build_cost <= 0.0 or upgrade_cost <= 0.0 or not upgrade_meaningful:
            return

        occupied = {(int(s.x), int(s.y)) for s in board.my_structs}
        occupied.update((int(s.x), int(s.y)) for s in board.opp_structs)
        cap = mobile_cap(getattr(self, "params", None))

        def aligns(tile, path, radius):
            if radius <= 0.0:
                return False
            x, y = tile
            radius2 = radius * radius + 1.0e-9
            return any((x - px) ** 2 + (y - py) ** 2 <= radius2
                       for px, py in path)

        for candidate in candidates:
            demo_ops = [op for op in candidate.offense_ops
                        if op[0] == "deploy" and op[1] == EI and len(op) >= 5]
            demo_count = sum(bounded_count(op[4], cap)
                             for op in demo_ops)
            if demo_count < 6:
                continue
            demo_spawns = {(int(op[2]), int(op[3])) for op in demo_ops}
            if len(demo_spawns) != 1:
                candidate.offense_ops = [
                    op for op in candidate.offense_ops
                    if not (op[0] == "deploy" and op[1] == EI)
                ]
                candidate.label += "+support_split_hold"
                continue
            spawn = (int(demo_ops[0][2]), int(demo_ops[0][3]))

            # Pull support actions out of this row before rebuilding them in an
            # affordable order.  This catches the injected range-arbitrage row
            # as well as ordinary candidate staging without disturbing turrets,
            # routing walls, or other defence actions.
            existing_tiles = {(int(s.x), int(s.y)) for s in existing}
            planned_tiles = []
            for op in candidate.defense_ops:
                if (op[0] == "build" and len(op) >= 4 and op[1] == EF):
                    tile = (int(op[2]), int(op[3]))
                    if tile not in planned_tiles:
                        planned_tiles.append(tile)
            support_tiles = existing_tiles | set(planned_tiles)
            defense_ops = [
                op for op in candidate.defense_ops
                if not ((op[0] == "build" and len(op) >= 4 and op[1] == EF)
                        or (op[0] == "upg" and len(op) >= 4
                            and (int(op[2]), int(op[3])) in support_tiles))
            ]

            # Routing-wall/core-gun rebuilds, removals, and explicit upgrades
            # are real defensive work.  Resolve them before spending on the
            # shield package; optional non-core expansion stays behind it.
            core_builds = {
                (int(op[2]), int(op[3])): int(op[1])
                for op in fortress_plan() if op[0] == "build"
            }
            mandatory_ops = []
            optional_ops = []
            for op in defense_ops:
                tile = ((int(op[2]), int(op[3])) if len(op) >= 4 else None)
                mandatory = (
                    op[0] in ("rm", "upg")
                    or (op[0] == "build" and tile in core_builds
                        and int(op[1]) == core_builds[tile])
                )
                (mandatory_ops if mandatory else optional_ops).append(op)
            mandatory_prep = resolve_my_plan(board, mandatory_ops, [],
                                              max_mobiles=cap)
            stage_occupied = {
                (int(s.x), int(s.y)) for s in mandatory_prep.structs
            }
            stage_occupied.update(
                (int(s.x), int(s.y)) for s in board.opp_structs
            )
            if spawn in stage_occupied:
                candidate.defense_ops = defense_ops
                candidate.offense_ops = [
                    op for op in candidate.offense_ops
                    if not (op[0] == "deploy" and op[1] == EI)
                ]
                candidate.label += "+support_path_invalid"
                continue
            path = lanes.scout_path(stage_occupied, spawn)
            if not path:
                candidate.defense_ops = defense_ops
                candidate.offense_ops = [
                    op for op in candidate.offense_ops
                    if not (op[0] == "deploy" and op[1] == EI)
                ]
                candidate.label += "+support_path_invalid"
                continue
            path = tuple((int(x), int(y)) for x, y in path)

            # Existing aligned supports get the first claim only after the
            # mandatory defensive prefix has resolved.
            sp_left = finite_number(mandatory_prep.sp_left, 0.0, lower=0.0)
            upgraded = {
                (int(s.x), int(s.y)): bool(getattr(s, "up", False))
                for s in existing
            }
            support_ops = []
            for support in existing:
                tile = (int(support.x), int(support.y))
                if (not upgraded[tile] and aligns(tile, path, upgraded_range)
                        and sp_left + 1.0e-9 >= upgrade_cost):
                    support_ops.append(("upg", None, tile[0], tile[1]))
                    upgraded[tile] = True
                    sp_left -= upgrade_cost

            # A new base is allowed only with its same-turn upgrade, unless all
            # prior supports have already been upgraded.  In the latter case a
            # base-only second support is intentional, rather than a silently
            # unaffordable build+upgrade pair.
            chosen_tiles = set()

            def next_tile(radius):
                for tile in planned_tiles:
                    if (tile not in chosen_tiles and tile not in stage_occupied
                            and aligns(tile, path, radius)):
                        return tile
                corridor = lanes.support_corridor_tiles(
                    stage_occupied | chosen_tiles, path, 1, radius, max_y=13) or ()
                for x, y in corridor:
                    tile = (int(x), int(y))
                    if tile not in stage_occupied and tile not in chosen_tiles:
                        return tile
                return None

            slots = max(0, 2 - len(existing))
            while len(chosen_tiles) < slots:
                pair_cost = build_cost + upgrade_cost
                pair_affordable = sp_left + 1.0e-9 >= pair_cost
                all_existing_upgraded = bool(existing) and all(upgraded.values())
                if pair_affordable:
                    tile = next_tile(upgraded_range)
                    if tile is None:
                        break
                    support_ops.extend((("build", EF, tile[0], tile[1]),
                                        ("upg", None, tile[0], tile[1])))
                    sp_left -= pair_cost
                    chosen_tiles.add(tile)
                elif all_existing_upgraded and sp_left + 1.0e-9 >= build_cost:
                    tile = next_tile(base_range)
                    if tile is None:
                        break
                    support_ops.append(("build", EF, tile[0], tile[1]))
                    sp_left -= build_cost
                    chosen_tiles.add(tile)
                else:
                    break

            aligned_upgraded = any(
                bool(getattr(support, "up", False))
                and aligns((int(support.x), int(support.y)), path, upgraded_range)
                for support in existing
            )
            if not aligned_upgraded:
                upgraded_tiles = {
                    (int(op[2]), int(op[3])) for op in support_ops
                    if op[0] == "upg" and len(op) >= 4
                }
                aligned_upgraded = any(
                    aligns(tile, path, upgraded_range) for tile in upgraded_tiles
                )
            if not aligned_upgraded:
                # A 6+ EMP packet is the mature rush.  If real defensive work
                # consumed the support bank, keep that work and defer the MP
                # packet instead of silently launching the exact unsupported
                # rush this sequencing rule is meant to eliminate.
                candidate.defense_ops = defense_ops
                candidate.offense_ops = [
                    op for op in candidate.offense_ops
                    if not (op[0] == "deploy" and op[1] == EI)
                ]
                candidate.label += "+support_bank"
                continue

            if support_ops:
                candidate.defense_ops = mandatory_ops + support_ops + optional_ops
                candidate.label += "+two_support_range"
            elif len(defense_ops) != len(candidate.defense_ops):
                # The row carried a support pair that no longer fits after an
                # existing upgrade took priority; drop it rather than submit an
                # action whose upgrade is guaranteed to fail.
                candidate.defense_ops = defense_ops

    def _apply_scout_probe_gate(self, candidates, board):
        """Require settled route evidence before committing more than two scouts."""
        cap = mobile_cap(getattr(self, "params", None))
        for candidate in candidates:
            scout_ops = [op for op in candidate.offense_ops
                         if op[0] == "deploy" and op[1] == PI and len(op) >= 5]
            total = sum(bounded_count(op[4], cap) for op in scout_ops)
            if total <= 2:
                continue
            if self.route_memory is None:
                self.route_memory = TerminalRouteMemory(board.cfg)
            # Resolve only the stationary plan.  Scout evidence belongs to an
            # exact live route, not to the candidate as a whole: one proven arm
            # of a two-prong row must never authorize a blind mass on the other.
            prep = resolve_my_plan(board, candidate.defense_ops, [],
                                   max_mobiles=cap)
            occupied = {(int(s.x), int(s.y)) for s in prep.structs}
            occupied.update((int(s.x), int(s.y))
                            for s in getattr(board, "opp_structs", ()))
            remaining = 2
            rewritten = []
            capped = False
            proven = False
            for op in candidate.offense_ops:
                if op[0] == "deploy" and op[1] == PI and len(op) >= 5:
                    count = bounded_count(op[4], cap)
                    spawn = (int(op[2]), int(op[3]))
                    path = lanes.scout_path(occupied, spawn)
                    key_builder = getattr(self.route_memory, "key_for_path", None)
                    key = ((key_builder(path) if callable(key_builder) else tuple(path))
                           if path else None)
                    scoring = (attack_path_length(occupied, spawn) is not None)
                    authorized = bool(
                        key is not None
                        and self.route_memory.has_conversion_evidence(
                            board, key, has_scoring_egress=scoring))
                    if authorized:
                        rewritten.append(op)
                        proven = True
                        continue
                    accepted = min(remaining, count)
                    if accepted > 0:
                        rewritten.append((op[0], op[1], op[2], op[3], accepted))
                        remaining -= accepted
                    capped = capped or accepted < count
                    continue
                rewritten.append(op)
            candidate.offense_ops = rewritten
            if proven:
                candidate.label += "+proven_scout_conversion"
            if capped:
                candidate.label += "+scout_probe"

    def _inject_immediate_route_probe(self, candidates, board):
        """Offer one tiny PI packet immediately after productive EI evidence.

        This is route memory, not door memory: the replay opportunity launches
        from an ordinary internal shelf while the elite door remains occupied.
        The prior spawn and endpoint must survive on the current live board;
        only a config-HP-surviving static route is admitted.  Selection consumes
        the evidence, so merely enumerating candidates cannot spend it.
        """
        if not candidates or self.route_memory is None:
            return
        # The door controller is a mandatory lifecycle, not another scored
        # candidate.  In particular, a post-fire/unsafe close row must retain
        # both rebuilds and its no-offense lock.  Copying that row here and then
        # stripping path builds would silently reopen the door for a PI probe.
        # Ordinary internal-shelf replay rows have none of these ownership
        # markers and remain eligible while the physical door is fully closed.
        reserved = set(getattr(self, "_reserved_attack_corridor", ()) or ())
        door_owned = (
            bool(getattr(self, "_elite_door_armed", False))
            or bool(getattr(self, "_elite_door_close_next", False))
            or bool(set(self.ELITE_DOOR_TILES) & reserved)
            or any(getattr(candidate, "door_cycle_action", None) is not None
                   for candidate in candidates)
        )
        if door_owned:
            return
        sources = self.route_memory.immediate_probe_sources(board)
        if not sources:
            return
        scout = board.cfg.stat(PI, False)
        cost = finite_number(getattr(scout, "cost_mp", 0.0), 0.0, lower=0.0)
        scout_hp = finite_number(
            board.cfg.full_hp(PI, False)
            if hasattr(board.cfg, "full_hp")
            else getattr(scout, "health", 0.0),
            0.0, lower=0.0)
        if cost <= 0.0 or scout_hp <= 0.0:
            return
        affordable = min(mobile_cap(self.params), int(
            finite_number(board.my_mp, 0.0, lower=0.0) // cost))
        count = min(2, affordable)
        if count <= 0:
            return
        coverage = lanes.turret_coverage(
            board.opp_structs, board.cfg, player=2)
        choices = []
        for evidence in sources:
            spawn = tuple(evidence.key.spawn)
            if spawn in board.occupied:
                continue
            path = tuple(lanes.scout_path(board.occupied, spawn))
            if not path or attack_path_length(board.occupied, spawn) is None:
                continue
            key = self.route_memory.key_for_path(path)
            if key is None or key.endpoint != evidence.key.endpoint:
                continue
            if self.route_memory.conversion_state(
                    board, key, has_scoring_egress=True) != "probe":
                continue
            exposure, reached, _length = lanes.path_damage(
                board.occupied, coverage, spawn)
            if not reached or exposure + 1.0e-9 >= scout_hp:
                continue
            path_delta = len(set(path).symmetric_difference(
                set(evidence.key.path)))
            choices.append((exposure, path_delta, spawn, path, key, evidence))
        if not choices:
            return
        _exposure, _delta, spawn, path, _key, evidence = min(choices)
        source = next((candidate for candidate in candidates
                       if not any(op[0] == "deploy"
                                  for op in candidate.offense_ops)),
                      candidates[0])
        live_path = {(int(x), int(y)) for x, y in path}
        defense = [
            op for op in source.defense_ops
            if not (op[0] == "build" and len(op) >= 4
                    and (int(op[2]), int(op[3])) in live_path)
        ]
        probe = Candidate(
            defense,
            [("deploy", PI, int(spawn[0]), int(spawn[1]), count)],
            "immediate_ei_route_probe",
        )
        probe.immediate_probe_source = evidence.key

        def resolved_matches(candidate):
            prepared = resolve_my_plan(
                board, candidate.defense_ops, candidate.offense_ops,
                max_mobiles=mobile_cap(self.params))
            emitted = any(
                op[0] == "deploy" and op[1] == PI
                and (int(op[2]), int(op[3])) == spawn
                and 1 <= int(op[4]) <= 2
                for op in prepared.ops)
            if not emitted:
                return False
            resolved_occupied = {
                (int(s.x), int(s.y)) for s in prepared.structs
            }
            resolved_occupied.update(
                (int(s.x), int(s.y)) for s in board.opp_structs)
            resolved_path = tuple(lanes.scout_path(
                resolved_occupied, spawn))
            if (not resolved_path
                    or attack_path_length(resolved_occupied, spawn) is None):
                return False
            resolved_key = self.route_memory.key_for_path(resolved_path)
            if (resolved_key is None
                    or resolved_key.endpoint != evidence.key.endpoint
                    or self.route_memory.conversion_state(
                        board, resolved_key,
                        has_scoring_egress=True) != "probe"):
                return False
            resolved_exposure, reached, _length = lanes.path_damage(
                resolved_occupied, coverage, spawn)
            return bool(reached and resolved_exposure + 1.0e-9 < scout_hp)

        if not resolved_matches(probe):
            # Path-affecting defense cannot spend a fleeting route observation.
            # Upgrades preserve occupancy; keep them, but defer builds/removals
            # for this one two-scout action if the full row reroutes the packet.
            probe.defense_ops = [op for op in defense if op[0] == "upg"]
            if not resolved_matches(probe):
                return
        candidates.insert(0, probe)

    def _cold_crack_lanes(self, board):
        """Launch tiles whose big scout waves repeatedly self-destructed for nothing.

        Same n=2 rule as demolisher lanes but applied to seal-crack scout waves: two
        eight-plus scout waves from a tile with zero breaches that turn mark it cold
        for twelve turns.  A real game repeated thirteen 14-19 scout cracks in a row;
        this makes the third impossible.  NOTE: an earlier variant also ROTATED cold
        demolisher lanes; self-play ablation showed that breaks the staged corridor
        siege (which deliberately re-uses its lane), so cold status only suppresses
        crack waves and never moves corridor demolishers."""
        failures = {}
        last_failure = {}
        for turn in sorted(self._our_scout_spawn_tiles):
            if int(turn) >= int(board.turn):
                continue
            breaches = self._our_breach_by_turn.get(turn, {})
            wave_breached = sum(bounded_count(breaches.get(unit, 0), 4096)
                                for unit in (PI, EI)) > 0
            for tile, count in self._our_scout_spawn_tiles[turn].items():
                if bounded_count(count, 4096) < 8:
                    continue
                key = (int(tile[0]), int(tile[1]))
                if wave_breached:
                    failures[key] = 0
                else:
                    failures[key] = failures.get(key, 0) + 1
                    last_failure[key] = int(turn)
        horizon = int(board.turn) - 12
        return {tile for tile, count in failures.items()
                if count >= 2 and last_failure.get(tile, -10000) > horizon}

    @classmethod
    def _elite_front_rail_ready(cls, board):
        """Whether the replay-copied quiet posture is complete enough to lease.

        A lease is never used to compensate for damage.  Every x=1..26 front
        cell, both door cells, the endpoint walls, and the first upgraded
        support must be live before we advertise an opening.
        """
        by_pos = {(int(s.x), int(s.y)): s for s in board.my_structs
                  if not bool(getattr(s, "rm", False))}
        if not all((x, 13) in by_pos and int(by_pos[(x, 13)].t) == DF
                   for x in range(1, 27)):
            return False
        if not all(tile in by_pos and int(by_pos[tile].t) == DF
                   for tile in cls.ELITE_DOOR_TILES):
            return False
        if not all(tile in by_pos and int(by_pos[tile].t) == FF
                   for tile in ((0, 13), (27, 13))):
            return False
        support = by_pos.get((9, 11))
        return bool(support is not None and int(support.t) == EF
                    and bool(getattr(support, "up", False)))

    @classmethod
    def _elite_open_board(cls, board):
        """Counterfactual snapshot after only the two replay-proven removals."""
        my_structs = [s for s in board.my_structs
                      if (int(s.x), int(s.y)) not in cls.ELITE_DOOR_TILES]
        occupied = set(board.occupied) - set(cls.ELITE_DOOR_TILES)
        return Board(
            cfg=board.cfg, turn=board.turn,
            my_hp=board.my_hp, opp_hp=board.opp_hp,
            my_sp=board.my_sp, my_mp=board.my_mp,
            opp_sp=board.opp_sp, opp_mp=board.opp_mp,
            my_structs=my_structs, opp_structs=list(board.opp_structs),
            occupied=occupied,
        )

    def _elite_door_siege(self, board):
        """Return a supported EI row that actually traverses the leased door."""
        cost = finite_number(board.cfg.stat(EI, False).cost_mp, 0.0, lower=0.0)
        if cost <= 0.0:
            return None, 0
        affordable = min(mobile_cap(self.params), int(
            finite_number(board.my_mp, 0.0, lower=0.0) // cost))
        if affordable < 4:
            return None, affordable
        siege = supported_demolisher_siege(board, affordable, max_supports=2)
        if siege is None:
            return None, affordable
        path = {(int(x), int(y)) for x, y in siege.path}
        if not self.ELITE_DOOR_TILES.issubset(path):
            return None, affordable
        return siege, affordable

    def _elite_conversion_safe(self, board):
        """Conservatively reject a second open-door phase on an imminent wave."""
        if bool(getattr(self, "_flood_screen_due", False)):
            return False
        if int(getattr(self, "_alpha_tell_turn", -1)) == int(board.turn):
            return False
        bank = finite_number(board.opp_mp, 0.0, lower=0.0)
        cap = mobile_cap(getattr(self, "params", None))
        ratios = []
        max_breach = 0.0
        for unit in MOBILES:
            stat = board.cfg.stat(unit, False)
            price = finite_number(
                getattr(stat, "cost_mp", 0.0), 0.0, lower=0.0)
            breach = finite_number(
                getattr(stat, "breach_damage", 0.0), 0.0, lower=0.0)
            if price <= 0.0 or breach <= 0.0:
                continue
            ratios.append(breach / price)
            max_breach = max(max_breach, breach)
        # Fractional resource efficiency is a conservative upper bound for any
        # mixed integer packet; the mobile cap supplies an independent bound.
        # Taking their minimum remains an upper bound while avoiding a pure-unit
        # maximum that can miss a lethal PI+EI combination.
        worst_breach = min(
            bank * max(ratios, default=0.0), cap * max_breach)
        health = finite_number(board.my_hp, 0.0, lower=0.0)
        return health > 0.0 and worst_breach + 1.0e-9 < health

    def _route_conversion_state(self, board, key, scoring):
        if self.route_memory is None or key is None:
            return "none"
        decide = getattr(self.route_memory, "conversion_state", None)
        if callable(decide):
            return decide(board, key, has_scoring_egress=scoring)
        legacy = getattr(self.route_memory, "has_conversion_evidence", None)
        if callable(legacy) and legacy(
                board, key, has_scoring_egress=scoring):
            return "mass"
        return "none"

    def _elite_route_facts(self, board, spawn, path=None, evidence_key=None):
        spawn = (int(spawn[0]), int(spawn[1]))
        path = tuple(path or lanes.scout_path(board.occupied, spawn))
        if not path or not self.ELITE_DOOR_TILES.issubset(set(path)):
            return None, path, False, "none"
        if self.route_memory is None:
            self.route_memory = TerminalRouteMemory(board.cfg)
        key = self.route_memory.key_for_path(path)
        scoring = attack_path_length(board.occupied, spawn) is not None
        mode = self._route_conversion_state(board, key, scoring)
        # A productive EI removal can itself change the terminal suffix.  For
        # the immediate post-EI probe only, carry evidence from the exact route
        # that just fired to the newly computed exact route from the same spawn.
        # Current scoring geometry and exposure are still revalidated below;
        # a rebuild that closes the egress therefore revokes this bridge.
        if (mode == "none" and scoring and evidence_key is not None
                and getattr(evidence_key, "spawn", None) == key.spawn):
            mode = self._route_conversion_state(
                board, evidence_key, True)
        if mode != "none":
            coverage = lanes.turret_coverage(
                board.opp_structs, board.cfg, player=2)
            exposure, _reached, _length = lanes.path_damage(
                board.occupied, coverage, spawn)
            scout_hp = finite_number(
                board.cfg.full_hp(PI, False)
                if hasattr(board.cfg, "full_hp")
                else getattr(board.cfg.stat(PI, False), "health", 0.0),
                0.0, lower=0.0)
            if scout_hp <= 0.0 or exposure + 1.0e-9 >= scout_hp:
                mode = "none"
        return key, path, scoring, mode

    def _elite_scout_fire(self, board, spawn, mode):
        cost = finite_number(
            getattr(board.cfg.stat(PI, False), "cost_mp", 0.0),
            0.0, lower=0.0)
        if cost <= 0.0:
            return []
        affordable = min(mobile_cap(self.params), int(
            finite_number(board.my_mp, 0.0, lower=0.0) // cost))
        count = affordable if mode == "mass" else min(2, affordable)
        if count <= 0:
            return []
        return [("deploy", PI, int(spawn[0]), int(spawn[1]), count)]

    def _set_elite_fire(self, candidates, board, spawn, path, fire,
                        key, action, mode):
        door = set(self.ELITE_DOOR_TILES)
        path_tiles = {(int(x), int(y)) for x, y in path}
        unit = int(fire[0][1])
        for candidate in candidates:
            defense = self._strip_door_ops(candidate.defense_ops, door)
            # A build on the current path would redirect or seal the packet.
            defense = [op for op in defense
                       if not (op[0] == "build" and len(op) >= 4
                               and (int(op[2]), int(op[3])) in path_tiles)]
            candidate.defense_ops = defense
            candidate.offense_ops = list(fire)
            candidate.corridor_release_tiles.clear()
            candidate.door_cycle_action = action
            candidate.door_cycle_turn = int(board.turn)
            candidate.door_cycle_unit = unit
            candidate.door_route_key = key
            candidate.door_spawn = (int(spawn[0]), int(spawn[1]))
            candidate.label += ("+elite_door_" + action
                                + ("_" + mode if unit == PI else ""))

    @staticmethod
    def _strip_door_ops(ops, door_tiles):
        return [op for op in ops
                if not (len(op) >= 4
                        and (int(op[2]), int(op[3])) in door_tiles)]

    def _close_elite_door(self, candidates, board, reason):
        """Rebuild the pair first and suppress offense until board truth is sealed."""
        present = {(int(s.x), int(s.y)) for s in board.my_structs}
        missing = sorted(set(self.ELITE_DOOR_TILES) - present)
        prefix = [("build", DF, x, y) for x, y in missing]
        for candidate in candidates:
            defense = self._strip_door_ops(candidate.defense_ops,
                                           self.ELITE_DOOR_TILES)
            candidate.defense_ops = prefix + defense
            candidate.offense_ops = [
                op for op in candidate.offense_ops
                if not (op[0] == "deploy" and op[1] in (PI, EI, SI))]
            candidate.corridor_release_tiles.clear()
            candidate.door_cycle_action = "close"
            candidate.door_cycle_turn = int(board.turn)
            candidate.label += "+elite_door_close_" + reason

    def _apply_elite_door_cycle(self, candidates, board):
        """Lease `(8,12)/(8,13)` for one evidence-gated attack cycle.

        This is a strategy state machine, not a scored optional row:

        closed -> arm both removals (no mobiles) -> EI or evidenced PI -> close.

        A settled EI result may extend that same lease by exactly one safe PI
        probe before closing.  The extension is essential because an opponent
        can rebuild the fleeting opening on the next action phase; it is also
        consumed after one use, so stale evidence cannot hold the door open.

        The gate is armed only from the complete live front rail and only when
        the hypothetical open board already contains a productive, supported
        range-arbitrage route.  Any damage, target rebuild, or missing support
        aborts to an immediate close rather than leaving a speculative hole.
        """
        if not candidates:
            return False
        door = set(self.ELITE_DOOR_TILES)
        by_pos = {(int(s.x), int(s.y)): s for s in board.my_structs}
        present = door & set(by_pos)
        clean_present = {tile for tile in present
                         if not bool(getattr(by_pos[tile], "rm", False))}

        # A fully lost EI packet is evidence that the leased route did not
        # realize its advertised standoff.  Do not keep, extend, or reopen the
        # hole while that evidence is live.  Seal the actual board geometry;
        # future EI rows remain possible only through the ordinary route
        # selector's strict safe-contact check, so a genuinely different
        # standoff route is not globally banned for the rest of the match.
        if int(getattr(self, "_demo_failure_streak", 0)) >= 1:
            if (self._elite_door_armed or self._elite_door_close_next
                    or clean_present != door):
                self._close_elite_door(candidates, board, "failed_demo")
                return True
            return False

        # The action after a fire turn is exclusively a close.  Wait for the
        # next board snapshot to prove both cells exist before clearing it.
        if self._elite_door_close_next:
            if clean_present == door:
                self._elite_door_close_next = False
                self._elite_door_post_fire_conversion_used = False
                self._elite_door_route_key = None
                self._elite_door_spawn = None
            else:
                if (not self._elite_door_post_fire_conversion_used
                        and self._elite_door_spawn is not None
                        and self._elite_conversion_safe(board)):
                    key, path, _scoring, mode = self._elite_route_facts(
                        board, self._elite_door_spawn,
                        evidence_key=self._elite_door_route_key)
                    if mode in ("mass", "probe"):
                        fire = self._elite_scout_fire(
                            board, self._elite_door_spawn, mode)
                        if fire:
                            self._set_elite_fire(
                                candidates, board, self._elite_door_spawn,
                                path, fire, key, "convert", mode)
                            return True
                self._close_elite_door(candidates, board, "post_fire")
                return True

        if self._elite_door_armed:
            # A one-turn removal normally means the pair is absent now.  If the
            # engine still reports it pending, hold and reassert only the exact
            # removals; never launch through an occupied/pending cell.
            if present:
                for candidate in candidates:
                    defense = self._strip_door_ops(candidate.defense_ops, door)
                    removals = [("rm", None, x, y) for x, y in sorted(present)]
                    candidate.defense_ops = removals + defense
                    candidate.offense_ops = [
                        op for op in candidate.offense_ops
                        if not (op[0] == "deploy" and op[1] in (PI, EI, SI))]
                    candidate.corridor_release_tiles = set(door)
                    candidate.door_cycle_action = "wait"
                    candidate.door_cycle_turn = int(board.turn)
                    candidate.label += "+elite_door_wait"
                return True

            siege, affordable = self._elite_door_siege(board)
            if siege is None:
                self._close_elite_door(candidates, board, "abort")
                return True
            key, path, _scoring, mode = self._elite_route_facts(
                board, siege.spawn, siege.path)
            if mode in ("mass", "probe"):
                if not self._elite_conversion_safe(board):
                    self._close_elite_door(candidates, board, "unsafe_conversion")
                    return True
                fire = self._elite_scout_fire(board, siege.spawn, mode)
            else:
                fire = [("deploy", EI, int(siege.spawn[0]),
                         int(siege.spawn[1]), affordable)]
            if not fire:
                self._close_elite_door(candidates, board, "empty_fire")
                return True
            self._set_elite_fire(
                candidates, board, siege.spawn, path, fire, key, "fire", mode)
            return True

        # A missing half-door outside an owned lease is damage only after this
        # geometry materially exists.  Fresh openings and replay fixtures from
        # the pre-rail policy must remain free to build their normal prefix;
        # otherwise this guard would reorder turn zero around two isolated guns.
        if clean_present != door:
            front_count = sum(
                int(s.t) == DF and int(s.y) == 13 and 1 <= int(s.x) <= 26
                for s in board.my_structs)
            if present or front_count >= 12:
                self._close_elite_door(candidates, board, "emergency")
                return True
            return False

        if not self._elite_front_rail_ready(board):
            return False
        if int(board.turn) - int(self._elite_door_last_fire_turn) < 3:
            return False
        open_board = self._elite_open_board(board)
        siege, _affordable = self._elite_door_siege(open_board)
        if siege is None:
            return False
        key, _path, _scoring, mode = self._elite_route_facts(
            open_board, siege.spawn, siege.path)
        if mode in ("mass", "probe") and not self._elite_conversion_safe(board):
            return False

        removals = [("rm", None, x, y) for x, y in sorted(door)]
        for candidate in candidates:
            defense = self._strip_door_ops(candidate.defense_ops, door)
            candidate.defense_ops = removals + defense
            candidate.offense_ops = [
                op for op in candidate.offense_ops
                if not (op[0] == "deploy" and op[1] in (PI, EI, SI))]
            candidate.corridor_release_tiles = set(door)
            candidate.door_cycle_action = "arm"
            candidate.door_cycle_turn = int(board.turn)
            candidate.door_cycle_unit = PI if mode in ("mass", "probe") else EI
            candidate.door_route_key = key
            candidate.door_spawn = (int(siege.spawn[0]), int(siege.spawn[1]))
            candidate.label += ("+elite_door_arm"
                                + ("_" + mode if mode != "none" else ""))
        return True

    def _protect_attack_corridors(self, candidates, board):
        """Reroute onto an open edge; cut an owned wall only when every route is sealed."""
        if self._apply_elite_door_cycle(candidates, board):
            return
        # This pass repeatedly asks the same two pure questions while trying
        # one- and two-build corridor variants.  Keep the memoization local to
        # the immutable current Board so it cannot change cross-turn behavior.
        resolve_cache = {}
        path_cache = {}

        def resolved(defense_ops, offense_ops=()):
            key = (tuple(defense_ops), tuple(offense_ops))
            value = resolve_cache.get(key)
            if value is None:
                value = resolve_my_plan(
                    board, defense_ops, offense_ops,
                    max_mobiles=mobile_cap(self.params))
                resolve_cache[key] = value
            return value

        def path_length(occupied, spawn):
            key = (frozenset(occupied), (int(spawn[0]), int(spawn[1])))
            if key not in path_cache:
                path_cache[key] = attack_path_length(occupied, spawn)
            return path_cache[key]
        # Repair a *catalogue demolisher* before the generic corridor pass can
        # discard it for its stale launch coordinate.  This is deliberately
        # not a scout fallback: in a high-exposure board only a concrete,
        # config-priced siege that can remove a reachable structure is allowed
        # to preserve an already-open launch path.
        live_demo_lanes = []
        for spawn in sorted(MY_EDGE):
            if spawn in board.occupied or path_length(board.occupied, spawn) is None:
                continue
            path = lanes.scout_path(board.occupied, spawn)
            if not path:
                continue
            own_path = {(int(x), int(y)) for x, y in path if int(y) < 14}
            live_demo_lanes.append((tuple(spawn), tuple(path), own_path))
        for candidate in candidates:
            demolishers = [op for op in candidate.offense_ops
                           if op[0] == "deploy" and op[1] == EI]
            if not demolishers or not live_demo_lanes:
                continue
            current = resolved(candidate.defense_ops, candidate.offense_ops)
            if current.n_mobiles > 0:
                continue
            repaired = []
            for spawn, path, own_path in live_demo_lanes:
                offense = [
                    ((op[0], op[1], spawn[0], spawn[1], op[4])
                     if op[0] == "deploy" and op[1] == EI else op)
                    for op in candidate.offense_ops]
                siege_count = sum(bounded_count(op[4], 4096) for op in offense
                                  if op[0] == "deploy" and op[1] == EI)
                arb = lanes.demolisher_range_arb(
                    spawn, path, board.opp_structs, board.cfg, count=siege_count)
                if not arb.productive:
                    continue
                defense = [op for op in candidate.defense_ops
                           if not (op[0] == "build" and len(op) >= 4
                                   and (int(op[2]), int(op[3])) in own_path)]
                trial = resolved(defense, offense)
                deployed = sum(int(op[4]) for op in trial.ops
                               if op[0] == "deploy" and op[1] == EI)
                if deployed > 0:
                    repaired.append((-float(arb.score), float(arb.pre_contact_exposure),
                                     len(path), spawn, defense, offense))
            if repaired:
                _neg_score, _exposure, _length, _spawn, defense, offense = min(repaired)
                candidate.defense_ops = defense
                candidate.offense_ops = offense
                candidate.label += "+live_demo_corridor"
        for candidate in candidates:
            offensive = [op for op in candidate.offense_ops
                         if op[0] == "deploy" and op[1] in (PI, EI)]
            if not offensive:
                continue
            prep = resolved(candidate.defense_ops)
            own_occupied = {(int(s.x), int(s.y)) for s in prep.structs}
            occupied = set(own_occupied)
            occupied.update((int(s.x), int(s.y)) for s in board.opp_structs)
            replacements = {}
            for op in offensive:
                original = (int(op[2]), int(op[3]))
                if (original not in occupied
                        and path_length(occupied, original) is not None):
                    continue
                # Demolishers with a connected friendly corridor are useful even when the
                # opponent has filled its entire target edge: they attack those structures and
                # create the opening for a later scout wave. Scouts are held until that opening.
                if (op[1] == EI and original not in own_occupied
                        and path_length(own_occupied, original) is not None):
                    candidate.label += "+enemy_edge_siege"
                    continue
                # A candidate can close a route that was open at turn start by constructing the
                # last funnel wall before deploying its mobiles.  Omit that new build from this
                # attack row; hold rows may still finish the wall on turns without an attack.
                planned_builds = {}
                for dop in candidate.defense_ops:
                    if dop[0] == "build" and len(dop) >= 4:
                        tile = (int(dop[2]), int(dop[3]))
                        if tile not in board.occupied and tile in occupied:
                            planned_builds.setdefault(tile, int(dop[1]))
                # Two individually harmless walls can jointly complete a seal.  Search singles
                # first, then pairs; this stays tiny because only newly affordable builds appear
                # here and avoids an exponential search inside every matrix row.
                planned_openers = []
                build_tiles = sorted(planned_builds)[:24]
                groups = list(combinations(build_tiles, 1))
                groups.extend(combinations(build_tiles, 2))
                for group in groups:
                    removed = set(group)
                    defense = [candidate_op for candidate_op in candidate.defense_ops
                               if not (len(candidate_op) >= 4
                                       and (int(candidate_op[2]), int(candidate_op[3])) in removed)]
                    trial = resolved(defense)
                    trial_occupied = {(int(s.x), int(s.y)) for s in trial.structs}
                    trial_occupied.update((int(s.x), int(s.y)) for s in board.opp_structs)
                    length = path_length(trial_occupied, original)
                    if length is None:
                        continue
                    type_rank = sum({FF: 0, EF: 1, DF: 2}.get(
                        planned_builds[tile], 3) for tile in group)
                    planned_openers.append((len(group), type_rank, length, group,
                                            defense, trial_occupied))
                if planned_openers:
                    _count, _rank, _length, _group, defense, trial_occupied = min(
                        planned_openers)
                    candidate.defense_ops = defense
                    occupied = trial_occupied
                    candidate.label += "+corridor_build_hold"
                    continue
                alternatives = []
                for spawn in sorted(MY_EDGE):
                    if spawn in board.occupied:
                        continue
                    # Do not build on the launch tile in the same deployment phase.  Re-resolve
                    # the defense because the removed build can itself be what preserves a path.
                    defense = [dop for dop in candidate.defense_ops
                               if not (len(dop) >= 4
                                       and (int(dop[2]), int(dop[3])) == spawn)]
                    trial = resolved(defense)
                    trial_occupied = {(int(s.x), int(s.y)) for s in trial.structs}
                    trial_occupied.update((int(s.x), int(s.y)) for s in board.opp_structs)
                    length = path_length(trial_occupied, spawn)
                    if length is None:
                        continue
                    distance = abs(spawn[0] - original[0]) + abs(spawn[1] - original[1])
                    alternatives.append((distance, length, -spawn[1], spawn[0], spawn, defense))
                if alternatives:
                    _distance, _length, _ny, _x, spawn, defense = min(alternatives)
                    replacements[original] = spawn
                    candidate.defense_ops = defense
                    occupied.discard(spawn)
                elif (op[1] == PI and original not in own_occupied
                      and path_length(own_occupied, original) is not None):
                    # The only remaining seal is the enemy target edge.  A MASSED wave
                    # stays available as a deliberate seal crack (concentrated
                    # self-destruct beyond one turn of enemy rebuild); lanes whose big
                    # cracks already failed twice are suppressed (n=2, no rotation).
                    if (bounded_count(op[4], 4096) >= SCOUT_SEAL_CRACK_MIN
                            and original not in self._cold_crack_lanes(board)):
                        candidate.label += "+scout_seal_crack"
                        continue
                    candidate.offense_ops = [candidate_op
                                             for candidate_op in candidate.offense_ops
                                             if candidate_op is not op]
                    candidate.label += "+enemy_edge_scout_hold"
            if replacements:
                candidate.offense_ops = [
                    ((op[0], op[1], replacements[(int(op[2]), int(op[3]))][0],
                      replacements[(int(op[2]), int(op[3]))][1], op[4])
                     if op[0] == "deploy" and (int(op[2]), int(op[3])) in replacements
                     else op)
                    for op in candidate.offense_ops
                ]
                candidate.label += "+open_lane"

        # Final legality backstop for same-turn construction.  If a PI/EI row still resolves to
        # zero mobiles, retry it without any *new* build from this turn.  Existing defenses are
        # untouched.  This covers multi-wall seals and launch-tile occupation without an
        # exponential subset search, while hold rows remain free to continue the fortress.
        for candidate in candidates:
            offensive = [op for op in candidate.offense_ops
                         if op[0] == "deploy" and op[1] in (PI, EI)]
            if not offensive:
                continue
            prepared = resolved(candidate.defense_ops, candidate.offense_ops)
            if prepared.n_mobiles > 0:
                continue
            defense = [op for op in candidate.defense_ops
                       if not (op[0] == "build" and len(op) >= 4
                               and (int(op[2]), int(op[3])) not in board.occupied)]
            trial = resolved(defense, candidate.offense_ops)
            if trial.n_mobiles > 0:
                candidate.defense_ops = defense
                candidate.label += "+corridor_new_build_hold"

        requested = sorted({(int(op[2]), int(op[3]))
                            for candidate in candidates for op in candidate.offense_ops
                            if op[0] == "deploy" and op[1] in (PI, EI)})
        occupied = {(int(s.x), int(s.y)) for s in board.my_structs}
        blocked = [spawn for spawn in requested
                   if spawn in occupied or path_length(occupied, spawn) is None]
        # A blocked scout row must not veto a separate, already legal and
        # positively feasible demolisher siege.  Open a corridor only when no
        # catalogue row can actually make live progress this turn.
        live_mobile_candidate = False
        for candidate in candidates:
            if not any(op[0] == "deploy" and op[1] in (PI, EI)
                       for op in candidate.offense_ops):
                continue
            prep = resolved(candidate.defense_ops, candidate.offense_ops)
            if prep.n_mobiles <= 0:
                continue
            if any(route[2] > 0.0 for route in self._prepared_route_metrics(board, prep)):
                live_mobile_candidate = True
                break
        if not self._reserved_attack_corridor and blocked and not live_mobile_candidate:
            # Offer one explicit release row, but retain the closed hold rows.  A one-ply matrix
            # must never be allowed to turn a future mobility benefit into a mandatory present
            # defensive sacrifice (self-play showed that forced cut loses a 30-0 fortress).
            hypothetical = set(occupied)
            planned = set()
            for _ in range(2):
                still_blocked = [spawn for spawn in blocked
                                 if path_length(hypothetical, spawn) is None]
                if not still_blocked:
                    break
                choices = []
                for struct in board.my_structs:
                    tile = (int(struct.x), int(struct.y))
                    if tile not in hypothetical:
                        continue
                    lengths = [path_length(hypothetical - {tile}, spawn)
                               for spawn in still_blocked]
                    opened = sum(length is not None for length in lengths)
                    if opened <= 0:
                        continue
                    type_rank = {FF: 0, EF: 1, DF: 2}.get(int(struct.t), 3)
                    path_total = sum(length for length in lengths if length is not None)
                    choices.append((type_rank, bool(struct.up), -opened, path_total,
                                    int(struct.y), int(struct.x), tile))
                if not choices:
                    break
                tile = min(choices)[-1]
                planned.add(tile)
                hypothetical.discard(tile)
            if planned:
                # Preserve the whole path exposed by the release, not merely
                # the wall removed this turn.  Otherwise the selected release
                # can immediately rebuild adjacent cells and leave every later
                # catalogue attack trapped behind its own fortress again.
                release_corridor = set(planned)
                for spawn in sorted(set(blocked)):
                    if path_length(hypothetical, spawn) is None:
                        continue
                    release_corridor.update(
                        (int(x), int(y)) for x, y in lanes.scout_path(hypothetical, spawn)
                        if int(y) < 14)
                release_min_mp = finite_number(
                    self.params.offense.get("corridor_release_min_mp", 20.0),
                    20.0, lower=4.0, upper=mobile_cap(self.params))
                quiet_turns = int(board.turn) - int(getattr(
                    self, "_last_enemy_breach_turn", -10000))
                if board.my_mp >= release_min_mp and quiet_turns >= 3:
                    # With a real wave banked, make demolition a one-turn commitment.  Removal
                    # remains pending during this action phase, so it does not weaken the current
                    # defense; the following turn attacks through the opening and then releases
                    # the reservation so the fortress can rebuild it.
                    removals = [("rm", None, x, y) for x, y in sorted(planned)]
                    for candidate in candidates:
                        defense = [op for op in candidate.defense_ops
                                   if not (len(op) >= 4
                                           and (int(op[2]), int(op[3])) in release_corridor)]
                        candidate.defense_ops = removals + defense
                        candidate.offense_ops = [
                            op for op in candidate.offense_ops
                            if op[0] != "deploy" or op[1] not in (PI, EI, SI)
                        ]
                        candidate.corridor_release_tiles = set(release_corridor)
                        candidate.label += "+forced_corridor_release"
                    return
                source = next((candidate for candidate in candidates
                               if any(op[0] == "deploy" and op[1] in (PI, EI)
                                      and (int(op[2]), int(op[3])) in blocked
                                      for op in candidate.offense_ops)), candidates[0])
                defense = [op for op in source.defense_ops
                           if not (len(op) >= 4
                                   and (int(op[2]), int(op[3])) in release_corridor)]
                removals = [("rm", None, x, y) for x, y in sorted(planned)]
                release = Candidate(removals + defense,
                                    [op for op in source.offense_ops
                                     if not (op[0] == "deploy" and op[1] in (PI, EI))],
                                    source.label + "+optional_corridor_release")
                release.corridor_release_tiles = set(release_corridor)
                candidates.insert(0, release)
                for candidate in candidates[1:]:
                    before = len(candidate.offense_ops)
                    candidate.offense_ops = [
                        op for op in candidate.offense_ops
                        if not (op[0] == "deploy" and op[1] in (PI, EI)
                                and (int(op[2]), int(op[3])) in blocked)
                    ]
                    if len(candidate.offense_ops) != before:
                        candidate.label += "+sealed_hold"

        reserved = {(int(x), int(y)) for x, y in self._reserved_attack_corridor}
        if not reserved:
            return
        waiting = any((int(struct.x), int(struct.y)) in reserved
                      for struct in board.my_structs)
        for candidate in candidates:
            kept = [op for op in candidate.defense_ops
                    if not (len(op) >= 4 and (int(op[2]), int(op[3])) in reserved)]
            removable = []
            for struct in board.my_structs:
                tile = (int(struct.x), int(struct.y))
                if tile in reserved and not bool(struct.rm):
                    type_rank = {FF: 0, EF: 1, DF: 2}.get(int(struct.t), 3)
                    removable.append((type_rank, bool(struct.up),
                                      int(struct.y), int(struct.x), tile))
            # The inherited release path is strategically useful, but a
            # resumed/prefix-forced state can contain an entire rebuilt rail
            # inside that remembered path.  Never mark more than the original
            # two-cell release budget in one turn; this preserves the proven
            # live sequence while ruling out the observed 17-structure
            # self-demolition cascade.
            removals = [("rm", None, tile[0], tile[1])
                        for *_rank, tile in sorted(removable)[:2]]
            candidate.defense_ops = removals + kept
            if waiting and any(op[0] == "deploy" and op[1] in (PI, EI)
                               for op in candidate.offense_ops):
                candidate.offense_ops = [op for op in candidate.offense_ops
                                         if not (op[0] == "deploy" and op[1] in (PI, EI))]
                candidate.label += "+corridor_release_hold"

    def _record_corridor_choice(self, candidate, prep):
        """Persist a chosen demolition, then allow rebuilding after the routed attack."""
        door_action = getattr(candidate, "door_cycle_action", None)
        if door_action == "arm":
            self._reserved_attack_corridor = set(self.ELITE_DOOR_TILES)
            self._elite_door_armed = True
            self._elite_door_close_next = False
            self._elite_door_post_fire_conversion_used = False
            return
        if door_action == "fire":
            self._reserved_attack_corridor.clear()
            self._elite_door_armed = False
            self._elite_door_close_next = True
            self._elite_door_post_fire_conversion_used = (
                getattr(candidate, "door_cycle_unit", None) == PI)
            self._elite_door_last_fire_turn = int(candidate.door_cycle_turn)
            self._elite_door_route_key = getattr(candidate, "door_route_key", None)
            self._elite_door_spawn = getattr(candidate, "door_spawn", None)
            return
        if door_action == "convert":
            self._reserved_attack_corridor.clear()
            self._elite_door_armed = False
            self._elite_door_close_next = True
            self._elite_door_post_fire_conversion_used = True
            self._elite_door_last_fire_turn = int(candidate.door_cycle_turn)
            self._elite_door_route_key = getattr(candidate, "door_route_key", None)
            self._elite_door_spawn = getattr(candidate, "door_spawn", None)
            return
        if door_action == "close":
            self._reserved_attack_corridor.clear()
            self._elite_door_armed = False
            self._elite_door_close_next = True
            self._elite_door_post_fire_conversion_used = True
            self._elite_door_route_key = None
            self._elite_door_spawn = None
            return
        if door_action == "wait":
            self._reserved_attack_corridor = set(self.ELITE_DOOR_TILES)
            self._elite_door_armed = True
            return
        previously_open = bool(self._reserved_attack_corridor)
        newly_released = set(getattr(candidate, "corridor_release_tiles", set()))
        self._reserved_attack_corridor.update(newly_released)
        scouts_attacked = any(op[0] == "deploy" and op[1] == PI
                              for op in getattr(prep, "ops", []))
        # Enemy-edge demolisher siege may require multiple turns. Keep our corridor reserved
        # through those waves; restore the fortress only after scouts use the resulting breach.
        if previously_open and scouts_attacked and not newly_released:
            self._reserved_attack_corridor.clear()

    def _failed_scout_recommit_due(self, board):
        """Combine a failed half-commit with the bank already available next turn."""
        prior = int(board.turn) - 1
        cost = finite_number(board.cfg.stat(PI, False).cost_mp, 0.0, lower=0.0)
        affordable = min(mobile_cap(self.params), int(board.my_mp // cost)) if cost > 0 else 0
        if prior > self._last_scout_failure_checked:
            self._last_scout_failure_checked = prior
            spawned = bounded_count(self._our_mobile_spawns.get(prior, {}).get(PI, 0), 4096)
            breached = bounded_count(self._our_breach_by_turn.get(prior, {}).get(PI, 0), 4096)
            died = bounded_count(self._our_mobile_deaths.get(prior, {}).get(PI, 0), 4096)
            doubled = min(mobile_cap(self.params), 2 * spawned)
            # This targets the observed 10+10 pathology: a partial cannon leaves enough MP to
            # afford roughly 20 on the following turn, but would otherwise half-commit again.
            # Do not turn an early all-in probe into a 15-turn reserve; self-play showed that
            # surrendering that much initiative is far more costly than the larger wave gains.
            if (spawned >= 4 and breached == 0 and died >= spawned
                    and affordable >= spawned):
                self._scout_recommit_target = max(
                    self._scout_recommit_target,
                    doubled)
            # All-in waves leave no bank, so they escape the half-commit rule
            # above and can dribble into a sealed wall forever.  Two
            # consecutive zero-breach all-ins (n=2) raise the next wave's
            # floor to 1.25x the failed size — capped at a bank the decayed
            # economy can actually reach, so the reserve can never become the
            # passive-death pathology the doubling rule already avoids.
            if (spawned >= 8 and breached == 0 and died >= spawned
                    and affordable < spawned):
                self._allin_scout_failures += 1
                self._allin_failed_size = max(self._allin_failed_size, spawned)
                if self._allin_scout_failures >= 2:
                    income = finite_number(
                        self.simcfg.mp_income(board.turn), 0.0, lower=0.0)
                    reachable = max(spawned + 2, int(3.5 * income))
                    escalated = min(mobile_cap(self.params), reachable,
                                    (self._allin_failed_size * 5 + 3) // 4)
                    self._scout_recommit_target = max(
                        self._scout_recommit_target, escalated)
            elif breached > 0:
                self._allin_scout_failures = 0
                self._allin_failed_size = 0
        if self._scout_recommit_target <= 0:
            return False
        return affordable < self._scout_recommit_target

    def _apply_failed_scout_bank(self, candidates, board):
        self._failed_scout_recommit_due(board)
        target = bounded_count(self._scout_recommit_target, mobile_cap(self.params))
        if target <= 0:
            return
        cost = finite_number(board.cfg.stat(PI, False).cost_mp, 0.0, lower=0.0)
        affordable = min(mobile_cap(self.params), int(board.my_mp // cost)) if cost > 0 else 0
        for candidate in candidates:
            committed = sum(bounded_count(op[4], mobile_cap(self.params))
                            for op in candidate.offense_ops
                            if op[0] == "deploy" and op[1] == PI and len(op) >= 5)
            # Reserve MP, not merely scouts: spending the bank on demos/interceptors prevents
            # the doubled recommit from ever materializing.  Until a row commits at least the
            # target scout count, its whole mobile action is converted to a hold.  Full all-in
            # scout rows remain available once affordable.
            if committed >= target:
                continue
            if affordable >= target and committed > 0:
                # Cannon rows intentionally commit only part of the affordable scouts.  Promote
                # such a row to the learned recommit floor instead of deadlocking behind its
                # normal half-commit parameter.  Non-scout mobile ops are removed so the resolver
                # can actually afford the promised scout count.
                remaining = target
                scout_ops = sum(1 for op in candidate.offense_ops
                                if op[0] == "deploy" and op[1] == PI and len(op) >= 5)
                rewritten = []
                seen = 0
                for op in candidate.offense_ops:
                    if op[0] == "deploy" and op[1] == PI and len(op) >= 5:
                        seen += 1
                        if seen == scout_ops:
                            count = remaining
                        else:
                            later = scout_ops - seen
                            proportional = int(round(target * bounded_count(
                                op[4], mobile_cap(self.params)) / max(1, committed)))
                            count = min(remaining - later, max(1, proportional))
                        remaining -= count
                        rewritten.append((op[0], op[1], op[2], op[3], count))
                    elif op[0] != "deploy" or op[1] not in (PI, EI, SI):
                        rewritten.append(op)
                candidate.offense_ops = rewritten
                candidate.label += "+scout_recommit"
                continue
            before = len(candidate.offense_ops)
            candidate.offense_ops = [op for op in candidate.offense_ops
                                     if op[0] != "deploy"
                                     or op[1] not in (PI, EI, SI)]
            if len(candidate.offense_ops) != before:
                candidate.label += "+scout_rebank"

    @staticmethod
    def _base_turret_range_preferred(board, profile):
        base = board.cfg.stat(DF, False)
        upgraded = board.cfg.stat(DF, True)
        demo_hp = board.cfg.stat(EI, False).health
        return (upgraded.attack_range + 1.0e-9 < base.attack_range
                and base.dmg_mobile + 1.0e-9 >= demo_hp)

    @staticmethod
    def _without_turret_upgrades(ops, board):
        types = {(int(s.x), int(s.y)): int(s.t) for s in board.my_structs}
        kept = []
        for op in ops:
            if op[0] == "build":
                types[(int(op[2]), int(op[3]))] = int(op[1])
            if (op[0] == "upg"
                    and types.get((int(op[2]), int(op[3]))) == DF):
                continue
            kept.append(op)
        return kept

    def _update_own_attrition(self, board):
        """Take the sole settled own-structure snapshot for this search turn."""
        if self.attrition_memory is None:
            self.attrition_memory = OwnStationaryAttritionMemory(board.cfg)
        door_active = bool(
            self._elite_door_armed
            or self._elite_door_close_next
            or set(self.ELITE_DOOR_TILES) & set(self._reserved_attack_corridor))
        ignored = set(self.ELITE_DOOR_TILES) if door_active else set()
        ignored.update(getattr(self, "_selected_removal_ignores", {}))
        updated = self.attrition_memory.update(board, ignored_tiles=ignored)
        if updated:
            # Preserve suppression for the config's removal delay.  Absence or
            # a changed construction hint establishes the new baseline early;
            # the bounded expiry handles engines that retain the original piece.
            by_tile = {(int(s.x), int(s.y)): s for s in board.my_structs}
            kept = {}
            for tile, row in self._selected_removal_ignores.items():
                _selected, expiry, _unit, hint = row
                struct = by_tile.get(tile)
                same_identity = bool(
                    struct is not None
                    and (hint is None
                         or int(getattr(struct, "hint", -1)) == hint))
                if same_identity and int(board.turn) <= int(expiry):
                    kept[tile] = row
            self._selected_removal_ignores = kept
        return updated

    def _remember_selected_removals(self, board, prep):
        """Persist chosen own removals until the next settled board snapshot."""
        rows = dict(getattr(self, "_selected_removal_ignores", {}))
        turn = int(board.turn)
        by_tile = {(int(s.x), int(s.y)): s for s in board.my_structs}
        for op in getattr(prep, "ops", ()):
            if op[0] != "rm" or len(op) < 4:
                continue
            tile = int(op[2]), int(op[3])
            struct = by_tile.get(tile)
            unit = (int(op[1]) if op[1] is not None
                    else int(getattr(struct, "t", FF)))
            stat = board.cfg.stat(
                unit, bool(getattr(struct, "up", False)))
            delay = max(0, min(64, bounded_count(
                getattr(stat, "turns_to_remove", 1), 64)))
            hint = (int(getattr(struct, "hint", -1))
                    if struct is not None else None)
            rows[tile] = (turn, turn + delay, unit, hint)
        if len(rows) > 64:
            keep = sorted(
                rows, key=lambda tile: (rows[tile][0], tile), reverse=True)[:64]
            rows = {tile: rows[tile] for tile in keep}
        self._selected_removal_ignores = rows

    def _demo_route_shelf_ops(self, board):
        """Persist compact base-range depth after repeated material pressure.

        Waiting for the first breach was falsified by the captured full-match
        attacks: one released packet can score five to nine points before a
        reactive shelf exists.  This is not a lane forecast.  Two already
        observed material waves buy a small central backstop; only settled
        breaches or scout-dominant repeated pressure select the side shelves.
        """
        occupied = {(int(x), int(y)) for x, y in board.occupied}
        material_waves = sum(
            sum(bounded_count(count, 4096) for count in by_type.values()) >= 8
            for old_turn, by_type in getattr(self, "_opp_mobile_spawns", {}).items()
            if int(old_turn) < int(board.turn))
        total_breaches = sum(
            bounded_count(count, 4096)
            for by_type in self._enemy_breach_counts.values()
            for count in by_type.values())
        scout_total = sum(
            bounded_count(by_type.get(PI, 0), 4096)
            for old_turn, by_type in getattr(self, "_opp_mobile_spawns", {}).items()
            if int(old_turn) < int(board.turn))
        other_total = sum(
            bounded_count(by_type.get(EI, 0), 4096)
            + bounded_count(by_type.get(SI, 0), 4096)
            for old_turn, by_type in getattr(self, "_opp_mobile_spawns", {}).items()
            if int(old_turn) < int(board.turn))
        scout_pressure = (material_waves >= 2
                          and scout_total >= 2 * max(1, other_total))
        if material_waves >= 2 or total_breaches > 0:
            self._demo_depth_latched = True
        if not bool(getattr(self, "_demo_depth_latched", False)):
            return []

        left_breaches = sum(
            bounded_count(count, 4096)
            for tile, by_type in self._enemy_breach_counts.items()
            if int(tile[0]) <= 13
            for count in by_type.values())
        right_breaches = sum(
            bounded_count(count, 4096)
            for tile, by_type in self._enemy_breach_counts.items()
            if int(tile[0]) >= 14
            for count in by_type.values())
        sides = getattr(self, "_route_shelf_sides", None)
        if sides is None:
            sides = self._route_shelf_sides = set()
        if scout_pressure:
            sides.update(("left", "right"))
        if left_breaches >= 3:
            sides.add("left")
        if right_breaches >= 3:
            sides.add("right")
        if sides == {"left", "right"}:
            self._demo_route_shelf_side = "both"
        elif sides:
            self._demo_route_shelf_side = next(iter(sides))

        shelf = [(14, 10), (14, 9)]
        rear_upgrade_tiles = []
        if "left" in sides:
            left_shelf = [(11, 11), (12, 11), (13, 11), (14, 11),
                          (12, 10), (13, 10)]
            shelf.extend(left_shelf)
            if scout_pressure:
                rear_upgrade_tiles.extend(left_shelf)
        if "right" in sides:
            right_shelf = [(17, 11), (18, 11), (19, 11), (20, 11),
                           (18, 10), (19, 10)]
            shelf.extend(right_shelf)
            if scout_pressure:
                rear_upgrade_tiles.extend(right_shelf)
        ops = [("build", DF, x, y) for x, y in shelf
               if (x, y) not in occupied]
        own_by_tile = {(int(s.x), int(s.y)): s for s in board.my_structs}
        for x, y in rear_upgrade_tiles:
            current = own_by_tile.get((x, y))
            if ((x, y) not in occupied
                    or (current is not None and int(current.t) == DF
                        and not bool(getattr(current, "up", False)))):
                ops.append(("upg", None, x, y))
        return ops

    def _attrition_reinforcement_ops(self, board):
        """Rebuild and deepen one repeatedly damaged region before it leaks.

        Only Destructors are added: the existing turret rail is repaired rather
        than replaced by a wall.  All operations remain ordinary resolver input,
        so live config SP prices and legality are still the final authority.
        """
        memory = self.attrition_memory
        if memory is None:
            return []
        hot = memory.hot_regions()
        if not hot:
            return []
        region = hot[0]
        present = {
            (int(s.x), int(s.y)): s for s in board.my_structs
            if not bool(getattr(s, "rm", False))
        }
        occupied = {(int(x), int(y)) for x, y in board.occupied}
        base = board.cfg.stat(DF, False)
        base_range = finite_number(
            getattr(base, "attack_range", 0.0), 0.0, lower=0.0)
        layer_limit = max(1, min(8, int(math.ceil(base_range / 2.0))))
        door_active = bool(
            self._elite_door_armed
            or self._elite_door_close_next
            or set(self.ELITE_DOOR_TILES) & set(self._reserved_attack_corridor))
        forbidden = set(self.ELITE_DOOR_TILES) if door_active else set()

        planned = []
        for op in fortress_plan():
            if op[0] != "build" or op[1] != DF:
                continue
            tile = int(op[2]), int(op[3])
            if memory.sector_for(tile) == region:
                planned.append(tile)
        rebuild_tiles = [
            tile for tile in planned
            if tile not in occupied and tile not in forbidden
        ][:layer_limit]

        recent = list(memory.recent_tiles(region))
        front_y = max(
            (int(op[3]) for op in fortress_plan()
             if op[0] == "build" and op[1] == DF),
            default=13)
        hot_front = []
        for tile in recent + rebuild_tiles:
            if tile[1] == front_y and tile not in hot_front:
                hot_front.append(tile)
        for tile, struct in sorted(present.items()):
            if (int(struct.t) != DF or tile[1] != front_y
                    or memory.sector_for(tile) != region):
                continue
            full = finite_number(
                board.cfg.full_hp(DF, bool(getattr(struct, "up", False))),
                0.0, lower=0.0)
            hp = finite_number(getattr(struct, "hp", 0.0), 0.0, lower=0.0)
            if full > 0.0 and hp <= 0.55 * full and tile not in hot_front:
                hot_front.append(tile)

        depth_tiles = []
        reserved = occupied | set(rebuild_tiles) | forbidden
        for x, y in hot_front:
            # Walk inward until the first empty depth cell.  A healthy second
            # rail at y-1 is coverage, not a reason to stop reinforcing: exact
            # hand states often had that rail intact while repeated waves kept
            # deleting the same front sector.
            for depth in range(1, max(2, int(math.ceil(base_range))) + 1):
                backing = (x, y - depth)
                if (backing[1] < 0 or 13 - backing[1] > backing[0]
                        or backing[0] > 14 + backing[1]
                        or backing in reserved):
                    continue
                depth_tiles.append(backing)
                reserved.add(backing)
                break
            if len(depth_tiles) >= layer_limit:
                break
        return ([('build', DF, x, y) for x, y in rebuild_tiles]
                + [('build', DF, x, y) for x, y in depth_tiles])

    def _breach_reinforcement_ops(self, board):
        """Prioritize local firepower only after the same endpoint repeatedly leaks."""
        confirmed = []
        for tile, by_type in self._enemy_breach_counts.items():
            total = sum(bounded_count(number, 4096) for number in by_type.values())
            recurrent = len(self._enemy_breach_turns.get(tile, set())) >= 2
            catastrophic = total >= 8
            x, y = int(tile[0]), int(tile[1])
            if total >= 3 and y >= 4 and (recurrent or catastrophic):
                unit_type = max(by_type, key=lambda t: bounded_count(by_type[t], 4096))
                confirmed.append((total, (x, y), int(unit_type)))
        if not confirmed:
            return []

        # One endpoint at a time keeps the correction cheap and lets a changed path produce fresh
        # evidence before the stationary layout grows again.
        _total, breach, unit_type = max(confirmed, key=lambda item: (item[0], item[1]))
        bx, by = breach
        base = board.cfg.stat(DF, False)
        upgraded = board.cfg.stat(DF, True)
        planned = {(int(op[2]), int(op[3])) for op in fortress_plan() if op[0] == "build"}
        planned_turrets = {(int(op[2]), int(op[3])) for op in fortress_plan()
                           if op[0] == "build" and op[1] == DF}
        planned_walls = {(int(op[2]), int(op[3])) for op in fortress_plan()
                         if op[0] == "build" and op[1] == FF}
        reserved = {(int(x), int(y)) for x, y in self._reserved_screen_edges}

        def legal(x, y):
            return 0 <= y < 14 and 13 - y <= x <= 14 + y

        # Maintain the closest planned core turrets before adding bounded local coverage.
        core = sorted(
            (tile for tile in planned_turrets
             if (tile[0] - bx) ** 2 + (tile[1] - by) ** 2 <= base.attack_range ** 2),
            key=lambda tile: ((tile[0] - bx) ** 2 + (tile[1] - by) ** 2,
                              -tile[1], tile[0]))[:3]

        core_walls = sorted(
            (tile for tile in planned_walls
             if (tile[0] - bx) ** 2 + (tile[1] - by) ** 2 <= base.attack_range ** 2),
            key=lambda tile: ((tile[0] - bx) ** 2 + (tile[1] - by) ** 2,
                              -tile[1], tile[0]))[:4]

        # A corner leak can require a route anchor just beyond direct endpoint range.
        # Replay counterfactuals show why this must stay a base turret: at five columns
        # inward its 4.5 range covers the approach and changes the route, while the
        # upgraded 3.5-range variant does neither job reliably.  Gate it on confirmed
        # corner damage so ordinary fortress geometry is unchanged.
        route_anchor = []
        if by == 13 and bx in (0, 27):
            inward = max(1, int(math.ceil(base.attack_range)))
            anchor = (bx + inward if bx == 0 else bx - inward, by)
            if (legal(anchor[0], anchor[1])
                    and anchor not in planned and anchor not in reserved):
                route_anchor.append(("build", DF, anchor[0], anchor[1]))

        replacements = []
        if self._safe_stationary_repair_window(board, unit_type):
            wall_by_tile = {(int(s.x), int(s.y)): s for s in board.my_structs
                            if s.t == FF}
            for x, y in core_walls:
                struct = wall_by_tile.get((x, y))
                if struct is None:
                    continue
                full = finite_number(board.cfg.full_hp(FF, bool(struct.up)), 0.0,
                                     lower=0.0)
                hp = finite_number(struct.hp, 0.0, lower=0.0)
                if full > 0.0 and hp <= 0.45 * full:
                    replacements.append(("rm", None, x, y))
            damaged_turrets = []
            for struct in board.my_structs:
                if struct.t != DF:
                    continue
                distance2 = (int(struct.x) - bx) ** 2 + (int(struct.y) - by) ** 2
                if distance2 > base.attack_range ** 2:
                    continue
                full = finite_number(board.cfg.full_hp(DF, bool(struct.up)), 0.0,
                                     lower=0.0)
                hp = finite_number(struct.hp, 0.0, lower=0.0)
                if full > 0.0 and hp <= 0.55 * full:
                    damaged_turrets.append((hp / full, distance2,
                                            int(struct.x), int(struct.y)))
            for _fraction, _distance2, x, y in sorted(damaged_turrets)[:3]:
                replacements.append(("rm", None, x, y))

        # An early catastrophic leak can arrive before the core's support diagonal exists.
        # Spending the next dozen SP on a full local turret cluster permanently starves that
        # shield economy and can turn an otherwise winnable damage race into passive banking.
        # Safe repairs remain immediate.  Even the replay-proven corner anchor waits for this
        # small maturity floor: spending its two SP one turn too early can remove the fourth
        # support (and the shield breakpoint) from an otherwise lethal counterattack.
        upgraded_support = any(
            int(struct.t) == EF and bool(getattr(struct, "up", False))
            for struct in board.my_structs)
        front_guns = sum(
            int(struct.t) == DF and int(struct.y) == 13
            and 1 <= int(struct.x) <= 26
            for struct in board.my_structs)
        # The old v92 maturity proxy was four supports.  This candidate caps
        # support count at two, so that predicate could never become true and
        # silently disabled first-catastrophe reinforcement.  The replay rail's
        # equivalent maturity is an upgraded door support plus most of the
        # first cannon row; both are observable live state.
        mature_core = upgraded_support and front_guns >= 12
        breach_turns = self._enemy_breach_turns.get(breach, set())
        recurrent = len(breach_turns) >= 2
        if unit_type == PI:
            fresh = bool(breach_turns) and max(breach_turns) == int(board.turn) - 1
            if recurrent or (fresh and mature_core):
                self._reinforcement_armed_tiles.add(breach)
            if breach not in self._reinforcement_armed_tiles:
                return replacements

        # Add bounded layered depth on previously unused tiles. Its radius is derived
        # solely from the observed endpoint and live attack range, not a fixed lane macro.
        radius = max(1, int(math.ceil(base.attack_range)))
        possibilities = []
        for y in range(max(0, by - radius), min(13, by + 1) + 1):
            for x in range(max(0, bx - radius), min(27, bx + radius) + 1):
                distance2 = (x - bx) ** 2 + (y - by) ** 2
                if ((x, y) != breach and legal(x, y)
                        and distance2 <= base.attack_range ** 2
                        and (x, y) not in planned
                        and (x, y) not in reserved):
                    possibilities.append((distance2, -y, abs(x - 13.5), x, y))
        positions = [(item[3], item[4]) for item in sorted(possibilities)[:5]]
        ops = replacements + [("build", DF, x, y) for x, y in core]
        ops += route_anchor
        ops += [("build", FF, x, y) for x, y in core_walls]
        ops += [("upg", None, x, y) for x, y in core_walls]
        ops += [("build", DF, x, y) for x, y in positions]

        # Upgrade only when the actual breaching unit survives base damage but not upgraded
        # damage. Exact-config demolishers stay on the longer-ranged base turret.
        if unit_type in (PI, EI, SI):
            hp = board.cfg.stat(unit_type, False).health
            if base.dmg_mobile + 1.0e-9 < hp <= upgraded.dmg_mobile + 1.0e-9:
                inward = max(1, int(math.ceil(base.attack_range)))
                route_anchors = {(inward, 13), (27 - inward, 13)}
                turrets = [
                    s for s in board.my_structs
                    if (s.t == DF and not s.up
                        and (int(s.x), int(s.y)) not in route_anchors)
                ]
                turrets.sort(key=lambda s: ((int(s.x) - bx) ** 2 + (int(s.y) - by) ** 2,
                                            -int(s.y), int(s.x)))
                for struct in turrets[:3]:
                    ops.append(("upg", None, int(struct.x), int(struct.y)))
        return ops

    def _front_damage_cover_ops(self, board):
        """Put base-range depth behind low front guns before static expansion.

        This is deliberately cover, not a speculative removal.  Replacing the
        damaged gun immediately would advertise a one-turn hole to a banked
        opponent.  Once the backing gun exists, the inherited safe-window
        repair logic may replace it when actual cadence evidence permits.
        """
        present = {(int(struct.x), int(struct.y))
                   for struct in board.my_structs
                   if not bool(getattr(struct, "rm", False))}
        front = [
            struct for struct in board.my_structs
            if (int(struct.t) == DF and int(struct.y) == 13
                and 1 <= int(struct.x) <= 26
                and not bool(getattr(struct, "rm", False)))
        ]
        damaged = []
        for struct in front:
            x = int(struct.x)
            backing = (x, 12)
            if backing in present or backing in self.ELITE_DOOR_TILES:
                continue
            full = finite_number(
                board.cfg.full_hp(DF, bool(getattr(struct, "up", False))),
                0.0, lower=0.0)
            hp = finite_number(getattr(struct, "hp", 0.0), 0.0, lower=0.0)
            if full > 0.0 and hp <= 0.55 * full:
                damaged.append((hp / full, x))
        return [("build", DF, x, 12) for _fraction, x in sorted(damaged)[:2]]

    def _safe_stationary_repair_window(self, board, unit_type):
        """Allow one-turn replacement only between demonstrated, separated waves."""
        waves = []
        for turn, row in sorted(self._opp_mobile_spawns.items()):
            if int(turn) >= int(board.turn):
                continue
            if bounded_count(row.get(unit_type, 0), 4096) > 0:
                waves.append(int(turn))
        if len(waves) < 2:
            return False
        interval = waves[-1] - waves[-2]
        since = int(board.turn) - waves[-1]
        return interval >= 3 and 1 <= since < interval - 1

    def _reserve_mobile_screen_tiles(self, ops, board):
        """Keep observed-path mobile edges open, removing an existing structure once."""
        reserved = {(int(x), int(y)) for x, y in self._reserved_screen_edges}
        kept = [op for op in ops
                if not (len(op) >= 4 and (int(op[2]), int(op[3])) in reserved)]
        removals = []
        for struct in board.my_structs:
            tile = (int(struct.x), int(struct.y))
            if tile in reserved and not bool(getattr(struct, "rm", False)):
                removals.append(("rm", None, tile[0], tile[1]))
        return removals + kept

    @staticmethod
    def _refined_defense_ops(ops):
        """Guarantee an upgraded flank core before the long fortress build queue.

        Keep the Edge5 build isolated to its observable expert mode. Prefixing that expensive
        specialist fortress onto every row consumes the opening 40 SP and regresses shield-heavy
        opponents before any evidence for Edge5 has been observed.
        """
        prefix = [
            ("build", FF, 0, 13), ("build", FF, 27, 13), ("build", FF, 26, 13),
            ("build", DF, 3, 10), ("upg", None, 3, 10),
            ("build", DF, 4, 10), ("upg", None, 4, 10),
            ("build", DF, 25, 11), ("upg", None, 25, 11),
            ("build", DF, 26, 12), ("upg", None, 26, 12),
        ]
        # Preserve the two legal mobile-defense edges used by the adaptive scout screen.
        screen_edges = {(4, 9), (23, 9)}
        tail = [op for op in ops
                if not (len(op) >= 4 and (op[2], op[3]) in screen_edges)]
        return prefix + tail

    @staticmethod
    def _edge5_defense_ops():
        # Retain the expert's detector without retaining its obsolete structure
        # policy.  The prior body built 29 walls and 9 supports, bypassing every
        # normal cap.  Any diagnostic/direct caller now receives the same
        # turret-dominant rail and base-range overflow as the live controller.
        return list(fortress_plan()) + list(sp_overflow_plan())

    @staticmethod
    def _balanced_sector_scout_mode(board, profile):
        scouts = bounded_count(profile.get(PI, 0), 4096)
        non_scouts = (bounded_count(profile.get(EI, 0), 4096)
                      + bounded_count(profile.get(SI, 0), 4096))
        if scouts < 10 or scouts < 2 * max(1, non_scouts):
            return False
        turret_count = sum(1 for struct in board.opp_structs if struct.t == DF)
        if turret_count > 16:
            return False
        sectors = [False, False, False, False]
        for struct in board.opp_structs:
            if struct.t == DF:
                sectors[min(3, max(0, int(struct.x) // 7))] = True
        return all(sectors)

    def _edge5_expert_active(self, board, profile):
        if not self._edge5_expert_mode:
            self._edge5_expert_mode = self._balanced_sector_scout_mode(board, profile)
        return self._edge5_expert_mode

    def _edge5_expert_candidates(self, board):
        defense = self._edge5_defense_ops()
        threshold = 9 + int(self.waves_fired)
        if board.my_mp + 1.0e-9 < threshold:
            return [Candidate(defense, [], "edge5_expert_hold")]
        count = min(2, mobile_cap(self.params), int(board.my_mp // max(
            1.0e-9, finite_number(board.cfg.stat(PI, False).cost_mp, 1.0,
                                   lower=1.0e-9))))
        return [Candidate(defense, [("deploy", PI, 14, 0, count)],
                          "edge5_expert_probe")]

    @staticmethod
    def _demo_dominant_history(profile):
        scouts = bounded_count(profile.get(PI, 0), 4096)
        demos = bounded_count(profile.get(EI, 0), 4096)
        return demos >= 6 and demos >= max(1, scouts)

    @staticmethod
    def _dense_demo_mode(board, demo_dominant):
        turrets = sum(1 for s in board.opp_structs if s.t == DF)
        supports = sum(1 for s in board.opp_structs if s.t == EF)
        structures = len(board.opp_structs)
        # Two generic cases benefit from committing demolishers instead of feeding scout pokes:
        # a mobile history dominated by demolisher cannons behind a large fortress, or a visibly
        # shield-heavy turret formation.  No opponent identity or fixed turn is involved.
        return ((demo_dominant and turrets >= 4 and structures >= 14)
                or (supports >= 4 and turrets >= 4))

    def _banked_demo_cannon_history(self, board):
        """Separate sparse saved demolisher cannons from continuous one/two-unit dribbles."""
        turns = []
        waves = []
        for turn in sorted(self._opp_mobile_spawns):
            if int(turn) >= int(board.turn):
                continue
            row = self._opp_mobile_spawns[turn]
            demos = bounded_count(row.get(EI, 0), 4096)
            if demos <= 0:
                continue
            turns.append(int(turn))
            if demos >= 3:
                waves.append(int(turn))
        if len(waves) < 2:
            return False
        observed_horizon = max(1, int(board.turn))
        sparse = len(turns) * 2 <= observed_horizon + 1
        saved = any(b - a >= 3 for a, b in zip(waves, waves[1:]))
        return sparse and saved

    def _dense_demo_candidates(self, board, enemy_structs):
        cost = finite_number(board.cfg.stat(EI, False).cost_mp, 0.0, lower=0.0)
        if cost <= 0.0:
            return []
        count = min(mobile_cap(self.params), int(board.my_mp // cost))
        if count < 3:
            return []
        main, alt = _best_offense_lane(board, enemy_structs)
        variants = [Candidate(
            list(fortress_plan()),
            [("deploy", EI, int(main[0]), int(main[1]), count)],
            "refine_dense_demo_cannon")]
        if tuple(alt) != tuple(main):
            variants.append(Candidate(
                list(fortress_plan()),
                [("deploy", EI, int(alt[0]), int(alt[1]), count)],
                "refine_dense_demo_cannon_alt"))
            left = count // 2
            right = count - left
            variants.append(Candidate(
                list(fortress_plan()),
                [("deploy", EI, int(main[0]), int(main[1]), left),
                 ("deploy", EI, int(alt[0]), int(alt[1]), right)],
                "refine_dense_demo_cannon_split"))
        return variants

    def _dense_demo_candidate(self, board, enemy_structs):
        """Compatibility helper for focused tests and downstream strategy experiments."""
        variants = self._dense_demo_candidates(board, enemy_structs)
        return variants[0] if variants else None

    def _adaptive_demo_screen_candidate(self, board):
        if self._mobile_screen_demonstrably_ineffective(EI):
            return None
        observed = []
        for turn in sorted(self._opp_mobile_spawns):
            if int(turn) >= int(board.turn):
                continue
            row = self._opp_mobile_spawns[turn]
            demos = bounded_count(row.get(EI, 0), 4096)
            others = (bounded_count(row.get(PI, 0), 4096)
                      + bounded_count(row.get(SI, 0), 4096))
            if demos >= 1 and demos >= max(1, others):
                observed.append((int(turn), demos))
        if len(observed) < 2:
            return None
        if observed[-2][0] != int(board.turn) - 2 or observed[-1][0] != int(board.turn) - 1:
            return None

        si_cost = finite_number(board.cfg.stat(SI, False).cost_mp, 0.0, lower=0.0)
        si_damage = finite_number(board.cfg.stat(SI, False).dmg_mobile, 0.0, lower=0.0)
        demo_cost = finite_number(board.cfg.stat(EI, False).cost_mp, 0.0, lower=0.0)
        demo_hp = finite_number(board.cfg.stat(EI, False).health, 0.0, lower=0.0)
        if min(si_cost, si_damage, demo_cost, demo_hp) <= 0.0:
            return None
        expected = max(observed[-1][1], int(board.opp_mp // demo_cost))
        hits_per_demo = max(1, int(math.ceil(demo_hp / si_damage)))
        wanted = expected * hits_per_demo
        affordable = min(mobile_cap(self.params), int(board.my_mp // si_cost))
        count = min(affordable, wanted)
        if count < 1:
            return None

        tiles = screen_tiles((13, 27))
        offense = []
        for index, (x, y) in enumerate(tiles):
            number = count // len(tiles) + (1 if index < count % len(tiles) else 0)
            if number > 0:
                offense.append(("deploy", SI, x, y, number))
        if not offense:
            return None
        return Candidate(list(fortress_plan()), offense,
                         "observed_continuous_demo_screen")


    def _damaging_scout_breach_count(self):
        return sum(
            bounded_count(by_type.get(PI, 0), 4096)
            for tile, by_type in self._enemy_breach_counts.items()
            if (int(tile[1]) >= 4
                and (len(self._enemy_breach_turns.get(tile, set())) >= 2
                     or sum(by_type.values()) >= 8))
        )

    def _path_coverage_scout_screen_ops(self, board, count):
        """Spread screens across route phases that overlap the last observed scout path."""
        if self._damaging_scout_breach_count() < 3:
            return None
        observed = None
        for turn in sorted(self._opp_scout_path_tiles, reverse=True):
            if int(turn) < int(board.turn) and self._opp_scout_path_tiles[turn]:
                observed = set(self._opp_scout_path_tiles[turn])
                break
        if not observed:
            return None
        defense = self._without_turret_upgrades(
            list(self._breach_reinforcement_ops(board)) + list(fortress_plan()), board)
        walls = {(int(s.x), int(s.y)) for s in board.my_structs + board.opp_structs}
        walls.update((int(op[2]), int(op[3])) for op in defense if op[0] == "build")
        range2 = board.cfg.stat(SI, False).attack_range ** 2
        ranked = []
        for spawn in sorted(MY_EDGE):
            if spawn in walls:
                continue
            path = lanes.scout_path(walls, spawn)
            near = sum(1 for point in path
                       if min((point[0] - other[0]) ** 2 + (point[1] - other[1]) ** 2
                              for other in observed) <= range2)
            exact = len(set(path) & observed)
            ranked.append((-near, -exact, len(path), int(spawn[0]), int(spawn[1])))
        if not ranked:
            return None
        n_routes = min(6, int(count), len(ranked))
        routes = sorted(ranked)[:n_routes]
        offense = []
        for index, row in enumerate(routes):
            number = count // n_routes + (1 if index < count % n_routes else 0)
            if number > 0:
                offense.append(("deploy", SI, row[3], row[4], number))
        return offense if sum(op[4] for op in offense) == count else None

    def _optimized_scout_screen_ops(self, board, count, expected):
        """Use exact live-config rollouts to place screens after demonstrated damage."""
        if self._damaging_scout_breach_count() < 3:
            return None
        by_lane = None
        for turn in sorted(self._opp_scout_spawns, reverse=True):
            row = {tile: bounded_count(number, 4096)
                   for tile, number in self._opp_scout_spawns[turn].items()
                   if bounded_count(number, 4096) > 0}
            if row:
                by_lane = row
                break
        if not by_lane:
            return None
        lane_items = sorted(by_lane.items(), key=lambda item: (-item[1], item[0]))
        observed_total = sum(number for _tile, number in lane_items)
        if observed_total <= 0:
            return None

        def allocate(total):
            left = max(0, int(total))
            result = []
            for index, (tile, number) in enumerate(lane_items):
                if index == len(lane_items) - 1:
                    share = left
                else:
                    share = min(left, int(round(total * number / float(observed_total))))
                result.append((tile, share))
                left -= share
            return result

        screen_alloc = allocate(count)
        enemy_alloc = dict(allocate(expected))
        reinforcement = self._breach_reinforcement_ops(board)
        defense = self._without_turret_upgrades(
            list(reinforcement) + list(fortress_plan()), board)
        scout_hp = board.cfg.full_hp(PI, False)
        scout_cost = finite_number(board.cfg.stat(PI, False).cost_mp, 0.0, lower=0.0)
        chosen = {}
        for enemy_tile, screen_n in screen_alloc:
            enemy_n = bounded_count(enemy_alloc.get(enemy_tile, 0), 4096)
            if screen_n <= 0 or enemy_n <= 0:
                continue
            enemy_mobiles = [
                MSpec(int(enemy_tile[0]), int(enemy_tile[1]), PI, scout_hp, 2,
                      200000 + index)
                for index in range(enemy_n)
            ]
            best = None
            for tile in sorted(MY_EDGE):
                prep = resolve_my_plan(
                    board, defense, [("deploy", SI, int(tile[0]), int(tile[1]), screen_n)])
                if prep.n_mobiles != screen_n:
                    continue
                state = build_state(
                    board.turn, prep, board.my_hp, board.opp_hp, board.opp_structs,
                    enemy_mobiles, board.opp_sp,
                    max(0.0, board.opp_mp - enemy_n * scout_cost))
                _post, summary, _meta = simulate_action_phase_rs(
                    state, board.cfg, max_frames=200, safe=True)
                score = (finite_number(summary.get("p1_hp_delta", 1.0e9), 1.0e9),
                         bounded_count(summary.get("p2_breaches", 4096), 4096),
                         -finite_number(summary.get("p2_hp_delta", 0.0), 0.0),
                         int(tile[0]), int(tile[1]))
                if best is None or score < best[0]:
                    best = (score, (int(tile[0]), int(tile[1])))
            if best is None:
                return None
            chosen[best[1]] = chosen.get(best[1], 0) + screen_n
        if sum(chosen.values()) != count:
            return None
        return [("deploy", SI, x, y, number)
                for (x, y), number in sorted(chosen.items()) if number > 0]

    def _adaptive_scout_screen_candidate(self, board, profile):
        if self._mobile_screen_demonstrably_ineffective(PI):
            return None
        scouts = bounded_count(profile.get(PI, 0), 4096)
        non_scouts = (bounded_count(profile.get(EI, 0), 4096)
                      + bounded_count(profile.get(SI, 0), 4096))
        income = finite_number(self.simcfg.mp_income(board.turn), 0.0, lower=0.0)
        if scouts < 8 or scouts < 2 * max(1, non_scouts):
            return None
        # Do not burn interceptors on every turn of a long bank.  Once a genuinely large scout
        # wave has been observed, its launch size is an opponent-specific *behavioral* firing
        # frontier.  Screen only when the live bank has rebuilt to that frontier.
        # Eight scouts is already a material early rush in the live economy (while five-scout
        # dribbles remain below the gate).  Scaling by income keeps the same distinction later.
        large_floor = max(8, int(round(1.5 * income)))
        waves = []
        cadence_waves = []
        for turn in sorted(self._opp_mobile_spawns):
            if turn >= int(board.turn):
                continue
            row = self._opp_mobile_spawns[turn]
            n_scout = bounded_count(row.get(PI, 0), 4096)
            n_other = bounded_count(row.get(EI, 0), 4096) + bounded_count(row.get(SI, 0), 4096)
            if n_scout >= 8 and n_scout >= 2 * max(1, n_other):
                cadence_waves.append((int(turn), n_scout))
            if n_scout >= large_floor and n_scout >= 2 * max(1, n_other):
                waves.append((int(turn), n_scout))
        if len(waves) < 2:
            return None
        _last_large_turn, last_size = waves[-1]
        # Requiring the full previous launch size avoids firing a disposable screen one turn
        # early while the enemy bank is merely approaching its frontier.
        firing_frontier = max(8.0, float(last_size))
        frontier_key = (_last_large_turn, last_size)
        if frontier_key != self._adaptive_frontier_key:
            self._adaptive_frontier_key = frontier_key
            self._adaptive_frontier_crosses = 0
        if board.opp_mp + 1.0e-9 >= firing_frontier:
            self._adaptive_frontier_crosses += 1
        else:
            self._adaptive_frontier_crosses = 0
        # With two waves, the rebuilt bank is the best available recurrence signal.
        frontier_due = len(waves) == 2 and self._adaptive_frontier_crosses == 1
        # After at least three large waves, a short, stable launch cadence is itself evidence.
        # This catches opponents that deliberately vary wave size below the previous frontier.
        fast_cadence = False
        if len(cadence_waves) >= 2:
            intervals = [cadence_waves[i][0] - cadence_waves[i - 1][0]
                         for i in range(1, len(cadence_waves))]
            expected_interval = intervals[-1]
            expected_interval = max(2, expected_interval)
            last_turn = cadence_waves[-1][0]
            fast_cadence = (
                expected_interval <= 8
                and int(board.turn) - last_turn == expected_interval
                and board.opp_mp + 1.0e-9 >= max(8.0, 0.85 * last_size))
        if not (frontier_due or fast_cadence):
            return None
        cost = finite_number(board.cfg.stat(SI, False).cost_mp, 0.0, lower=0.0)
        if cost <= 0.0:
            return None
        affordable = min(mobile_cap(self.params), int(board.my_mp // cost))
        expected = int(board.opp_mp // max(
            1.0e-9, finite_number(board.cfg.stat(PI, False).cost_mp, 1.0, lower=1.0e-9)))
        wanted = expected
        if self._scout_defense_stable(board):
            wanted = max(4, int(round(0.65 * expected)))
        count = min(affordable, max(4, wanted))
        if count < 2:
            return None
        offense = self._path_coverage_scout_screen_ops(board, count)
        if offense is None:
            offense = self._optimized_scout_screen_ops(board, count, expected)
        if offense is None:
            tiles = self._observed_scout_screen_tiles()
            offense = []
            for index, (x, y) in enumerate(tiles):
                number = count // len(tiles) + (1 if index < count % len(tiles) else 0)
                if number > 0:
                    offense.append(("deploy", SI, x, y, number))
        if not offense:
            return None
        return Candidate(list(fortress_plan()), offense, "refine_banked_scout_screen")

    def _mobile_screen_demonstrably_ineffective(self, enemy_type):
        """Stop repeating a costly screen after none of its units ever fires.

        A breach is not required evidence here: if the stationary board stopped the
        wave while four or more interceptors contributed zero attacks, repeating that
        mobile placement still has no defensive value.
        """
        if self._mobile_screen_retired:
            return True
        for turn, spawned in self._our_si_spawns.items():
            if (bounded_count(spawned, 4096) < 4
                    or int(turn) in self._our_si_attack_turns):
                continue
            # Interceptors with nothing to intercept prove nothing: only a
            # turn where enemy mobiles actually crossed (spawned crossers or
            # recorded breaches) is evidence the screen placement is useless.
            row = self._opp_mobile_spawns.get(int(turn), {})
            crossers = (bounded_count(row.get(PI, 0), 4096)
                        + bounded_count(row.get(EI, 0), 4096))
            breached = sum(
                bounded_count(number, 4096) for number in
                self._enemy_breach_by_turn.get(int(turn), {}).values())
            if crossers <= 0 and breached <= 0:
                continue
            self._mobile_screen_retired = True
            return True
        return False

    def _observed_scout_screen_edge(self):
        for turn in sorted(self._opp_scout_spawns, reverse=True):
            by_lane = self._opp_scout_spawns.get(turn, {})
            total = sum(bounded_count(n, 4096) for n in by_lane.values())
            if total <= 0:
                continue
            mean_x = sum(int(tile[0]) * bounded_count(n, 4096)
                         for tile, n in by_lane.items()) / float(total)
            return (23, 9) if mean_x < 14.0 else (4, 9)
        return (23, 9)

    def _observed_scout_screen_tiles(self):
        for turn in sorted(self._opp_scout_spawns, reverse=True):
            by_lane = self._opp_scout_spawns.get(turn, {})
            total = sum(bounded_count(n, 4096) for n in by_lane.values())
            if total <= 0:
                continue
            # A 180-degree mirror of the observed enemy spawn follows the same path in our
            # coordinate frame. Use it directly when the normal fortress leaves every mirrored
            # edge open; otherwise retain the broad legal center screen for split paths.
            mirrors = []
            for tile, number in sorted(by_lane.items()):
                if bounded_count(number, 4096) > 0:
                    mirror = (27 - int(tile[0]), 27 - int(tile[1]))
                    if mirror not in mirrors:
                        mirrors.append(mirror)
            fortress_tiles = {(int(op[2]), int(op[3])) for op in fortress_plan()
                              if op[0] == "build"}
            if mirrors and not any(tile in fortress_tiles for tile in mirrors):
                return mirrors
            mean_x = sum(int(tile[0]) * bounded_count(n, 4096)
                         for tile, n in by_lane.items()) / float(total)
            return screen_tiles((mean_x, 27))
        return screen_tiles((13, 27))


    def _adaptive_scout_reserve_due(self, board, profile):
        scouts = bounded_count(profile.get(PI, 0), 4096)
        non_scouts = (bounded_count(profile.get(EI, 0), 4096)
                      + bounded_count(profile.get(SI, 0), 4096))
        if scouts < 8 or scouts < 2 * max(1, non_scouts):
            return False
        prior = []
        for turn in sorted(self._opp_mobile_spawns):
            if turn >= int(board.turn):
                continue
            row = self._opp_mobile_spawns[turn]
            n_scout = bounded_count(row.get(PI, 0), 4096)
            n_other = (bounded_count(row.get(EI, 0), 4096)
                       + bounded_count(row.get(SI, 0), 4096))
            if n_scout >= 8 and n_scout >= 2 * max(1, n_other):
                prior.append(n_scout)
        if not prior:
            return False
        return board.opp_mp + 1.0e-9 >= max(6.0, 0.7 * prior[-1])

    def _damaging_scout_cadence_reserve_due(self, board, profile):
        scouts = bounded_count(profile.get(PI, 0), 4096)
        non_scouts = (bounded_count(profile.get(EI, 0), 4096)
                      + bounded_count(profile.get(SI, 0), 4096))
        breached = sum(bounded_count(by_type.get(PI, 0), 4096)
                       for tile, by_type in self._enemy_breach_counts.items()
                       if (int(tile[1]) >= 4
                           and (len(self._enemy_breach_turns.get(tile, set())) >= 2
                                or sum(by_type.values()) >= 8)))
        if scouts < 8 or scouts < 2 * max(1, non_scouts) or breached < 3:
            return False
        # Do not turn a close, already-productive damage race into passive defeat.  If our
        # counterattack has scored and kept the live HP gap within one small breach wave, the
        # exact matrix should retain offensive rows.  Large deficits still reserve for defense.
        starting_hp = finite_number(board.cfg.starting_hp, 30.0, lower=1.0)
        if (finite_number(board.opp_hp, starting_hp, lower=-4096.0) < starting_hp
                and finite_number(board.my_hp, starting_hp, lower=-4096.0) + 3.0
                >= finite_number(board.opp_hp, starting_hp, lower=-4096.0)):
            return False
        waves = []
        for turn, row in sorted(self._opp_mobile_spawns.items()):
            if int(turn) >= int(board.turn):
                continue
            n_scout = bounded_count(row.get(PI, 0), 4096)
            n_other = (bounded_count(row.get(EI, 0), 4096)
                       + bounded_count(row.get(SI, 0), 4096))
            if n_scout >= 8 and n_scout >= 2 * max(1, n_other):
                waves.append(int(turn))
        if len(waves) < 2:
            return False
        interval = waves[-1] - waves[-2]
        # Include the predicted boundary itself.  Under simultaneous deployment an
        # opponent may use that turn to remove its own blockers and launch on the next;
        # dumping our bank on the boundary loses both the defensive reserve and the
        # chance to attack the temporarily open formation one turn later.
        if not (2 <= interval <= 8
                and waves[-1] < int(board.turn) <= waves[-1] + interval):
            return False
        # The first turns after a learned wave fires are the strike window: the enemy
        # bank is spent and our income across the remaining cycle rebuilds the
        # defensive reserve.  With a full cannon bank already available, keep the
        # offensive rows and let the exact matrix decide; below that bank the
        # enumerator's own banking discipline still suppresses dribbles.  Without this
        # escape, a recurring opponent cadence plus an unproductive early game reserves
        # every remaining turn and the bot dies passively holding a full bank.
        if (int(board.turn) <= waves[-1] + max(1, interval // 2)
                and finite_number(board.my_mp, 0.0, lower=0.0)
                >= self._cannon_threshold(board.turn, board.cfg)):
            return False
        return True

    def _scout_defense_stable(self, board):
        wave_sizes = []
        for turn, row in self._opp_mobile_spawns.items():
            if turn >= int(board.turn):
                continue
            n_scout = bounded_count(row.get(PI, 0), 4096)
            n_other = (bounded_count(row.get(EI, 0), 4096)
                       + bounded_count(row.get(SI, 0), 4096))
            if n_scout >= 8 and n_scout >= 2 * max(1, n_other):
                wave_sizes.append(n_scout)
        recent = wave_sizes[-3:]
        non_escalating = (len(recent) >= 3
                          and recent[-1] <= max(recent[:-1]))
        return (len(wave_sizes) >= 6 and non_escalating
                and int(board.turn) - int(self._last_enemy_breach_turn) >= 6)

    # ---- sparse scout-bank flood counter ---------------------------------
    def _observed_flood_waves(self, board, estimate):
        """Count recent action-frame scout waves above a live-income-sized threshold."""
        f = self.params.flood
        minimum = max(1, bounded_count(estimate.get("min_wave", 0), 4096))
        lookback = _bounded_int(f.get("mode_latch_turns", 6), 6, 1, 64)
        recent = 0
        for turn, by_lane in self._opp_scout_spawns.items():
            if (int(board.turn) - lookback <= turn < int(board.turn)
                    and sum(by_lane.values()) >= minimum):
                recent += 1
        return recent

    def _observed_mobile_history(self, board):
        """Aggregate bounded enemy mobile spawn telemetry for the pure-flood gate."""
        f = self.params.flood
        lookback = _bounded_int(f.get("detect_mobile_history_turns", 64), 64, 1, 64)
        counts = {PI: 0, EI: 0, SI: 0}
        for turn, by_type in self._opp_mobile_spawns.items():
            if int(board.turn) - lookback <= turn < int(board.turn):
                for unit in counts:
                    counts[unit] += bounded_count(by_type.get(unit, 0), 4096)
        return counts

    def _update_flood_detection(self, board):
        """Latch only the pure scout-flood signature, never a generic bank."""
        f = self.params.flood
        self._flood_screen_due = False
        self._flood_estimate = None
        if not f.get("enable", True):
            self.scout_flood_mode = False
            return
        cap = mobile_cap(self.params)
        estimate = wave_estimate(board, self.simcfg, f, cap)
        investment = cumulative_structure_investment(board, f)
        quiet_build = investment["sparse"]
        observed_waves = self._observed_flood_waves(board, estimate)
        mobile_history = scout_dominant_mobile_history(
            self._observed_mobile_history(board), estimate.get("min_wave", 0), f)
        imminent = confirmed_signature(estimate, quiet_build,
                                       mobile_history["scout_dominant"], observed_waves, f)
        if imminent:
            self._flood_lane, self._flood_path = least_damage_enemy_lane(board)
            self._flood_estimate = estimate
            self._flood_screen_due = True
            latch = _bounded_int(f.get("mode_latch_turns", 6), 6, 1, 64)
            self._flood_mode_until = max(self._flood_mode_until, int(board.turn) + latch)
            gamelib.debug_write(
                f"[route] scout-flood t={board.turn} mp={estimate['opp_mp']:.1f} "
                f"wave={estimate['expected_scouts']} prior={observed_waves} "
                f"struct={investment['count']}/{investment['count_limit']} "
                f"sp={investment['spent']:.1f}/{investment['value_limit']:.1f} "
                f"mob={mobile_history['scouts']}/{mobile_history['total']} "
                f"lane={self._flood_lane}")
        self.scout_flood_mode = int(board.turn) <= self._flood_mode_until

    def _flood_mode_active(self, board):
        return bool(self.scout_flood_mode and int(board.turn) <= self._flood_mode_until)

    def _apply_flood_counter(self, candidates, board):
        """Add the mandatory screen to every normal row for an imminent wave."""
        if not candidates:
            return
        if not self._flood_screen_due or not self._flood_estimate:
            return
        if self._mobile_screen_demonstrably_ineffective(PI):
            return

        f = self.params.flood
        count = interceptor_screen_count(board, self._flood_estimate["expected_scouts"], f,
                                         mobile_cap(self.params))
        # Preserve the verified two-edge legacy counter for sparse flood mode.  The concentrated
        # one-lane screen belongs to the separate Edge5 expert and must not silently alter every
        # baseline flood matchup merely because the experimental portfolio is enabled.
        tiles = screen_tiles(self._flood_lane)
        screen = []
        for index, tile in enumerate(tiles):
            number = count // len(tiles) + (1 if index < count % len(tiles) else 0)
            if number > 0:
                screen.append(("deploy", SI, int(tile[0]), int(tile[1]), number))
        reinforcement = lane_defense_ops(board, self._flood_path, f)
        for candidate in candidates:
            # Upgrade-only reinforcement has no pathing footprint.  Preserve
            # every normal offense operation; the resolver only diverts MP to
            # the prefix needed for this exact imminent wave.
            candidate.defense_ops = list(reinforcement) + list(candidate.defense_ops)
            candidate.offense_ops = list(screen) + list(candidate.offense_ops)
            candidate.label = "flood-screen+" + candidate.label

    def _record_turn_start_removals(self, turn_state):
        """Record enemy stationary self-removals resolving in this turn-start frame.

        Removal deaths carry ``is_removal=True`` and land in the frame handed to
        ``on_turn`` (never in action frames), so this is the earliest and only
        planning-time view of an opponent opening its own wall.
        """
        tiles = []
        try:
            events = json.loads(turn_state).get("events", {})
            for death in events.get("death", []):
                if len(death) < 5 or not death[4]:
                    continue
                if int(death[3]) != 2 or int(death[1]) not in (FF, EF, DF):
                    continue
                tiles.append((int(death[0][0]), int(death[0][1])))
        except Exception:
            tiles = []
        self._alpha_removal_tiles = tiles

    def _update_alpha_tell(self, board):
        """Latch the same-turn massed-wave tell from healthy self-removals.

        An opponent that deletes two or more healthy pieces of its own wall while
        holding a launch-sized bank has opened a corridor for a wave THIS action
        phase: the removal refund penalty is only worth paying for an attack.
        Damaged-structure refresh removals (rebuild churn) stay below the health
        floor and never fire this.  Purely state-based; no lane or name memory.
        """
        tiles = list(getattr(self, "_alpha_removal_tiles", []))
        healthy = [tile for tile in tiles
                   if self._opp_struct_last_hp.get(tile, 0.0) >= 0.6]
        income = finite_number(self.simcfg.mp_income(board.turn), 0.0, lower=0.0)
        banked = (finite_number(board.opp_mp, 0.0, lower=0.0) + 1.0e-9
                  >= max(8.0, 1.2 * income))
        self._alpha_tell_turn = (int(board.turn)
                                 if len(healthy) >= 2 and banked else -1)
        self._alpha_tell_tiles = healthy if self._alpha_tell_turn >= 0 else []
        self._opp_struct_last_hp = {
            (int(s.x), int(s.y)):
                finite_number(s.hp, 0.0, lower=0.0)
                / max(1.0e-9, finite_number(board.cfg.full_hp(s.t, s.up), 1.0,
                                            lower=1.0e-9))
            for s in board.opp_structs}

    def _alpha_tell_hypothesis_cached(self, board):
        """Once-per-turn cached list of (groups, baseline) wave hypotheses."""
        cache = getattr(self, "_alpha_hyp_cache", None)
        if cache is not None and cache[0] == int(board.turn):
            return cache[1]
        scout_cost = finite_number(board.cfg.stat(PI, False).cost_mp, 0.0,
                                   lower=0.0)
        hypotheses = []
        if scout_cost > 0.0:
            expected = int(finite_number(board.opp_mp, 0.0, lower=0.0)
                           // scout_cost)
            if expected >= 8:
                hypotheses = self._alpha_wave_hypothesis(board, expected)
        self._alpha_hyp_cache = (int(board.turn), hypotheses)
        return hypotheses

    def _apply_alpha_tell_defense(self, candidates, board):
        """React to a telegraphed same-turn wave inside the matrix game.

        Interceptors were proven useless against corridor crunch waves in
        this config and mandatory defense prefixes starved the offense, so
        neither is forced.  Instead: (a) interceptor prefixes that fail
        against ANY plausible wave shape are stripped, and (b) the best
        sim-priced corner patch is offered as its OWN row cloned from the
        safe fortress row.  The matching threat columns added in search_turn
        let CFR+ price every row against the real wave shapes and make the
        attack/defense tradeoff itself.
        """
        if not candidates:
            return
        hypotheses = self._alpha_tell_hypothesis_cached(board)
        serious = [h for h in hypotheses if h[1] >= 2.0]
        if not serious:
            return
        self._strip_futile_screens(candidates, board, serious)
        groups, baseline = serious[0]
        corridor = [(int(x), int(y))
                    for x, y in getattr(self, "_alpha_tell_tiles", [])]
        mean_x = (sum(x for x, _y in corridor) / float(len(corridor))
                  if corridor else float(groups[0][0][0]))
        menu = self._alpha_corner_menu(board, left=mean_x < 14.0,
                                       corridor=corridor)
        best_ops = None
        best_delta = baseline
        for ops in menu:
            delta = self._alpha_wave_damage(board, groups, ops)
            if delta < best_delta - 1.0e-9:
                best_delta = delta
                best_ops = ops
        if best_ops is None or baseline - best_delta < 2.0:
            return
        base = next((c for c in candidates if c.label == "fortress+hold"),
                    candidates[0])
        patch = Candidate(list(best_ops) + list(base.defense_ops), [],
                          "tell_patch+" + base.label)
        candidates.insert(0, patch)

    def _alpha_tell_dampen_rows(self, candidates, board):
        """Offer MP-dampening rows on tell turns; the tell columns price them.

        Early banked MP decays 25%/turn, so on a telegraphed-wave turn the
        real cost of spending it defensively is small; whether interceptors
        or a counter-scout run through the opened corridor beats banking is
        exactly what the payoff matrix decides once such rows EXIST.  These
        are ordinary rows, never forced; CFR+ ignores them when they price
        dead (as they provably do against a corner crunch at full speed).
        """
        if not candidates:
            return
        hypotheses = self._alpha_tell_hypothesis_cached(board)
        serious = [h for h in hypotheses if h[1] >= 2.0]
        if not serious:
            return
        base = next((c for c in candidates if c.label == "fortress+hold"),
                    candidates[0])
        groups, _baseline = serious[0]
        scout_cost = finite_number(board.cfg.stat(PI, False).cost_mp, 0.0,
                                   lower=0.0)
        expected = int(finite_number(board.opp_mp, 0.0, lower=0.0)
                       // max(1.0e-9, scout_cost))
        count = interceptor_screen_count(board, expected, self.params.flood,
                                         mobile_cap(self.params))
        if count > 0 and not self._mobile_screen_demonstrably_ineffective(PI):
            tiles = screen_tiles(groups[0][0])
            screen = []
            for index, (x, y) in enumerate(tiles):
                number = count // len(tiles) + (1 if index < count % len(tiles)
                                                else 0)
                if number > 0:
                    screen.append(("deploy", SI, int(x), int(y), number))
            if screen:
                candidates.insert(1, Candidate(list(base.defense_ops), screen,
                                               "tell_intercept"))
        affordable = (int(board.my_mp // scout_cost) if scout_cost > 0 else 0)
        affordable = min(mobile_cap(self.params), affordable)
        if affordable >= 8:
            # Run at the corridor the enemy opened for its own wave: its gap
            # is a two-way door during this action phase.
            mirror = (27 - int(groups[0][0][0]), 27 - int(groups[0][0][1]))
            counter = [("deploy", PI, mirror[0], mirror[1], affordable)]
            candidates.insert(1, Candidate(list(base.defense_ops), counter,
                                           "tell_counter_scouts"))
        demo_cost = finite_number(board.cfg.stat(EI, False).cost_mp, 0.0,
                                  lower=0.0)
        n_demos = int(board.my_mp // demo_cost) if demo_cost > 0 else 0
        n_demos = min(mobile_cap(self.params), n_demos)
        if n_demos >= 4:
            # Demo screen (new-cannon.replay evidence): same-turn demolisher
            # deploys wiped two full 17-scout mew-family waves to the last
            # scout (47/45 attack events, zero breaches) — the losses came
            # on the turns the screen was NOT offered.  Demos out-damage
            # interceptors 6/frame at the same 4.5 range and the wave's
            # transit crosses their path.  Priced by the tell columns like
            # every dampening row.
            tiles = screen_tiles(groups[0][0])
            demo_ops = []
            for index, (x, y) in enumerate(tiles[:2]):
                number = n_demos // 2 + (1 if index < n_demos % 2 else 0)
                if number > 0:
                    demo_ops.append(("deploy", EI, int(x), int(y), number))
            if demo_ops:
                # Path-forcing note (handoff §0.3, user-clarified): the wave is
                # already channelled by our STANDING layout — the fortress walls
                # the edge that is not our mobile/demo lane, so the tell wave is
                # routed across the demo screen's path rather than sliding to a
                # free flank — and the tell-patch MOUTH WALL (see _alpha_corner_
                # menu) already provokes the vanguard to self-destruct on cheap
                # throwaways.  So the demo screen needs no extra per-row walls; it
                # is offered as-is and priced by the tell columns.
                candidates.insert(1, Candidate(list(base.defense_ops),
                                               demo_ops, "tell_demo_screen"))

    def _strip_futile_screens(self, candidates, board, hypotheses):
        """Remove interceptor prefixes that fail against any plausible shape."""
        screen_ops = None
        for candidate in candidates:
            ops = []
            for op in candidate.offense_ops:
                if op[0] == "deploy" and op[1] == SI:
                    ops.append(op)
                else:
                    break
            if ops:
                screen_ops = ops
                break
        if not screen_ops:
            return
        for groups, baseline in hypotheses:
            screened = self._alpha_wave_damage(board, groups, [],
                                               offense_ops=screen_ops)
            if baseline - screened < 2.0:
                break
        else:
            return
        for candidate in candidates:
            kept = list(candidate.offense_ops)
            while kept and kept[0][0] == "deploy" and kept[0][1] == SI:
                kept.pop(0)
            candidate.offense_ops = kept

    def _alpha_wave_hypothesis(self, board, expected):
        """Plausible telegraphed-wave shapes, most damaging first.

        Returns a list of ``(spawn_groups, hp_delta)``: the worst single-stack
        spawn and the worst vanguard+body pair.  Both shapes matter: a rebuilt
        corner can hold a single stack while the phased pair crunches through,
        and a screen that stops one shape may be useless against the other.
        """
        corridor = [(int(x), int(y))
                    for x, y in getattr(self, "_alpha_tell_tiles", [])]
        walls = {(s.x, s.y) for s in board.my_structs}
        walls.update((s.x, s.y) for s in board.opp_structs)
        open_spawns = [s for s in lanes.enemy_spawn_tiles()
                       if (int(s[0]), int(s[1])) not in walls]
        lengths = {}
        through = []
        for spawn in open_spawns:
            try:
                path = lanes.scout_path(walls, spawn)
            except Exception:
                continue
            if not path:
                continue
            lengths[spawn] = len(path)
            if corridor:
                near = min(min((int(px) - cx) ** 2 + (int(py) - cy) ** 2
                               for cx, cy in corridor)
                           for px, py in path)
                if near <= 2.0:
                    through.append(spawn)
        candidates = through if through else [s for s in open_spawns
                                              if s in lengths]
        if not candidates:
            return []
        best_single = None
        for spawn in candidates:
            groups = [((int(spawn[0]), int(spawn[1])), expected)]
            delta = self._alpha_wave_damage(board, groups, [])
            if best_single is None or delta > best_single[1]:
                best_single = (groups, delta)
        best_pair = None
        vanguard_n = max(3, expected // 3)
        body_n = expected - vanguard_n
        if body_n >= 4 and len(candidates) >= 2:
            # A crunch wave is a vanguard that self-destructs on the corner
            # defense plus a body arriving a few frames later through the
            # fresh hole.  Both halves must travel deep lanes: a short-path
            # vanguard arrives shieldless and alone.
            deep = sorted((s for s in candidates if lengths.get(s, 0) >= 8),
                          key=lambda s: lengths[s])
            by_length = []
            seen_lengths = set()
            for spawn in deep:
                if lengths[spawn] not in seen_lengths:
                    seen_lengths.add(lengths[spawn])
                    by_length.append(spawn)
            by_length = by_length[-8:]
            budget = 16
            for i, vanguard in enumerate(by_length):
                for body in by_length[i + 1:]:
                    gap = lengths[body] - lengths[vanguard]
                    if not 1 <= gap <= 8:
                        continue
                    if budget <= 0:
                        break
                    budget -= 1
                    groups = [((int(vanguard[0]), int(vanguard[1])),
                               vanguard_n),
                              ((int(body[0]), int(body[1])), body_n)]
                    delta = self._alpha_wave_damage(board, groups, [])
                    if best_pair is None or delta > best_pair[1]:
                        best_pair = (groups, delta)
        hypotheses = [h for h in (best_single, best_pair) if h is not None]
        hypotheses.sort(key=lambda h: -h[1])
        return hypotheses

    def _alpha_corner_menu(self, board, left, corridor=()):
        """Affordable structural patches for the threatened corner, cheap first."""
        if left:
            wall_tiles = [(0, 13), (1, 13), (1, 12), (2, 11)]
            turret_tiles = [(2, 12), (2, 13), (3, 12), (3, 11), (2, 11)]
        else:
            wall_tiles = [(27, 13), (26, 13), (26, 12), (25, 11)]
            turret_tiles = [(25, 12), (25, 13), (24, 12), (24, 11), (25, 11)]
        own = {(s.x, s.y): s for s in board.my_structs}
        occupied = set(board.occupied)
        walls = [("build", FF, x, y) for x, y in wall_tiles
                 if (x, y) not in occupied]
        wall_upgrades = [("upg", None, s.x, s.y) for tile in wall_tiles
                         for s in (own.get(tile),)
                         if s is not None and s.t == FF and not s.up]
        turret_builds = []
        turret_upgrades = []
        for x, y in turret_tiles:
            existing = own.get((x, y))
            if existing is None and (x, y) not in occupied:
                turret_builds.append(("build", DF, x, y))
            elif existing is not None and existing.t == DF and not existing.up:
                turret_upgrades.append(("upg", None, x, y))
        menu = []
        if walls:
            menu.append(list(walls))
        if walls or wall_upgrades:
            menu.append(list(walls) + list(wall_upgrades))
        if turret_upgrades:
            menu.append(list(walls) + list(turret_upgrades))
        if turret_builds:
            menu.append(list(walls) + list(turret_builds))
        # Mouth stack (user-proposed): fresh SAME-TURN-UPGRADED walls at the
        # tiles right under the opened corridor absorb the vanguard's
        # self-destructs (15 dmg r1.5 each) so the crunch spends itself on
        # 2sp throwaways instead of the standing defense.  Same-turn build+
        # upgrade is legal, and upgrading a damaged base wall is an instant
        # +80hp heal for 1sp.  Fortress turret tiles are excluded so a wall
        # never squats a killzone spot.
        df_tiles = {(op[2], op[3]) for op in fortress_plan()
                    if op[0] == "build" and op[1] == DF}
        mouth = []
        for cx, _cy in corridor:
            tile = (min(max(int(cx), 0), 27), 13)
            if tile not in mouth:
                mouth.append(tile)
        corner_tile = (0, 13) if left else (27, 13)
        if corner_tile not in mouth:
            mouth.append(corner_tile)
        stack = []
        for x, y in mouth:
            if (x, y) in df_tiles:
                continue
            existing = own.get((x, y))
            if existing is None and (x, y) not in occupied:
                stack.append(("build", FF, x, y))
                stack.append(("upg", None, x, y))
            elif existing is not None and existing.t == FF and not existing.up:
                stack.append(("upg", None, x, y))
        if stack:
            menu.insert(0, list(stack))
            menu.append(list(stack) + list(walls) + list(wall_upgrades))
        full = (list(walls) + list(wall_upgrades) + list(turret_builds)
                + list(turret_upgrades))
        if full and full not in menu:
            menu.append(full)
        return menu

    def _alpha_wave_damage(self, board, spawn_groups, defense_ops,
                           offense_ops=()):
        """Exact-sim hp loss for the hypothesized wave against a patched board."""
        prep = resolve_my_plan(board, list(defense_ops), list(offense_ops))
        scout_hp = board.cfg.full_hp(PI, False)
        scout_cost = finite_number(board.cfg.stat(PI, False).cost_mp, 0.0,
                                   lower=0.0)
        enemy_mobiles = []
        total = 0
        for (x, y), number in spawn_groups:
            for index in range(int(number)):
                enemy_mobiles.append(
                    MSpec(int(x), int(y), PI, scout_hp, 2,
                          210000 + 1000 * len(enemy_mobiles) + index))
            total += int(number)
        state = build_state(
            board.turn, prep, board.my_hp, board.opp_hp, board.opp_structs,
            enemy_mobiles, board.opp_sp,
            max(0.0, board.opp_mp - total * scout_cost))
        _post, summary, _meta = simulate_action_phase_rs(
            state, board.cfg, max_frames=400, safe=True)
        return finite_number(summary.get("p1_hp_delta", 1.0e9), 1.0e9)

    def _anti_jpaulson_active(self):
        if self.policy_config.get("anti_jpaulson_always", False):
            return True
        return self.jpaulson_mode or self.jpaulson_armed

    def _update_jpaulson_detection(self, board):
        """Port hard5's actual config-relative ``up >= 11 && dumps >= 3`` latch.

        The deployed source also requires six turrets and only detects in the opening.  Unlike
        hard5, the latch only admits/biases actions in the matrix game; it never bypasses CFR+.
        """
        j = self.params.jpaulson
        if not j.get("enable", True):
            return
        if self._opp_mp_prev is not None:
            previous_mp = self._opp_mp_prev
            projected = self.simcfg.project_mp(previous_mp, max(0, board.turn - 1), 1)
            income = max(1.0e-9, finite_number(self.simcfg.mp_income(board.turn), 0.0,
                                                lower=0.0))
            spent = max(0.0, projected - finite_number(board.opp_mp, 0.0, lower=0.0))
            dump_fraction = finite_number(j.get("detect_dump_projected_frac", 0.35), 0.35,
                                          lower=0.0, upper=1.0)
            bank_multiple = finite_number(j.get("detect_dump_min_income_mult", 2.0), 2.0,
                                          lower=0.0)
            if projected >= bank_multiple * income and spent >= dump_fraction * max(projected, income):
                self._opp_dumps += 1
                # Edge5 raises its firing gate by one MP after each full scout dump.  We retain
                # the observed pre-dump bank (rather than an absolute turn number) so the threat
                # column only appears at the next plausible firing threshold.
                growth = finite_number(j.get("threat_wave_growth", 1.0), 1.0, lower=0.0)
                self._jp_next_cannon_mp = previous_mp + growth
        self._opp_mp_prev = finite_number(board.opp_mp, 0.0, lower=0.0)

        if self.jpaulson_mode or board.turn > _bounded_int(
                j.get("detect_max_turn", 21), 21, 0, 200):
            return
        upgraded = sum(1 for s in board.opp_structs if getattr(s, "up", False))
        turrets = sum(1 for s in board.opp_structs if s.t == DF)
        dense = (upgraded >= _bounded_int(j.get("detect_min_upgraded", 11), 11, 1, 128)
                 and turrets >= _bounded_int(j.get("detect_min_turrets", 6), 6, 1, 128))
        cannon = self._opp_dumps >= _bounded_int(j.get("detect_min_dumps", 3), 3, 1, 64)
        # Edge5's critical bank occurs one turn earlier than the strict source latch: at that
        # frontier it has eight upgrades, two observed dumps, and a large live MP bank.  Keep
        # hard5's strict latch below, but pre-arm only the *matrix* response at this guarded
        # frontier.  Eight remains above SPF51's observed roughly-seven upgrades.
        prearm_dense = (upgraded >= _bounded_int(
            j.get("prearm_min_upgraded", j.get("detect_min_upgraded", 11)), 11, 1, 128)
                         and turrets >= _bounded_int(j.get("detect_min_turrets", 6), 6, 1, 128))
        prearm_cannon = self._opp_dumps >= _bounded_int(
            j.get("prearm_min_dumps", j.get("detect_min_dumps", 3)), 3, 1, 64)
        if prearm_dense and prearm_cannon and not self.jpaulson_armed:
            self.jpaulson_armed = True
            gamelib.debug_write(f"[route] jpaulson pre-arm t={board.turn} up={upgraded} "
                                f"tur={turrets} dumps={self._opp_dumps}")
        if dense and cannon:
            self.jpaulson_mode = True
            gamelib.debug_write(f"[route] jpaulson latch t={board.turn} up={upgraded} "
                                f"tur={turrets} dumps={self._opp_dumps}")

    def _jpaulson_cannon_imminent(self, board):
        if not self._anti_jpaulson_active():
            return False
        if (getattr(self, "refinement_enabled", False)
                and self._demo_dominant_history(self._observed_mobile_history(board))):
            # The legacy latch inferred a scout cannon from MP sawteeth alone.  Against an
            # observed demolisher cannon that synthetic scout column selects wasted interceptors;
            # the generic demo threat column already models the actual mobile mix.
            return False
        threshold = self._jp_next_cannon_mp
        if threshold is None:
            return False
        fraction = finite_number(self.params.jpaulson.get("threat_imminent_fraction", 1.0), 1.0,
                                 lower=0.1, upper=1.0)
        return finite_number(board.opp_mp, 0.0, lower=0.0) + 1.0e-9 >= threshold * fraction

    def _anti_jpaulson_candidate(self, board):
        j = self.params.jpaulson
        cap = mobile_cap(self.params)
        # Shipped hard5 params keep the demolisher branch disabled, but preserve its MP reservation
        # semantics so a changed config cannot make the interceptor count unaffordable.
        demo_tiles = [tuple(t) for t in j.get("demo_tiles", [])
                      if isinstance(t, (list, tuple)) and len(t) >= 2]
        demo_every = _bounded_int(j.get("demo_every", 3), 3, 1, 128)
        demo_due = bool(j.get("demo_enable", False)) and board.turn % demo_every == 0
        demo_cost = finite_number(board.cfg.stat(EI, False).cost_mp, 0.0, lower=0.0)
        demo_count = 0
        if demo_due and demo_tiles and demo_cost > 0.0:
            available = finite_number(board.my_mp, 0.0, lower=0.0)
            min_surplus = finite_number(j.get("demo_min_surplus_mp", 9.0), 9.0, lower=0.0)
            wanted = _bounded_int(j.get("demo_count", 4), 4, 0, cap)
            if available >= min_surplus:
                demo_count = min(wanted, int(available // demo_cost))
        # config-relative: weaker-damage interceptors (cfg) need MORE units to clear the same wave
        # than the reference damage the base/per_mp/max were tuned at (never hardcode stats).
        _si_ratio = (finite_number(j.get("intercept_dmg_ref", 20.0), 20.0, lower=1.0)
                     / max(1e-6, finite_number(board.cfg.stat(SI, False).dmg_mobile, 20.0, lower=1e-6)))
        target = (_bounded_int(j.get("intercept_base", 6), 6, 0, cap)
                  + finite_number(j.get("intercept_per_mp", 0.5), 0.5, lower=0.0)
                  * finite_number(board.opp_mp, 0.0, lower=0.0)) * _si_ratio
        count = min(int(round(target)), int(_bounded_int(j.get("intercept_max", 20), 20, 0, cap) * _si_ratio))
        interceptor_cost = finite_number(board.cfg.stat(SI, False).cost_mp, 0.0, lower=0.0)
        if interceptor_cost > 0.0:
            count = min(count, int(max(0.0, board.my_mp - demo_count * demo_cost)
                                   // interceptor_cost))
        tiles = [tuple(t) for t in j.get("intercept_tiles", [[13, 0], [14, 0]])
                 if isinstance(t, (list, tuple)) and len(t) >= 2]
        if not tiles:
            tiles = [(13, 0), (14, 0)]
        offense = []
        for index, tile in enumerate(tiles):
            n = count // len(tiles) + (1 if index < count % len(tiles) else 0)
            if n > 0:
                offense.append(("deploy", SI, int(tile[0]), int(tile[1]), n))
        for index in range(demo_count):
            tile = demo_tiles[index % len(demo_tiles)]
            offense.append(("deploy", EI, int(tile[0]), int(tile[1]), 1))
        defense = list(fortress_plan())
        for tile in j.get("channel_turrets", []):
            if isinstance(tile, (list, tuple)) and len(tile) >= 2:
                defense.append(("build", DF, int(tile[0]), int(tile[1])))
                defense.append(("upg", None, int(tile[0]), int(tile[1])))
        defense.extend(self._hard5_leftover_defense(board))
        return Candidate(defense, offense, "anti_jpaulson_interceptor")

    def _hard5_leftover_defense(self, board):
        """Encode hard5's post-fortress SP priority as a simulatable macro tail."""
        core = [(3, 10), (4, 10), (6, 10), (4, 9), (7, 9), (5, 8), (6, 7), (7, 6),
                (25, 11), (26, 12), (25, 12), (11, 4), (16, 4), (13, 6), (14, 6),
                (18, 6), (20, 7), (21, 9), (19, 8), (22, 10)]
        left_turrets = sum(1 for s in board.my_structs if s.t == DF and s.x < 14)
        right_turrets = sum(1 for s in board.my_structs if s.t == DF and s.x >= 14)
        weak_left = left_turrets <= right_turrets
        if self.scored_on:
            left_breaches = sum(1 for x, _y in self.scored_on if x < 14)
            right_breaches = len(self.scored_on) - left_breaches
            if left_breaches != right_breaches:
                weak_left = left_breaches > right_breaches
        extra = [(5, 9), (8, 7), (3, 12)] if weak_left else [(22, 9), (19, 7), (24, 11)]
        ops = []
        for x, y in core + extra:
            ops.append(("build", DF, x, y))
            ops.append(("upg", None, x, y))
        builds = [op for op in fortress_plan() if op[0] == "build"]
        # Match hard5's order: turrets, then walls, then a full upgrade sweep.  Existing supports
        # are upgraded by the final sweep but no extra support build is introduced here.
        for _kind, unit, x, y in builds:
            if unit == DF:
                ops.append(("build", DF, x, y))
        for _kind, unit, x, y in builds:
            if unit == FF:
                ops.append(("build", FF, x, y))
        for _kind, _unit, x, y in builds:
            ops.append(("upg", None, x, y))
        return ops

    def _update_crunch_bait(self, board):
        """Latch a bait corner after one corner-crunch breach.

        Corner rushers choose the flank that reads weakest, so the flank they
        just breached is the one they will keep probing while it stays weak.
        Keeping it deliberately weak-LOOKING and building the kill-box just
        BELOW the corner (walls, plus base turrets at y<=11 whose 4.5 range
        still covers the enemy-half approach tiles) steers every future wave
        into our strongest defense instead of splitting SP across two corners.
        """
        if self._crunch_bait_side == "off":
            return
        sides = {"left": 0, "right": 0}
        for tile, by_type in self._enemy_breach_counts.items():
            x, y = int(tile[0]), int(tile[1])
            total = sum(bounded_count(n, 4096) for n in by_type.values())
            if total >= 4 and y >= 11 and (x <= 1 or x >= 26):
                sides["left" if x <= 1 else "right"] += len(
                    self._enemy_breach_turns.get(tile, set())) or 1
        if self._crunch_bait_side is None:
            # Latch only on DEMONSTRATED weakness-seeking: two separate
            # crunches at the same corner.  One breach is not yet behavior;
            # this must generalize to the whole rusher family, not one
            # implementation's exact side-selection arithmetic.
            for side, hits in sides.items():
                if hits >= 2 and sides["left" if side == "right" else
                                       "right"] == 0:
                    self._crunch_bait_side = side
                    gamelib.debug_write(f"[route] crunch bait latched: {side}")
            return
        # Self-verification: a crunch landing at the NON-bait corner
        # falsifies the steering assumption for this opponent.  Turn the
        # bait off permanently; both corners then get normal treatment.
        other = "left" if self._crunch_bait_side == "right" else "right"
        if sides[other] > 0:
            self._crunch_bait_side = "off"
            gamelib.debug_write("[route] crunch bait falsified: off")

    def _apply_crunch_bait(self, candidates, board):
        """Suppress bait-window turret work; append the below-window kill-box."""
        left = self._crunch_bait_side == "left"
        window = {(x, y) for x in ((1, 2, 3) if left else (24, 25, 26))
                  for y in (12, 13)}
        if left:
            killbox = [("build", FF, 0, 13), ("build", FF, 1, 13),
                       ("build", FF, 1, 12), ("build", FF, 2, 11),
                       ("build", DF, 3, 11), ("build", DF, 3, 10),
                       ("build", DF, 4, 10), ("build", DF, 4, 11)]
        else:
            killbox = [("build", FF, 27, 13), ("build", FF, 26, 13),
                       ("build", FF, 26, 12), ("build", FF, 25, 11),
                       ("build", DF, 24, 11), ("build", DF, 24, 10),
                       ("build", DF, 23, 10), ("build", DF, 23, 11)]
        occupied = set(board.occupied)
        killbox = [op for op in killbox if (op[2], op[3]) not in occupied]
        for candidate in candidates:
            kept = []
            for op in candidate.defense_ops:
                if (len(op) >= 4 and op[0] == "upg"
                        and (int(op[2]), int(op[3])) in window):
                    # Never UPGRADE inside the census window the rusher reads:
                    # upgraded turrets are its primary count, and base range
                    # (4.5 vs 3.5) covers the approach better anyway.  Builds
                    # stay — base turrets in-window are real defense that
                    # reads weak.
                    continue
                kept.append(op)
            candidate.defense_ops = kept + list(killbox)

    def _attrition_mode(self, board):
        """Value structure grind at face value once breaching has stalled out.

        The repair-aware discount (v88) correctly zeroes futile siege value
        turn-by-turn, but it is blind to attrition: against a 50-75-turret
        wall no row ever breaches, every grind row prices as worthless, CFR
        holds, and the bank decays 25%/turn to nothing (observed online: 397
        and 756 MP spoiled in total-paralysis losses).  When the bank has been
        saturated for a while, nothing has breached for many turns, and we do
        not hold a winning position, draining the opponent's SP through
        sustained structure damage IS the plan, so the discount turns off.
        Purely state-based; resets as soon as a breach lands.
        """
        turn = int(board.turn)
        if turn < 15:
            return False
        if finite_number(board.my_hp, 0.0) > finite_number(board.opp_hp, 0.0):
            return False
        last_breach = -1
        for prior, row in self._our_breach_by_turn.items():
            if int(prior) > last_breach and sum(
                    bounded_count(n, 4096) for n in row.values()) > 0:
                last_breach = int(prior)
        if turn - last_breach <= 10:
            return False
        income = finite_number(self.simcfg.mp_income(turn), 0.0, lower=0.0)
        saturated = finite_number(board.my_mp, 0.0, lower=0.0) >= 3.0 * income
        if not saturated:
            return False
        if not self._attrition_since:
            self._attrition_since = turn
        return True

    # ---- last-resort legal move ------------------------------------------
    def safe_fallback(self, game_state):
        try:
            # Deadline/error handling must preserve the same strategy as the
            # normal path.  Spend every affordable SP on base-range guns; never
            # fall back to the old extra-wall/short-range-upgrade opening.
            game_state.attempt_spawn(self.sh_turret, [
                [1, 12], [26, 12], [2, 13], [25, 13],
                [3, 13], [24, 13], [4, 11], [23, 11],
                [10, 13], [17, 13], [12, 8], [15, 8],
            ])
        except Exception:
            pass

    def on_action_frame(self, turn_string):
        try:
            state = json.loads(turn_string)
            events = state.get("events", {})
            turn_info = state.get("turnInfo", [])
            turn = _bounded_int(turn_info[1] if len(turn_info) >= 2 else -1, -1, -1, 10000)
            breach_ids = self._enemy_breach_ids.setdefault(turn, set())
            our_breach_ids = self._our_breach_ids.setdefault(turn, set())
            our_breach_locations = self._our_breach_locations.setdefault(turn, {})
            for breach in events.get("breach", []):
                if len(breach) < 5:
                    continue
                try:
                    loc = (int(breach[0][0]), int(breach[0][1]))
                    unit_type = int(breach[2])
                    owner = int(breach[4])
                    uid = str(breach[3])
                except (TypeError, ValueError, IndexError):
                    continue
                if unit_type not in (PI, EI, SI):
                    continue
                if owner == 1:
                    if uid not in our_breach_ids:
                        our_breach_ids.add(uid)
                        row = self._our_breach_by_turn.setdefault(
                            turn, {PI: 0, EI: 0, SI: 0})
                        row[unit_type] = bounded_count(row.get(unit_type, 0) + 1, 4096)
                        by_type = our_breach_locations.setdefault(
                            loc, {PI: 0, EI: 0, SI: 0})
                        by_type[unit_type] = bounded_count(
                            by_type.get(unit_type, 0) + 1, 4096)
                    continue
                if owner != 2 or uid in breach_ids:
                    continue
                breach_ids.add(uid)
                self._last_enemy_breach_turn = max(
                    int(getattr(self, "_last_enemy_breach_turn", -10000)), turn)
                by_type = self._enemy_breach_counts.setdefault(loc, {})
                by_type[unit_type] = bounded_count(by_type.get(unit_type, 0) + 1, 4096)
                by_turn = self._enemy_breach_by_turn.setdefault(turn, {})
                by_turn[unit_type] = bounded_count(by_turn.get(unit_type, 0) + 1, 4096)
                self._enemy_breach_turns.setdefault(loc, set()).add(int(turn))
                if loc not in self.scored_on:
                    self.scored_on.append(loc)
                    self.scored_on = self.scored_on[-12:]
            if turn >= 0:
                path_tiles = self._opp_scout_path_tiles.setdefault(turn, set())
                for move in events.get("move", []):
                    if len(move) < 6:
                        continue
                    try:
                        if int(move[3]) != PI or int(move[5]) != 2:
                            continue
                        start = (int(move[0][0]), int(move[0][1]))
                        finish = (int(move[1][0]), int(move[1][1]))
                    except (TypeError, ValueError, IndexError):
                        continue
                    path_tiles.add(start)
                    path_tiles.add(finish)
                scout_counts = self._opp_scout_spawns.setdefault(turn, {})
                demo_counts = self._opp_demo_spawns.setdefault(turn, {})
                mobile_counts = self._opp_mobile_spawns.setdefault(turn, {PI: 0, EI: 0, SI: 0})
                seen_ids = self._opp_mobile_spawn_ids.setdefault(turn, set())
                our_seen_ids = self._our_mobile_spawn_ids.setdefault(turn, set())
                for spawn in events.get("spawn", []):
                    if len(spawn) < 4:
                        continue
                    loc, unit_type, _uid, owner = spawn[:4]
                    try:
                        unit_type = int(unit_type)
                        owner = int(owner)
                        if unit_type not in (PI, EI, SI):
                            continue
                        tile = (int(loc[0]), int(loc[1]))
                    except (TypeError, ValueError, IndexError):
                        continue
                    uid = str(_uid)
                    if owner == 1:
                        if uid not in our_seen_ids:
                            our_seen_ids.add(uid)
                            our_row = self._our_mobile_spawns.setdefault(
                                turn, {PI: 0, EI: 0, SI: 0})
                            our_row[unit_type] = bounded_count(
                                our_row.get(unit_type, 0) + 1, 4096)
                            if unit_type == SI:
                                self._our_si_spawns[turn] = bounded_count(
                                    self._our_si_spawns.get(turn, 0) + 1, 4096)
                            elif unit_type == EI:
                                tiles = self._our_demo_spawn_tiles.setdefault(turn, {})
                                tiles[tile] = bounded_count(tiles.get(tile, 0) + 1, 4096)
                            elif unit_type == PI:
                                tiles = self._our_scout_spawn_tiles.setdefault(turn, {})
                                tiles[tile] = bounded_count(tiles.get(tile, 0) + 1, 4096)
                        continue
                    if owner != 2:
                        continue
                    if uid in seen_ids:
                        continue
                    seen_ids.add(uid)
                    mobile_counts[unit_type] = mobile_counts.get(unit_type, 0) + 1
                    if unit_type == PI:
                        scout_counts[tile] = scout_counts.get(tile, 0) + 1
                    elif unit_type == EI:
                        demo_counts[tile] = demo_counts.get(tile, 0) + 1
                for attack in events.get("attack", []):
                    try:
                        if int(attack[3]) == SI and int(attack[6]) == 1:
                            self._our_si_attack_turns.add(turn)
                    except (TypeError, ValueError, IndexError):
                        continue
                death_ids = self._our_mobile_death_ids.setdefault(turn, set())
                for death in events.get("death", []):
                    try:
                        unit_type = int(death[1])
                        uid = str(death[2])
                        owner = int(death[3])
                    except (TypeError, ValueError, IndexError):
                        continue
                    if owner != 1 or unit_type not in (PI, EI, SI) or uid in death_ids:
                        continue
                    death_ids.add(uid)
                    row = self._our_mobile_deaths.setdefault(turn, {PI: 0, EI: 0, SI: 0})
                    row[unit_type] = bounded_count(row.get(unit_type, 0) + 1, 4096)
                destruct_ids = self._our_self_destruct_ids.setdefault(turn, set())
                for event in events.get("selfDestruct", []):
                    try:
                        unit_type = int(event[3])
                        uid = str(event[4])
                        owner = int(event[5])
                    except (TypeError, ValueError, IndexError):
                        continue
                    if owner != 1 or unit_type not in (PI, EI, SI) or uid in destruct_ids:
                        continue
                    destruct_ids.add(uid)
                    row = self._our_self_destructs.setdefault(
                        turn, {PI: 0, EI: 0, SI: 0})
                    row[unit_type] = bounded_count(row.get(unit_type, 0) + 1, 4096)
                if self._scout_recommit_target > 0:
                    spawned = bounded_count(
                        self._our_mobile_spawns.get(turn, {}).get(PI, 0), 4096)
                    if spawned >= self._scout_recommit_target:
                        self._scout_recommit_target = 0
                # The detector only needs a small rolling window.  Bounded telemetry is part of
                # the deadline guarantee even if a malformed engine repeats action frames.
                for old_turn in sorted(self._opp_mobile_spawns)[:-64]:
                    self._opp_scout_spawns.pop(old_turn, None)
                    self._opp_demo_spawns.pop(old_turn, None)
                    self._opp_mobile_spawns.pop(old_turn, None)
                    self._opp_mobile_spawn_ids.pop(old_turn, None)
                    self._opp_scout_path_tiles.pop(old_turn, None)
                    self._enemy_breach_ids.pop(old_turn, None)
                    self._enemy_breach_by_turn.pop(old_turn, None)
                    self._our_si_spawns.pop(old_turn, None)
                    self._our_mobile_spawns.pop(old_turn, None)
                    self._our_mobile_spawn_ids.pop(old_turn, None)
                    self._our_mobile_deaths.pop(old_turn, None)
                    self._our_mobile_death_ids.pop(old_turn, None)
                    self._our_breach_by_turn.pop(old_turn, None)
                    self._our_breach_ids.pop(old_turn, None)
                    self._our_breach_locations.pop(old_turn, None)
                    self._our_self_destructs.pop(old_turn, None)
                    self._our_self_destruct_ids.pop(old_turn, None)
                    self._our_si_attack_turns.discard(old_turn)
        except Exception:
            pass


if __name__ == "__main__":
    AlgoStrategy().start()
