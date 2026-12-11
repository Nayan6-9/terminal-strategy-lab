"""Spar: full y=13 turret line + upgrades + corner scout farms.

Mirrors ranked losses 55/57 — wall then breach (0,13)/(27,13)/(26,12).
"""
import gamelib


class AlgoStrategy(gamelib.AlgoCore):
    def on_game_start(self, config):
        self.config = config
        ui = config["unitInformation"]
        self.TURRET = ui[2]["shorthand"]
        self.SCOUT = ui[3]["shorthand"]
        self.last = -99

    def on_turn(self, turn_state):
        gs = gamelib.GameState(self.config, turn_state)
        gs.suppress_warnings(True)
        for x in range(28):
            gs.attempt_spawn(self.TURRET, [x, 13])
        for x in range(28):
            gs.attempt_upgrade([x, 13])
        # Corner shoulder turrets
        for loc in ([1, 12], [2, 12], [26, 12], [25, 12], [3, 12], [24, 12]):
            gs.attempt_spawn(self.TURRET, loc)
            gs.attempt_upgrade(loc)
        if gs.turn_number - self.last >= 4 and gs.get_resource(gs.MP) >= 8:
            # Alternate corners
            spawn = [3, 10] if (gs.turn_number // 4) % 2 == 0 else [24, 10]
            if not gs.can_spawn(self.SCOUT, spawn):
                spawn = [14, 0]
            gs.attempt_spawn(self.SCOUT, spawn, 1000)
            self.last = gs.turn_number
        gs.submit_turn()


if __name__ == "__main__":
    AlgoStrategy().start()
