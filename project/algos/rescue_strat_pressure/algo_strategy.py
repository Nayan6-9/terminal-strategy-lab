"""Deterministic tempo-and-pressure strategy for C1 Terminal.

The policy opens with a two-lane scout probe, protects both short corner exits,
then banks MP for path-scored bursts.  Successful routes are repeated; failed
routes and structure-heavy opponents draw a measured demolisher component.
"""

import json
import math
import sys
import time
import traceback

import gamelib


class AlgoStrategy(gamelib.AlgoCore):
    """Small, bounded, configuration-driven pressure policy."""

    LANE_POINTS = (
        (14, 0), (13, 0), (16, 2), (11, 2), (18, 4),
        (9, 4), (20, 6), (7, 6), (24, 10), (3, 10),
    )

    def __init__(self):
        super().__init__()
        self.ready = False
        self.deadline = 0.0
        self.breach_heat = [0.0, 0.0, 0.0]
        self.breach_sites = {}
        self.lane_trials = {}
        self.lane_breaches = {}
        self.mobile_origins = {}
        self.active_wave_turn = -1
        self.active_wave_size = 0
        self.active_wave_breaches = 0
        self.last_wave_turn = -99
        self.last_wave_rate = 0.0
        self.last_primary = None
        self.failed_primary = None

    def on_game_start(self, config):
        self.config = config
        try:
            units = config["unitInformation"]
            if len(units) < 6:
                raise ValueError("expected six playable unit definitions")
            self.wall, self.support, self.turret = [units[i]["shorthand"] for i in range(3)]
            self.scout, self.demolisher, self.interceptor = [units[i]["shorthand"] for i in range(3, 6)]
            self.scout_index, self.demolisher_index = 3, 4

            self.scout_hp = self._positive(units[3].get("startHealth"), 1.0)
            self.demo_hp = self._positive(units[4].get("startHealth"), 1.0)
            self.demo_range = self._positive(units[4].get("attackRange"), 1.0)
            self.scout_cost = self._positive(units[3].get("cost2"), 1.0)
            self.demo_cost = self._positive(units[4].get("cost2"), self.scout_cost)
            resources = config.get("resources", {})
            self.base_income = self._positive(resources.get("bitsPerRound"), 5.0)

            soft_ms = self._positive(
                config.get("timingAndReplay", {}).get("waitTimeBotSoft"), 4000.0
            )
            # The work is deliberately tiny; this cap keeps optional path probes
            # far below the platform's five-second soft limit.
            self.turn_budget_s = min(0.80, max(0.08, soft_ms / 1000.0 * 0.15))
            self.ready = True
        except Exception:
            self.ready = False
            gamelib.debug_write("[pressure] startup error:\n" + traceback.format_exc()[:1200])

    @staticmethod
    def _positive(value, fallback):
        try:
            value = float(value)
            return value if math.isfinite(value) and value > 0 else float(fallback)
        except (TypeError, ValueError):
            return float(fallback)

    def on_turn(self, turn_state):
        state = None
        started = time.monotonic()
        self.deadline = started + getattr(self, "turn_budget_s", 0.25)
        try:
            state = gamelib.GameState(self.config, turn_state)
            state.suppress_warnings(True)
            if self.ready:
                self._finish_previous_wave(state.turn_number)
                self._play(state)
                elapsed_ms = (time.monotonic() - started) * 1000.0
                gamelib.debug_write(
                    "[pressure] t={} wave_rate={:.2f} elapsed_ms={:.1f}".format(
                        state.turn_number, self.last_wave_rate, elapsed_ms
                    )
                )
        except Exception:
            gamelib.debug_write("[pressure] safe hold:\n" + traceback.format_exc()[:1200])
        finally:
            self._submit_safely(state)

    def _play(self, state):
        self._decay_breach_heat()
        board = self._scan_board(state)
        self._build_core(state)
        self._patch_breaches(state)
        self._expand_defense(state)
        self._offense(state, board)
        self._emergency_interceptors(state)

    def _build_core(self, state):
        """Protect both short corner exits before buying central depth."""
        state.attempt_spawn(
            self.turret,
            [[3, 12], [24, 12], [13, 11], [14, 11], [8, 11], [19, 11]],
        )
        state.attempt_spawn(
            self.wall,
            [[0, 13], [27, 13], [3, 13], [24, 13], [13, 12], [14, 12]],
        )
        state.attempt_upgrade([[3, 12], [24, 12], [13, 11], [14, 11]])
        state.attempt_upgrade([[0, 13], [27, 13]])
        state.attempt_spawn(self.support, [13, 2])

    def _expand_defense(self, state):
        if not self._time_left():
            return
        state.attempt_spawn(self.support, [14, 2])
        state.attempt_spawn(self.turret, [[6, 10], [21, 10]])
        state.attempt_spawn(self.wall, [[6, 11], [21, 11], [10, 10], [17, 10]])
        state.attempt_upgrade([[13, 2], [14, 2], [8, 11], [19, 11]])

    def _patch_breaches(self, state):
        """Spend SP specifically in the region that actually leaked."""
        exact_sites = sorted(
            self.breach_sites.items(), key=lambda item: (-item[1], item[0][1], item[0][0])
        )
        for (x, y), count in exact_sites[:3]:
            if not self._time_left():
                return
            guard_y = min(13, y + 1)
            toward_center = 1 if x < 14 else -1
            guards = [[x, guard_y], [x + toward_center, guard_y]]
            for guard in guards:
                if state.game_map.in_arena_bounds(guard):
                    existing = state.contains_stationary_unit(guard)
                    if existing and existing.unit_type != self.turret:
                        continue
                    if not existing:
                        state.attempt_spawn(self.turret, guard)
                    state.attempt_upgrade(guard)
                    if state.contains_stationary_unit(guard):
                        break
            if count >= 2 and state.game_map.in_arena_bounds([x, y]):
                state.attempt_spawn(self.wall, [x, y])

        patches = (
            ([[4, 9], [7, 8]], [[3, 10], [6, 9]]),
            ([[11, 6], [16, 6]], [[12, 6], [15, 6]]),
            ([[23, 9], [20, 8]], [[24, 10], [21, 9]]),
        )
        order = sorted(range(3), key=lambda i: (-self.breach_heat[i], i))
        for region in order:
            heat = self.breach_heat[region]
            if heat < 0.5 or not self._time_left():
                continue
            turrets, walls = patches[region]
            state.attempt_spawn(self.turret, turrets[0])
            state.attempt_spawn(self.wall, walls[0])
            state.attempt_upgrade(turrets[0])
            if heat >= 1.5:
                state.attempt_spawn(self.turret, turrets[1])
                state.attempt_spawn(self.wall, walls[1])

    def _emergency_interceptors(self, state):
        """Use MP defensively only after evidence of a leak and a banked threat."""
        if max(self.breach_heat) < 0.8:
            return
        enemy_mp = float(state.get_resource(state.MP, 1) or 0.0)
        threshold = max(self.base_income * 1.6, self.scout_cost * 7.0)
        if enemy_mp < threshold:
            return
        region = max(range(3), key=lambda i: (self.breach_heat[i], -i))
        lane = ([7, 6], [13, 0], [20, 6])[region]
        state.attempt_spawn(self.interceptor, lane, 1)

    def _scan_board(self, state):
        enemy_structures = []
        counts = {self.wall: 0, self.turret: 0, self.support: 0}
        side_counts = [{self.wall: 0, self.turret: 0, self.support: 0} for _ in range(2)]
        for location in state.game_map:
            for unit in state.game_map[location]:
                if unit.player_index != 1 or not unit.stationary:
                    continue
                enemy_structures.append(unit)
                if unit.unit_type in counts:
                    counts[unit.unit_type] += 1
                    side_counts[0 if unit.x < 14 else 1][unit.unit_type] += 1
        return {"units": enemy_structures, "counts": counts, "sides": side_counts}

    def _offense(self, state, board):
        if not self._time_left():
            return
        probes = self._lane_probes(state, board)
        if not probes:
            return
        affordable_scouts = state.number_affordable(self.scout) or 0
        if affordable_scouts <= 0:
            return

        # Immediate two-lane tempo probe.  It produces lane-specific evidence
        # without spending the opening on interceptors.
        if state.turn_number == 0:
            primary, secondary = self._distinct_pair(probes)
            first = max(1, int(math.ceil(affordable_scouts * 0.6)))
            spawned = state.attempt_spawn(self.scout, list(primary["lane"]), first)
            if secondary is not None:
                spawned += state.attempt_spawn(
                    self.scout, list(secondary["lane"]), affordable_scouts - spawned
                )
            self._mark_wave(state.turn_number, spawned, primary["lane"])
            return

        mp = float(state.get_resource(state.MP) or 0.0)
        target = max(self.base_income * 1.6, self.scout_cost * 8.0)
        turret_count = board["counts"][self.turret]
        if turret_count >= 10:
            target *= 1.15
        if self.last_wave_rate >= 0.18:
            target *= 0.88
        elif self.last_wave_turn >= 0 and self.last_wave_rate == 0.0:
            target *= 1.06
        opening_burst = state.turn_number == 2 and mp >= target * 0.58
        banked_burst = (state.turn_number - self.last_wave_turn >= 2 and mp >= target)
        if not (opening_burst or banked_burst):
            return

        primary, secondary = self._distinct_pair(probes)
        use_demos = self._should_use_demos(board, probes)
        spawned = 0
        if use_demos and state.number_affordable(self.demolisher):
            demo_probe = min(
                probes,
                key=lambda p: (p["exposure"] / self.demo_hp - 1.6 * p["targets"], p["priority"]),
            )
            mobile_budget = max(1, int(mp / self.scout_cost))
            demo_count = min(
                int(state.number_affordable(self.demolisher) or 0),
                max(1, mobile_budget // 4),
            )
            spawned += state.attempt_spawn(
                self.demolisher, list(demo_probe["lane"]), demo_count
            )

        remaining = int(state.number_affordable(self.scout) or 0)
        if remaining > 0:
            committed = self._committed_probe(probes)
            if committed is not None:
                primary = committed
            primary_count = remaining
            if secondary is not None and remaining >= 8 and committed is None:
                primary_count = max(1, int(math.ceil(remaining * 0.72)))
            spawned += state.attempt_spawn(self.scout, list(primary["lane"]), primary_count)
            remaining = int(state.number_affordable(self.scout) or 0)
            if remaining > 0 and secondary is not None:
                spawned += state.attempt_spawn(self.scout, list(secondary["lane"]), remaining)
        self._mark_wave(state.turn_number, spawned, primary["lane"])

    def _lane_probes(self, state, board):
        probes = []
        for priority, lane_tuple in enumerate(self.LANE_POINTS):
            if not self._time_left():
                break
            lane = list(lane_tuple)
            if state.contains_stationary_unit(lane):
                continue
            path = state.find_path_to_edge(lane)
            if not path:
                continue
            exposure = 0.0
            threatening_turrets = set()
            for step in path:
                if not self._time_left():
                    break
                for attacker in state.get_attackers(step, 0):
                    if attacker.unit_type == self.turret:
                        exposure += float(attacker.damage_i)
                        threatening_turrets.add((attacker.x, attacker.y))

            targets = set()
            walls_near = set()
            range_sq = self.demo_range * self.demo_range
            for unit in board["units"]:
                for step in path:
                    if (unit.x - step[0]) ** 2 + (unit.y - step[1]) ** 2 <= range_sq:
                        targets.add((unit.x, unit.y))
                        if unit.unit_type == self.wall:
                            walls_near.add((unit.x, unit.y))
                        break
            trials = self.lane_trials.get(lane_tuple, 0)
            breaches = self.lane_breaches.get(lane_tuple, 0)
            success = breaches / float(max(1, trials))
            failed_probe = min(5.0, trials / 2.5) if trials >= 3 and breaches == 0 else 0.0
            if self.failed_primary == lane_tuple:
                failed_probe += 6.0
            score = (
                exposure / self.scout_hp
                + 0.20 * len(threatening_turrets)
                + 0.10 * len(walls_near)
                + 0.01 * len(path)
                + 0.35 * priority
                + failed_probe
                - 7.0 * success
            )
            endpoint_side = 0 if path[-1][0] < 14 else 1
            probes.append(
                {
                    "lane": lane_tuple,
                    "score": score,
                    "exposure": exposure,
                    "targets": len(targets),
                    "endpoint_side": endpoint_side,
                    "priority": priority,
                }
            )
        probes.sort(key=lambda p: (p["score"], p["priority"]))
        return probes

    @staticmethod
    def _distinct_pair(probes):
        primary = probes[0]
        secondary = next(
            (probe for probe in probes[1:] if probe["endpoint_side"] != primary["endpoint_side"]),
            probes[1] if len(probes) > 1 else None,
        )
        return primary, secondary

    def _committed_probe(self, probes):
        if self.last_wave_turn >= 0 and self.last_wave_rate == 0.0:
            return None
        best = None
        for probe in probes:
            lane = probe["lane"]
            trials = self.lane_trials.get(lane, 0)
            breaches = self.lane_breaches.get(lane, 0)
            if trials < 3 or breaches <= 0:
                continue
            candidate = (-(breaches / float(trials)), -breaches, probe["score"], probe["priority"], probe)
            if best is None or candidate[:-1] < best[:-1]:
                best = candidate
        return best[-1] if best is not None else None

    def _should_use_demos(self, board, probes):
        counts = board["counts"]
        soft_structures = counts[self.wall] + counts[self.support]
        best_targets = max((probe["targets"] for probe in probes), default=0)
        return (
            soft_structures >= 6
            and best_targets >= 3
            and soft_structures >= counts[self.turret] * 1.35
            and not (self.last_wave_turn >= 0 and self.last_wave_rate == 0.0)
        )

    def _mark_wave(self, turn, spawned, primary):
        if spawned <= 0:
            return
        self.active_wave_turn = turn
        self.active_wave_size = spawned
        self.active_wave_breaches = 0
        self.last_wave_turn = turn
        self.last_primary = tuple(primary)

    def _finish_previous_wave(self, turn):
        if self.active_wave_turn < 0 or self.active_wave_turn >= turn:
            return
        self.last_wave_rate = self.active_wave_breaches / float(max(1, self.active_wave_size))
        self.failed_primary = self.last_primary if self.last_wave_rate == 0.0 else None
        self.active_wave_turn = -1
        self.active_wave_size = 0
        self.active_wave_breaches = 0

    def _decay_breach_heat(self):
        self.breach_heat = [heat * 0.88 for heat in self.breach_heat]

    def _time_left(self):
        return time.monotonic() < self.deadline

    def on_action_frame(self, turn_string):
        """Record-only hot path: exact spawn origins, attack success, and leaks."""
        try:
            state = json.loads(turn_string)
            events = state.get("events", {})
            for spawn in events.get("spawn", ()):  # [loc, type, id, owner]
                if len(spawn) < 4 or spawn[3] != 1:
                    continue
                if spawn[1] not in (self.scout_index, self.demolisher_index):
                    continue
                lane = (int(spawn[0][0]), int(spawn[0][1]))
                unit_id = str(spawn[2])
                self.mobile_origins[unit_id] = lane
                self.lane_trials[lane] = self.lane_trials.get(lane, 0) + 1
            for breach in events.get("breach", ()):  # [loc, damage, type, id, owner]
                if len(breach) < 5:
                    continue
                if breach[4] == 1:
                    lane = self.mobile_origins.get(str(breach[3]))
                    if lane is not None:
                        self.lane_breaches[lane] = self.lane_breaches.get(lane, 0) + 1
                    self.active_wave_breaches += 1
                else:
                    x = int(breach[0][0])
                    y = int(breach[0][1])
                    region = 0 if x <= 8 else (2 if x >= 19 else 1)
                    self.breach_heat[region] += 1.0
                    site = (x, y)
                    self.breach_sites[site] = self.breach_sites.get(site, 0) + 1
        except Exception:
            pass

    @staticmethod
    def _submit_safely(state):
        try:
            if state is not None:
                state.submit_turn()
                return
        except Exception:
            gamelib.debug_write("[pressure] submit fallback")
        try:
            sys.stdout.write("[]\n[]\n")
            sys.stdout.flush()
        except Exception:
            pass


if __name__ == "__main__":
    AlgoStrategy().start()
