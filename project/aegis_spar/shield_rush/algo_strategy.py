"""
Sparring partner: shield_rush — a STRONG support-boosted scout-cannon.

Archetype (the design aegis most fears): minimal-but-smart defense plus an
economy that pours SP into UPGRADED supports lining the outbound scout corridor,
then fires large, heavily-shielded scout waves on a decay-aware 3-turn bank.

Defense (cheap): two UPGRADED corner turrets + a spine wall to funnel and to
protect the launch corners.  Everything else is offense.

Economy: UPGRADED supports (shield = 1 + shieldBonusPerY * y, per config) placed
at HIGH y on the corridor side each wave passes through, so shields land where
the wave is (~8-10 HP/scout each near y=10-13).  Left-corner launches
(BOTTOM_LEFT -> TOP_RIGHT) path up-and-right => supports on the x>=13 side;
right-corner launches (BOTTOM_RIGHT -> TOP_LEFT) path up-and-left => supports on
the x<=14 side.

Attack: bank MP on a 3-turn cadence (accounting for 25%/turn decay), then dump a
large shielded scout wave (>= WAVE_FLOOR) at whichever launch corner faces the
enemy seam that breached us last (alternating corners otherwise).  If that lane
is hard-walled (path can't reach the edge, i.e. a self-destruct path), lead with
a few demolishers to crack it before the scouts.

Stats are read from config in on_game_start; only grid coordinates and integer
count thresholds are literals.
"""

import gamelib
import json


