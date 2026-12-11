"""Seamless-wall, banked scout-flood sparring bot for Terminal.

``flood_wall`` is deliberately an opponent, not a submission.  Its default
state is a complete two-row horizontal front: all 28 y=13 cells form the
gap-free barrier and all 26 valid y=12 cells form the staggered rear layer.
This is the barrier an incoming top-side mobile must cross before it can reach
either diagonal scoring edge. The only exception is an atomic launch action:
after a long MP bank, the bot removes a lane-specific front/rear pair and
deploys its entire scout bank in the same turn. Both cells are repaired before
any further mobile deployment on the following turn.

The offense is based on flood_adaptive's live lane scan.  While evaluating a
release, it temporarily opens the launch gate only in the local GameState so
that every legal spawn can be scored against the route that will exist after
the submitted removals.  The live state is restored before submission.
"""

import json
import math
import sys
import time
import traceback

import gamelib


class AlgoStrategy(gamelib.AlgoCore):
    """A deterministic high-volume scout-flood regression opponent."""

    ARENA_SIZE = 28
    FRONT_Y = 13
    REAR_Y = 12

    def __init__(self):
        super().__init__()
        self.config = None
        self.ready = False
        self.turn_budget_s = 0.0

        self.wall = None
        self.turret = None
        self.scout = None
        self.wall_cost_sp = 0.0
        self.wall_upgrade_cost_sp = 0.0
        self.wall_hp = 0.0
        self.wall_upgrade_hp = 0.0
        self.turret_shot = 0.0
        self.scout_hp = 1.0
        self.scout_tower_damage = 1.0
        self.scout_cost_mp = 1.0
        self.max_scout_bank = 1

        self.front_wall = []
        self.rear_wall = []
        self.wall_repair_order = []
        self.spawn_lanes = []
        self.gate_by_lane = {}
        self.initial_turret_sites = []
        self.turret_sites = []

        self.bank_turns = 0
        self.waves_fired = 0
        self.max_wave_size = 0
        self.wave_multiplier = 1.5
        self.min_wave = 1
        self.release_floor = 1
        self.bit_interval = 10

        self.last_wave_spawn = None
        self.last_wave_damage = None
        self.last_target_edge = None
        self.last_target_side = None
        self.last_target_tile = None
        self.last_confirmed_breach = None

    def on_game_start(self, config):
        """Load all unit and economy quantities from the active configuration."""
        self.config = config
        try:
            units = config["unitInformation"]
            if len(units) < 6:
                raise ValueError("expected six Terminal unit definitions")

            self.wall = units[0]["shorthand"]
            self.turret = units[2]["shorthand"]
            self.scout = units[3]["shorthand"]

            self.wall_cost_sp = self._positive(units[0].get("cost1", 0.0), 0.0)
            self.wall_upgrade_cost_sp = self._positive(
                units[0].get("upgrade", {}).get("cost1", self.wall_cost_sp),
                self.wall_cost_sp)
            self.wall_hp = self._positive(units[0].get("startHealth", 0.0), 1.0)
            self.wall_upgrade_hp = self._positive(
                units[0].get("upgrade", {}).get("startHealth", self.wall_hp),
                self.wall_hp)
            self.turret_shot = self._positive(units[2].get("attackDamageWalker", 0.0), 0.0)
            self.scout_hp = self._positive(units[3].get("startHealth", 0.0), 1.0)
            self.scout_tower_damage = self._positive(
                units[3].get("attackDamageTower", 0.0), 1.0)
            self.scout_cost_mp = self._positive(units[3].get("cost2", 0.0), 1.0)

            resources = config.get("resources", {})
            max_bits = self._positive(resources.get("maxBits", 0.0), 1.0)
            self.max_scout_bank = max(1, int(math.floor(max_bits / self.scout_cost_mp)))
            self.bit_interval = max(1, int(self._positive(
                resources.get("turnIntervalForBitSchedule", 10), 10)))

            # A wave should at least bring enough scout structure damage to
            # outlast one base wall by the same 1.5x saturation margin.  This
            # supplies a config-relative lower bound before live turret damage
            # makes the target larger.
            self.min_wave = max(1, int(math.ceil(
                self.wave_multiplier * self.wall_hp / self.scout_tower_damage)))
            self.release_floor = max(1, int(math.ceil(self.min_wave * 0.80)))

            soft_ms = float(config.get("timingAndReplay", {}).get("waitTimeBotSoft", 5000))
            if not math.isfinite(soft_ms) or soft_ms < 0:
                raise ValueError("invalid waitTimeBotSoft")
            self.turn_budget_s = (soft_ms / 1000.0) * 0.75

            self._set_defense_plan()
            self.ready = True
            gamelib.debug_write(
                "[flood_wall] wall={:.1f}/{:.1f} cost={:.1f}/{:.1f} "
                "min_wave={} cap={}".format(
                    self.wall_hp, self.wall_upgrade_hp, self.wall_cost_sp,
                    self.wall_upgrade_cost_sp, self.min_wave, self.max_scout_bank))
        except Exception:
            self.ready = False
            gamelib.debug_write("[flood_wall] startup error:\n" + traceback.format_exc()[:1000])

    def on_turn(self, turn_state):
        """Repair the complete wall first, then consider a single banked release."""
        start = time.monotonic()
        deadline = start + self.turn_budget_s
        game_state = None
        try:
            game_state = gamelib.GameState(self.config, turn_state)
            game_state.suppress_warnings(True)
            if self.ready:
                self._play_turn(game_state, deadline)
        except Exception:
            gamelib.debug_write("[flood_wall] turn error:\n" + traceback.format_exc()[:1000])
        finally:
            self._submit_safely(game_state)

    def _set_defense_plan(self):
        """Create a complete y=13 front wall and offset y=12 rear layer.

        The horizontal front is the seam cfr2 must cross to reach the lower
        scoring edges. A missing y=13 cell permits a long but direct run to a
        score, so every one is repaired before turrets, upgrades, or mobile
        actions.  Each ordinary edge spawn has a matching front/rear gate; the
        two extreme corner spawns need only their own front wall removed.
        """
        self.front_wall = [[x, self.FRONT_Y] for x in range(self.ARENA_SIZE)]
        self.rear_wall = [[x, self.REAR_Y] for x in range(1, self.ARENA_SIZE - 1)]
        self.wall_repair_order = self.front_wall + self.rear_wall

        # These are the 28 legal bottom-edge scout spawns, not the horizontal
        # wall cells. A candidate owns a gate at the same x-coordinate in the
        # two defensive rows.
        self.spawn_lanes = (
            [[13 - y, y] for y in range(14)] +
            [[14 + y, y] for y in range(14)]
        )
        for lane in self.spawn_lanes:
            x = lane[0]
            gate = [[x, self.FRONT_Y]]
            if 1 <= x < self.ARENA_SIZE - 1:
                gate.append([x, self.REAR_Y])
            self.gate_by_lane[tuple(lane)] = gate

        # These three mirrored bands overlap the complete y=13 barrier. They
        # are installed immediately after the front row, before the rear
        # layer, so cfr2's early T3 scout action is not allowed to grind bare
        # walls at any x-coordinate.
        self.initial_turret_sites = [
            [2, 11], [25, 11], [6, 10], [21, 10], [10, 10], [17, 10],
        ]
        self.turret_sites = self.initial_turret_sites + [
            [12, 8], [15, 8], [8, 8], [19, 8], [4, 9], [23, 9],
            [13, 7], [14, 7], [10, 7], [17, 7], [6, 7], [21, 7],
        ]

    def _play_turn(self, game_state, deadline):
        self._build_defense(game_state, deadline)
        if not self._before(deadline):
            return

        # MP is deliberately never spent on dribbles.  It starts banking from
        # turn zero, including the wall-building turns, so the first release is
        # a genuine long-bank wave rather than a 2/3-turn poke.
        self.bank_turns += 1
        # A complete front is the non-negotiable no-seam condition. The rear
        # layer is also repaired before this point, but a demo-damaged rear
        # cell is not allowed to suppress every future flood once the actual
        # scoring barrier and this launch lane's rear gate are restored.
        if not self._front_wall_is_sealed(game_state) or not self._before(deadline):
            return

        # Avoid path scans while the bank is tiny; this keeps all early turns
        # dominated by the complete defense build and keeps timing comfortably
        # below the soft deadline.
        if self.bank_turns < max(3, self.bit_interval // 2):
            return

        selected = self._choose_open_gate_lane(game_state, deadline)
        if selected is None or not self._before(deadline):
            return

        affordable = game_state.number_affordable(self.scout)
        target = self._wave_target(selected)
        if affordable < 1:
            return

        # Four income-ramp intervals give the first special.json wave roughly
        # forty turns to grow; later waves wait even longer.  In high-decay
        # configurations a bank can plateau below the live target, so the
        # release floor makes the resulting smaller wave explicit rather than
        # silently never attacking.
        bank_limit = self.bit_interval * min(5, 2 + self.waves_fired)
        reached_target = affordable >= target
        plateau_release = self.bank_turns >= bank_limit and affordable >= self.release_floor
        if not (reached_target or plateau_release):
            return

        # The scan used a local, temporary opening. These removals create the
        # exact lane-specific two-tile corridor in the submitted action; both
        # walls are
        # rebuilt before any mobile logic on the next turn.
        launch_gate = selected["gate"]
        removed = game_state.attempt_remove(launch_gate)
        if removed != len(launch_gate):
            return
        spawned = game_state.attempt_spawn(self.scout, selected["spawn"], 1000)
        if not spawned:
            return

        self._remember_wave(selected)
        self.waves_fired += 1
        self.max_wave_size = max(self.max_wave_size, spawned)
        self.bank_turns = 0
        reason = "target" if reached_target else "plateau"
        gamelib.debug_write(
            "[flood_wall] wave={} n={} {}={} target={} shots={} dmg={:.1f} "
            "spawn={} gate={} end={}{}".format(
                self.waves_fired, spawned, reason, affordable, target,
                selected["shots"], selected["damage"], selected["spawn"],
                launch_gate, selected["end"], " switch" if selected["switched"] else ""))

    def _build_defense(self, game_state, deadline):
        """Repair every wall before turrets/upgrades and before any mobile action."""
        for location in self.front_wall:
            if not self._before(deadline):
                return
            game_state.attempt_spawn(self.wall, location)

        # Initial turret coverage is deliberately ahead of the rear chevron.
        # The outer edge is already complete; six overlapping base turrets are
        # materially safer against an early scout wave than five more inner
        # walls which cannot prevent a breach through a destroyed outer tile.
        for location in self.initial_turret_sites:
            if not self._before(deadline):
                return
            game_state.attempt_spawn(self.turret, location)

        # Complete the full turret perimeter next. Each surplus core upgrades
        # the edge wall cfr2's *current* lowest-coverage top-edge path is most
        # likely to grind. cfr2 chooses from the pre-build board, making this
        # a same-turn defensive correction instead of a one-turn-late patch.
        tail_sites = self.turret_sites[len(self.initial_turret_sites):]
        for location in tail_sites:
            if not self._before(deadline):
                return
            game_state.attempt_spawn(self.turret, location)

        if not self._turrets_built(game_state, tail_sites):
            for location in self._threatened_wall_order(game_state, deadline):
                if not self._before(deadline):
                    return
                game_state.attempt_upgrade(location)
            return

        # The staggered rear layer completes after all direct front coverage.
        # It is still repaired before upgrades/mobile actions and is mandatory
        # before any flood release; an attacker that breaks one front tile is
        # then forced to spend more time under the overlapping turret bands.
        for location in self.rear_wall:
            if not self._before(deadline):
                return
            game_state.attempt_spawn(self.wall, location)

        if not self._wall_is_sealed(game_state):
            return

        # Harden the six perimeter bands before upgrading the deeper turret
        # tail. This is especially important against cfr2's early scout-alt
        # and demo-lane branches, which repeatedly pressure one scoring tile.
        # A base turret cannot stop a dense 12+ scout packet at one wall, while
        # an upgraded turret is a config-relative 16-damage kill in special.
        for location in self.initial_turret_sites:
            if not self._before(deadline):
                return
            game_state.attempt_upgrade(location)

        if not self._turrets_upgraded(game_state, self.initial_turret_sites):
            return

        # Once every base is present, spend four cores on a turret upgrade
        # before returning surplus to the low-HP wall sweep.
        for location in self.turret_sites:
            if not self._before(deadline):
                return
            game_state.attempt_upgrade(location)
        for location in self._weak_wall_order(game_state):
            if not self._before(deadline):
                return
            game_state.attempt_upgrade(location)

    def _wall_is_sealed(self, game_state):
        if not self._front_wall_is_sealed(game_state):
            return False
        for location in self.rear_wall:
            unit = game_state.contains_stationary_unit(location)
            if unit is False or unit.unit_type != self.wall:
                return False
        return True

    def _front_wall_is_sealed(self, game_state):
        """Return whether the full, gap-free y=13 scoring barrier is present."""
        for location in self.front_wall:
            unit = game_state.contains_stationary_unit(location)
            if unit is False or unit.unit_type != self.wall:
                return False
        return True

    def _turrets_upgraded(self, game_state, locations):
        for location in locations:
            unit = game_state.contains_stationary_unit(location)
            if unit is False or unit.unit_type != self.turret or not unit.upgraded:
                return False
        return True

    def _turrets_built(self, game_state, locations):
        for location in locations:
            unit = game_state.contains_stationary_unit(location)
            if unit is False or unit.unit_type != self.turret:
                return False
        return True

    def _weak_wall_order(self, game_state):
        """Return existing wall cells from lowest remaining HP to highest."""
        ranked = []
        for index, location in enumerate(self.front_wall + self.rear_wall):
            unit = game_state.contains_stationary_unit(location)
            if unit is False or unit.unit_type != self.wall or unit.upgraded:
                continue
            health = self._positive(getattr(unit, "health", 0.0), 0.0)
            max_health = self._positive(getattr(unit, "max_health", 0.0), self.wall_hp)
            ranked.append((health / max(max_health, 1.0e-6), index, location))
        ranked.sort(key=lambda item: (item[0], item[1]))
        return [location for _fraction, _index, location in ranked]

    def _threatened_wall_order(self, game_state, deadline):
        """Rank front-row walls by cfr-style lowest-coverage incoming paths.

        The enemy's top-edge scout routes currently terminate beside the
        sealed front. The wall nearest each terminus is the one a cfr2 scout
        cannon will attack first if it keeps the same pre-build route.  We
        upgrade those walls first, with a deterministic full-edge fallback.
        """
        choices = []
        game_map = game_state.game_map
        lanes = (game_map.get_edge_locations(game_map.TOP_LEFT) +
                 game_map.get_edge_locations(game_map.TOP_RIGHT))
        for lane in lanes:
            if not self._before(deadline) or game_state.contains_stationary_unit(lane):
                continue
            try:
                path = game_state.find_path_to_edge(lane)
                if not path:
                    continue
                damage = 0.0
                for location in path:
                    if not self._before(deadline):
                        return self.front_wall
                    for attacker in game_state.get_attackers(location, 1):
                        if attacker.unit_type == self.turret:
                            damage += self._positive(getattr(attacker, "damage_i", 0.0), 0.0)
                end = path[-1]
                wall = min(self.front_wall,
                           key=lambda tile: ((tile[0] - end[0]) ** 2 +
                                             (tile[1] - end[1]) ** 2,
                                             tile[1], tile[0]))
                choices.append((damage, tuple(wall)))
            except Exception:
                continue
        choices.sort(key=lambda item: (item[0], item[1][1], item[1][0]))
        ordered = []
        seen = set()
        for _damage, wall in choices:
            if wall not in seen:
                seen.add(wall)
                ordered.append([wall[0], wall[1]])
        ordered.extend(tile for tile in self._weak_wall_order(game_state)
                       if tuple(tile) not in seen)
        return ordered

    def _choose_open_gate_lane(self, game_state, deadline):
        """Reuse the adaptive all-spawn scan with a matched temporary gate.

        Every legal edge spawn gets its own virtual outer/inner opening. The
        pair is restored before the next candidate, so each score sees the
        real complete defense except for the exact gate that would be removed
        when that lane fires.
        """
        if not self._before(deadline) or game_state.number_affordable(self.scout) < 1:
            return None
        candidates = []
        for lane in self.spawn_lanes:
            if not self._before(deadline):
                return None
            gate = self.gate_by_lane.get(tuple(lane))
            candidate = self._score_lane_through_gate(game_state, lane, gate, deadline)
            if candidate is not None:
                candidates.append(candidate)
        if not candidates:
            return None

        primary = min(candidates, key=self._primary_key)
        selected = primary
        switched = False
        if self.last_target_edge is not None:
            old_lane = next((candidate for candidate in candidates
                             if tuple(candidate["spawn"]) == self.last_wave_spawn), None)
            reinforced = (old_lane is None or self.last_wave_damage is None or
                          old_lane["damage"] > self.last_wave_damage + 1.0e-6)
            if reinforced:
                alternatives = [candidate for candidate in candidates
                                if candidate["target_edge"] != self.last_target_edge]
                if alternatives:
                    selected = min(alternatives, key=self._primary_key)
                    switched = True
            else:
                other_side = [candidate for candidate in candidates
                              if candidate["side"] != self.last_target_side]
                if other_side:
                    alternate = min(other_side, key=self._primary_key)
                    if alternate["damage"] <= primary["damage"] + self.turret_shot:
                        selected = alternate
                        switched = tuple(selected["spawn"]) != tuple(primary["spawn"])
        selected["switched"] = switched
        return selected

    def _score_lane_through_gate(self, game_state, lane, gate, deadline):
        if not gate:
            return None
        saved = {}
        try:
            for location in gate:
                key = tuple(location)
                unit = game_state.contains_stationary_unit(location)
                if unit is False or unit.unit_type != self.wall:
                    return None
                saved[key] = list(game_state.game_map[key])
                game_state.game_map.remove_unit(location)
            if not game_state.can_spawn(self.scout, lane):
                return None
            candidate = self._score_lane(game_state, lane, deadline)
            if candidate is not None:
                candidate["gate"] = [list(location) for location in gate]
            return candidate
        finally:
            for key, units in saved.items():
                game_state.game_map[key] = units

    def _score_lane(self, game_state, lane, deadline):
        try:
            target_edge = game_state.get_target_edge(lane)
            scoring_tiles = {tuple(tile) for tile in
                             game_state.game_map.get_edge_locations(target_edge)}
            path = game_state.find_path_to_edge(lane)
            if not path or tuple(path[-1]) not in scoring_tiles:
                return None
            damage, shots = self._path_turret_damage(game_state, path, deadline)
            if damage is None or not math.isfinite(damage):
                return None

            end = tuple(int(value) for value in path[-1])
            half = game_state.game_map.HALF_ARENA
            arena = game_state.game_map.ARENA_SIZE
            extremes = ((0, half), (arena - 1, half),
                        (half - 1, arena - 1), (half, arena - 1))
            edge_rank = min(abs(end[0] - x) + abs(end[1] - y)
                            for x, y in extremes)
            return {
                "spawn": [int(lane[0]), int(lane[1])],
                "target_edge": target_edge,
                "end": end,
                "side": "left" if end[0] < half else "right",
                "damage": damage,
                "shots": shots,
                "edge_rank": edge_rank,
                "path_length": len(path),
                "switched": False,
            }
        except Exception:
            return None

    def _path_turret_damage(self, game_state, path, deadline):
        damage = 0.0
        shots = 0
        for location in path:
            if not self._before(deadline):
                return None, None
            for attacker in game_state.get_attackers(location, 0):
                if attacker.unit_type != self.turret:
                    continue
                shot = self._positive(getattr(attacker, "damage_i", 0.0), 0.0)
                if shot > 0:
                    damage += shot
                    shots += 1
        return damage, shots

    def _wave_target(self, candidate):
        """Use 1.5x the live path's scout-kill capacity, config-relatively."""
        turret_capacity = candidate["damage"] / max(self.scout_hp, 1.0e-6)
        target = int(math.ceil(self.wave_multiplier * turret_capacity))
        # maxBits is an authoritative configuration upper bound; it prevents
        # impossible targets when an opponent accumulates exceptional coverage.
        return max(self.min_wave, min(self.max_scout_bank, target))

    @staticmethod
    def _primary_key(candidate):
        spawn = candidate["spawn"]
        return (candidate["damage"], candidate["edge_rank"], candidate["path_length"],
                spawn[1], spawn[0])

    def _remember_wave(self, candidate):
        self.last_wave_spawn = tuple(candidate["spawn"])
        self.last_wave_damage = candidate["damage"]
        self.last_target_edge = candidate["target_edge"]
        self.last_target_side = candidate["side"]
        self.last_target_tile = candidate["end"]

    def on_action_frame(self, turn_string):
        """Use confirmed own breaches to diversify the next full wave."""
        try:
            state = json.loads(turn_string)
            for breach in state.get("events", {}).get("breach", []):
                if len(breach) >= 5 and int(breach[4]) == 1:
                    location = tuple(int(value) for value in breach[0][:2])
                    self.last_confirmed_breach = location
                    if location[1] >= 14:
                        self.last_target_edge = 1 if location[0] < 14 else 0
                        self.last_target_side = "left" if location[0] < 14 else "right"
                        self.last_target_tile = location
        except Exception:
            pass

    @staticmethod
    def _positive(value, default):
        try:
            value = float(value)
            return value if math.isfinite(value) and value > 0 else default
        except (TypeError, ValueError, OverflowError):
            return default

    @staticmethod
    def _before(deadline):
        return time.monotonic() < deadline

    @staticmethod
    def _submit_safely(game_state):
        try:
            if game_state is not None:
                game_state.submit_turn()
                return
        except Exception:
            gamelib.debug_write("[flood_wall] submit error:\n" + traceback.format_exc()[:500])
        try:
            sys.stdout.write("[]\n[]\n")
            sys.stdout.flush()
        except Exception:
            pass


if __name__ == "__main__":
    AlgoStrategy().start()
