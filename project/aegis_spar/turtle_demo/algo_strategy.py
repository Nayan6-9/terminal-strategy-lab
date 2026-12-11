"""
Sparring partner 2: Turtle + Demolisher-Line Sieger.

Strategy: build a dense, upgraded turret wall behind 200-HP walls; never rush
with scouts.  Every SIEGE_CADENCE turns fire a line of demolishers down the
right lane (highest-x band) from behind the wall screen.  Interceptors fill any
remaining MP for anti-scout defence.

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

        # Unit shorthands
        self.WALL = ui[0]["shorthand"]
        self.SUPPORT = ui[1]["shorthand"]
        self.TURRET = ui[2]["shorthand"]
        self.SCOUT = ui[3]["shorthand"]
        self.DEMOLISHER = ui[4]["shorthand"]
        self.INTERCEPTOR = ui[5]["shorthand"]

        # Costs
        self.wall_cost = ui[0].get("cost1", 1)
        self.wall_upg_cost = ui[0]["upgrade"].get("cost1", 2)
        self.turret_cost = ui[2].get("cost1", 2)
        self.turret_upg_cost = ui[2]["upgrade"].get("cost1", 4)
        self.demo_cost = ui[4].get("cost2", 2)
        self.intcp_cost = ui[5].get("cost2", 1)

        # We need wall + upgrade total sp to screen each turret
        self.wall_total_sp = self.wall_cost + self.wall_upg_cost  # = 3 per upgraded wall

        # Siege cadence: fire demolishers every N turns
        self.SIEGE_CADENCE = 4

        # Demolisher spawn tile (bottom-right — targets TOP_LEFT)
        self.DEMO_SPAWN = [14, 0]

        # How many demolishers to send per siege wave (spend all available MP)
        # Actual count computed from current MP each time.

        # ---- Defensive layout ----
        # Back-row of turrets (y=11) — the "spine"
        self.SPINE_TURRETS = [
            [3, 11], [6, 11], [9, 11], [12, 11],
            [15, 11], [18, 11], [21, 11], [24, 11],
        ]
        # Front screens (y=12, directly in front of turrets at y=11)
        self.SCREEN_WALLS = [
            [3, 12], [6, 12], [9, 12], [12, 12],
            [15, 12], [18, 12], [21, 12], [24, 12],
        ]
        # Extra edge closure walls along y=13
        self.EDGE_WALLS = [
            [0, 13], [1, 13], [2, 13], [4, 13], [5, 13],
            [7, 13], [8, 13], [10, 13], [11, 13], [13, 13],
            [14, 13], [16, 13], [17, 13], [19, 13], [20, 13],
            [22, 13], [23, 13], [25, 13], [26, 13], [27, 13],
        ]
        # Additional corner turrets to cap the flanks
        self.CORNER_TURRETS = [[0, 13], [27, 13]]

    def on_action_frame(self, turn_string):
        pass  # O(1)

    def on_turn(self, turn_state):
        try:
            gs = gamelib.GameState(self._config, turn_state)
            self._build_defense(gs)
            self._maybe_siege(gs)
        except Exception as e:
            gamelib.debug_write(f"[turtle_demo] on_turn exception: {e}")
        finally:
            gs.submit_turn()

    # ------------------------------------------------------------------
    def _build_defense(self, gs):
        """Priority: screen walls (upgraded) > spine turrets (upgraded) > edge closure."""

        # 1. Screen walls — want them at 200 HP to eat demolisher fire
        for loc in self.SCREEN_WALLS:
            if gs.can_spawn(self.WALL, loc):
                gs.attempt_spawn(self.WALL, loc)
        # Upgrade any screen walls that exist and are not yet upgraded
        for loc in self.SCREEN_WALLS:
            units = gs.game_map[loc[0], loc[1]]
            if units:
                u = units[0]
                if not u.upgraded:
                    gs.attempt_upgrade(loc)

        # 2. Spine turrets
        for loc in self.SPINE_TURRETS:
            if gs.can_spawn(self.TURRET, loc):
                gs.attempt_spawn(self.TURRET, loc)

        # 3. Upgrade spine turrets (start with outer anchors for max coverage)
        for loc in self.SPINE_TURRETS:
            units = gs.game_map[loc[0], loc[1]]
            if units:
                u = units[0]
                if not u.upgraded:
                    gs.attempt_upgrade(loc)

        # 4. Close the edge with walls
        for loc in self.EDGE_WALLS:
            if gs.can_spawn(self.WALL, loc):
                gs.attempt_spawn(self.WALL, loc)

        # 5. Corner turrets if SP allows
        for loc in self.CORNER_TURRETS:
            if gs.can_spawn(self.TURRET, loc):
                gs.attempt_spawn(self.TURRET, loc)

        # 6. Repair: rebuild any dead spine turret immediately
        for loc in self.SPINE_TURRETS:
            if not gs.game_map[loc[0], loc[1]]:
                if gs.can_spawn(self.TURRET, loc):
                    gs.attempt_spawn(self.TURRET, loc)

    def _maybe_siege(self, gs):
        """Every SIEGE_CADENCE turns, fire a demolisher line down the right lane."""
        turn = gs.turn_number
        mp = gs.get_resource(gs.MP)

        if turn % self.SIEGE_CADENCE != 0:
            # Off-cadence: spend leftover MP on interceptors for anti-rush
            n_intcp = int(mp // self.intcp_cost)
            if n_intcp >= 2:
                # Place interceptors near the center to cover both lanes
                for spawn in [[13, 1], [14, 1]]:
                    if gs.can_spawn(self.INTERCEPTOR, spawn):
                        gs.attempt_spawn(self.INTERCEPTOR, spawn)
            return

        # Siege turn: send as many demolishers as we can afford
        n_demo = int(mp // self.demo_cost)
        if n_demo < 1:
            return

        spawn = self.DEMO_SPAWN
        if not gs.can_spawn(self.DEMOLISHER, spawn, n_demo):
            # Try opposite corner
            spawn = [13, 0]
        gs.attempt_spawn(self.DEMOLISHER, spawn, n_demo)


if __name__ == "__main__":
    algo = AlgoStrategy()
    algo.start()
