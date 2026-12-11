"""Deterministic, low-overhead scout-wave opponent for Terminal.

The bot commits only a small, idempotent wall/turret shell.  It then preserves
mobile points for alternating two- and three-turn windows and releases every
affordable scout through the least turret-damage central back-edge route.
All unit identifiers, costs, damage, and timing come from the live config.
"""

import math
import sys
import time
import traceback

import gamelib


class AlgoStrategy(gamelib.AlgoCore):
    """A reproducible bank-and-flood baseline opponent."""

    def __init__(self):
        super().__init__()
        self.config = None
        self.ready = False
        self.bank_turns = 0
        self.bank_target = 2
        self.waves_fired = 0
        self.turn_budget_s = 0.0

    def on_game_start(self, config):
        """Load every game-dependent value from the server-supplied config."""
        self.config = config
        try:
            units = config["unitInformation"]
            if len(units) < 6:
                raise ValueError("expected the six Terminal unit definitions")

            self.wall = units[0]["shorthand"]
            self.turret = units[2]["shorthand"]
            self.scout = units[3]["shorthand"]

            # The special config advertises 5000 ms, yielding a 3.75 s budget.
            # This is intentionally config-relative for event-specific timing.
            soft_ms = float(config.get("timingAndReplay", {}).get("waitTimeBotSoft", 5000))
            if not math.isfinite(soft_ms) or soft_ms < 0:
                raise ValueError("invalid soft turn limit")
            self.turn_budget_s = (soft_ms / 1000.0) * 0.75
            self.ready = True
        except Exception:
            self.ready = False
            gamelib.debug_write("[scout_flood] startup error:\n" + traceback.format_exc()[:1000])

    def on_turn(self, turn_state):
        """Plan cheaply and always emit a turn, including after an unexpected error."""
        start = time.monotonic()
        deadline = start + self.turn_budget_s
        game_state = None
        try:
            game_state = gamelib.GameState(self.config, turn_state)
            game_state.suppress_warnings(True)
            if self.ready:
                self._play_turn(game_state, deadline)
        except Exception:
            gamelib.debug_write("[scout_flood] turn error:\n" + traceback.format_exc()[:1000])
        finally:
            self._submit_safely(game_state)

    def _play_turn(self, game_state, deadline):
        """Build the compact defense, then either bank MP or launch one full wave."""
        if self._before(deadline):
            self._minimal_defense(game_state)
        if not self._before(deadline):
            return

        if self.bank_turns < self.bank_target:
            self.bank_turns += 1
            return

        spawned = self._flood_scouts(game_state, deadline)
        if spawned:
            self.waves_fired += 1
            self.bank_turns = 0
            # Repeat with a deterministic 2, 3, 2, 3... bank cadence.
            self.bank_target = 2 + (self.waves_fired % 2)

    def _minimal_defense(self, game_state):
        """Use only two turrets and four inexpensive walls; affordability is config-driven."""
        # Central turrets with a shallow wall screen defend both short approaches
        # while leaving every central spawn edge open for the scout waves.
        game_state.attempt_spawn(self.turret, [[12, 11], [15, 11]])
        game_state.attempt_spawn(self.wall, [[12, 12], [15, 12], [13, 12], [14, 12]])

    def _flood_scouts(self, game_state, deadline):
        """Deploy every scout currently affordable at the safest central-back edge."""
        if not self._before(deadline):
            return 0

        # number_affordable delegates to GameState.type_cost, which reads the
        # live config and therefore also handles event-specific scout costs.
        affordable = game_state.number_affordable(self.scout)
        if not affordable:
            return 0

        lane = self._least_turret_damage_lane(game_state, deadline)
        if lane is None or not self._before(deadline):
            return 0
        # The engine performs the affordability cap.  Keeping the deliberately
        # oversized request makes this opponent match the all-in flood shape
        # used by the real loss reports.
        return game_state.attempt_spawn(self.scout, lane, 1000)

    def _least_turret_damage_lane(self, game_state, deadline):
        """Choose a deterministic back-center lane by cumulative enemy turret damage."""
        lanes = self._back_center_lanes(game_state)
        best = None
        for priority, lane in enumerate(lanes):
            if not self._before(deadline):
                return None
            if not game_state.can_spawn(self.scout, lane):
                continue
            damage = self._path_turret_damage(game_state, lane, deadline)
            if damage is None:
                return None
            candidate = (damage, priority, lane)
            if best is None or candidate < best:
                best = candidate
        return best[2] if best is not None else None

    @staticmethod
    def _back_center_lanes(game_state):
        """Return the six most central legal bottom-edge locations in fixed order.

        On the standard map this starts ``[13, 0], [14, 0]``, then expands one
        tile out along each bottom edge only when those preferred spawns are not
        usable.  Sorting supplies deterministic tie-breaking without RNG.
        """
        game_map = game_state.game_map
        lanes = (game_map.get_edge_locations(game_map.BOTTOM_LEFT)
                 + game_map.get_edge_locations(game_map.BOTTOM_RIGHT))
        center_x2 = game_map.ARENA_SIZE - 1
        lanes.sort(key=lambda point: (abs((2 * point[0]) - center_x2), point[1], point[0]))
        return lanes[:6]

    def _path_turret_damage(self, game_state, lane, deadline):
        """Estimate only turret shots along a path using config-populated unit damage."""
        path = game_state.find_path_to_edge(lane)
        if not path:
            return float("inf")

        damage = 0.0
        for location in path:
            if not self._before(deadline):
                return None
            for attacker in game_state.get_attackers(location, 0):
                if attacker.unit_type == self.turret:
                    # GameUnit.damage_i is read from the live config and includes
                    # the opponent's actual upgrade state when applicable.
                    damage += float(attacker.damage_i)
        return damage

    @staticmethod
    def _before(deadline):
        return time.monotonic() < deadline

    @staticmethod
    def _submit_safely(game_state):
        """Keep the protocol live even if construction or planning failed."""
        try:
            if game_state is not None:
                game_state.submit_turn()
                return
        except Exception:
            gamelib.debug_write("[scout_flood] submit error:\n" + traceback.format_exc()[:500])

        # GameState could not be created or could not serialize; an empty valid
        # turn is still safer than returning without emitting the required lines.
        try:
            sys.stdout.write("[]\n[]\n")
            sys.stdout.flush()
        except Exception:
            pass


if __name__ == "__main__":
    AlgoStrategy().start()
