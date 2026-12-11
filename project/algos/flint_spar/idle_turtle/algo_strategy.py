"""Spar: rebuild-only turret turtle — never spends MP.

Mirrors ranked 58 (0-0 T100). Forces flint to convert damage into breaches
or lose on secondary / stall.
"""
import gamelib


class AlgoStrategy(gamelib.AlgoCore):
    def on_game_start(self, config):
        self.config = config
        ui = config["unitInformation"]
        self.WALL = ui[0]["shorthand"]
        self.TURRET = ui[2]["shorthand"]

    def on_turn(self, turn_state):
        gs = gamelib.GameState(self.config, turn_state)
        gs.suppress_warnings(True)
        # Corner plugs + dense front
        for loc in ([0, 13], [1, 13], [26, 13], [27, 13]):
            gs.attempt_spawn(self.WALL, loc)
            gs.attempt_upgrade(loc)
        for x in range(28):
            gs.attempt_spawn(self.TURRET, [x, 13])
        for x in range(28):
            gs.attempt_upgrade([x, 13])
        for y in (12, 11):
            for x in range(2, 26):
                gs.attempt_spawn(self.TURRET, [x, y])
                gs.attempt_upgrade([x, y])
        # Never attack — pure turtle
        gs.submit_turn()


if __name__ == "__main__":
    AlgoStrategy().start()
