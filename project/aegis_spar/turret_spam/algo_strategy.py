"""
Sparring partner: Turret-Spam (ranked-opponent mimic).

Reproduces the ranked opponent seen in replay 6-3-2026-15-26-18 (that
opponent was player2 there). Observed behaviour, parsed from the replay:

  * Turn 0->1: drops a heavy turret line of 20 turrets along its front
    (its absolute rows y=14..15). Almost NO walls the entire game.
  * Every subsequent turn it keeps adding turrets, filling the front row
    solid, then a full second row behind it, reaching ~54 turrets. Only a
    handful of stray walls ever appear.
  * It banks MP each turn and, when the bank reaches ~17-18 MP (roughly
    every 5-6 turns), dumps the whole bank as a Scout/Ping wave from two
    fixed back-edge tiles, split ~3:1 between them. No adaptation.

We play as player1 (bottom half), so every replayed tile is mirrored
across the horizontal mid-line: (x, y) -> (x, 27 - y). Thus the opponent's
front rows y=14/y=15 map to our y=13/y=12, and its spawn tiles y=25/26 map
to our y=1/2.

Only grid coordinates and integer count/turn thresholds are literals; all
unit shorthands, costs, and MP income/decay come from the game config read
in on_game_start.
"""

import gamelib


def _mirror(tiles):
    """Mirror opponent (top-half) tiles to our (bottom-half) tiles."""
    return [[x, 27 - y] for (x, y) in tiles]


class AlgoStrategy(gamelib.AlgoCore):

    def on_game_start(self, config):
        self._config = config
        ui = config["unitInformation"]
        res = config["resources"]

        # Unit shorthands (indices fixed by spec: 0 wall, 1 support,
        # 2 turret, 3 scout, 4 demolisher, 5 interceptor).
        self.WALL = ui[0]["shorthand"]
        self.SUPPORT = ui[1]["shorthand"]
        self.TURRET = ui[2]["shorthand"]
        self.SCOUT = ui[3]["shorthand"]

        # Costs read from config (turrets use cost1 / structure points,
        # scouts use cost2 / mobile points). Fall back to S3 defaults.
        self.turret_cost = ui[2].get("cost1", 2)
        self.scout_cost = ui[3].get("cost2", 1)

        # MP income / decay (unused for decisions but read for completeness /
        # so the banking threshold could be config-tuned later).
        self.mp_decay = res.get("bitDecayPerRound", 0.25)
        self.bits_per_round = res.get("bitsPerRound", 1)

        # --- Turret build order, mirrored from the replay's per-turn adds ---
        # Front row is the opponent's y=14 -> our y=13; second row y=15 -> y=12.
        # The lists below are the incremental additions observed each turn.
        # Any tile already occupied is simply skipped, so the schedule is
        # self-healing if a turret dies or a turn's cores fall short.
        FRONT_Y = 13   # 27 - 14
        BACK_Y = 12    # 27 - 15

        # Turn 1: the initial heavy line of 20 turrets (front row, with the
        # center gap x=11..16 and the two extreme edges left open initially).
        opening = [[x, FRONT_Y] for x in
                   [1, 2, 3, 4, 5, 6, 7, 8, 9, 10,
                    17, 18, 19, 20, 21, 22, 23, 24, 25, 26]]

        # Turns 2-4: fill the rest of the front row (center gap + edges).
        front_fill = [[x, FRONT_Y] for x in [13, 14, 12, 15, 16, 0, 11, 27]]

        # Turns 5-14: fill the full second row behind the front line.
        back_fill = [[x, BACK_Y] for x in
                     [7, 20, 6, 21, 3, 4, 13, 14, 15, 19, 22, 23, 24,
                      1, 2, 5, 12, 16, 10, 11, 17, 9, 18, 8, 25, 26]]

        # One ordered priority list. Each turn we walk it and place every
        # affordable, not-yet-built turret. This reproduces the steady
        # 20 -> ~54 growth without hardcoding a per-turn cap.
        self.TURRET_PLAN = opening + front_fill + back_fill

        # --- Scout wave behaviour ---
        # Bank MP until it reaches the observed dump threshold, then spend the
        # whole bank as scouts split across two fixed mirrored spawn tiles.
        # Observed dumps fired at MP ~17.4 / 18.9 / 18.5 -> threshold 17.
        self.WAVE_MP_THRESHOLD = 17
        # Spawn tiles mirrored from (14, 26) and (12, 25); the replay split
        # the wave roughly 3:1 between them (e.g. 13 vs 5).
        self.WAVE_TILE_MAIN = [14, 1]   # gets the bulk of the wave
        self.WAVE_TILE_SIDE = [12, 2]   # gets a small fixed share
        self.WAVE_SIDE_COUNT = 5        # matches the ~5 seen on the side tile

    def on_action_frame(self, turn_string):
        pass  # O(1) — this archetype tracks nothing between frames.

    def on_turn(self, turn_state):
        # Construct GameState before the try so a parse failure cannot leave
        # `gs` unbound and turn `finally: gs.submit_turn()` into a NameError
        # (which would be a hard forfeit).
        gs = gamelib.GameState(self._config, turn_state)
        try:
            self._build_turrets(gs)
            self._maybe_wave(gs)
        except Exception as e:
            gamelib.debug_write("[turret_spam] on_turn exception: {}".format(e))
        finally:
            gs.submit_turn()

    # ------------------------------------------------------------------
    def _build_turrets(self, gs):
        """Walk the ordered turret plan, placing every affordable turret.

        Spends all available structure points on turrets each turn, in the
        observed order, until cores run out or the plan is complete.
        """
        for loc in self.TURRET_PLAN:
            # Stop early once we can no longer afford a turret this turn.
            if gs.get_resource(gs.SP) < self.turret_cost:
                break
            if gs.can_spawn(self.TURRET, loc):
                gs.attempt_spawn(self.TURRET, loc)

    def _maybe_wave(self, gs):
        """Bank MP; once past threshold, dump the whole bank as a scout wave."""
        mp = gs.get_resource(gs.MP)
        if mp < self.WAVE_MP_THRESHOLD:
            return  # keep banking

        total = int(mp // self.scout_cost)
        if total < 1:
            return

        # Small fixed share on the side tile, the rest on the main tile.
        side = min(self.WAVE_SIDE_COUNT, total)
        main = total - side

        if side > 0 and gs.can_spawn(self.SCOUT, self.WAVE_TILE_SIDE, side):
            gs.attempt_spawn(self.SCOUT, self.WAVE_TILE_SIDE, side)
        if main > 0 and gs.can_spawn(self.SCOUT, self.WAVE_TILE_MAIN, main):
            gs.attempt_spawn(self.SCOUT, self.WAVE_TILE_MAIN, main)


if __name__ == "__main__":
    algo = AlgoStrategy()
    algo.start()
