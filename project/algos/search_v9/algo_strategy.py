"""search_v8 — matrix-game search with a belief-independent worst-case floor + DEPTH-2.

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
import math
import random
import traceback

import gamelib

from oracle.params import Params
from oracle.adapter import read_board, resolve_my_plan, apply_ops_live, DF, PI, EF, FF, EI, SI
from oracle.value import ValueFn
from oracle.enumerator import enumerate_candidates, fortress_plan
from oracle.opponent_model import predict_defense, sample_opponents
from oracle.search import search
from oracle.defense_bias import defense_bias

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
        # v5 GATED anti-cannon (jpaulson archetype) detection + counter state
        self.jpaulson_mode = False   # latched once the archetype is confidently detected
        self._opp_mp_prev = None     # enemy MP last turn (for the MP-sawtooth dump detector)
        self._opp_dumps = 0          # # of enemy MP dumps (banked-then-fired) observed
        self._opp_up_max = 0         # max upgraded enemy structures seen (dense fortress signal)
        self._opp_turret_max = 0     # max enemy turret count seen
        self._opp_support_max = 0    # max enemy support count (shield-diagonal cannon signature)
        self._last_poke_turn = -99   # last turn our demolisher poke fired (bank between pokes)
        self._force_jp = os.environ.get("TERMINAL_FORCE_JPAULSON") == "1"

    def on_game_start(self, config):
        self.config = config
        self.params = Params.load()
        self.simcfg = SimConfig(raw=config)
        self.params._defense_bias_cache = defense_bias(self.simcfg, self.params)
        self.valuefn = ValueFn(self.simcfg, self.params)
        # config-derived unit-type shorthands (gamelib WALL/TURRET are module globals, not attrs)
        sh = [u.get("shorthand") for u in config["unitInformation"]]
        self.sh_wall, self.sh_support, self.sh_turret = sh[0], sh[1], sh[2]
        self.sh_scout = sh[3]
        # config-relative feature flags
        self.support_shields = self.simcfg.stat(EF, False).shield_per_unit > 0 \
            or self.simcfg.stat(EF, True).shield_per_unit > 0
        self._init_jpaulson_detector_scales()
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
        gamelib.debug_write(f"[sv8] sim core backend: {self.sim_backend}")

    # ---- robustness core ---------------------------------------------------
    def on_turn(self, turn_state):
        t0 = time.time()
        game_state = gamelib.GameState(self.config, turn_state)
        game_state.suppress_warnings(True)
        note = "fallback"
        try:
            note = self.search_turn(game_state, t0)
        except Exception:
            gamelib.debug_write("search_v8 ERROR:\n" + traceback.format_exc()[:1500])
            try:
                self.safe_fallback(game_state)
            except Exception:
                pass
        game_state.submit_turn()
        dt = time.time() - t0
        self._turn_times.append(dt)
        # one bounded telemetry line (never a huge single debug write)
        gamelib.debug_write(f"[sv8] t={game_state.turn_number} {note} dt={dt*1000:.0f}ms")

    # ---- the search-driven turn -------------------------------------------
    def search_turn(self, game_state, t0):
        deadline = t0 + self.turn_budget_s

        def should_stop():
            return time.time() >= deadline

        board = read_board(game_state, self.simcfg)
        breaches = list(self.scored_on)

        # v5 GATED counter: detect the jpaulson_edge5 archetype (dense upgraded fortress + a
        # fixed-lane shielded-scout MP-sawtooth cannon). Only THEN engage the deterministic
        # anti-cannon defense; off-target this is a no-op and the search below is byte-identical to v6.
        self._update_jpaulson_detection(board)
        if self.jpaulson_mode and self.params.jpaulson.get("enable", True):
            return self._anti_cannon_turn(game_state, board)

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

    # ---- v5 GATED anti-cannon counter (jpaulson_edge5 archetype) -----------
    def _init_jpaulson_detector_scales(self):
        """Cache live-config economy/cost quantities used by the archetype detector."""
        cfg = self.simcfg.cfg
        up_costs = []
        base_costs = []
        for t in (FF, EF, DF):
            base = self.simcfg.stat(t, False)
            base_costs.append(max(0.1, float(base.cost_sp)))
            if getattr(base, "upgrade", None):
                up_costs.append(max(0.1, float(self.simcfg.stat(t, True).cost_sp)))
        if not up_costs:
            up_costs = base_costs
        self._jp_starting_sp = float(cfg.starting_sp)
        self._jp_sp_per_round = float(cfg.sp_per_round)
        self._jp_avg_up_cost = sum(up_costs) / max(1, len(up_costs))
        self._jp_turret_cost = max(0.1, float(self.simcfg.stat(DF, False).cost_sp))
        self._jp_support_cost = max(0.1, float(self.simcfg.stat(EF, False).cost_sp))

    def _jpaulson_sp_budget(self, turn):
        return max(0.0, self._jp_starting_sp + self._jp_sp_per_round * max(0, turn))

    @staticmethod
    def _ceil_bar(value):
        return max(1, int(math.ceil(value - 1e-9)))

    def _jpaulson_relative_bars(self, turn):
        """Density bars as fractions of what this config's SP economy can afford by `turn`.

        The shipped coefficients are calibrated so competition.json at the original latch turn
        (t=18) reproduces the former absolute bars: up>=6, turrets>=8, supports>=2.
        """
        j = self.params.jpaulson
        sp_budget = self._jpaulson_sp_budget(turn)
        up = self._ceil_bar((sp_budget / self._jp_avg_up_cost)
                            * j.get("detect_upgraded_afford_frac", 0.375))
        tur = self._ceil_bar((sp_budget / self._jp_turret_cost)
                             * j.get("detect_turret_afford_frac", 0.20))
        sup = self._ceil_bar((sp_budget / self._jp_support_cost)
                             * j.get("detect_support_afford_frac", 0.10))
        return up, tur, sup

    def _update_jpaulson_detection(self, board):
        """Latch jpaulson_mode iff the opponent shows a dense UPGRADED fortress AND a fixed-lane
        shielded-scout MP-sawtooth cannon. Multi-signal + latch so no adaptive field bot trips it."""
        j = self.params.jpaulson
        # enemy structural signals (persistent)
        up = sum(1 for s in board.opp_structs if getattr(s, "up", False))
        tur = sum(1 for s in board.opp_structs if s.t == DF)
        sup = sum(1 for s in board.opp_structs if s.t == EF)
        self._opp_up_max = max(self._opp_up_max, up)
        self._opp_turret_max = max(self._opp_turret_max, tur)
        self._opp_support_max = max(self._opp_support_max, sup)
        # MP-sawtooth: estimate enemy MP spent since last turn by projecting the previous MP
        # through config income/decay, then compare that spend to projected no-spend MP.
        if self._opp_mp_prev is not None:
            projected = self.simcfg.project_mp(self._opp_mp_prev, max(0, board.turn - 1), 1)
            spent = max(0.0, projected - board.opp_mp)
            income = max(0.1, float(self.simcfg.mp_income(board.turn)))
            dump_bar = j.get("detect_dump_projected_frac", 0.35) * max(projected, income)
            bank_bar = j.get("detect_dump_min_income_mult", 2.0) * income
            if projected >= bank_bar and spent >= dump_bar:
                self._opp_dumps += 1
        self._opp_mp_prev = board.opp_mp
        if self.jpaulson_mode:
            return
        if self._force_jp:
            self.jpaulson_mode = True
            return
        if not j.get("enable", True) or board.turn > j.get("detect_max_turn", 30):
            return
        # a fixed center-bottom breach lane (repeat hits at <=2 near-center tiles) — logged as a
        # corroborating signal only; NOT a trigger (an adaptive center-rush bot like mymg70 can
        # concentrate breaches without being a banked open-loop cannon, so triggering on it misfires).
        fixed_lane = False
        if self.scored_on:
            lanes_hit = {(x, y) for (x, y) in self.scored_on if y <= 2}
            fixed_lane = len(lanes_hit) <= 2 and len(self.scored_on) >= 2
        # dense FULLY-UPGRADED fortress WITH a shield diagonal (supports) — the shielded-cannon
        # archetype. supports is the KEY discriminator vs adaptive MP-dump bots (owenz builds ~0),
        # and the MP-SAWTOOTH (banks then dumps) is what separates the open-loop cannon from a
        # continuous-rush bot (mymg dumps=0). The conjunction fires on jpaulson_edge5 ALONE.
        up_bar, tur_bar, sup_bar = self._jpaulson_relative_bars(board.turn)
        dense = (self._opp_up_max >= up_bar
                 and self._opp_turret_max >= tur_bar
                 and self._opp_support_max >= sup_bar)
        cannon = self._opp_dumps >= j.get("detect_min_dumps", 2)
        if dense and cannon:
            self.jpaulson_mode = True
            gamelib.debug_write(f"[sv5] JPAULSON archetype LATCHED t={board.turn} "
                                f"up={self._opp_up_max} tur={self._opp_turret_max} "
                                f"sup={self._opp_support_max} dumps={self._opp_dumps} "
                                f"bars={up_bar}/{tur_bar}/{sup_bar} "
                                f"fixed_lane={fixed_lane}")

    def _anti_cannon_turn(self, game_state, board):
        """Deterministic hard counter: cumulative fortress + a dense UPGRADED kill-zone on the fixed
        left descent channel, an interceptor screen sized to the enemy's banked wave (interceptors:
        40 HP / 20-dmg-per-hit / 40 self-destruct, lethal to shielded scouts), and a periodic
        demolisher poke into the enemy's lighter center to hold/extend our HP lead."""
        j = self.params.jpaulson
        WALL, TURRET = self.sh_wall, self.sh_turret
        idx_to_sh = {i: u.get("shorthand") for i, u in enumerate(game_state.config["unitInformation"])}
        SI_SH = idx_to_sh.get(SI)
        EI_SH = idx_to_sh.get(EI)
        # 1) base fortress (idempotent, cumulative) then the channel kill-zone (priority SP)
        self._commit_fortress(game_state)
        chan = [list(t) for t in j.get("channel_turrets", [])]
        try:
            game_state.attempt_spawn(TURRET, chan)
            game_state.attempt_upgrade(chan)
        except Exception:
            pass
        # 2) pour remaining SP into the fortress/killzone (reuse v4's leftover allocator)
        self._spend_leftover(game_state, board)

        # 3) interceptor screen sized to the enemy's banked MP (the incoming escalating wave)
        mp = game_state.get_resource(game_state.MP, 0)
        opp_mp = board.opp_mp
        target = j.get("intercept_base", 4) + j.get("intercept_per_mp", 0.34) * opp_mp
        n_int = int(min(j.get("intercept_max", 16), round(target)))
        # reserve MP for a demolisher poke this turn if it is a poke turn
        poke_turn = (j.get("demo_enable", True) and EI_SH is not None
                     and (board.turn - self._last_poke_turn) >= j.get("demo_every", 3))
        dcost = self.simcfg.stat(EI, False).cost_mp
        demo_reserve = (j.get("demo_count", 4) * dcost) if poke_turn else 0.0
        n_int = int(max(0, min(n_int, mp - demo_reserve)))
        tiles = j.get("intercept_tiles", [[13, 0], [12, 1], [11, 2]])
        placed = 0
        if SI_SH is not None and tiles:
            for k in range(n_int):
                loc = tiles[k % len(tiles)]
                try:
                    placed += int(game_state.attempt_spawn(SI_SH, [loc[0], loc[1]], 1) or 0)
                except Exception:
                    pass
        # 4) demolisher poke into the enemy's lighter center (surplus MP only)
        mp2 = game_state.get_resource(game_state.MP, 0)
        n_demo = 0
        if poke_turn and mp2 - (j.get("demo_count", 4) * dcost) >= -1e-9 \
                and mp2 >= j.get("demo_min_surplus_mp", 9.0):
            for k in range(int(j.get("demo_count", 4))):
                loc = j.get("demo_tiles", [[14, 0]])[k % len(j.get("demo_tiles", [[14, 0]]))]
                try:
                    n_demo += int(game_state.attempt_spawn(EI_SH, [loc[0], loc[1]], 1) or 0)
                except Exception:
                    pass
            if n_demo > 0:
                self._last_poke_turn = board.turn
        return f"anti_cannon int={placed} demo={n_demo} oppmp={opp_mp:.0f}"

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
        db = getattr(self.params, "_defense_bias_cache", 0.0)
        if db > 0:
            d = self.params.defense_bias
            thr *= 1.0 + db * d.get("cannon_threshold_add", 0.70)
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
