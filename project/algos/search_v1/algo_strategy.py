"""search_v1 — a search-driven Terminal agent on the validated action-phase simulator.

Every turn: adapt the live GameState -> a sim pre-action State, enumerate defense x offense
candidate plans, sample K opponent replies (predicted-defense board + adversarial mobiles),
roll every (myplan x oppsample) through the sim under Common Random Numbers, 2-phase cull, and
commit the max-mean-EV plan. hold-all-MP is always a candidate, so bank-vs-commit is emergent.

Robustness (never crash / never forfeit): on_turn is fully wrapped; on any exception or watchdog
fire we drop to a weak safe fallback (corner turrets + a scout poke); submit_turn() always runs.
Everything (stats/costs) is read from the live config; only strategy knobs live in oracle/params.json.
"""
import os
import time
import random
import traceback

import gamelib

from oracle.params import Params
from oracle.adapter import read_board, resolve_my_plan, apply_ops_live, DF, PI, EF
from oracle.value import ValueFn
from oracle.enumerator import enumerate_candidates
from oracle.opponent_model import predict_defense, sample_opponents
from oracle.search import search

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent / "simlib"))
from config_sim import SimConfig  # noqa: E402


class AlgoStrategy(gamelib.AlgoCore):
    def __init__(self):
        super().__init__()
        self.seed = int(os.environ.get("TERMINAL_SEED", "1337"))
        random.seed(self.seed)
        self.scored_on = []          # tiles enemy breached on us (for reactive patches)
        self._turn_times = []

    def on_game_start(self, config):
        self.config = config
        self.params = Params.load()
        self.simcfg = SimConfig(raw=config)
        self.valuefn = ValueFn(self.simcfg, self.params)
        # config-relative feature flags
        self.support_shields = self.simcfg.stat(EF, False).shield_per_unit > 0 \
            or self.simcfg.stat(EF, True).shield_per_unit > 0
        soft_ms = config.get("timingAndReplay", {}).get("waitTimeBotSoft", 15000)
        self.turn_budget_s = (soft_ms / 1000.0) * self.params.search["watchdog_frac"]

    # ---- robustness core ---------------------------------------------------
    def on_turn(self, turn_state):
        t0 = time.time()
        game_state = gamelib.GameState(self.config, turn_state)
        game_state.suppress_warnings(True)
        note = "fallback"
        try:
            note = self.search_turn(game_state, t0)
        except Exception:
            gamelib.debug_write("search_v1 ERROR:\n" + traceback.format_exc()[:1500])
            try:
                self.safe_fallback(game_state)
            except Exception:
                pass
        game_state.submit_turn()
        dt = time.time() - t0
        self._turn_times.append(dt)
        # one bounded telemetry line (never a huge single debug write)
        gamelib.debug_write(f"[sv1] t={game_state.turn_number} {note} dt={dt*1000:.0f}ms")

    # ---- the search-driven turn -------------------------------------------
    def search_turn(self, game_state, t0):
        deadline = t0 + self.turn_budget_s

        def should_stop():
            return time.time() >= deadline

        board = read_board(game_state, self.simcfg)
        breaches = list(self.scored_on)

        candidates = enumerate_candidates(board, self.params, breaches, self.support_shields)
        if not candidates:
            self.safe_fallback(game_state)
            return "no-cands"

        preps = [resolve_my_plan(board, c.defense_ops, c.offense_ops) for c in candidates]
        enemy_structs, enemy_sp = predict_defense(board, self.params)
        samples = sample_opponents(board, self.params)

        res = search(preps, enemy_structs, enemy_sp, samples, self.valuefn, self.simcfg,
                     board.my_hp, board.opp_hp, board.turn, self.params, should_stop)

        best = preps[res.best_idx]
        apply_ops_live(game_state, best.ops)
        # spend leftover SP defensively so cores never sit fully idle (cheap, legal, greedy)
        self._spend_leftover(game_state)
        lbl = candidates[res.best_idx].label
        return f"{lbl} r={res.rollouts} c={len(candidates)} s={res.best_score:.0f}"

    def _spend_leftover(self, game_state):
        # only reinforces already-decided intent: upgrade corner turrets, then a couple walls.
        try:
            game_state.attempt_upgrade([[3, 12], [24, 12], [0, 13], [27, 13]])
            game_state.attempt_spawn(game_state.WALL, [[1, 13], [26, 13], [2, 13], [25, 13]])
        except Exception:
            pass

    # ---- weak safe fallback (never substitutes for the search) -------------
    def safe_fallback(self, game_state):
        WALL, TURRET, SCOUT = game_state.WALL, game_state.TURRET, game_state.SCOUT
        game_state.attempt_spawn(TURRET, [[3, 12], [24, 12], [13, 11], [14, 11]])
        game_state.attempt_spawn(WALL, [[0, 13], [27, 13], [13, 12], [14, 12]])
        game_state.attempt_upgrade([[3, 12], [24, 12]])
        mp = game_state.get_resource(game_state.MP, 0)
        if mp >= 5:
            game_state.attempt_spawn(SCOUT, [14, 0], 1000)

    # ---- observe --------------------------------------------------------
    def on_action_frame(self, turn_string):
        import json
        try:
            state = json.loads(turn_string)
            for breach in state["events"]["breach"]:
                if breach[4] != 1:  # a breach owned by the enemy = they scored on us
                    loc = breach[0]
                    if [int(loc[0]), int(loc[1])] not in self.scored_on:
                        self.scored_on.append([int(loc[0]), int(loc[1])])
                        if len(self.scored_on) > 12:
                            self.scored_on.pop(0)
        except Exception:
            pass


if __name__ == "__main__":
    AlgoStrategy().start()
