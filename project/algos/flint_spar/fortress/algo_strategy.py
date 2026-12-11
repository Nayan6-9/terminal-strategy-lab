"""Spar: wall curtain + flank turrets + scout flanks.

Mirrors ranked loss 49 — heavy walls, few turrets, left-flank breaches.
"""
import gamelib


class AlgoStrategy(gamelib.AlgoCore):
    WALLS = (
        [[x, 13] for x in range(28)]
        + [[x, 12] for x in (0, 1, 2, 3, 24, 25, 26, 27)]
        + [[3, 11], [4, 11], [23, 11], [24, 11], [5, 10], [22, 10]]
    )
    TURRETS = [[2, 11], [25, 11], [3, 10], [24, 10], [13, 11], [14, 11]]
    SUPPORTS = [[13, 9], [14, 9]]

    def on_game_start(self, config):
        self.config = config
        ui = config["unitInformation"]
        self.WALL = ui[0]["shorthand"]
        self.SUPPORT = ui[1]["shorthand"]
        self.TURRET = ui[2]["shorthand"]
        self.SCOUT = ui[3]["shorthand"]
        self.last = -99

    def on_turn(self, turn_state):
        gs = gamelib.GameState(self.config, turn_state)
        gs.suppress_warnings(True)
        for loc in self.WALLS:
            if gs.game_map.in_arena_bounds(loc):
                gs.attempt_spawn(self.WALL, loc)
                if loc[1] >= 12:
                    gs.attempt_upgrade(loc)
        for loc in self.TURRETS:
            gs.attempt_spawn(self.TURRET, loc)
            gs.attempt_upgrade(loc)
        for loc in self.SUPPORTS:
            gs.attempt_spawn(self.SUPPORT, loc)
            gs.attempt_upgrade(loc)
        if gs.turn_number - self.last >= 4 and gs.get_resource(gs.MP) >= 8:
            spawn = [5, 8] if (gs.turn_number // 4) % 2 == 0 else [22, 8]
            if not gs.can_spawn(self.SCOUT, spawn):
                spawn = [14, 0]
            gs.attempt_spawn(self.SCOUT, spawn, 1000)
            self.last = gs.turn_number
        gs.submit_turn()


if __name__ == "__main__":
    AlgoStrategy().start()
