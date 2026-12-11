import gamelib
import random
import os
import time
import traceback
from sys import maxsize

"""
Hardened safe baseline for Terminal.

Design goals (briefing §4.6 robustness layer):
  - NEVER crash or time out: on_turn is fully wrapped; submit_turn always runs.
  - Deterministic: seed from TERMINAL_SEED env (default fixed) for reproducible regression tests.
  - Internal time budget: stop optional work if we approach the soft per-turn limit (read from config).
  - Reads ALL costs/thresholds from config — no hardcoded stats (prime directive).

Strategy is intentionally simple & solid (corner-anchored turrets + reactive defense + MP-banked
scout pressure / demolisher line). The clever, simulator-driven algo lives in a separate folder;
this one exists to be the safe slot-filler that beats the starter with zero forfeits.
"""


class AlgoStrategy(gamelib.AlgoCore):
    def __init__(self):
        super().__init__()
        seed = int(os.environ.get("TERMINAL_SEED", "1337"))
        random.seed(seed)

    def on_game_start(self, config):
        self.config = config
        global WALL, SUPPORT, TURRET, SCOUT, DEMOLISHER, INTERCEPTOR, MP, SP
        ui = config["unitInformation"]
        WALL = ui[0]["shorthand"]; SUPPORT = ui[1]["shorthand"]; TURRET = ui[2]["shorthand"]
        SCOUT = ui[3]["shorthand"]; DEMOLISHER = ui[4]["shorthand"]; INTERCEPTOR = ui[5]["shorthand"]
        MP, SP = 1, 0
        self.scored_on_locations = []
        # Soft per-turn budget (ms → s); leave headroom (use 70%).
        soft_ms = config.get("timingAndReplay", {}).get("waitTimeBotSoft", 5000)
        self.turn_budget_s = (soft_ms / 1000.0) * 0.70
        self._t0 = time.time()

    # ---- robustness core ---------------------------------------------------
    def on_turn(self, turn_state):
        self._t0 = time.time()
        game_state = gamelib.GameState(self.config, turn_state)
        game_state.suppress_warnings(True)
        try:
            self.strategy(game_state)
        except Exception:
            gamelib.debug_write("STRATEGY ERROR:\n" + traceback.format_exc())
            # fall through — we still submit whatever was queued so we never hang/forfeit.
        game_state.submit_turn()

    def _time_ok(self):
        return (time.time() - self._t0) < self.turn_budget_s

    # ---- strategy ----------------------------------------------------------
    def strategy(self, game_state):
        self.build_defences(game_state)
        self.build_reactive_defense(game_state)

        if game_state.turn_number < 3:
            self.stall_with_interceptors(game_state)
        else:
            self.offense(game_state)

        # Spare SP → economy supports in the back, then extra walls.
        if self._time_ok():
            game_state.attempt_spawn(SUPPORT, [[13, 2], [14, 2], [13, 3], [14, 3]])

    def build_defences(self, game_state):
        # Corner-anchored turrets (corners = shortest scoring routes), then central chokes.
        primary = [[3, 12], [24, 12], [13, 11], [14, 11]]
        game_state.attempt_spawn(TURRET, primary)
        # Front walls to soak damage / shape pathing.
        walls = [[0, 13], [27, 13], [3, 13], [24, 13], [13, 12], [14, 12]]
        game_state.attempt_spawn(WALL, walls)
        # Upgrade corner turrets first (biggest EV: range 2.5→3.5, dmg 5→15).
        game_state.attempt_upgrade([[3, 12], [24, 12]])
        # Secondary turrets if SP remains.
        game_state.attempt_spawn(TURRET, [[8, 11], [19, 11]])
        game_state.attempt_upgrade([[13, 11], [14, 11]])
        game_state.attempt_upgrade([[0, 13], [27, 13]])

    def build_reactive_defense(self, game_state):
        for location in self.scored_on_locations:
            build_location = [location[0], location[1] + 1]
            game_state.attempt_spawn(TURRET, build_location)
            game_state.attempt_upgrade(build_location)

    def stall_with_interceptors(self, game_state):
        edges = (game_state.game_map.get_edge_locations(game_state.game_map.BOTTOM_LEFT)
                 + game_state.game_map.get_edge_locations(game_state.game_map.BOTTOM_RIGHT))
        deploy = [loc for loc in edges if not game_state.contains_stationary_unit(loc)]
        # Two interceptors on defensive corners early to soak/scout.
        if deploy:
            for loc in ([[7, 6], [20, 6]] if game_state.turn_number > 0 else deploy[:2]):
                if game_state.get_resource(MP) >= game_state.type_cost(INTERCEPTOR)[MP]:
                    game_state.attempt_spawn(INTERCEPTOR, loc)

    def offense(self, game_state):
        # If enemy stacks the front, grind it with demolishers from behind a cheap line.
        if self.detect_enemy_front(game_state) > 10:
            self.demolisher_line(game_state)
            return
        # Otherwise: MP-banked scout pressure. Attack-timing rises with the MP cap curve.
        mp = game_state.get_resource(MP)
        threshold = 8 + game_state.turn_number // 10  # bank more as income grows
        if mp >= threshold and game_state.turn_number % 2 == 1:
            options = [[13, 0], [14, 0], [3, 10], [24, 10]]
            options = [o for o in options if not game_state.contains_stationary_unit(o)]
            if options:
                best = self.least_damage_spawn(game_state, options)
                game_state.attempt_spawn(SCOUT, best, 1000)

    def demolisher_line(self, game_state):
        for x in range(27, 5, -1):
            if not self._time_ok():
                break
            game_state.attempt_spawn(WALL, [x, 11])
        game_state.attempt_spawn(DEMOLISHER, [24, 10], 1000)

    # ---- helpers -----------------------------------------------------------
    def detect_enemy_front(self, game_state):
        total = 0
        for location in game_state.game_map:
            if location[1] in (14, 15) and game_state.contains_stationary_unit(location):
                for unit in game_state.game_map[location]:
                    if unit.player_index == 1:
                        total += 1
        return total

    def least_damage_spawn(self, game_state, options):
        damages = []
        turret_dmg = gamelib.GameUnit(TURRET, game_state.config).damage_i
        for location in options:
            path = game_state.find_path_to_edge(location)
            dmg = 0
            if path:
                for p in path:
                    dmg += len(game_state.get_attackers(p, 0)) * turret_dmg
            damages.append(dmg)
        return options[damages.index(min(damages))]

    def on_action_frame(self, turn_string):
        import json
        try:
            state = json.loads(turn_string)
            for breach in state["events"]["breach"]:
                if breach[4] != 1:  # scored on us
                    self.scored_on_locations.append(breach[0])
        except Exception:
            pass


if __name__ == "__main__":
    AlgoStrategy().start()
