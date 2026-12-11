"""
Sparring partner 3: Balanced / Starter-Kit-Like.

Strategy: spread turrets and walls across a standard front, mix reactive
interceptors for defence, and every ATTACK_CADENCE turns send a mixed
demolisher+scout wave at whichever side has fewer enemy turrets.  No advanced
simulation — just reactive heuristics in the starter-kit spirit.

Stats are read from config in on_game_start; only grid coordinates and integer
count thresholds are literals.  Written independently; does not copy the kit's
strategy code verbatim.
"""

import gamelib
import sys


class AlgoStrategy(gamelib.AlgoCore):

    def on_game_start(self, config):
        self._config = config
        ui = config["unitInformation"]
        res = config["resources"]

        # Unit shorthands
        self.WALL = ui[0]["shorthand"]
        self.SUPPORT = ui[1]["shorthand"]
        self.TURRET = ui[2]["shorthand"]
        self.SCOUT = ui[3]["shorthand"]
        self.DEMOLISHER = ui[4]["shorthand"]
        self.INTERCEPTOR = ui[5]["shorthand"]

        # Costs
        self.wall_cost = ui[0].get("cost1", 1)
        self.turret_cost = ui[2].get("cost1", 2)
        self.turret_upg_cost = ui[2]["upgrade"].get("cost1", 4)
        self.scout_cost = ui[3].get("cost2", 1)
        self.demo_cost = ui[4].get("cost2", 2)
        self.intcp_cost = ui[5].get("cost2", 1)

        # Attack cadence
        self.ATTACK_CADENCE = 3

        # Minimum MP before attacking
        self.MP_FLOOR = 6

        # ---- Defensive layout (symmetric spread) ----
        # Outer shoulder turrets
        self.SHOULDER_TURRETS = [[3, 12], [24, 12]]
        # Inner spread turrets
        self.INNER_TURRETS = [
            [7, 11], [11, 11], [14, 11], [18, 11], [22, 11],
        ]
        # Front-line wall cap
        self.FRONT_WALLS = [
            [0, 13], [1, 13], [2, 13], [4, 13], [5, 13],
            [6, 13], [8, 13], [9, 13], [10, 13], [13, 13],
            [14, 13], [17, 13], [19, 13], [20, 13],
            [21, 13], [23, 13], [25, 13], [26, 13], [27, 13],
        ]
        # Turret wall screens (one per inner turret)
        self.TURRET_SCREENS = [
            [7, 12], [11, 12], [14, 12], [18, 12], [22, 12],
        ]

        # Interceptor home tiles (near centre, covers both lanes)
        self.INTCP_HOMES = [[13, 1], [14, 1]]

        # Attack spawn corners
        self.LEFT_SPAWN = [13, 0]
        self.RIGHT_SPAWN = [14, 0]

        # Track which side we last attacked (alternate for unpredictability)
        self._last_attack_side = "right"

    def on_action_frame(self, turn_string):
        pass  # O(1)

    def on_turn(self, turn_state):
        try:
            gs = gamelib.GameState(self._config, turn_state)
            self._build_defense(gs)
            self._maybe_attack(gs)
        except Exception as e:
            gamelib.debug_write(f"[balanced] on_turn exception: {e}")
        finally:
            gs.submit_turn()

    # ------------------------------------------------------------------
    def _build_defense(self, gs):
        """Spread turrets+walls, upgrade shoulders, reactive interceptors."""

        # 1. Shoulder turrets first
        for loc in self.SHOULDER_TURRETS:
            if gs.can_spawn(self.TURRET, loc):
                gs.attempt_spawn(self.TURRET, loc)

        # 2. Front walls to cap the border
        for loc in self.FRONT_WALLS:
            if gs.can_spawn(self.WALL, loc):
                gs.attempt_spawn(self.WALL, loc)

        # 3. Inner turrets spread across the front
        for loc in self.INNER_TURRETS:
            if gs.can_spawn(self.TURRET, loc):
                gs.attempt_spawn(self.TURRET, loc)

        # 4. Screen walls in front of inner turrets
        for loc in self.TURRET_SCREENS:
            if gs.can_spawn(self.WALL, loc):
                gs.attempt_spawn(self.WALL, loc)

        # 5. Upgrade shoulder turrets once we can afford it
        for loc in self.SHOULDER_TURRETS:
            units = gs.game_map[loc[0], loc[1]]
            if units and not units[0].upgraded:
                gs.attempt_upgrade(loc)

        # 6. Reactive interceptors if we have leftover MP and it's not attack turn
        if gs.turn_number % self.ATTACK_CADENCE != 0:
            mp = gs.get_resource(gs.MP)
            if mp >= 2 * self.intcp_cost:
                for spawn in self.INTCP_HOMES:
                    if gs.can_spawn(self.INTERCEPTOR, spawn):
                        gs.attempt_spawn(self.INTERCEPTOR, spawn)

    def _choose_attack_side(self, gs):
        """Pick the side with fewer enemy turrets in the top rows."""
        left_turrets = 0
        right_turrets = 0
        # Scan enemy half top rows (y in [21..27]) for turrets
        for x in range(0, 14):
            for y in range(21, 28):
                units = gs.game_map[x, y]
                if units and units[0].unit_type == self.TURRET:
                    left_turrets += 1
        for x in range(14, 28):
            for y in range(21, 28):
                units = gs.game_map[x, y]
                if units and units[0].unit_type == self.TURRET:
                    right_turrets += 1

        if right_turrets < left_turrets:
            return "right"
        elif left_turrets < right_turrets:
            return "left"
        else:
            # Alternate when equal
            return "left" if self._last_attack_side == "right" else "right"

    def _maybe_attack(self, gs):
        """Every ATTACK_CADENCE turns, send a mixed demolisher+scout wave."""
        turn = gs.turn_number
        if turn % self.ATTACK_CADENCE != 0:
            return

        mp = gs.get_resource(gs.MP)
        if mp < self.MP_FLOOR:
            return

        side = self._choose_attack_side(gs)
        self._last_attack_side = side

        if side == "right":
            spawn = self.RIGHT_SPAWN
        else:
            spawn = self.LEFT_SPAWN

        # Spend 1/3 of MP on demolishers (rounded down), rest on scouts
        n_demo = max(1, int((mp / 3) // self.demo_cost))
        mp_after_demo = mp - n_demo * self.demo_cost
        n_scout = int(mp_after_demo // self.scout_cost)

        # Spawn demolishers first so they walk behind the scout screen
        if n_demo >= 1 and gs.can_spawn(self.DEMOLISHER, spawn, n_demo):
            gs.attempt_spawn(self.DEMOLISHER, spawn, n_demo)

        if n_scout >= 1 and gs.can_spawn(self.SCOUT, spawn, n_scout):
            gs.attempt_spawn(self.SCOUT, spawn, n_scout)


if __name__ == "__main__":
    algo = AlgoStrategy()
    algo.start()
