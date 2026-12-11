"""Faithful replay opponent: plays a recorded funnel-fortress + scout-flood game.

Moves come from moves.json — the exact per-turn structure/mobile spawns of a real
competition opponent that beat our submission, converted to own-frame coordinates
(y_own = 27 - y_absolute) so the engine reproduces them on whichever side this runs.
Every unit identifier comes from the live config; nothing here is scored, this is a
deterministic sparring/regression opponent only.
"""

import json
import os
import sys
import time
import traceback

import gamelib


class AlgoStrategy(gamelib.AlgoCore):
    def __init__(self):
        super().__init__()
        self.config = None
        self.ready = False
        self.moves = {}
        self.shorthand = {}
        self.turn_budget_s = 3.0

    def on_game_start(self, config):
        self.config = config
        try:
            units = config["unitInformation"]
            # type index -> shorthand: 0 wall,1 support,2 turret,3 scout,4 demo,5 interceptor
            self.shorthand = {i: units[i]["shorthand"] for i in range(min(6, len(units)))}
            soft_ms = float(config.get("timingAndReplay", {}).get("waitTimeBotSoft", 5000))
            self.turn_budget_s = max(0.5, (soft_ms / 1000.0) * 0.75)
            path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "moves.json")
            with open(path) as f:
                self.moves = json.load(f)
            self.ready = True
        except Exception:
            self.ready = False
            gamelib.debug_write("[boss] startup error:\n" + traceback.format_exc()[:1000])

    def on_turn(self, turn_state):
        start = time.monotonic()
        deadline = start + self.turn_budget_s
        game_state = None
        try:
            game_state = gamelib.GameState(self.config, turn_state)
            game_state.suppress_warnings(True)
            if self.ready:
                self._replay_turn(game_state, deadline)
        except Exception:
            gamelib.debug_write("[boss] turn error:\n" + traceback.format_exc()[:1000])
        finally:
            self._submit_safely(game_state)

    def _replay_turn(self, game_state, deadline):
        entry = self.moves.get(str(int(game_state.turn_number)))
        if not entry:
            return
        # Structures first (defense), then mobiles (the flood), exactly as recorded.
        for typ, x, y in entry.get("struct", []):
            if time.monotonic() >= deadline:
                return
            sh = self.shorthand.get(int(typ))
            if sh is not None:
                game_state.attempt_spawn(sh, [int(x), int(y)])
        for typ, x, y in entry.get("mobile", []):
            if time.monotonic() >= deadline:
                return
            sh = self.shorthand.get(int(typ))
            if sh is not None:
                game_state.attempt_spawn(sh, [int(x), int(y)])

    @staticmethod
    def _submit_safely(game_state):
        try:
            if game_state is not None:
                game_state.submit_turn()
                return
        except Exception:
            gamelib.debug_write("[boss] submit error:\n" + traceback.format_exc()[:500])
        try:
            sys.stdout.write("[]\n[]\n")
            sys.stdout.flush()
        except Exception:
            pass


if __name__ == "__main__":
    AlgoStrategy().start()