class AlgoStrategy(gamelib.AlgoCore):

    def on_game_start(self, config):
        self._config = config
        ui = config["unitInformation"]
        res = config["resources"]

        # ---- Unit shorthands (indices fixed by spec) ----
        self.WALL = ui[0]["shorthand"]
        self.SUPPORT = ui[1]["shorthand"]
        self.TURRET = ui[2]["shorthand"]
        self.SCOUT = ui[3]["shorthand"]
        self.DEMOLISHER = ui[4]["shorthand"]
        self.INTERCEPTOR = ui[5]["shorthand"]

        # ---- Costs (SP for structures, MP for mobiles) ----
        self.wall_cost = ui[0].get("cost1", 1)
        self.support_cost = ui[1].get("cost1", 4)
        self.support_upg_cost = ui[1]["upgrade"].get("cost1", 2)
        self.turret_cost = ui[2].get("cost1", 2)
        self.turret_upg_cost = ui[2]["upgrade"].get("cost1", 4)
        self.scout_cost = ui[3].get("cost2", 1)
        self.demo_cost = ui[4].get("cost2", 2)

        # SP needed to place-and-upgrade one support this turn.
        self.support_total_sp = self.support_cost + self.support_upg_cost

        # ---- MP economy (decay-aware banking) ----
        self.mp_decay = res.get("bitDecayPerRound", 0.25)

        # ---- Behavioral knobs (counts only, no stats) ----
        self.WAVE_FLOOR = 10        # min scouts to overwhelm a lane in one burst
        self.BANK_TURNS = 3         # decay-optimal bank cadence
        self.DEMO_CRACK = 3         # demolishers led ahead of scouts vs a hard wall
        self.MAX_SUPPORTS = 8       # cap the support corridor length

        # ---- Launch geometry ----
        # Two attack corners in P1 territory (y=0). Left corner -> TOP_RIGHT edge
        # (wave drifts up-and-right); right corner -> TOP_LEFT (up-and-left).
        self.LEFT_CORNER = [13, 0]
        self.RIGHT_CORNER = [14, 0]

        # Support corridors: HIGH-y tiles on the side the wave actually passes.
        # Left launch drifts to increasing x -> supports on x>=13 up the middle-right.
        self.LEFT_SUPPORTS = [
            [13, 11], [14, 10], [13, 9], [14, 8],
            [13, 7], [14, 6], [13, 5], [14, 4],
        ]
        # Right launch drifts to decreasing x -> supports on x<=14 up the middle-left.
        self.RIGHT_SUPPORTS = [
            [14, 11], [13, 10], [14, 9], [13, 8],
            [14, 7], [13, 6], [14, 5], [13, 4],
        ]

        # ---- Minimal defense ----
        # Two corner turrets (upgraded) guard the launch corners / flanks.
        self.CORNER_TURRETS = [[2, 12], [25, 12]]
        # A shallow spine wall that funnels enemy waves and shields our launch
        # corners without blocking our own outbound corridor (x in {13,14} open).
        self.SPINE_WALLS = [
            [1, 13], [2, 13], [3, 13], [25, 13], [26, 13], [27, 13],
            [7, 11], [10, 11], [17, 11], [20, 11],
        ]

        # ---- State ----
        self.next_corner = "left"       # alternate corners between waves
        self.last_breach_side = None    # "left"/"right": seam the enemy last broke
        self._last_fire_turn = -self.BANK_TURNS   # allow an early first wave

    # ------------------------------------------------------------------
    def on_action_frame(self, turn_string):
        """O(1) bookkeeping: note which side the enemy last breached us on so the
        next wave targets that (proven-weak-to-us) seam. Fully guarded — any
        format surprise is ignored rather than raising."""
        try:
            state = json.loads(turn_string)
            events = state.get("events", {})
            for ev in events.get("breach", []):
                # C1 breach event: [ [x,y], dmg, type, id, player_index ].
                # player_index 1 == self (we breached them), 2 == opponent broke us.
                loc = ev[0]
                who = ev[-1]
                if who == 2:  # our seam was breached
                    self.last_breach_side = "left" if loc[0] < 14 else "right"
        except Exception:
            pass

    def on_turn(self, turn_state):
        # Build GameState before the try so a parse failure can't leave `gs`
        # unbound and turn the finally into a NameError (a hard forfeit).
        gs = gamelib.GameState(self._config, turn_state)
        try:
            self._build_defense(gs)
            self._build_supports(gs)
            self._maybe_attack(gs)
        except Exception as e:
            gamelib.debug_write("[shield_rush] on_turn exception: {}".format(e))
        finally:
            gs.submit_turn()

    # ------------------------------------------------------------------
    def _build_defense(self, gs):
        """Minimal: two upgraded corner turrets + spine wall. Rebuild dead ones."""
        for loc in self.CORNER_TURRETS:
            if gs.can_spawn(self.TURRET, loc):
                gs.attempt_spawn(self.TURRET, loc)
        for loc in self.CORNER_TURRETS:
            units = gs.game_map[loc[0], loc[1]]
            if units and not units[0].upgraded:
                gs.attempt_upgrade(loc)
        for loc in self.SPINE_WALLS:
            if gs.can_spawn(self.WALL, loc):
                gs.attempt_spawn(self.WALL, loc)

    def _build_supports(self, gs):
        """Economy core: line the outbound corridor with UPGRADED supports so
        shields land at high y where the wave passes. Build+upgrade one at a time,
        newest closest to where the next wave will launch, until SP runs out."""
        corridor = self.LEFT_SUPPORTS if self.next_corner == "left" else self.RIGHT_SUPPORTS
        built = 0
        for loc in corridor:
            if built >= self.MAX_SUPPORTS:
                break
            units = gs.game_map[loc[0], loc[1]]
            if not units:
                # Only place if we can afford to upgrade it the same turn — an
                # un-upgraded support (2 HP shield, tiny range) is near-worthless.
                if gs.get_resource(gs.SP) >= self.support_total_sp:
                    if gs.attempt_spawn(self.SUPPORT, loc):
                        gs.attempt_upgrade(loc)
                        built += 1
                else:
                    break
            elif not units[0].upgraded:
                gs.attempt_upgrade(loc)
                built += 1
            else:
                built += 1

    def _maybe_attack(self, gs):
        """Decay-aware 3-turn bank, then dump a large shielded scout wave at the
        seam the enemy last broke (else alternate). Lead with demolishers if the
        chosen lane is hard-walled (self-destruct path)."""
        turn = gs.turn_number
        mp = gs.get_resource(gs.MP)

        # Respect the bank cadence unless we already hold a full wave's worth.
        banked_enough = mp >= self.WAVE_FLOOR * self.scout_cost
        cadence_ready = (turn - self._last_fire_turn) >= self.BANK_TURNS
        if not (banked_enough and cadence_ready):
            return

        # Aim at the seam the enemy last broke us on; else alternate corners.
        if self.last_breach_side is not None:
            side = self.last_breach_side
        else:
            side = self.next_corner
        spawn = self.LEFT_CORNER if side == "left" else self.RIGHT_CORNER

        # Fall back to the other corner if this one is blocked.
        if not gs.can_spawn(self.SCOUT, spawn):
            side = "right" if side == "left" else "left"
            spawn = self.LEFT_CORNER if side == "left" else self.RIGHT_CORNER

        mp_left = mp

        # Hard-wall check: if scouts can't reach the edge from here, the lane is
        # walled — crack it with a few demolishers first (they outrange turrets).
        path = gs.find_path_to_edge(spawn)
        target_edge = gs.get_target_edge(spawn)
        hard_walled = (
            path is None
            or (path and list(path[-1]) not in gs.game_map.get_edge_locations(target_edge))
        )
        if hard_walled:
            n_demo = min(self.DEMO_CRACK, int(mp_left // self.demo_cost))
            if n_demo >= 1 and gs.can_spawn(self.DEMOLISHER, spawn, n_demo):
                spawned = gs.attempt_spawn(self.DEMOLISHER, spawn, n_demo)
                mp_left -= spawned * self.demo_cost

        # Dump the rest of the bank as scouts in one shielded wave.
        n_scout = int(mp_left // self.scout_cost)
        if n_scout >= 1 and gs.can_spawn(self.SCOUT, spawn, n_scout):
            gs.attempt_spawn(self.SCOUT, spawn, n_scout)

        # Reset cadence and flip corners so supports migrate next time.
        self._last_fire_turn = turn
        self.next_corner = "right" if side == "left" else "left"
        self.last_breach_side = None


if __name__ == "__main__":
    algo = AlgoStrategy()
    algo.start()
