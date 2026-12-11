"""Adaptive edge-targeting scout-flood opponent for Terminal.

The bot keeps a compact, mirrored funnel on its own half, saves mobile
points for two or three turns, and then sends every affordable scout down the
live least-turret-damage scoring path.  It evaluates every legal back-edge
spawn, including the centre and both side corners, rather than assuming that a
single centre lane is always weak.
"""

import json
import math
import sys
import time
import traceback

import gamelib


class AlgoStrategy(gamelib.AlgoCore):
    """A deterministic sparring opponent that exposes weak fortress edges."""

    def __init__(self):
        super().__init__()
        self.config = None
        self.ready = False
        self.turn_budget_s = 0.0

        self.wall = None
        self.support = None
        self.turret = None
        self.scout = None
        self.turret_shot = 0.0
        self.support_shield = 0.0

        self.bank_turns = 0
        self.bank_target = 2
        self.waves_fired = 0

        # A wave remembers its planned scoring edge.  The next wave recomputes
        # that exact spawn's path, so a newly covered lane is observable without
        # relying on replay files or random probing.
        self.last_wave_spawn = None
        self.last_wave_damage = None
        self.last_target_edge = None
        self.last_target_side = None
        self.last_target_tile = None
        self.last_confirmed_breach = None

        self.defense_builds = []
        self.upgrade_order = []

    def on_game_start(self, config):
        """Read all unit and timing values from the live game configuration."""
        self.config = config
        try:
            units = config["unitInformation"]
            if len(units) < 6:
                raise ValueError("expected six Terminal unit definitions")

            self.wall = units[0]["shorthand"]
            self.support = units[1]["shorthand"]
            self.turret = units[2]["shorthand"]
            self.scout = units[3]["shorthand"]
            self.turret_shot = self._nonnegative(units[2].get("attackDamageWalker", 0.0))
            # Supports are evaluated from config, but deliberately not placed:
            # the same-turn shield experiment shortened cluster survival below
            # 30 turns by delaying the initial turret prefix.
            self.support_shield = self._nonnegative(units[1].get("shieldPerUnit", 0.0))

            soft_ms = float(config.get("timingAndReplay", {}).get("waitTimeBotSoft", 5000))
            if not math.isfinite(soft_ms) or soft_ms < 0:
                raise ValueError("invalid waitTimeBotSoft")
            # The whole turn, including the 28-lane scan, is bounded by 75% of
            # the authoritative soft deadline using a monotonic clock.
            self.turn_budget_s = (soft_ms / 1000.0) * 0.75

            self._set_defense_plan()
            self.ready = True
        except Exception:
            self.ready = False
            gamelib.debug_write("[flood_adaptive] startup error:\n" + traceback.format_exc()[:1000])

    def on_turn(self, turn_state):
        """Always submit a legal turn, even if pathing or parsing unexpectedly fails."""
        start = time.monotonic()
        deadline = start + self.turn_budget_s
        game_state = None
        try:
            game_state = gamelib.GameState(self.config, turn_state)
            game_state.suppress_warnings(True)
            if self.ready:
                self._play_turn(game_state, deadline)
        except Exception:
            gamelib.debug_write("[flood_adaptive] turn error:\n" + traceback.format_exc()[:1000])
        finally:
            self._submit_safely(game_state)

    def _set_defense_plan(self):
        """Build a compact mirrored V-funnel before spending any mobile points.

        Under ``special.json`` the first turn spends all 40 SP on a corner
        shell plus the full V-funnel wall line and its first two kill-zone
        turrets. The remaining turrets, walls, and upgrades are
        deliberately ordered as a persistent prefix, so the defense becomes
        stronger every SP tick instead of freezing after a cheap shell.
        """
        wall = self.wall
        turret = self.turret
        builds = [
            # First-turn corner survival. These structures plug the two score
            # vertices before cfr2's first scout cannon can arrive.
            (wall, [0, 13]), (wall, [27, 13]), (wall, [26, 13]),
            (turret, [2, 12]), (turret, [3, 10]), (turret, [4, 10]),
            (turret, [25, 11]), (turret, [26, 12]),
            (wall, [1, 13]), (wall, [1, 12]), (wall, [2, 11]),

            # Full V wall line: walls are cheap pathing control and complete
            # before the later turret/upgrade tail consumes SP.
            (wall, [6, 11]), (wall, [7, 10]), (wall, [8, 9]), (wall, [9, 8]),
            (wall, [10, 7]), (wall, [11, 6]), (wall, [12, 5]), (wall, [13, 4]),
            (wall, [17, 3]), (wall, [18, 4]), (wall, [19, 5]), (wall, [20, 6]),
            (wall, [21, 7]), (wall, [22, 8]), (wall, [23, 9]), (wall, [24, 10]),
            (wall, [14, 3]), (wall, [15, 3]), (wall, [16, 3]),

            # Accumulating kill-zone turrets and the last wall repairs.
            (turret, [6, 10]), (turret, [4, 9]), (turret, [7, 9]),
            (turret, [25, 12]), (turret, [5, 8]),
            (turret, [11, 4]), (turret, [16, 4]),
            (turret, [13, 6]), (turret, [14, 6]),
            (turret, [18, 6]), (turret, [20, 7]), (turret, [21, 9]),
            (turret, [19, 8]), (turret, [22, 10]),
            (turret, [6, 7]), (turret, [7, 6]),
            (wall, [3, 11]), (wall, [4, 11]),
            (wall, [24, 12]), (wall, [24, 13]),
        ]
        self.defense_builds = builds
        self.upgrade_order = [
            [2, 12], [3, 10], [4, 10], [25, 11], [26, 12],
            [6, 10], [4, 9], [7, 9], [25, 12], [5, 8],
            [11, 4], [16, 4], [13, 6], [14, 6],
            [18, 6], [20, 7], [21, 9], [19, 8], [22, 10],
        ]

    def _play_turn(self, game_state, deadline):
        self._build_defense(game_state, deadline)
        if not self._before(deadline):
            return

        # A 2, 3, 2, 3... bank cadence creates waves large enough to exploit a
        # real gap, instead of feeding the target one scout at a time.
        if self.bank_turns < self.bank_target:
            self.bank_turns += 1
            return

        selected = self._choose_wave_lane(game_state, deadline)
        if selected is None or not self._before(deadline):
            return
        spawned = game_state.attempt_spawn(self.scout, selected["spawn"], 1000)
        if spawned:
            self._remember_wave(selected)
            self.waves_fired += 1
            self.bank_turns = 0
            self.bank_target = 2 + (self.waves_fired % 2)
            gamelib.debug_write(
                "[flood_adaptive] wave={} n={} spawn={} target={} damage={:.1f}{}".format(
                    self.waves_fired, spawned, selected["spawn"], selected["end"],
                    selected["damage"], " switch" if selected["switched"] else ""))

    def _build_defense(self, game_state, deadline):
        """Idempotently restore the funnel and spend later SP on upgrades."""
        for unit, location in self.defense_builds:
            if not self._before(deadline):
                return
            game_state.attempt_spawn(unit, location)

        for location in self.upgrade_order:
            if not self._before(deadline):
                return
            game_state.attempt_upgrade(location)

    def _choose_wave_lane(self, game_state, deadline):
        """Return the best live scoring route across all 28 own back-edge tiles.

        Damage is the primary order: each tile in a static scout path is charged
        for every enemy turret that can shoot it.  Candidates whose path ends at
        a self-destruct tile are rejected.  The secondary order favors the
        side-corner and centre-tip channels that commonly expose thin fortress
        seams. The stock pathfinder normally exits one or two tiles inside an
        extreme endpoint, so nearness to those extremes breaks the tie.
        """
        if not self._before(deadline) or game_state.number_affordable(self.scout) < 1:
            return None

        candidates = []
        game_map = game_state.game_map
        lanes = (game_map.get_edge_locations(game_map.BOTTOM_LEFT) +
                 game_map.get_edge_locations(game_map.BOTTOM_RIGHT))
        for lane in lanes:
            if not self._before(deadline):
                return None
            if not game_state.can_spawn(self.scout, lane):
                continue
            candidate = self._score_lane(game_state, lane, deadline)
            if candidate is not None:
                candidates.append(candidate)

        if not candidates:
            return None

        primary = min(candidates, key=self._primary_key)
        selected = primary
        switched = False

        if self.last_target_edge is not None:
            # Compare this wave's fresh path for the *same spawn*.  A missing
            # scoring route is also a reinforcement signal: the opponent walled
            # the old lane off, so use the next weakest scoring edge.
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
                # When the two sides are within one live turret shot, rotate
                # pressure rather than repeatedly giving the defender a single
                # lane to reinforce.  The allowed slack is config-relative and
                # becomes an exact damage tie on a non-attacking config.
                other_side = [candidate for candidate in candidates
                              if candidate["side"] != self.last_target_side]
                if other_side:
                    alternate = min(other_side, key=self._primary_key)
                    slack = max(0.0, self.turret_shot)
                    if alternate["damage"] <= primary["damage"] + slack:
                        selected = alternate
                        switched = tuple(selected["spawn"]) != tuple(primary["spawn"])

        selected["switched"] = switched
        return selected

    def _score_lane(self, game_state, lane, deadline):
        """Score one legal spawn; return ``None`` for a non-scoring path."""
        try:
            target_edge = game_state.get_target_edge(lane)
            scoring_tiles = {tuple(tile) for tile in
                             game_state.game_map.get_edge_locations(target_edge)}
            path = game_state.find_path_to_edge(lane)
            if not path or tuple(path[-1]) not in scoring_tiles:
                return None

            damage = self._path_turret_damage(game_state, path, deadline)
            if damage is None or not math.isfinite(damage):
                return None

            end = tuple(int(value) for value in path[-1])
            half = game_state.game_map.HALF_ARENA
            arena = game_state.game_map.ARENA_SIZE
            # In the player-one-relative live frame the enemy scoring extremes
            # are the side corners and central top tips. GameLib's shortest-path
            # tie order usually chooses an adjacent edge tile (for example
            # [26, 15] near [27, 14]), hence this distance rank.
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
                "edge_rank": edge_rank,
                "path_length": len(path),
                "switched": False,
            }
        except Exception:
            # One malformed candidate must not prevent a legal flood through
            # another edge; on_turn still has the outer never-forfeit boundary.
            return None

    def _path_turret_damage(self, game_state, path, deadline):
        """Sum config-populated enemy turret mobile damage along a scout path."""
        damage = 0.0
        for location in path:
            if not self._before(deadline):
                return None
            for attacker in game_state.get_attackers(location, 0):
                if attacker.unit_type == self.turret:
                    shot = float(attacker.damage_i)
                    if math.isfinite(shot) and shot > 0:
                        damage += shot
        return damage

    @staticmethod
    def _primary_key(candidate):
        """Deterministic minimum-damage order with weak-edge tie preferences."""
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
        """Record the scoring edge the last wave actually reached, when known."""
        try:
            state = json.loads(turn_string)
            for breach in state.get("events", {}).get("breach", []):
                # The GameState view presented to an algorithm is always its
                # player-one-relative frame; owner 1 is therefore our scout.
                if len(breach) >= 5 and int(breach[4]) == 1:
                    location = tuple(int(value) for value in breach[0][:2])
                    self.last_confirmed_breach = location
                    # Bottom-origin scouts score only on a top edge. Matching
                    # GameState.get_target_edge's constants lets the next live
                    # scan switch away from the edge the wave truly reached.
                    if location[1] >= 14:
                        self.last_target_edge = 1 if location[0] < 14 else 0
                        self.last_target_side = "left" if location[0] < 14 else "right"
                        self.last_target_tile = location
        except Exception:
            pass

    @staticmethod
    def _nonnegative(value):
        try:
            value = float(value)
            return value if math.isfinite(value) and value > 0 else 0.0
        except (TypeError, ValueError, OverflowError):
            return 0.0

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
            gamelib.debug_write("[flood_adaptive] submit error:\n" + traceback.format_exc()[:500])
        try:
            sys.stdout.write("[]\n[]\n")
            sys.stdout.flush()
        except Exception:
            pass


if __name__ == "__main__":
    AlgoStrategy().start()
