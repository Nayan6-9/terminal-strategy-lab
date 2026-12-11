"""Spar: corner-launch flank scout-flood (SPAR-A, AUTOPSY_V47 LM-1).

Clones ranked killers from flint_v4.7 R22/R27/R31: front turret row with
flood corridors, bank MP to 20+, dump one huge scout wave from a deep edge
tile so it crosses the board hugging the flank and breaches the (7,6)/(20,6)
band. All 6 older spar bots launch center — this is the gate's blind spot.
"""
import gamelib


class AlgoStrategy(gamelib.AlgoCore):
    # y=13 row with gaps at x 7/8 and 19/20 so our own waves can path out.
    ROW_TURRETS = [[x, 13] for x in range(2, 26) if x not in (7, 8, 19, 20)]
    GAP_GUARDS = [[6, 12], [9, 12], [18, 12], [21, 12]]
    CORNERS = [[0, 13], [1, 13], [26, 13], [27, 13]]
    # Deep edge launches: left pair targets enemy (7,6)-band, right pair (20,6).
    LAUNCHES = [[10, 3], [20, 6], [6, 7], [17, 3]]

    def on_game_start(self, config):
        self.config = config
        ui = config["unitInformation"]
        self.WALL = ui[0]["shorthand"]
        self.TURRET = ui[2]["shorthand"]
        self.SCOUT = ui[3]["shorthand"]
        self.wave = 0

    def on_turn(self, turn_state):
        gs = gamelib.GameState(self.config, turn_state)
        gs.suppress_warnings(True)
        for loc in self.GAP_GUARDS:
            gs.attempt_spawn(self.TURRET, loc)
        for loc in self.CORNERS:
            gs.attempt_spawn(self.WALL, loc)
        for loc in self.ROW_TURRETS:
            gs.attempt_spawn(self.TURRET, loc)
        for loc in self.GAP_GUARDS + self.ROW_TURRETS:
            gs.attempt_upgrade(loc)
        # Bank, then dump everything from one corner-ish tile.
        need = 20 if self.wave == 0 else 18
        if gs.get_resource(gs.MP) >= need:
            spawn = self.LAUNCHES[self.wave % len(self.LAUNCHES)]
            if gs.can_spawn(self.SCOUT, spawn):
                gs.attempt_spawn(self.SCOUT, spawn, 1000)
                self.wave += 1
        gs.submit_turn()


if __name__ == "__main__":
    AlgoStrategy().start()
