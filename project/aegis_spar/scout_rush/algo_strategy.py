"""
Sparring partner 1: Scout-Rush Spammer.

Strategy: build a thin front of walls for minimal path-lengthening, add one or
two turrets for colour, then bank all MP until the threshold is reached and dump
the entire bank as scouts at a single fixed corner every time.  No adaptation.

Stats are read from config in on_game_start; only grid coordinates and integer
count thresholds are literals.
"""

import gamelib
import sys


class AlgoStrategy(gamelib.AlgoCore):

    def on_game_start(self, config):
        self._config = config
        ui = config["unitInformation"]
        res = config["resources"]

        # Unit shorthands (indices are fixed by spec)
        self.WALL = ui[0]["shorthand"]
        self.SUPPORT = ui[1]["shorthand"]
        self.TURRET = ui[2]["shorthand"]
        self.SCOUT = ui[3]["shorthand"]
        self.DEMOLISHER = ui[4]["shorthand"]
        self.INTERCEPTOR = ui[5]["shorthand"]

        # Costs read from config
        self.wall_cost = ui[0].get("cost1", 1)
        self.turret_cost = ui[2].get("cost1", 2)
        self.scout_cost = ui[3].get("cost2", 1)

        # MP income / decay
        self.mp_decay = res.get("bitDecayPerRound", 0.25)
        self.bits_per_round = res.get("bitsPerRound", 1)

        # Attack threshold: bank until we have enough scouts to flood one lane.
        # 10 * scout_cost is a robust threshold; adjustable if sweep needed.
        self.MP_THRESHOLD = 10 * self.scout_cost

        # Fixed spawn corner: bottom-right corner of P1's territory.
        # Scouts spawned here target TOP_LEFT edge (opponent's right flank).
        self.SPAWN_CORNER = [14, 0]

        # Thin defensive front tiles (path-lengtheners only, not a real wall)
        self.FRONT_WALLS = [
            [0, 13], [1, 13], [2, 13], [3, 13], [4, 13],
            [23, 13], [24, 13], [25, 13], [26, 13], [27, 13],
        ]
        # Two shoulder turrets for minimal deterrence
        self.SHOULDER_TURRETS = [[3, 12], [24, 12]]

        # A couple of supports to slightly boost scouts
        self.SUPPORTS = [[13, 1], [14, 1]]

    def on_action_frame(self, turn_string):
        pass  # O(1) — nothing to track for this simple archetype

    def on_turn(self, turn_state):
        # Build GameState BEFORE the try so a parse failure can't leave `gs` unbound and
        # turn the `finally: gs.submit_turn()` into a NameError (a hard forfeit). If the
        # constructor itself raises, we let the base loop handle it rather than crash in
        # finally on an undefined name.
        gs = gamelib.GameState(self._config, turn_state)
        try:
            self._build_defense(gs)
            self._maybe_attack(gs)
        except Exception as e:
            gamelib.debug_write(f"[scout_rush] on_turn exception: {e}")
        finally:
            gs.submit_turn()

    # ------------------------------------------------------------------
    def _build_defense(self, gs):
        """Place front walls and shoulder turrets if affordable."""
        # Front walls first (cheap)
        for loc in self.FRONT_WALLS:
            if gs.can_spawn(self.WALL, loc):
                gs.attempt_spawn(self.WALL, loc)

        # Shoulder turrets
        for loc in self.SHOULDER_TURRETS:
            if gs.can_spawn(self.TURRET, loc):
                gs.attempt_spawn(self.TURRET, loc)

        # Supports behind spawn to lightly shield our scouts
        for loc in self.SUPPORTS:
            if gs.can_spawn(self.SUPPORT, loc):
                gs.attempt_spawn(self.SUPPORT, loc)

    def _maybe_attack(self, gs):
        """Dump entire MP bank as scouts once threshold is reached."""
        mp = gs.get_resource(gs.MP)
        if mp < self.MP_THRESHOLD:
            return  # Keep banking

        # Spend all MP on scouts at our fixed spawn corner
        n = int(mp // self.scout_cost)
        if n < 1:
            return
        if gs.can_spawn(self.SCOUT, self.SPAWN_CORNER, n):
            gs.attempt_spawn(self.SCOUT, self.SPAWN_CORNER, n)
        else:
            # Spawn corner might be occupied; try the other side
            alt = [13, 0]
            gs.attempt_spawn(self.SCOUT, alt, n)


if __name__ == "__main__":
    algo = AlgoStrategy()
    algo.start()
