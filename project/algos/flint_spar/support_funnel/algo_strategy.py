"""Spar: diagonal funnel + support dome + demolisher/int center pressure.

Mirrors ranked loss 51 — breach (13,0)/(12,1).
Coords are our-half; staircase funnels attackers, offense dumps center.
"""
import gamelib


class AlgoStrategy(gamelib.AlgoCore):
    FUNNEL_WALLS = [
        [25, 13], [23, 12], [22, 11], [21, 10], [20, 9], [19, 8], [18, 7], [17, 6],
        [2, 13], [4, 12], [5, 11], [6, 10], [7, 9], [8, 8], [9, 7], [10, 6],
        [11, 5], [16, 5], [12, 4], [15, 4],
    ]
    SUPPORTS = [[13, 2], [14, 2], [12, 3], [15, 3], [11, 3], [16, 3], [13, 1], [14, 1]]
    TURRETS = [[3, 12], [24, 12], [10, 12], [17, 12], [4, 11], [23, 11]]

    def on_game_start(self, config):
        self.config = config
        ui = config["unitInformation"]
        self.WALL = ui[0]["shorthand"]
        self.SUPPORT = ui[1]["shorthand"]
        self.TURRET = ui[2]["shorthand"]
        self.SCOUT = ui[3]["shorthand"]
        self.DEMOLISHER = ui[4]["shorthand"]
        self.INTERCEPTOR = ui[5]["shorthand"]
        self.last = -99

    def on_turn(self, turn_state):
        gs = gamelib.GameState(self.config, turn_state)
        gs.suppress_warnings(True)
        for loc in self.FUNNEL_WALLS:
            gs.attempt_spawn(self.WALL, loc)
        for loc in self.TURRETS:
            gs.attempt_spawn(self.TURRET, loc)
            gs.attempt_upgrade(loc)
        for loc in self.SUPPORTS:
            gs.attempt_spawn(self.SUPPORT, loc)
            gs.attempt_upgrade(loc)
        if gs.turn_number - self.last >= 3 and gs.get_resource(gs.MP) >= 6:
            # Center demolisher + interceptor pressure like ranked 51
            if gs.turn_number % 6 < 3:
                gs.attempt_spawn(self.DEMOLISHER, [14, 0], 1000)
            else:
                gs.attempt_spawn(self.INTERCEPTOR, [14, 0], 1000)
                gs.attempt_spawn(self.SCOUT, [13, 0], 1000)
            self.last = gs.turn_number
        gs.submit_turn()


if __name__ == "__main__":
    AlgoStrategy().start()
