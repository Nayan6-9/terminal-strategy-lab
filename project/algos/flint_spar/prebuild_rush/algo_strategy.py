"""Spar: T0/T1 pre-build corner rush into funnel grind (SPAR-B, AUTOPSY_V47 R31).

Spends the very first MP on scouts+interceptor from a deep edge tile before
the opponent's defense is relevant (the 9-HP swing that decided R31), then
settles into a symmetric funnel with demo waves and IC escorts.
"""
import gamelib


class AlgoStrategy(gamelib.AlgoCore):
    FUNNEL_WALLS = [[0, 13], [27, 13], [2, 11], [25, 11], [5, 12], [22, 12],
                    [7, 11], [20, 11], [11, 9], [16, 9]]
    FUNNEL_TURRETS = [[2, 10], [25, 10], [7, 10], [20, 10], [11, 8], [16, 8]]
    RUSH_SPAWN = [6, 7]

    def on_game_start(self, config):
        self.config = config
        ui = config["unitInformation"]
        self.WALL = ui[0]["shorthand"]
        self.TURRET = ui[2]["shorthand"]
        self.SCOUT = ui[3]["shorthand"]
        self.DEMOLISHER = ui[4]["shorthand"]
        self.INTERCEPTOR = ui[5]["shorthand"]
        self.last = -99

    def on_turn(self, turn_state):
        gs = gamelib.GameState(self.config, turn_state)
        gs.suppress_warnings(True)
        if gs.turn_number <= 1:
            # Pre-build rush: all MP out the door before defenses exist.
            gs.attempt_spawn(self.INTERCEPTOR, self.RUSH_SPAWN, 1)
            gs.attempt_spawn(self.SCOUT, self.RUSH_SPAWN, 1000)
        for loc in self.FUNNEL_WALLS:
            gs.attempt_spawn(self.WALL, loc)
            gs.attempt_upgrade(loc)
        for loc in self.FUNNEL_TURRETS:
            gs.attempt_spawn(self.TURRET, loc)
            gs.attempt_upgrade(loc)
        if gs.turn_number >= 2 and gs.turn_number - self.last >= 2 \
                and gs.get_resource(gs.MP) >= 8:
            gs.attempt_spawn(self.INTERCEPTOR, [3, 10], 1)
            gs.attempt_spawn(self.DEMOLISHER, [14, 0], 1000)
            self.last = gs.turn_number
        gs.submit_turn()


if __name__ == "__main__":
    AlgoStrategy().start()
