"""
Sparring Partner A -- "Turret-Wall Rusher" (mimic of the fast-kill ranked
archetype that beat aegis by T6-22; LIVE_META.md section 4, Partner A).
Covers lethal vectors L7, L10, L16, L20, W9.

Behavior (this bot is P1, defends bottom half y=0..13, attacks UP toward y=27).
Opponent-half coords in LIVE_META (y=14 midline, y=27 back) are mirrored to P1
via  y_p1 = 27 - y_top,  so their y=14 front line -> our y=13 front row and
their (13,27) spawn -> our (13,0).

Defense: dump the 40-SP opening into a continuous turret line on our front row
(y=13), fill gaps over the next turns to ~27 turrets, then upgrade one turret
per turn (dmg 5->16) cycling the whole line. Pure version: no walls, no supports.

Attack: escalating scout waves from a single front-center tile that track the MP
ramp -- 8 early -> 13 -> 15, one wave every few turns as MP re-banks, emptying
the pool each rush to snowball the +1 SP/breach bonus.

All unit stats/costs are read from config; only board coords and integer wave
sizes / turn thresholds are literals (they encode the observed ranked timings).
Stdlib-only, crash-guarded, compute-lean for the T99 time tiebreak.
"""

import gamelib


class AlgoStrategy(gamelib.AlgoCore):

    def on_game_start(self, config):
        self._config = config
        ui = config["unitInformation"]
        res = config["resources"]

        # Unit shorthands (spec-fixed indices)
        self.WALL = ui[0]["shorthand"]
        self.SUPPORT = ui[1]["shorthand"]
        self.TURRET = ui[2]["shorthand"]
        self.SCOUT = ui[3]["shorthand"]
        self.DEMOLISHER = ui[4]["shorthand"]
        self.INTERCEPTOR = ui[5]["shorthand"]

        # Costs from config (never hardcode economy)
        self.turret_cost = ui[2].get("cost1", 2)
        self.turret_upg_cost = ui[2].get("upgrade", {}).get("cost1", self.turret_cost)
        self.scout_cost = ui[3].get("cost2", 1)

        # --- Defensive line: continuous turret row across our front (y=13). ---
        # Skip the two extreme corner columns (0,27) which are edge tiles our own
        # scouts path off of; that still yields a 26-turret continuous curtain.
        self.TURRET_LINE = [[x, 13] for x in range(1, 27)]

        # --- Attack: single front-center spawn tile, escalating scout waves. ---
        self.SCOUT_SPAWN = [13, 0]        # mirror of opp (13,27)
        self.SCOUT_SPAWN_ALT = [14, 0]    # fallback if primary is blocked

        # Wave schedule: turn_index -> scout count. Tracks the observed MP ramp
        # (8 @ T1, ~13 @ T3-7, 15 @ T8+), a wave every ~3-4 turns to let MP
        # re-bank between rushes. Counts are capped by affordability at runtime.
        self.WAVE_AT = {1: 8, 3: 13, 7: 15}
        self.WAVE_PERIOD = 4      # after the scripted openers, one wave every N turns
        self.WAVE_STEADY = 15     # steady-state all-in wave size cap

    def on_action_frame(self, turn_string):
        pass  # O(1): nothing to accumulate for this archetype.

    def on_turn(self, turn_state):
        gs = gamelib.GameState(self._config, turn_state)
        try:
            self._build_defense(gs)
            self._attack(gs)
        except Exception as e:  # never crash -> never forfeit
            gamelib.debug_write("[meta_rush] on_turn exception: {}".format(e))
        finally:
            gs.submit_turn()

    # ------------------------------------------------------------------
    def _build_defense(self, gs):
        """Fill the turret line, then upgrade one turret per turn."""
        # 1) Place any missing turrets on the front line (SP permitting).
        for loc in self.TURRET_LINE:
            if gs.can_spawn(self.TURRET, loc):
                gs.attempt_spawn(self.TURRET, loc)

        # 2) From T4 on, upgrade one un-upgraded turret per turn, cycling the
        #    line center-out (the observed W9 pattern reached full upgrade ~T25).
        if gs.turn_number >= 4 and gs.get_resource(gs.SP) >= self.turret_upg_cost:
            for loc in self._center_out(self.TURRET_LINE):
                units = gs.game_map[loc[0], loc[1]]  # all TURRET_LINE tiles are in-bounds
                if units and units[0].unit_type == self.TURRET and not units[0].upgraded:
                    if gs.attempt_upgrade([loc]):
                        break  # one upgrade per turn keeps compute + SP lean

    def _attack(self, gs):
        """Escalating scout waves; empty the MP pool on wave turns."""
        t = gs.turn_number
        mp = gs.get_resource(gs.MP)

        # Decide this turn's target wave size.
        want = self.WAVE_AT.get(t)
        if want is None:
            # After the scripted openers, rush every WAVE_PERIOD turns.
            if t > 7 and t % self.WAVE_PERIOD == 0:
                want = self.WAVE_STEADY
            else:
                return  # bank MP toward the next rush (decay is accepted cost)

        affordable = int(mp // self.scout_cost)
        n = min(want, affordable)
        if n < 1:
            return

        spawn = self.SCOUT_SPAWN
        if not gs.can_spawn(self.SCOUT, spawn, n):
            spawn = self.SCOUT_SPAWN_ALT
            if not gs.can_spawn(self.SCOUT, spawn, n):
                return
        gs.attempt_spawn(self.SCOUT, spawn, n)

    # ------------------------------------------------------------------
    @staticmethod
    def _center_out(line):
        """Order a list of [x,y] by distance from center column 13.5 (center-out)."""
        return sorted(line, key=lambda loc: abs(loc[0] - 13.5))


if __name__ == "__main__":
    AlgoStrategy().start()
