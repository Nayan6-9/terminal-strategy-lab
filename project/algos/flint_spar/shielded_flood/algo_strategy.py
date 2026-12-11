"""Spar: support-shielded corner-launch scout floods (tiger_v1 ranked killers).

Escalation of flank_flood to ranked strength: upgraded supports shield each
wave (+4-7 HP/scout), first wave lands ~T4 (mirrors the T3 floods in tiger
losses 21-51-32/42), then 20+ scout dumps from rotating deep edge tiles.
"""
import gamelib


class AlgoStrategy(gamelib.AlgoCore):
    ROW_TURRETS = [[x, 13] for x in range(2, 26) if x not in (7, 8, 19, 20)]
    GAP_GUARDS = [[6, 12], [9, 12], [18, 12], [21, 12]]
    CORNERS = [[0, 13], [1, 13], [26, 13], [27, 13]]
    # Shield the exit corridors of both flank lanes (support range 7 upgraded).
    # Capped at ranked strength: ~2-4 supports (+8-16 HP/scout), not a super-stack.
    SUPPORTS = [[11, 4], [16, 4], [10, 5], [17, 5]]
    LAUNCHES = [[10, 3], [20, 6], [6, 7], [17, 3]]

    def on_game_start(self, config):
        self.config = config
        ui = config["unitInformation"]
        self.WALL = ui[0]["shorthand"]
        self.SUPPORT = ui[1]["shorthand"]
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
        for loc in self.SUPPORTS[:2 + min(2, self.wave)]:
            gs.attempt_spawn(self.SUPPORT, loc)
            if self.wave >= 2:
                gs.attempt_upgrade(loc)
        for loc in self.ROW_TURRETS:
            gs.attempt_spawn(self.TURRET, loc)
        for loc in self.GAP_GUARDS + self.ROW_TURRETS:
            gs.attempt_upgrade(loc)
        # First wave early (~T4, mirrors ranked T3 floods), then bank bigger.
        need = 15 if self.wave == 0 else 20
        if gs.get_resource(gs.MP) >= need:
            spawn = self.LAUNCHES[self.wave % len(self.LAUNCHES)]
            if gs.can_spawn(self.SCOUT, spawn):
                gs.attempt_spawn(self.SCOUT, spawn, 1000)
                self.wave += 1
        gs.submit_turn()


if __name__ == "__main__":
    AlgoStrategy().start()
