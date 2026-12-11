"""search_v3 — a search-driven Terminal agent on the ~40x COMPILED action-phase core + DEPTH-2.

Every turn: adapt the live GameState -> a sim pre-action State, enumerate defense x offense
candidate plans, sample K opponent replies (predicted-defense board + adversarial mobiles),
roll every (myplan x oppsample) through the COMPILED sim core under Common Random Numbers,
2-phase cull + best-response maximin, then DEPTH-2 project the top survivors one turn forward
(the compiled core's speed buys real depth) and commit argmax combined = 0.6*s1 + 0.4*s2.
hold-all-MP is always a candidate, so bank-vs-commit is emergent.

Sim backend: vendored simlib/compiled_core.py loads the bundled sim_rs/*.abi3.so (rust-bundled),
byte-exact with the pure-Python sim, with a 3-tier never-forfeit fallback to pure Python.

Robustness (never crash / never forfeit): on_turn is fully wrapped; on any exception or watchdog
fire we drop to a weak safe fallback (corner turrets + a scout poke); submit_turn() always runs.
The search is anytime (deadline checked before every rollout) so the budget adapts to whichever
backend loaded. Everything (stats/costs) is read from the live config; only strategy knobs live in
oracle/params.json.
"""
import os
import time
import random
import traceback

import gamelib

from oracle.params import Params
from oracle.adapter import read_board, resolve_my_plan, apply_ops_live, DF, PI, EF, FF
from oracle.value import ValueFn
from oracle.enumerator import enumerate_candidates, fortress_plan
from oracle.opponent_model import predict_defense, sample_opponents
from oracle.search import search

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent / "simlib"))
from config_sim import SimConfig  # noqa: E402
from compiled_core import core_available, backend as sim_backend  # noqa: E402


def _iter_builds():
    """Fortress build ops (build only) as (kind, type_idx, x, y) — for the leftover-SP sweep."""
    for op in fortress_plan():
        if op[0] == "build":
            yield op


