"""Sparring bot: y=14 turret line + scout dumps. Mirrors live meta opponents."""
import gamelib

class AlgoStrategy(gamelib.AlgoCore):
    def on_game_start(self, config):
        self.config = config
        ui = config["unitInformation"]
        self.TURRET = ui[2]["shorthand"]
        self.SCOUT = ui[3]["shorthand"]
        self.DEMOLISHER = ui[4]["shorthand"]
        self.last = -99

    def on_turn(self, turn_state):
        gs = gamelib.GameState(self.config, turn_state)
        gs.suppress_warnings(True)
        # fill y=14 turret line (our perspective: y=13 is front for us when we're bottom;
        # as p2 the engine mirrors — place on our front row y=13 from our view = their y=14 absolute)
        for x in range(28):
            gs.attempt_spawn(self.TURRET, [x, 13])
        for x in range(28):
            gs.attempt_upgrade([x, 13])
        # bank then dump scouts / demos into corners
        if gs.turn_number - self.last >= 4 and gs.get_resource(gs.MP) >= 8:
            # demolishers to crack walls, else scouts
            if gs.turn_number % 8 < 4:
                gs.attempt_spawn(self.DEMOLISHER, [14, 0], 1000)
            gs.attempt_spawn(self.SCOUT, [14, 0], 1000)
            self.last = gs.turn_number
        gs.submit_turn()

if __name__ == "__main__":
    AlgoStrategy().start()
