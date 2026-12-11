"""
Sparring Partner B -- "Fortress Turtle" (mimic of the turn-99 turtle archetype;
LIVE_META.md section 4, Partner B + section 2c). Covers lethal vectors L11, L13,
L14 and the T99 time-tiebreak lesson (L18/W9).

Behavior (this bot is P1, defends bottom half y=0..13, attacks UP toward y=27).
LIVE_META opponent-half coords (y=14 midline, y=27 back edge) are mirrored to P1
via  y_p1 = 27 - y_top:  their wall curtain y=14..18 -> our y=13..9, their
support dome y=22..25 -> our y=5..2, their flank turrets (2,16)/(25,16) ->
(2,11)/(25,11), their demolisher flanks (3,17)/(24,17) -> (3,10)/(24,10).

Defense (built almost entirely in the first two turns to keep later compute
near-zero for the tiebreak):
  * A dense continuous WALL curtain across the front (y=13), upgraded to 120 HP.
  * 3-4 flank+center TURRETS upgraded to 16 dmg (range stays 4.5-class).
  * A growing SUPPORT dome behind the wall: 6 to open, +1 per turn toward ~18.
  * A cheap wall-cycling probe on two flank tiles to shape enemy paths
    (build+remove same turn; removal takes 1 turn; 0.8 refund makes it ~free).

Attack: this is a turtle -- it attacks RARELY. Alternating demolisher flank
waves (7 -> 10 -> 9 -> 9) every ~7 turns, otherwise it banks and sits, keeping
per-turn compute minimal so that at equal HP on T99 it wins the compute tiebreak.

All unit stats/costs read from config; only board coords, integer wave sizes,
and turn thresholds are literals (encoding observed ranked timings).
Stdlib-only, crash-guarded, compute-lean.
"""

import gamelib


class AlgoStrategy(gamelib.AlgoCore):

    def on_game_start(self, config):
        self._config = config
        ui = config["unitInformation"]

        # Unit shorthands (spec-fixed indices)
        self.WALL = ui[0]["shorthand"]
        self.SUPPORT = ui[1]["shorthand"]
        self.TURRET = ui[2]["shorthand"]
        self.SCOUT = ui[3]["shorthand"]
        self.DEMOLISHER = ui[4]["shorthand"]
        self.INTERCEPTOR = ui[5]["shorthand"]

        # Costs from config (never hardcode economy)
        self.wall_cost = ui[0].get("cost1", 1)
        self.wall_upg_cost = ui[0].get("upgrade", {}).get("cost1", self.wall_cost)
        self.turret_cost = ui[2].get("cost1", 2)
        self.support_cost = ui[1].get("cost1", 4)
        self.demo_cost = ui[4].get("cost2", 2)

        # --- Wall curtain across the front row (mirror of opp y=14 line). ---
        # Leave the two extreme corners open as our own attack exits.
        self.WALL_CURTAIN = [[x, 13] for x in range(1, 27)]

        # --- Upgraded turrets: two flanks + two center (behind the curtain). ---
        self.TURRETS = [[2, 11], [25, 11], [11, 11], [16, 11]]

        # --- Support dome behind the wall (mirror of opp y=22..25 arc). ---
        # Opens with these 6; then one new support per turn toward ~18.
        self.SUPPORT_SEED = [[11, 4], [12, 3], [13, 2], [14, 2], [15, 3], [16, 4]]
        # Extra dome tiles filled one-per-turn after the seed.
        self.SUPPORT_FILL = [[10, 5], [17, 5], [11, 3], [16, 3], [12, 4], [15, 4],
                             [13, 3], [14, 3], [9, 5], [18, 5], [10, 4], [17, 4]]

        # --- Wall-cycling probe tiles (build+remove same turn, ~free). ---
        self.PROBE_TILES = [[2, 12], [25, 12]]

        # --- Attack: alternating demolisher flanks, rare waves. ---
        self.DEMO_FLANK_L = [3, 10]   # mirror of opp (3,17)
        self.DEMO_FLANK_R = [24, 10]  # mirror of opp (24,17)
        self.DEMO_WAVES = [7, 10, 9, 9]   # escalating-ish wave sizes
        self.ATTACK_PERIOD = 7            # a wave only every ~7 turns (turtle)
        self.ATTACK_FIRST = 6             # first wave no earlier than this turn
        self._wave_idx = 0

    def on_action_frame(self, turn_string):
        pass  # O(1): keep per-turn compute minimal for the tiebreak.

    def on_turn(self, turn_state):
        gs = gamelib.GameState(self._config, turn_state)
        try:
            self._build_defense(gs)
            self._maybe_attack(gs)
            self._probe(gs)
        except Exception as e:  # never crash -> never forfeit
            gamelib.debug_write("[meta_fortress] on_turn exception: {}".format(e))
        finally:
            gs.submit_turn()

    # ------------------------------------------------------------------
    def _build_defense(self, gs):
        """Core fortress up front; upgrades + one support per turn thereafter."""
        # 1) Turrets first (they carry the defense) then the wall curtain.
        gs.attempt_spawn(self.TURRET, self.TURRETS)
        gs.attempt_spawn(self.WALL, self.WALL_CURTAIN)

        # 2) Seed the support dome (front-loaded in the first turns).
        gs.attempt_spawn(self.SUPPORT, self.SUPPORT_SEED)

        # 3) Upgrade turrets to 16 dmg, then the front walls to 120 HP.
        gs.attempt_upgrade(self.TURRETS)
        gs.attempt_upgrade(self.WALL_CURTAIN)

        # 4) One new support per turn toward ~18 total (dome growth).
        if gs.turn_number >= 1:
            for loc in self.SUPPORT_FILL:
                if gs.can_spawn(self.SUPPORT, loc):
                    if gs.attempt_spawn(self.SUPPORT, loc):
                        break  # exactly one per turn keeps SP + compute lean

    def _maybe_attack(self, gs):
        """Rare alternating demolisher flank waves; otherwise bank and sit."""
        t = gs.turn_number
        if t < self.ATTACK_FIRST or (t - self.ATTACK_FIRST) % self.ATTACK_PERIOD != 0:
            return  # turtle: no wave this turn

        want = self.DEMO_WAVES[min(self._wave_idx, len(self.DEMO_WAVES) - 1)]
        # Alternate flanks each successive wave.
        spawn = self.DEMO_FLANK_L if (self._wave_idx % 2 == 0) else self.DEMO_FLANK_R

        affordable = int(gs.get_resource(gs.MP) // self.demo_cost)
        n = min(want, affordable)
        if n >= 1 and gs.can_spawn(self.DEMOLISHER, spawn, n):
            gs.attempt_spawn(self.DEMOLISHER, spawn, n)
            self._wave_idx += 1

    def _probe(self, gs):
        """Wall-cycling path-shaping probe: build a transient wall then remove it."""
        for loc in self.PROBE_TILES:
            if gs.can_spawn(self.WALL, loc):
                if gs.attempt_spawn(self.WALL, loc):
                    gs.attempt_remove([loc])  # removal takes 1 turn; 0.8 refund


if __name__ == "__main__":
    AlgoStrategy().start()