class AlgoStrategy(gamelib.AlgoCore):
    def __init__(self):
        super().__init__()
        self.seed = int(os.environ.get("TERMINAL_SEED", "1337"))
        random.seed(self.seed)
        self.scored_on = []          # tiles enemy breached on us (for reactive patches)
        self._turn_times = []
        self.waves_fired = 0         # v4: # of banked cannon waves dumped (escalating threshold)

    def on_game_start(self, config):
        self.config = config
        self.params = Params.load()
        self.simcfg = SimConfig(raw=config)
        self.valuefn = ValueFn(self.simcfg, self.params)
        # config-derived unit-type shorthands (gamelib WALL/TURRET are module globals, not attrs)
        sh = [u.get("shorthand") for u in config["unitInformation"]]
        self.sh_wall, self.sh_support, self.sh_turret = sh[0], sh[1], sh[2]
        self.sh_scout = sh[3]
        # config-relative feature flags
        self.support_shields = self.simcfg.stat(EF, False).shield_per_unit > 0 \
            or self.simcfg.stat(EF, True).shield_per_unit > 0
        soft_ms = config.get("timingAndReplay", {}).get("waitTimeBotSoft", 15000)
        self.turn_budget_s = (soft_ms / 1000.0) * self.params.search["watchdog_frac"]
        # TUNING hook: a REDUCED fixed per-turn budget (budget-independent params are being tuned, so
        # fewer rollouts are safe and matches run fast). Unset for the full-budget final agent.
        _bud = os.environ.get("TERMINAL_TURN_BUDGET_S")
        if _bud:
            try:
                self.turn_budget_s = float(_bud)
            except ValueError:
                pass
        # Eager-load the compiled core NOW (pay import/allocator warmup off the clock, before turn 0)
        # so no rollout on turn 0 eats the one-time cost. Logs which of the 3 tiers loaded.
        try:
            core_available()
            self.sim_backend = sim_backend()
        except Exception:
            self.sim_backend = "python"
        gamelib.debug_write(f"[sv3] sim core backend: {self.sim_backend}")

    # ---- robustness core ---------------------------------------------------
    def on_turn(self, turn_state):
        t0 = time.time()
        game_state = gamelib.GameState(self.config, turn_state)
        game_state.suppress_warnings(True)
        note = "fallback"
        try:
            note = self.search_turn(game_state, t0)
        except Exception:
            gamelib.debug_write("search_v3 ERROR:\n" + traceback.format_exc()[:1500])
            try:
                self.safe_fallback(game_state)
            except Exception:
                pass
        game_state.submit_turn()
        dt = time.time() - t0
        self._turn_times.append(dt)
        # one bounded telemetry line (never a huge single debug write)
        gamelib.debug_write(f"[sv3] t={game_state.turn_number} {note} dt={dt*1000:.0f}ms")

    # ---- the search-driven turn -------------------------------------------
    def search_turn(self, game_state, t0):
        deadline = t0 + self.turn_budget_s

        def should_stop():
            return time.time() >= deadline

        board = read_board(game_state, self.simcfg)
        breaches = list(self.scored_on)

        # #4: density-driven predicted enemy fortress, computed first so offense paths through it.
        enemy_structs, enemy_sp = predict_defense(board, self.params)
        # v6: the config-RELATIVE escalating bank gate for the shielded cannon (turns-of-MP-income,
        # so it auto-scales with ANY config's economy — jpaulson attack_strength, economy-normalized).
        cannon_threshold = self._cannon_threshold(board.turn)
        candidates = enumerate_candidates(board, self.params, breaches, self.support_shields,
                                          enemy_structs, cannon_threshold=cannon_threshold)
        if not candidates:
            self._commit_fortress(game_state)
            self._spend_leftover(game_state, board)
            return "no-cands"

        preps = [resolve_my_plan(board, c.defense_ops, c.offense_ops) for c in candidates]
        samples = sample_opponents(board, self.params)

        res = search(preps, enemy_structs, enemy_sp, samples, self.valuefn, self.simcfg,
                     board.my_hp, board.opp_hp, board.turn, self.params, should_stop,
                     opp_mp=board.opp_mp)

        best = preps[res.best_idx]
        # #3: CUMULATIVE, symmetric defense FIRST — build the committed fortress prefix every turn
        # (attempt_* idempotent) with SP priority so BOTH corners complete before the search's
        # one-flank extras can starve the far seam; then the search's plan (offense MP + any
        # cannon-corridor supports) on the remainder, then pour ALL leftover SP into the seam.
        self._commit_fortress(game_state)
        apply_ops_live(game_state, best.ops)
        self._spend_leftover(game_state, board)
        lbl = candidates[res.best_idx].label
        # v4: a fired cannon escalates the next wave's MP threshold (bank higher next time).
        if lbl.startswith("cannon") and best.n_mobiles > 0:
            self.waves_fired += 1
        return f"{lbl} r={res.rollouts} c={len(candidates)} s={res.best_score:.0f}"

    def _cannon_threshold(self, turn):
        """v6: CONFIG-RELATIVE escalating bank gate, in TURNS-OF-MP-INCOME.

        threshold = mult * mp_income(turn), where the multiplier = base + escalation*waves_fired
        (capped), all measured in *turns of the config's current MP income*. Since MP decay is
        config-constant, this is an exact economy-scaling quantity: the gate (and hence the banked
        wave size/cadence) auto-adjusts to ANY config's economy instead of a competition-tuned
        absolute MP. Never exceeds the config MP cap. Falls back safely on any missing key."""
        o = self.params.offense
        income = self.simcfg.mp_income(turn)
        mult = o.get("cannon_base_income_mult", 3.4) \
            + o.get("cannon_escalation_income_mult", 0.0) * self.waves_fired
        mult = min(mult, o.get("cannon_max_income_mult", 4.2))
        thr = mult * income
        try:
            thr = min(thr, self.simcfg.cfg.mp_cap)
        except Exception:
            pass
        return thr

    def _commit_fortress(self, game_state):
        """#3: replay the persistent wall-funnel fortress prefix (idempotent) so defense is
        cumulative across turns regardless of which candidate the search selected this turn."""
        idx_to_sh = {i: u.get("shorthand") for i, u in enumerate(game_state.config["unitInformation"])}
        for op in fortress_plan():
            try:
                if op[0] == "build":
                    _, t, x, y = op
                    game_state.attempt_spawn(idx_to_sh[t], [x, y])
                elif op[0] == "upg":
                    _, _, x, y = op
                    game_state.attempt_upgrade([x, y])
            except Exception:
                continue

    def _weak_flank_left(self, board):
        my_left = sum(1 for s in board.my_structs if s.t == DF and s.x < 14)
        my_right = sum(1 for s in board.my_structs if s.t == DF and s.x >= 14)
        # a recent breach on a flank overrides the count
        if self.scored_on:
            bl = sum(1 for (x, _) in self.scored_on if x < 14)
            br = sum(1 for (x, _) in self.scored_on if x >= 14)
            if bl != br:
                return bl > br
        return my_left <= my_right

    def _spend_leftover(self, game_state, board):
        """#3: never strand SP. Harden the most-threatened flank (upgrade its turrets + add depth),
        then sweep-upgrade the whole fortress, then add general depth — all idempotent/greedy."""
        WALL, TURRET = self.sh_wall, self.sh_turret
        try:
            # 0) reinforce the killzone + BOTH corners FIRST (upgrade the linchpin turrets so a
            # banked wave can't overwhelm any single one), regardless of which side we attack.
            core = [[3, 10], [4, 10], [6, 10], [4, 9], [7, 9], [5, 8], [6, 7], [7, 6],
                    [25, 11], [26, 12], [25, 12], [11, 4], [16, 4], [13, 6], [14, 6],
                    [18, 6], [20, 7], [21, 9], [19, 8], [22, 10]]
            game_state.attempt_spawn(TURRET, core)
            game_state.attempt_upgrade(core)
            # 1) most-threatened flank: extra depth turret in the killzone
            if self._weak_flank_left(board):
                extra = [[5, 9], [8, 7], [3, 12]]
            else:
                extra = [[22, 9], [19, 7], [24, 11]]
            game_state.attempt_spawn(TURRET, extra)
            game_state.attempt_upgrade(extra)
            # 2) sweep-build+upgrade the whole fortress (funnel walls, turrets, supports) so no SP is
            # stranded and the funnel stays intact vs a demolisher line chewing it.
            builds = list(_iter_builds())
            game_state.attempt_spawn(TURRET, [[x, y] for (_, t, x, y) in builds if t == DF])
            game_state.attempt_spawn(WALL, [[x, y] for (_, t, x, y) in builds if t == FF])
            game_state.attempt_upgrade([[x, y] for (_, t, x, y) in builds])
        except Exception:
            pass

    # ---- weak safe fallback (never substitutes for the search) -------------
    def safe_fallback(self, game_state):
        WALL, TURRET, SCOUT = self.sh_wall, self.sh_turret, self.sh_scout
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
