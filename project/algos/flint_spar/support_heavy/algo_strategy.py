"""Spar: support-heavy wall fort, sparse front turrets — no y=14 line.

Mirrors flint_v4.7 loss 19-24-31 (timeout 5-9). Forces non-wall scout/siege plan.
"""
import gamelib


class AlgoStrategy(gamelib.AlgoCore):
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
        # Diagonal / layered walls + supports, few front turrets
        for x in range(0, 28):
            if x % 2 == 0:
                gs.attempt_spawn(self.WALL, [x, 13])
                gs.attempt_upgrade([x, 13])
        for loc in ([13, 12], [14, 12], [12, 11], [15, 11], [11, 10], [16, 10],
                    [10, 12], [17, 12], [9, 11], [18, 11]):
            gs.attempt_spawn(self.WALL, loc)
            gs.attempt_upgrade(loc)
        for loc in ([13, 11], [14, 11], [12, 10], [15, 10], [11, 9], [16, 9],
                    [10, 10], [17, 10], [13, 9], [14, 9]):
            gs.attempt_spawn(self.SUPPORT, loc)
            gs.attempt_upgrade(loc)
        for loc in ([3, 12], [4, 12], [24, 12], [23, 12], [7, 12], [20, 12]):
            gs.attempt_spawn(self.TURRET, loc)
            gs.attempt_upgrade(loc)
        if gs.turn_number - self.last >= 5 and gs.get_resource(gs.MP) >= 10:
            spawn = [14, 0] if gs.turn_number % 10 < 5 else [3, 10]
            if not gs.can_spawn(self.SCOUT, spawn):
                spawn = [14, 0]
            gs.attempt_spawn(self.SCOUT, spawn, 1000)
            self.last = gs.turn_number
        gs.submit_turn()


if __name__ == "__main__":
    AlgoStrategy().start()
