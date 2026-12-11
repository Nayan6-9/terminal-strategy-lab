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
import random
import traceback
import json
import signal
import sys
from pathlib import Path

import gamelib

from oracle.params import Params
from oracle.adapter import (read_board, resolve_my_plan, apply_ops_live, build_state,
                            DF, PI, EF, FF, EI, SI)
from oracle.cfr import solve as solve_cfr_plus, choose as choose_cfr_action
from oracle.value import ValueFn
from oracle.enumerator import (enumerate_candidates, fortress_plan,
                               fortress_focus_turret_tiles, fortress_turret_tiles)
from oracle.opponent_model import predict_defense, sample_opponents
from oracle.search import search
from oracle.defense_bias import defense_bias
from oracle.safety import bounded_affordable, bounded_count, finite_number, mobile_cap

sys.path.insert(0, str(Path(__file__).resolve().parent / "simlib"))
from config_sim import SimConfig  # noqa: E402
from compiled_core import core_available, backend as sim_backend, simulate_action_phase_rs  # noqa: E402


class _TurnDeadline(RuntimeError):
    """Raised by the emergency wall-clock alarm while Python is executing."""
    _terminal_deadline = True


def _iter_builds(cfg=None):
    """Fortress build ops (build only) as (kind, type_idx, x, y) — for the leftover-SP sweep."""
    for op in fortress_plan(cfg):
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
        self._opp_scout_spawns = {}  # turn -> {(x,y): scout count}, populated from action frames
        self._ready = False
        self.turn_budget_s = 0.0
        self.hard_turn_s = 35.0
        self._alarm_after_s = 33.0

    def on_game_start(self, config):
        self.config = config
        try:
            self.params = Params.load()
            self.simcfg = SimConfig(raw=config)
            self.params._defense_bias_cache = defense_bias(self.simcfg, self.params)
            self.valuefn = ValueFn(self.simcfg, self.params)
            # config-derived shorthands (gamelib WALL/TURRET are module globals, not attrs)
            units = config.get("unitInformation", [])
            sh = [u.get("shorthand") if isinstance(u, dict) else None for u in units]
            if len(sh) < 6 or any(not x for x in sh[:6]):
                raise ValueError("config must define six unit shorthands")
            self.sh_wall, self.sh_support, self.sh_turret = sh[0], sh[1], sh[2]
            self.sh_scout = sh[3]
            self.support_shields = self.simcfg.stat(EF, False).shield_per_unit > 0 \
                or self.simcfg.stat(EF, True).shield_per_unit > 0

            # Budget against BOTH engine limits. A modified config with soft>hard can no longer
            # turn the tuning hook or watchdog fraction into a >hard-limit search.
            timing = config.get("timingAndReplay", {})
            soft_ms = finite_number(timing.get("waitTimeBotSoft", 15000), 15000, lower=0.0)
            hard_ms = finite_number(timing.get("waitTimeBotMax", 35000), 35000, lower=0.0)
            soft_s = soft_ms / 1000.0
            self.hard_turn_s = max(0.05, hard_ms / 1000.0)
            wd_frac = finite_number(self.params.search.get("watchdog_frac", 0.6), 0.6,
                                    lower=0.0, upper=1.0)
            hard_frac = finite_number(self.params.safety.get("hard_watchdog_frac", 0.75), 0.75,
                                      lower=0.05, upper=0.95)
            submit_reserve = finite_number(self.params.safety.get("submit_reserve_s", 1.0),
                                           1.0, lower=0.01, upper=self.hard_turn_s)
            ceiling = max(0.0, min(self.hard_turn_s * hard_frac,
                                   self.hard_turn_s - submit_reserve))
            self.turn_budget_s = max(0.0, min(soft_s * wd_frac, ceiling))
            _bud = os.environ.get("TERMINAL_TURN_BUDGET_S")
            if _bud:
                requested = finite_number(_bud, self.turn_budget_s, lower=0.0)
                self.turn_budget_s = min(requested, ceiling)
            alarm_reserve = finite_number(self.params.safety.get("alarm_reserve_s", 2.0),
                                          2.0, lower=0.01, upper=self.hard_turn_s)
            # A special config may advertise a hard limit above the shared competition ceiling;
            # preserve a normal config-relative soft budget, but never let the emergency handler
            # fire after the 35s safety contract (leave two seconds for submission/recovery).
            self._alarm_after_s = max(0.01, min(self.hard_turn_s - alarm_reserve, 33.0))

            # Eager-load now so import/allocator warmup is outside turn 0.
            core_available()
            self.sim_backend = sim_backend()
            self._ready = True
            gamelib.debug_write(f"[sv8h] sim core backend: {self.sim_backend} "
                                f"search={self.turn_budget_s:.2f}s hard={self.hard_turn_s:.2f}s")
        except Exception:
            self._ready = False
            self.sim_backend = "unavailable"
            gamelib.debug_write("search_v8_hard STARTUP ERROR:\n" + traceback.format_exc()[:1500])

    # ---- robustness core ---------------------------------------------------
    def on_turn(self, turn_state):
        t0 = time.monotonic()
        game_state = None
        note = "raw-fallback"
        alarm_state = self._arm_turn_alarm()
        try:
            # Construction is inside the safety boundary: malformed/illegal coordinates used to
            # escape here and forfeit before submit_turn() could run.
            game_state = gamelib.GameState(self.config, turn_state)
            game_state.suppress_warnings(True)
            self._sanitize_live_state_numbers(game_state)
            if not self._ready:
                raise RuntimeError("agent initialization incomplete")
            note = self.search_turn(game_state, t0)
        except _TurnDeadline:
            note = "deadline-fallback"
            gamelib.debug_write("[sv8h] emergency turn deadline fired")
            try:
                if game_state is not None and self._ready:
                    self.safe_fallback(game_state)
            except Exception:
                pass
        except Exception:
            note = "error-fallback"
            gamelib.debug_write("search_v8_hard ERROR:\n" + traceback.format_exc()[:1500])
            try:
                if game_state is not None and self._ready:
                    self.safe_fallback(game_state)
            except Exception:
                pass
        finally:
            self._disarm_turn_alarm(alarm_state)

        self._submit_safely(game_state)
        dt = time.monotonic() - t0
        self._turn_times.append(dt)
        try:
            turn = game_state.turn_number if game_state is not None else "?"
            gamelib.debug_write(f"[sv8h] t={turn} {note} dt={dt*1000:.0f}ms")
        except Exception:
            pass

    def _arm_turn_alarm(self):
        """Best-effort independent wall-clock interrupt for Python/main-thread work."""
        if not hasattr(signal, "setitimer") or not hasattr(signal, "SIGALRM"):
            return None
        try:
            old_handler = signal.getsignal(signal.SIGALRM)
            old_timer = signal.getitimer(signal.ITIMER_REAL)

            def _fire(_signum, _frame):
                raise _TurnDeadline("engine hard-deadline reserve reached")

            signal.signal(signal.SIGALRM, _fire)
            signal.setitimer(signal.ITIMER_REAL, self._alarm_after_s)
            return old_handler, old_timer
        except (ValueError, OSError):  # non-main-thread unit tests / unsupported platform
            return None

    @staticmethod
    def _disarm_turn_alarm(alarm_state):
        if alarm_state is None:
            return
        try:
            signal.setitimer(signal.ITIMER_REAL, 0.0)
            old_handler, old_timer = alarm_state
            signal.signal(signal.SIGALRM, old_handler)
            if old_timer[0] > 0:
                signal.setitimer(signal.ITIMER_REAL, old_timer[0], old_timer[1])
        except (ValueError, OSError):
            pass

    @staticmethod
    def _submit_safely(game_state):
        """Emit both protocol lines in one bounded write, falling back to two empty commands."""
        try:
            build = getattr(game_state, "_build_stack", []) if game_state is not None else []
            deploy = getattr(game_state, "_deploy_stack", []) if game_state is not None else []
            payload = json.dumps(build, separators=(",", ":")) + "\n" \
                + json.dumps(deploy, separators=(",", ":")) + "\n"
        except Exception:
            payload = "[]\n[]\n"
        try:
            sys.stdout.write(payload)
            sys.stdout.flush()
        except Exception:
            # A dead engine pipe cannot be repaired in-process, but submission errors must never
            # re-enter planner code or mask the original failure.
            pass

    @staticmethod
    def _sanitize_live_state_numbers(game_state):
        """Keep gamelib affordability arithmetic aligned with the sanitized simulation board."""
        try:
            for resources in game_state._player_resources:
                resources["SP"] = finite_number(resources.get("SP", 0.0), 0.0, lower=0.0)
                resources["MP"] = finite_number(resources.get("MP", 0.0), 0.0, lower=0.0)
            game_state.my_health = finite_number(game_state.my_health, 0.0,
                                                 lower=-1.0e30, upper=1.0e30)
            game_state.enemy_health = finite_number(game_state.enemy_health, 0.0,
                                                    lower=-1.0e30, upper=1.0e30)
        except Exception:
            pass

    # ---- the search-driven turn -------------------------------------------
    def search_turn(self, game_state, t0):
        deadline = t0 + self.turn_budget_s

        def should_stop():
            return time.monotonic() >= deadline

        board = read_board(game_state, self.simcfg)
        breaches = list(self.scored_on)
        if should_stop():
            self.safe_fallback(game_state)
            return "deadline-before-model"

        # v5 GATED counter: detect the jpaulson_edge5 archetype (dense upgraded fortress + a
        # fixed-lane shielded-scout MP-sawtooth cannon). Only THEN engage the deterministic
        # anti-cannon defense; off-target this is a no-op and the search below is byte-identical to v6.
        self._update_jpaulson_detection(board)
        if self.jpaulson_mode and self.params.jpaulson.get("enable", True):
            return self._anti_cannon_turn(game_state, board)

        # #4: density-driven predicted enemy fortress, computed first so offense paths through it.
        enemy_structs, enemy_sp = predict_defense(board, self.params)
        if should_stop():
            self.safe_fallback(game_state)
            return "deadline-after-predict"
        # v6: the config-RELATIVE escalating bank gate for the shielded cannon (turns-of-MP-income,
        # so it auto-scales with ANY config's economy — jpaulson attack_strength, economy-normalized).
        cannon_threshold = self._cannon_threshold(board.turn)
        # A continuous rusher's current MP can be low even as its real wave size grows.  Feed the
        # recent observed peak into candidate admission so interceptors answer evidence rather
        # than consuming every turn's MP by default.
        recent_waves = [sum(counts.values()) for seen_turn, counts in self._opp_scout_spawns.items()
                        if board.turn - 4 <= seen_turn < board.turn]
        self.params.enumeration["interceptor_observed_scouts"] = max(recent_waves, default=0)
        candidates = enumerate_candidates(board, self.params, breaches, self.support_shields,
                                          enemy_structs, cannon_threshold=cannon_threshold)
        if not candidates:
            self._commit_fortress(game_state)
            self._spend_leftover(game_state, board)
            return "no-cands"

        safe_label = "fortress+hold"
        preps = []
        kept_candidates = []
        mob_cap = mobile_cap(self.params)
        for c in candidates:
            if should_stop():
                break
            preps.append(resolve_my_plan(board, c.defense_ops, c.offense_ops,
                                         max_mobiles=mob_cap))
            kept_candidates.append(c)
        candidates = kept_candidates
        if not preps or not any(c.label == safe_label for c in candidates):
            self.safe_fallback(game_state)
            return "deadline-before-safe-prep"
        samples = sample_opponents(board, self.params)
        if should_stop():
            self.safe_fallback(game_state)
            return "deadline-after-samples"

        safe_idx = next(i for i, c in enumerate(candidates) if c.label == safe_label)
        # The hard5 maximin search remains the conservative fallback, but special's rich threat
        # set benefits from solving the complete, deterministic rollout matrix rather than having
        # phase-one culling repeatedly select the interceptor escape row.  This is still the same
        # hard5 sim/value/candidate surface; CFR+ only chooses among fully resolved rows.
        chosen_idx, policy_note = self._cfr_matrix_choice(
            preps, candidates, samples, enemy_structs, enemy_sp, board, should_stop, safe_idx)
        if chosen_idx is None:
            res = search(preps, enemy_structs, enemy_sp, samples, self.valuefn, self.simcfg,
                         board.my_hp, board.opp_hp, board.turn, self.params, should_stop,
                         opp_mp=board.opp_mp, safe_idx=safe_idx)
            chosen_idx = res.best_idx
            policy_note = f"search r={res.rollouts} s={res.best_score:.0f}"

        best = preps[chosen_idx]
        # Commit exactly the resolved row the matrix scored.  The inherited hard5 wrapper also
        # replayed a full fortress and an unconditional leftover sweep here, which made anchor /
        # empty rows cosmetic and spent SP on the expensive turret plan even when the search had
        # selected a different defense.  Fortress rows remain cumulative because their prefix is
        # re-enumerated against the live board on every turn; they are now a real strategic choice.
        apply_ops_live(game_state, best.ops)
        lbl = candidates[chosen_idx].label
        # v4: a fired cannon escalates the next wave's MP threshold (bank higher next time).
        if lbl.startswith("cannon") and best.n_mobiles > 0:
            self.waves_fired += 1
        return f"{lbl} c={len(candidates)} {policy_note}"

    def _cfr_matrix_choice(self, preps, candidates, samples, enemy_structs, enemy_sp,
                           board, should_stop, safe_idx):
        """Solve a bounded exact payoff matrix; return ``None`` only on an incomplete matrix."""
        cfg = self.params.raw.get("cfr", {})
        max_rows = bounded_count(cfg.get("n_candidates", 20), 24)
        max_cols = bounded_count(cfg.get("n_threat_columns", 8), 12)
        rows = list(range(min(len(preps), max_rows)))
        if safe_idx not in rows:
            rows[-1] = safe_idx
            rows.sort()
        cols = list(samples[:max_cols]) or []
        if not rows or not cols:
            return None, "cfr-empty"
        matrix = []
        for i in rows:
            row = []
            for sample in cols:
                if should_stop():
                    return None, "cfr-cut"
                state = build_state(board.turn, preps[i], board.my_hp, board.opp_hp,
                                    enemy_structs, sample.mobiles, enemy_sp, sample.mp_left)
                post, summary, _meta = simulate_action_phase_rs(state, self.simcfg,
                                                                 max_frames=200, safe=True)
                row.append(self.valuefn.score(post, summary, preps[i].n_mobiles))
            matrix.append(row)
        policy, value, complete, iters = solve_cfr_plus(
            matrix, [s.belief_weight for s in cols],
            bounded_count(cfg.get("iterations", 1400), 100000), should_stop,
            finite_number(cfg.get("opponent_prior_mix", 0.15), 0.15, lower=0.0, upper=1.0))
        if not complete or not policy:
            return None, "cfr-cut"
        local = choose_cfr_action(policy)
        local = max(0, min(local, len(rows) - 1))
        return rows[local], f"cfr m={len(rows)}x{len(cols)} it={iters} v={value:.0f}"

    # ---- v5 GATED anti-cannon counter (jpaulson_edge5 archetype) -----------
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
        # Config-relative MP sawtooth: compare current MP with the no-spend projection. Raw adjacent
        # drops misclassified ordinary decay as a dump and missed real spending in rich economies.
        if self._opp_mp_prev is not None:
            projected = self.simcfg.project_mp(self._opp_mp_prev, max(0, board.turn - 1), 1)
            income = max(1e-9, finite_number(self.simcfg.mp_income(board.turn), 0.0,
                                             lower=0.0))
            spent = max(0.0, projected - board.opp_mp)
            dump_frac = finite_number(j.get("detect_dump_projected_frac", 0.35), 0.35,
                                      lower=0.0, upper=1.0)
            bank_mult = finite_number(j.get("detect_dump_min_income_mult", 2.0), 2.0,
                                      lower=0.0)
            if projected >= bank_mult * income and spent >= dump_frac * max(projected, income):
                self._opp_dumps += 1
        self._opp_mp_prev = board.opp_mp
        if self.jpaulson_mode:
            return
        if self._force_jp:
            self.jpaulson_mode = True
            return
        if not j.get("enable", True) or board.turn > j.get("detect_max_turn", 30):
            return
        # Require observed scout-heavy waves from one repeated spawn tile. The old `fixed_lane`
        # value was logging-only (and an empty filtered set evaluated as fixed), so a decoy fortress
        # plus arbitrary MP changes could latch the irreversible counter.
        fixed_lane, fixed_tile = self._fixed_enemy_scout_lane(board.turn)
        # dense FULLY-UPGRADED fortress WITH a shield diagonal (supports) — the shielded-cannon
        # archetype. supports is the KEY discriminator vs adaptive MP-dump bots (owenz builds ~0),
        # and the MP-SAWTOOTH (banks then dumps) is what separates the open-loop cannon from a
        # continuous-rush bot (mymg dumps=0). The conjunction fires on jpaulson_edge5 ALONE.
        # Use CURRENT density, not lifetime maxima: temporary decoy structures no longer poison the
        # latch after they are removed. Absolute bars are retained for target-config strength, while
        # the required live lane/type evidence prevents the off-archetype spoof.
        # A permanent counter takeover needs *actual fixed-lane scout evidence*, not merely a
        # dense board plus MP changes.  Omitting `fixed_lane` here falsely latched ordinary
        # fortress/economy bots and then spent every future MP on interceptors.
        dense = (up >= j.get("detect_min_upgraded", 6)
                 and tur >= j.get("detect_min_turrets", 8)
                 and sup >= j.get("detect_min_supports", 1))
        cannon = self._opp_dumps >= j.get("detect_min_dumps", 2)
        if dense and cannon and fixed_lane:
            self.jpaulson_mode = True
            gamelib.debug_write(f"[sv5] JPAULSON archetype LATCHED t={board.turn} "
                                f"up={up} tur={tur} sup={sup} dumps={self._opp_dumps} "
                                f"fixed_lane={fixed_tile}")

    def _fixed_enemy_scout_lane(self, before_turn):
        j = self.params.jpaulson
        min_units = max(1, bounded_count(j.get("detect_min_wave_scouts", 3), 256))
        need = max(1, bounded_count(j.get("detect_min_fixed_waves", 2), 16))
        share = finite_number(j.get("detect_fixed_lane_share", 0.8), 0.8,
                              lower=0.5, upper=1.0)
        waves = []
        for turn in sorted(t for t in self._opp_scout_spawns if t < before_turn):
            counts = self._opp_scout_spawns[turn]
            total = sum(max(0, int(v)) for v in counts.values())
            if total < min_units:
                continue
            tile, n = max(counts.items(), key=lambda kv: (kv[1], kv[0]))
            if n >= share * total:
                waves.append((tuple(tile), total))
        if len(waves) < need:
            return False, None
        recent = waves[-need:]
        tiles = [tile for tile, _size in recent]
        min_growth = bounded_count(j.get("detect_min_wave_growth", 1), 64)
        sizes = [size for _tile, size in recent]
        escalating = all(b >= a + min_growth for a, b in zip(sizes, sizes[1:]))
        return len(set(tiles)) == 1 and escalating, tiles[-1]

    def _anti_cannon_turn(self, game_state, board):
        """Deterministic hard counter: cumulative mirrored kill-zone, a live-stat-normalized
        interceptor screen, and (when enabled) a config-costed demolisher counterpoke."""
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
        # `intercept_*` was tuned at the parameterized reference damage.  Normalize against the
        # live interceptor damage so special's 15-damage interceptor requests 20/15 as many
        # screen units, without baking any event stat into the screen formula.
        si = self.simcfg.stat(SI, False)
        si_dmg = finite_number(si.dmg_mobile, 0.0, lower=0.0)
        dmg_ref = finite_number(j.get("intercept_dmg_ref", 20.0), 20.0, lower=0.0)
        dmg_scale = (dmg_ref / si_dmg) if si_dmg > 1e-9 and dmg_ref > 0.0 else 1.0
        base = finite_number(j.get("intercept_base", 4.0), 4.0, lower=0.0)
        per_mp = finite_number(j.get("intercept_per_mp", 0.34), 0.34, lower=0.0)
        ref_cap = bounded_count(j.get("intercept_max", 16), mobile_cap(self.params))
        cap = min(mobile_cap(self.params), bounded_count(round(ref_cap * dmg_scale),
                                                         mobile_cap(self.params)))
        target = (base + per_mp * max(0.0, opp_mp)) * dmg_scale
        n_int = min(cap, bounded_count(round(target), cap))
        # reserve MP for a demolisher poke this turn if it is a poke turn
        poke_turn = (j.get("demo_enable", True) and EI_SH is not None
                     and (board.turn - self._last_poke_turn) >= j.get("demo_every", 3))
        dcost = finite_number(self.simcfg.stat(EI, False).cost_mp, 0.0, lower=0.0)
        demo_reserve = (j.get("demo_count", 4) * dcost) if poke_turn else 0.0
        si_cost = finite_number(si.cost_mp, 0.0, lower=0.0)
        spendable_mp = max(0.0, finite_number(mp, 0.0, lower=0.0) - demo_reserve)
        n_int = min(n_int, bounded_affordable(spendable_mp, si_cost, cap))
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
        """Replay the persistent config-aware turret fortress (idempotent and cumulative)."""
        idx_to_sh = {i: u.get("shorthand") for i, u in enumerate(game_state.config["unitInformation"])}
        for op in fortress_plan(self.simcfg):
            try:
                if op[0] == "build":
                    _, t, x, y = op
                    game_state.attempt_spawn(idx_to_sh[t], [x, y])
                elif op[0] == "upg":
                    _, _, x, y = op
                    game_state.attempt_upgrade([x, y])
                elif op[0] == "upg_pair":
                    _, _, x1, y1, x2, y2 = op
                    # The normal path replays resolver-expanded individual upgrades.  This
                    # branch serves only no-candidate/anti-cannon fallbacks, so reserve both
                    # live upgrade costs before preserving the mirrored action.
                    c = self.simcfg.stat(DF, False).upgrade_cost()
                    sp = finite_number(game_state.get_resource(game_state.SP, 0), 0.0,
                                       lower=0.0)
                    if sp + 1e-9 >= 2.0 * c:
                        game_state.attempt_upgrade([[x1, y1], [x2, y2]])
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
        """Never strand SP: complete the symmetric turret killzone before cheap funnel walls.

        Only the protected throat receives upgrades.  The broad base-turret ring retains its live
        coverage range and the walls stay cheap/rebuildable, which is important when an upgrade
        trades range for damage under a special config.
        """
        WALL, TURRET = self.sh_wall, self.sh_turret
        try:
            focus = [list(xy) for xy in fortress_focus_turret_tiles(board.cfg)]
            all_turrets = [list(xy) for xy in fortress_turret_tiles(board.cfg)]
            # 0) the symmetric, upgraded throat is the primary defensive asset.
            game_state.attempt_spawn(TURRET, focus)
            game_state.attempt_upgrade(focus)
            # 1) retain the outer native-range coverage ring at base level.
            game_state.attempt_spawn(TURRET, all_turrets)
            # 2) A real breach may justify a small asymmetric repair, but never preemptively
            # starve one mirror flank just because its current turret count is tied.
            if self.scored_on:
                extra = [[5, 9], [8, 7], [3, 12]] if self._weak_flank_left(board) \
                    else [[22, 9], [19, 7], [24, 11]]
                game_state.attempt_spawn(TURRET, extra)
                game_state.attempt_upgrade(extra)
            # 3) Sweep the remaining permanent plan.  Walls are built but never mass-upgraded.
            builds = list(_iter_builds(board.cfg))
            game_state.attempt_spawn(TURRET, [[x, y] for (_, t, x, y) in builds if t == DF])
            game_state.attempt_spawn(WALL, [[x, y] for (_, t, x, y) in builds if t == FF])
        except Exception:
            pass

    # ---- weak safe fallback (never substitutes for the search) -------------
    def safe_fallback(self, game_state):
        WALL, TURRET, SCOUT = self.sh_wall, self.sh_turret, self.sh_scout
        game_state.attempt_spawn(TURRET, [[3, 12], [24, 12], [13, 11], [14, 11]])
        game_state.attempt_spawn(WALL, [[0, 13], [27, 13], [13, 12], [14, 12]])
        game_state.attempt_upgrade([[3, 12], [24, 12]])
        try:
            mp = finite_number(game_state.get_resource(game_state.MP, 0), 0.0, lower=0.0)
            scout_cost = finite_number(self.simcfg.stat(PI, False).cost_mp, 0.0, lower=0.0)
            cap = mobile_cap(self.params) if hasattr(self, "params") else 1
            n_scouts = bounded_affordable(mp, scout_cost, cap)
            if n_scouts > 0:
                game_state.attempt_spawn(SCOUT, [14, 0], n_scouts)
        except Exception:
            # Keep the final fallback legal even if startup failed before SimConfig was built.
            try:
                game_state.attempt_spawn(SCOUT, [14, 0])
            except Exception:
                pass

    # ---- observe --------------------------------------------------------
    def on_action_frame(self, turn_string):
        try:
            state = json.loads(turn_string)
            events = state.get("events", {})
            for breach in events.get("breach", []):
                if len(breach) >= 5 and breach[4] == 2:  # enemy scored on us
                    loc = breach[0]
                    if [int(loc[0]), int(loc[1])] not in self.scored_on:
                        self.scored_on.append([int(loc[0]), int(loc[1])])
                        if len(self.scored_on) > 12:
                            self.scored_on.pop(0)
            ti = state.get("turnInfo", [])
            turn = int(ti[1]) if len(ti) >= 2 else -1
            if turn >= 0:
                counts = self._opp_scout_spawns.setdefault(turn, {})
                for spawn in events.get("spawn", []):
                    if len(spawn) < 4:
                        continue
                    loc, unit_type, _uid, owner = spawn[:4]
                    if int(owner) != 2 or int(unit_type) != PI:
                        continue
                    tile = (int(loc[0]), int(loc[1]))
                    counts[tile] = counts.get(tile, 0) + 1
                # Bound defensive telemetry even on malformed, never-ending frame streams.
                for old in sorted(self._opp_scout_spawns)[:-32]:
                    self._opp_scout_spawns.pop(old, None)
        except Exception:
            pass


if __name__ == "__main__":
    AlgoStrategy().start()
