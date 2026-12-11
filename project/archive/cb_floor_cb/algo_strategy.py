"""CFR+ portfolio policy for Terminal's simultaneous deployment turn.

Each turn is treated as a small normal-form game.  Rows are resolved macro-actions,
columns are opponent-model threats, and every matrix cell is an exact action-phase
simulation.  CFR+ returns an average mixed row policy; a seeded inverse-CDF draw is
the only stochastic operation.  The whole turn is guarded by both a soft anytime
deadline and a hard alarm, so a partial model always degrades to a legal safe turn.
"""
from __future__ import annotations

import json
import os
import random
import signal
import sys
import time
import traceback
from pathlib import Path

import gamelib

from oracle.adapter import DF, EI, FF, PI, SI, apply_ops_live, build_state, read_board, resolve_my_plan
from oracle.cfr import choose_policy_action, solve_cfr_plus
from oracle.defense_spend import circuit_breaker_ops
from oracle.enumerator import Candidate, enumerate_candidates, fortress_plan
from oracle.flood import (breach_reinforcement_ops, burst_signature,
                           confirmed_signature, cumulative_structure_investment,
                           interceptor_screen_count, lane_defense_ops,
                           large_pure_scout_bursts, own_edge_or_tip,
                           pure_scout_mobile_spend, screen_tiles, wave_estimate,
                           weakest_enemy_edge_path)
from oracle.opponent_model import OppSample, predict_defense, sample_opponents
from oracle.params import Params
from oracle.safety import bounded_count, finite_number, mobile_cap
from oracle.value import ValueFn

sys.path.insert(0, str(Path(__file__).resolve().parent / "simlib"))
from compiled_core import backend as sim_backend, core_available, simulate_action_phase_rs  # noqa: E402
from config_sim import SimConfig  # noqa: E402


class _TurnDeadline(RuntimeError):
    _terminal_deadline = True


def _bounded_int(value, default, low, high):
    try:
        value = int(value)
    except (TypeError, ValueError, OverflowError):
        value = default
    return max(low, min(high, value))


class AlgoStrategy(gamelib.AlgoCore):
    def __init__(self):
        super().__init__()
        self.seed = _bounded_int(os.environ.get("TERMINAL_SEED", 1337), 1337, 0, 2**31 - 1)
        self.scored_on = []
        self.waves_fired = 0
        # This is a CFR row/column feature, never a hard-coded takeover.  The copied hard5
        # sawtooth state gates the expensive specialist macro to the cannon family only.
        self.jpaulson_mode = False
        self.jpaulson_armed = False
        self._opp_mp_prev = None
        self._opp_dumps = 0
        self._jp_next_cannon_mp = None
        # Independent of the dense-fortress Edge5 detector: a pure scout flooder repeats
        # all-scout dumps.  Edge-only counters still need a proven losing breach below.
        self.scout_flood_mode = False
        self._flood_mode_until = -1
        self._opp_scout_spawns = {}
        self._opp_mobile_spawns = {}
        self._opp_mobile_spawn_ids = {}
        self._flood_screen_due = False
        self._flood_estimate = None
        self._flood_lane = (13, 27)
        self._flood_path = []
        self._flood_edge_paths = {}
        self._flood_signal = None
        self._under_scout_flood_active = False
        # A dense funnel is not sparse, so it has its own mobile-only burst
        # state.  It shares the additive screen machinery only after it has
        # passed the two-burst + live-bank gate.
        self._burst_screen_due = False
        # Keep a cumulative spend ledger for the strict pure-scout gate.  The
        # bounded per-turn maps below are still used for imminent-wave shape;
        # this ledger deliberately never forgets an observed demo/interceptor.
        self._opp_mobile_cumulative = {PI: 0, EI: 0, SI: 0}
        self._recent_enemy_edge_breaches = []
        self._recent_our_breaches = []
        # Unlike the bounded recent-breach view used for lane telemetry, this
        # is a whole-game score ledger.  A flooder whose defense lets us score
        # repeatedly is an offense race to keep taking, not a reason to divert
        # scarce MP into the flood-only screen.
        self._our_scoring_breaches = 0
        self._breach_event_ids = {}
        # Residual-failure circuit breaker state.  A lane is armed only after
        # the selected v3 row actually resolved its screen on that tile; a
        # later action-frame breach must then reappear on the exact same tile.
        self._breaker_response_source_turn = {}
        self._breaker_patched_lanes = set()
        self._breaker_due_tiles = ()
        # This is diagnostics only.  It is reset before each deploy decision
        # so the turn log can prove that a normal turn emitted v3 alone.
        self._breaker_turn_trace = {"triggered": False, "reason": "not-run"}
        self._ready = False
        self.turn_budget_s = 8.0
        self.hard_turn_s = 35.0
        self._alarm_after_s = 33.0
        self._turn_times = []

    def on_game_start(self, config):
        self.config = config
        try:
            self.params = Params.load()
            self.cfr = dict(self.params.raw.get("cfr", {}))
            self.seed = _bounded_int(
                os.environ.get("TERMINAL_SEED", self.cfr.get("seed", self.seed)),
                self.seed, 0, 2**31 - 1)
            self.simcfg = SimConfig(raw=config)
            self.valuefn = ValueFn(self.simcfg, self.params)
            shorthands = [u.get("shorthand") for u in config.get("unitInformation", [])]
            if len(shorthands) < 6 or any(not x for x in shorthands[:6]):
                raise ValueError("config must define the six Terminal unit shorthands")
            self.sh_wall, self.sh_support, self.sh_turret = shorthands[:3]
            self.sh_scout = shorthands[PI]

            timing = config.get("timingAndReplay", {})
            soft_s = finite_number(timing.get("waitTimeBotSoft", 15000), 15000,
                                   lower=0.0) / 1000.0
            self.hard_turn_s = max(0.05, finite_number(
                timing.get("waitTimeBotMax", 35000), 35000, lower=50.0) / 1000.0)
            requested = finite_number(self.cfr.get("turn_budget_s", 8.0), 8.0,
                                      lower=0.05, upper=self.hard_turn_s)
            soft_cap = max(0.05, soft_s * finite_number(
                self.cfr.get("soft_budget_frac", 0.60), 0.60, lower=0.05, upper=1.0))
            reserve = finite_number(self.params.safety.get("submit_reserve_s", 1.0), 1.0,
                                    lower=0.05, upper=self.hard_turn_s)
            self.turn_budget_s = min(requested, soft_cap, max(0.05, self.hard_turn_s - reserve))
            env_budget = os.environ.get("TERMINAL_TURN_BUDGET_S")
            if env_budget:
                self.turn_budget_s = min(self.turn_budget_s, finite_number(
                    env_budget, self.turn_budget_s, lower=0.05, upper=self.turn_budget_s))
            alarm_reserve = finite_number(self.params.safety.get("alarm_reserve_s", 2.0), 2.0,
                                          lower=0.05, upper=self.hard_turn_s)
            self._alarm_after_s = max(0.05, self.hard_turn_s - alarm_reserve)

            # Load the Rust backend before the first deploy deadline.
            core_available()
            self._backend = sim_backend()
            self._ready = True
            gamelib.debug_write(f"[a] backend={self._backend} budget={self.turn_budget_s:.2f}s")
        except Exception:
            self._ready = False
            gamelib.debug_write("[a] startup failure:\n" + traceback.format_exc()[:1500])

    # ---- hard never-forfeit boundary -------------------------------------
    def on_turn(self, turn_state):
        t0 = time.monotonic()
        game_state = None
        note = "fallback"
        self._breaker_turn_trace = {"triggered": False, "reason": "not-run"}
        alarm_state = self._arm_turn_alarm()
        try:
            game_state = gamelib.GameState(self.config, turn_state)
            game_state.suppress_warnings(True)
            self._sanitize_live_state_numbers(game_state)
            if not self._ready:
                raise RuntimeError("CFR setup was incomplete")
            note = self.search_turn(game_state, t0)
        except _TurnDeadline:
            note = "hard-deadline-fallback"
            try:
                if game_state is not None:
                    self.safe_fallback(game_state)
            except Exception:
                pass
        except Exception:
            note = "error-fallback"
            gamelib.debug_write("[a] turn failure:\n" + traceback.format_exc()[:1500])
            try:
                if game_state is not None:
                    self.safe_fallback(game_state)
            except Exception:
                pass
        except BaseException as exc:
            # PyO3 PanicException derives directly from BaseException.  Preserve process-control
            # exceptions, but keep a simulator panic inside the never-forfeit boundary.
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            note = "base-error-fallback"
            gamelib.debug_write("[a] nonstandard turn failure:\n" + traceback.format_exc()[:1500])
            try:
                if game_state is not None:
                    self.safe_fallback(game_state)
            except Exception:
                pass
        finally:
            self._disarm_turn_alarm(alarm_state)
        self._submit_safely(game_state)
        elapsed = time.monotonic() - t0
        self._turn_times.append(elapsed)
        try:
            breaker_trace = getattr(self, "_breaker_turn_trace", {}) or {}
            gamelib.debug_write(f"[a] t={game_state.turn_number if game_state else '?'} "
                                f"{note} breaker={int(bool(breaker_trace.get('triggered')))}"
                                f":{breaker_trace.get('reason', 'not-run')} "
                                f"dt={elapsed * 1000:.0f}ms")
        except Exception:
            pass

    def _arm_turn_alarm(self):
        if not hasattr(signal, "setitimer") or not hasattr(signal, "SIGALRM"):
            return None
        try:
            old_handler = signal.getsignal(signal.SIGALRM)
            old_timer = signal.getitimer(signal.ITIMER_REAL)

            def _fire(_signum, _frame):
                raise _TurnDeadline("hard deadline reserve")

            signal.signal(signal.SIGALRM, _fire)
            signal.setitimer(signal.ITIMER_REAL, self._alarm_after_s)
            return old_handler, old_timer
        except (ValueError, OSError):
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
        try:
            build = getattr(game_state, "_build_stack", []) if game_state is not None else []
            deploy = getattr(game_state, "_deploy_stack", []) if game_state is not None else []
            payload = json.dumps(build, separators=(",", ":")) + "\n" + \
                json.dumps(deploy, separators=(",", ":")) + "\n"
        except Exception:
            payload = "[]\n[]\n"
        try:
            sys.stdout.write(payload)
            sys.stdout.flush()
        except Exception:
            pass

    @staticmethod
    def _sanitize_live_state_numbers(game_state):
        try:
            for resources in game_state._player_resources:
                resources["SP"] = finite_number(resources.get("SP", 0.0), 0.0, lower=0.0)
                resources["MP"] = finite_number(resources.get("MP", 0.0), 0.0, lower=0.0)
        except Exception:
            pass

    # ---- per-turn normal-form game --------------------------------------
    def search_turn(self, game_state, t0):
        deadline = t0 + self.turn_budget_s

        def should_stop():
            return time.monotonic() >= deadline

        board = read_board(game_state, self.simcfg)
        if should_stop():
            self.safe_fallback(game_state)
            return "deadline-before-board"
        self._update_jpaulson_detection(board)
        self._update_flood_detection(board)
        enemy_structs, enemy_sp = predict_defense(board, self.params)
        candidates = self._candidates(board, enemy_structs)
        if not candidates or should_stop():
            self.safe_fallback(game_state)
            return "deadline-before-candidates"
        preps = []
        kept = []
        for candidate in candidates:
            if should_stop():
                break
            # The adapter correctly models a damage-only upgrade now.  v3's
            # action space, however, deliberately never selected those
            # range-trading upgrades: its legacy resolver skipped them before
            # they could enter Prepared.ops.  Preserve that proven v3 policy
            # surface here while retaining the adapter fix for any candidate
            # that explicitly has a non-damage upgrade to model.
            v3_defense_ops = self._v3_policy_defense_ops(board, candidate.defense_ops)
            preps.append(resolve_my_plan(board, v3_defense_ops, candidate.offense_ops,
                                         max_mobiles=mobile_cap(self.params)))
            kept.append(candidate)
        candidates = kept
        safe_idx = next((i for i, c in enumerate(candidates)
                         if c.label.endswith("fortress+hold")), 0)
        if not preps or should_stop():
            self.safe_fallback(game_state)
            return "deadline-before-prep"

        columns = self._columns(board)
        if not columns:
            columns = [OppSample([], board.opp_mp, "threat_bank", belief_weight=1.0)]
        preps, candidates = self._fit_matrix_budget(preps, candidates, safe_idx, len(columns))
        safe_idx = next((i for i, c in enumerate(candidates)
                         if c.label.endswith("fortress+hold")), 0)
        matrix, complete = self._payoff_matrix(preps, columns, enemy_structs, enemy_sp, board,
                                                should_stop)
        if not complete:
            # Missing cells must never be interpreted as a zero payoff.  The already-resolved
            # fortress+hold row is exact, legal, and is the only deadline policy here.
            apply_ops_live(game_state, preps[safe_idx].ops)
            return "deadline-matrix-safe-row"

        weights = [getattr(column, "belief_weight", 1.0) for column in columns]
        iterations = _bounded_int(self.cfr.get("cfr_iterations", 700), 700, 1, 100000)
        prior_mix = finite_number(self.cfr.get("opponent_prior_mix", 0.15), 0.15,
                                  lower=0.0, upper=1.0)
        if self._jpaulson_cannon_imminent(board):
            # The specialized column is still adversarial under column regret matching.  This
            # bounded extra belief share merely makes a verified cannon visible earlier in CFR+.
            prior_mix = max(prior_mix, finite_number(
                self.params.jpaulson.get("prior_mix", prior_mix), prior_mix,
                lower=0.0, upper=1.0))
        result = solve_cfr_plus(matrix, weights, iterations, should_stop, prior_mix)
        if not result.policy:
            self.safe_fallback(game_state)
            return "empty-policy"
        rng = random.Random((self.seed * 1000003 + int(board.turn) * 9176) & 0x7FFFFFFF)
        selection_mode = str(self.cfr.get("sample_vs_argmax", "sample"))
        chosen = choose_policy_action(result.policy, selection_mode, rng.random())
        chosen = max(0, min(chosen, len(preps) - 1))
        breaker_trace = self._commit_selected_plan(
            game_state, board, preps[chosen], candidates[chosen], deadline)
        if breaker_trace and breaker_trace.get("active"):
            gamelib.debug_write(
                f"[a] r t={board.turn} tiles={breaker_trace['tiles']} "
                f"ops={breaker_trace['ops']} sp={breaker_trace['sp_before']:.1f}"
                f"->{breaker_trace['sp_after']:.1f}")
        if "cannon" in candidates[chosen].label and preps[chosen].n_mobiles > 0:
            self.waves_fired += 1
        support = sum(1 for p in result.policy if p >= 0.05)
        return (f"{candidates[chosen].label} cells={len(preps) * len(columns)} "
                f"m={len(preps)}x{len(columns)} "
                f"it={result.iterations} mix={support} v={result.value:.1f} "
                f"{'ok' if result.complete else 'cut'}")

    def _commit_selected_plan(self, game_state, board, prepared, candidate, deadline):
        """Commit v3 byte-for-byte, then append a proved residual suffix only."""
        # This is deliberately the first and only live call on a normal turn.
        # Keeping the exact Prepared list intact makes the non-trigger stream
        # byte-for-byte identical to v3's resolved operation list.
        apply_ops_live(game_state, prepared.ops)
        trace = {
            "active": False,
            "triggered": False,
            "reason": "no-residual",
            "tiles": [],
            "ops": [],
            "v3_ops": len(prepared.ops),
            "emitted_ops": len(prepared.ops),
        }
        if self._breaker_due_tiles:
            extra, trace = circuit_breaker_ops(
                board, prepared, self._breaker_due_tiles,
                sp_reserve=self.params.enumeration.get("sp_reserve", 0.0),
                deadline=deadline,
                deadline_reserve_s=finite_number(
                    self.params.flood.get("breaker_deadline_reserve_s", 0.05), 0.05,
                    lower=0.0, upper=1.0))
        else:
            extra = []
        trace["triggered"] = bool(extra)
        trace["v3_ops"] = len(prepared.ops)
        trace["emitted_ops"] = len(prepared.ops) + len(extra)
        if extra:
            apply_ops_live(game_state, [(kind, unit, x, y, 1)
                                        for kind, unit, x, y in extra])
            self._breaker_patched_lanes.update(trace["tiles"])
            try:
                trace["sp_after"] = round(game_state.get_resource(game_state.SP, 0), 4)
                trace["spent"] = round(trace["sp_before"] - trace["sp_after"], 4)
            except (AttributeError, TypeError, ValueError):
                pass
        # Retain the trace even when the breaker was not due, was unaffordable,
        # or was deadline-skipped.  The per-turn flag is used by the field
        # no-op audit and never influences action selection.
        self._breaker_turn_trace = trace
        self._record_v3_response(board, candidate, prepared)
        return trace

    def _cannon_threshold(self, turn):
        income = finite_number(self.simcfg.mp_income(turn), 0.0, lower=0.0)
        o = self.params.offense
        multiplier = finite_number(o.get("cannon_base_income_mult", 2.4), 2.4, lower=0.0)
        multiplier += self.waves_fired * finite_number(
            o.get("cannon_escalation_income_mult", 0.0), 0.0, lower=0.0)
        multiplier = min(multiplier, finite_number(o.get("cannon_max_income_mult", multiplier),
                                                    multiplier, lower=0.0))
        try:
            return min(income * multiplier, self.simcfg.cfg.mp_cap)
        except Exception:
            return income * multiplier

    @staticmethod
    def _v3_policy_defense_ops(board, defense_ops):
        """Keep the resolved v3 defense action space separate from adapter parity.

        The adapter's damage-stat upgrade fix is retained: when a caller asks
        to model an upgrade, ``resolve_my_plan`` applies every meaningful live
        stat change.  The shipped v3 policy did not have a damage-only turret
        upgrade action, though—the older resolver omitted it before live
        submission.  Passing such an op through now would silently convert a
        non-breaker turn into a different policy.  Remove only that historical
        non-action; health/range/shield upgrades and all builds/removals retain
        their original ordered representation.
        """
        known = {}
        for structure in getattr(board, "my_structs", ()) or ():
            try:
                known[(int(structure.x), int(structure.y))] = int(structure.t)
            except (AttributeError, TypeError, ValueError):
                continue

        filtered = []
        for op in defense_ops or ():
            try:
                kind = op[0]
            except (TypeError, IndexError):
                filtered.append(op)
                continue
            if kind == "build":
                try:
                    known[(int(op[2]), int(op[3]))] = int(op[1])
                except (TypeError, ValueError, IndexError):
                    pass
                filtered.append(op)
                continue
            if kind != "upg":
                filtered.append(op)
                continue
            try:
                pos = (int(op[2]), int(op[3]))
                unit = known.get(pos)
                if unit is None:
                    filtered.append(op)
                    continue
                base = board.cfg.stat(unit, False)
                upgraded = board.cfg.stat(unit, True)
                historical_non_action = (
                    upgraded.health <= base.health
                    and upgraded.attack_range <= base.attack_range
                    and upgraded.shield_per_unit <= base.shield_per_unit
                    and (upgraded.dmg_mobile > base.dmg_mobile
                         or upgraded.dmg_struct > base.dmg_struct))
            except (AttributeError, TypeError, ValueError, KeyError, IndexError):
                historical_non_action = False
            if not historical_non_action:
                filtered.append(op)
        return filtered

    def _candidates(self, board, enemy_structs):
        cap = _bounded_int(self.cfr.get("n_candidates", 20), 20, 4, 24)
        old_cap = self.params.enumeration.get("max_candidates", cap)
        old_bank_suppress = self.params.offense.get("bank_suppress_pokes", True)
        self.params.enumeration["max_candidates"] = max(1, cap - 1)
        # Between detected Edge5 waves, preserving our own large scout bank is inferior to the
        # hard5-style demolisher counterpoke that establishes an HP lead.  This is intentionally
        # scoped to the armed archetype; the baseline CFR policy retains its verified banking
        # discipline against the wider field.
        if self._anti_jpaulson_active() and self.params.jpaulson.get("allow_counterpokes", True):
            self.params.offense["bank_suppress_pokes"] = False
        try:
            raw = enumerate_candidates(board, self.params, self.scored_on,
                                       self.simcfg.stat(1, False).shield_per_unit > 0
                                       or self.simcfg.stat(1, True).shield_per_unit > 0,
                                       enemy_structs, self._cannon_threshold(board.turn))
        finally:
            self.params.enumeration["max_candidates"] = old_cap
            self.params.offense["bank_suppress_pokes"] = old_bank_suppress
        # The enumerator's fortress/anchor/empty/reactive atoms ARE the row action space.  Do
        # not inherit a shared fortress here: doing so would make differently labelled rows
        # resolve to the identical plan and would invalidate the matrix game.
        candidates = [Candidate(list(c.defense_ops), list(c.offense_ops), c.label)
                      for c in raw[:max(1, cap - 1)]]
        # The interceptor counter remains an ordinary row rather than an irreversible
        # hard5-style takeover.  It is introduced only after the observable dense-upgrade
        # signature that makes this expensive, specialized macro relevant; otherwise the
        # one-ply evaluator values unused interceptors too highly (resource_weight is tuned
        # to zero in the inherited value function).
        if self._jpaulson_cannon_imminent(board):
            anti = self._anti_jpaulson_candidate(board)
            seen = {(tuple(c.defense_ops), tuple(c.offense_ops)) for c in candidates}
            if (tuple(anti.defense_ops), tuple(anti.offense_ops)) not in seen:
                # Retain the specialist if a future threat set expands beyond the rollout cap.
                candidates.insert(0, anti)
        # A confirmed flood only changes the current, imminent-wave turn.  A
        # latched inter-wave turn is the normal CFR candidate set.
        if self._flood_screen_due:
            self._apply_flood_counter(candidates, board)
        self._apply_recent_breach_reinforcement(candidates, board)
        return candidates[:cap]

    # ---- scout flood counters --------------------------------------------
    def _recent_breach_window(self, board):
        """Return fresh enemy edge tiles and both sides' breach counts.

        The breach race is measured from action-frame ownership, not from HP
        deltas: a score is unambiguous even when a non-breach damage effect
        happens in the same phase.  The short window makes the response
        transient and prevents an old seam from spending a later attack bank.
        """
        lookback = _bounded_int(self.params.flood.get("breach_lookback_turns", 3),
                                3, 1, 12)
        now = int(board.turn)
        enemy = [(turn, tile) for turn, tile in self._recent_enemy_edge_breaches
                 if 0 <= now - int(turn) <= lookback]
        ours = [turn for turn in self._recent_our_breaches
                if 0 <= now - int(turn) <= lookback]
        return [tile for _turn, tile in enemy], len(ours), len(enemy)

    def _breaker_residual_tiles(self, board):
        """Return re-breached lanes after an already-committed v3 response.

        The primary flood predicate is evaluated by ``_under_scout_flood``
        before this function runs.  Source event turns (rather than a count of
        scores) prevent a single large wave from arming and firing the breaker
        against itself.  Exact edge coordinates are deliberately the lane key:
        a screen at one corner cannot authorize geometry at another.
        """
        f = self.params.flood
        if not bool(f.get("breaker_enable", False)):
            return ()
        if not self._under_scout_flood_active:
            return ()
        window = _bounded_int(f.get("breaker_rebreach_window_turns", 3), 3, 1, 12)
        lookback = _bounded_int(f.get("breach_lookback_turns", 3), 3, 1, 12)
        now = int(board.turn)
        due = []
        seen = set()
        for event_turn, tile in self._recent_enemy_edge_breaches:
            try:
                event_turn = int(event_turn)
                lane = (int(tile[0]), int(tile[1]))
            except (TypeError, ValueError, IndexError):
                continue
            if lane in seen or lane in self._breaker_patched_lanes:
                continue
            if not (0 <= now - event_turn <= lookback):
                continue
            source_turn = self._breaker_response_source_turn.get(lane)
            if source_turn is None:
                continue
            # The screen commit was in a later deploy phase than its source
            # breach.  A qualifying re-breach is necessarily a new action
            # frame event, strictly later than that source turn.
            if event_turn <= source_turn or event_turn - source_turn > window:
                continue
            seen.add(lane)
            due.append(lane)
        return tuple(due)

    def _record_v3_response(self, board, candidate, prepared):
        """Remember only a resolved v3 screen on its exact scoring tile.

        ``breach-reinforce+`` is an upgrade-only v3 overlay, not the screen
        required by the residual circuit-breaker contract.  Labels alone also
        are insufficient: the resolver can legally omit a requested mobile
        op.  Arm a lane only when the selected ``flood-screen+`` row resolved
        an interceptor deployment on that very scoring coordinate.
        """
        label = str(getattr(candidate, "label", ""))
        if "flood-screen+" not in label:
            return
        screened_tiles = set()
        for op in getattr(prepared, "ops", ()):
            try:
                if op[0] == "deploy" and int(op[1]) == SI and int(op[4]) > 0:
                    screened_tiles.add((int(op[2]), int(op[3])))
            except (TypeError, ValueError, IndexError):
                continue
        if not screened_tiles:
            return
        lookback = _bounded_int(self.params.flood.get("breach_lookback_turns", 3),
                                3, 1, 12)
        now = int(board.turn)
        latest = {}
        for event_turn, tile in self._recent_enemy_edge_breaches:
            try:
                event_turn = int(event_turn)
                lane = (int(tile[0]), int(tile[1]))
            except (TypeError, ValueError, IndexError):
                continue
            if lane in screened_tiles and 0 <= now - event_turn <= lookback:
                latest[lane] = max(latest.get(lane, -1), event_turn)
        self._breaker_response_source_turn.update(latest)
        # Bounded telemetry is a runtime invariant even under a malformed
        # replay that reports a new edge coordinate every action frame.
        horizon = max(lookback, _bounded_int(
            self.params.flood.get("breaker_rebreach_window_turns", 3), 3, 1, 12)) + 2
        self._breaker_response_source_turn = {
            lane: turn for lane, turn in self._breaker_response_source_turn.items()
            if now - int(turn) <= horizon
        }

    def _under_scout_flood(self, board, mobile_spend):
        """Exact gate for every cfr2_edge-only flood intervention.

        A screen, threatened-lane upgrade, or reactive breach upgrade is legal
        only after all three independent facts are true: cumulative enemy MP
        spend is almost all scouts, a fresh enemy-owned edge/tip breach exists,
        and their defense has remained seamless for a whole-game grace period.
        The recent breach window deliberately selects the threatened lane; it
        is not a race detector, because an early enemy breach can precede an
        offense race that we are already winning.
        """
        breach_tiles, our_breaches, enemy_breaches = self._recent_breach_window(board)
        f = self.params.flood
        max_our_scores = _bounded_int(f.get("seamless_max_our_breaches", 4), 4, 0, 1000)
        grace_turn = _bounded_int(f.get("seamless_grace_turn", 12), 12, 0, 200)
        cumulative_our_scores = _bounded_int(self._our_scoring_breaches, 0, 0, 1_000_000)
        active = bool(mobile_spend.get("pure_scout", False)
                      and breach_tiles
                      and int(board.turn) >= grace_turn
                      and cumulative_our_scores <= max_our_scores)
        return active, breach_tiles, our_breaches, enemy_breaches

    def _observed_flood_waves(self, board, estimate):
        """Count recent action-frame scout waves above a live-income-sized threshold."""
        f = self.params.flood
        minimum = max(1, bounded_count(estimate.get("min_wave", 0), 4096))
        lookback = _bounded_int(f.get("mode_latch_turns", 6), 6, 1, 64)
        recent = 0
        for turn, by_lane in self._opp_scout_spawns.items():
            if (int(board.turn) - lookback <= turn < int(board.turn)
                    and sum(by_lane.values()) >= minimum):
                recent += 1
        return recent

    def _observed_mobile_history(self, board):
        """Aggregate bounded enemy mobile spawn telemetry for the pure-flood gate."""
        f = self.params.flood
        lookback = _bounded_int(f.get("detect_mobile_history_turns", 64), 64, 1, 64)
        counts = {PI: 0, EI: 0, SI: 0}
        for turn, by_type in self._opp_mobile_spawns.items():
            if int(board.turn) - lookback <= turn < int(board.turn):
                for unit in counts:
                    counts[unit] += bounded_count(by_type.get(unit, 0), 4096)
        return counts

    def _update_flood_detection(self, board):
        """Arm an additive screen only for an imminent, demonstrated flood.

        The inherited sparse-flood predicate remains intact for tiny-shell
        flooders.  The burst predicate is deliberately structure-agnostic so
        a dense adaptive funnel cannot hide behind its stationary investment.
        """
        f = self.params.flood
        self._flood_screen_due = False
        self._burst_screen_due = False
        self._flood_estimate = None
        self._flood_signal = None
        self._flood_path = []
        self._flood_edge_paths = {}
        self._under_scout_flood_active = False
        self._breaker_due_tiles = ()
        if not f.get("enable", True):
            self.scout_flood_mode = False
            return
        cap = mobile_cap(self.params)
        estimate = wave_estimate(board, self.simcfg, f, cap)
        investment = cumulative_structure_investment(board, f)
        quiet_build = investment["sparse"]
        observed_waves = self._observed_flood_waves(board, estimate)
        mobile_history = pure_scout_mobile_spend(
            self._opp_mobile_cumulative, board.cfg, estimate.get("min_wave", 0), f)
        sparse_imminent = confirmed_signature(estimate, quiet_build,
                                              mobile_history["pure_scout"], observed_waves, f)
        bursts = large_pure_scout_bursts(self._opp_mobile_spawns, board.turn,
                                         estimate.get("min_wave", 0), f)
        dense_burst_imminent = bool(f.get("burst_enable", True)
                                    and burst_signature(estimate, bursts, f)
                                    and mobile_history["pure_scout"])
        imminent = sparse_imminent or dense_burst_imminent
        (self._under_scout_flood_active, breaches,
         our_breaches, enemy_breaches) = self._under_scout_flood(board, mobile_history)
        # This is deliberately evaluated before arming a response for the
        # current breach.  Thus the existing wave can never qualify as both
        # "screened" and residual; only a later same-tile action-frame score
        # may reach the post-selection breaker tail.
        self._breaker_due_tiles = self._breaker_residual_tiles(board)
        if imminent and self._under_scout_flood_active:
            (self._flood_lane, self._flood_path,
             self._flood_edge_paths) = weakest_enemy_edge_path(board, breaches)
            self._flood_estimate = estimate
            self._burst_screen_due = dense_burst_imminent
            self._flood_signal = "burst" if dense_burst_imminent else "sparse"
            self._flood_screen_due = True
            latch = _bounded_int(f.get("mode_latch_turns", 6), 6, 1, 64)
            self._flood_mode_until = max(self._flood_mode_until, int(board.turn) + latch)
            gamelib.debug_write(
                f"[a] {self._flood_signal} t={board.turn} mp={estimate['opp_mp']:.1f} "
                f"wave={estimate['expected_scouts']} prior={observed_waves} "
                f"struct={investment['count']}/{investment['count_limit']} "
                f"sp={investment['spent']:.1f}/{investment['value_limit']:.1f} "
                f"mob={mobile_history['scouts']} spend={mobile_history['scout_share']:.2f} "
                f"bursts={len(bursts)} screen={int(self._flood_screen_due)} "
                f"recent={our_breaches}/{enemy_breaches} "
                f"seamless={self._our_scoring_breaches}/"
                f"{_bounded_int(f.get('seamless_max_our_breaches', 4), 4, 0, 1000)} "
                f"lane={self._flood_lane}")
        self.scout_flood_mode = int(board.turn) <= self._flood_mode_until

    def _flood_mode_active(self, board):
        return bool(self.scout_flood_mode and int(board.turn) <= self._flood_mode_until)

    def _apply_flood_counter(self, candidates, board):
        """Add the mandatory screen to every normal row for an imminent wave."""
        if not candidates:
            return
        if not self._flood_screen_due or not self._flood_estimate:
            return
        if not self._under_scout_flood_active:
            return

        f = self.params.flood
        count = interceptor_screen_count(board, self._flood_estimate["expected_scouts"], f,
                                         mobile_cap(self.params))
        tiles = screen_tiles(self._flood_lane)
        screen = []
        for index, tile in enumerate(tiles):
            number = count // len(tiles) + (1 if index < count % len(tiles) else 0)
            if number > 0:
                screen.append(("deploy", SI, int(tile[0]), int(tile[1]), number))
        reinforcement = lane_defense_ops(board, self._flood_path, f)
        for candidate in candidates:
            # Upgrade-only reinforcement has no pathing footprint.  Preserve
            # every normal offense operation; the resolver only diverts MP to
            # the prefix needed for this exact imminent wave.
            candidate.defense_ops = list(reinforcement) + list(candidate.defense_ops)
            candidate.offense_ops = list(screen) + list(candidate.offense_ops)
            # Keep the established row label stable: deadline selection keys
            # by its fortress suffix, and existing diagnostics group all
            # screen variants under the same additive flood row.
            candidate.label = "flood-screen+" + candidate.label

    def _apply_recent_breach_reinforcement(self, candidates, board):
        """Upgrade turrets around the last breached route on the next turn."""
        if not candidates:
            return
        if not self._under_scout_flood_active:
            return
        breaches, _our_breaches, _enemy_breaches = self._recent_breach_window(board)
        if not breaches:
            return
        if self._flood_path:
            path = self._flood_path
        else:
            _spawn, path, _by_edge = weakest_enemy_edge_path(board, breaches)
        reinforcement = breach_reinforcement_ops(board, path, self.params.flood)
        if not reinforcement:
            return
        for candidate in candidates:
            existing = set(candidate.defense_ops)
            prefix = [op for op in reinforcement if op not in existing]
            if prefix:
                candidate.defense_ops = prefix + list(candidate.defense_ops)
                candidate.label = "breach-reinforce+" + candidate.label

    def _anti_jpaulson_active(self):
        if self.cfr.get("anti_jpaulson_always", False):
            return True
        return self.jpaulson_mode or self.jpaulson_armed

    def _update_jpaulson_detection(self, board):
        """Port hard5's actual config-relative ``up >= 11 && dumps >= 3`` latch.

        The deployed source also requires six turrets and only detects in the opening.  Unlike
        hard5, the latch only admits/biases actions in the matrix game; it never bypasses CFR+.
        """
        j = self.params.jpaulson
        if not j.get("enable", True):
            return
        if self._opp_mp_prev is not None:
            previous_mp = self._opp_mp_prev
            projected = self.simcfg.project_mp(previous_mp, max(0, board.turn - 1), 1)
            income = max(1.0e-9, finite_number(self.simcfg.mp_income(board.turn), 0.0,
                                                lower=0.0))
            spent = max(0.0, projected - finite_number(board.opp_mp, 0.0, lower=0.0))
            dump_fraction = finite_number(j.get("detect_dump_projected_frac", 0.35), 0.35,
                                          lower=0.0, upper=1.0)
            bank_multiple = finite_number(j.get("detect_dump_min_income_mult", 2.0), 2.0,
                                          lower=0.0)
            if projected >= bank_multiple * income and spent >= dump_fraction * max(projected, income):
                self._opp_dumps += 1
                # Edge5 raises its firing gate by one MP after each full scout dump.  We retain
                # the observed pre-dump bank (rather than an absolute turn number) so the threat
                # column only appears at the next plausible firing threshold.
                growth = finite_number(j.get("threat_wave_growth", 1.0), 1.0, lower=0.0)
                self._jp_next_cannon_mp = previous_mp + growth
        self._opp_mp_prev = finite_number(board.opp_mp, 0.0, lower=0.0)

        if self.jpaulson_mode or board.turn > _bounded_int(
                j.get("detect_max_turn", 21), 21, 0, 200):
            return
        upgraded = sum(1 for s in board.opp_structs if getattr(s, "up", False))
        turrets = sum(1 for s in board.opp_structs if s.t == DF)
        dense = (upgraded >= _bounded_int(j.get("detect_min_upgraded", 11), 11, 1, 128)
                 and turrets >= _bounded_int(j.get("detect_min_turrets", 6), 6, 1, 128))
        cannon = self._opp_dumps >= _bounded_int(j.get("detect_min_dumps", 3), 3, 1, 64)
        # Edge5's critical bank occurs one turn earlier than the strict source latch: at that
        # frontier it has eight upgrades, two observed dumps, and a large live MP bank.  Keep
        # hard5's strict latch below, but pre-arm only the *matrix* response at this guarded
        # frontier.  Eight remains above SPF51's observed roughly-seven upgrades.
        prearm_dense = (upgraded >= _bounded_int(
            j.get("prearm_min_upgraded", j.get("detect_min_upgraded", 11)), 11, 1, 128)
                         and turrets >= _bounded_int(j.get("detect_min_turrets", 6), 6, 1, 128))
        prearm_cannon = self._opp_dumps >= _bounded_int(
            j.get("prearm_min_dumps", j.get("detect_min_dumps", 3)), 3, 1, 64)
        if prearm_dense and prearm_cannon and not self.jpaulson_armed:
            self.jpaulson_armed = True
            gamelib.debug_write(f"[a] pa t={board.turn} up={upgraded} "
                                f"tur={turrets} dumps={self._opp_dumps}")
        if dense and cannon:
            self.jpaulson_mode = True
            gamelib.debug_write(f"[a] lt t={board.turn} up={upgraded} "
                                f"tur={turrets} dumps={self._opp_dumps}")

    def _jpaulson_cannon_imminent(self, board):
        if not self._anti_jpaulson_active():
            return False
        threshold = self._jp_next_cannon_mp
        if threshold is None:
            return False
        fraction = finite_number(self.params.jpaulson.get("threat_imminent_fraction", 1.0), 1.0,
                                 lower=0.1, upper=1.0)
        return finite_number(board.opp_mp, 0.0, lower=0.0) + 1.0e-9 >= threshold * fraction

    def _anti_jpaulson_candidate(self, board):
        j = self.params.jpaulson
        cap = mobile_cap(self.params)
        # Shipped hard5 params keep the demolisher branch disabled, but preserve its MP reservation
        # semantics so a changed config cannot make the interceptor count unaffordable.
        demo_tiles = [tuple(t) for t in j.get("demo_tiles", [])
                      if isinstance(t, (list, tuple)) and len(t) >= 2]
        demo_every = _bounded_int(j.get("demo_every", 3), 3, 1, 128)
        demo_due = bool(j.get("demo_enable", False)) and board.turn % demo_every == 0
        demo_cost = finite_number(board.cfg.stat(EI, False).cost_mp, 0.0, lower=0.0)
        demo_count = 0
        if demo_due and demo_tiles and demo_cost > 0.0:
            available = finite_number(board.my_mp, 0.0, lower=0.0)
            min_surplus = finite_number(j.get("demo_min_surplus_mp", 9.0), 9.0, lower=0.0)
            wanted = _bounded_int(j.get("demo_count", 4), 4, 0, cap)
            if available >= min_surplus:
                demo_count = min(wanted, int(available // demo_cost))
        # config-relative: weaker-damage interceptors (cfg) need MORE units to clear the same wave
        # than the reference damage the base/per_mp/max were tuned at (never hardcode stats).
        _si_ratio = (finite_number(j.get("intercept_dmg_ref", 20.0), 20.0, lower=1.0)
                     / max(1e-6, finite_number(board.cfg.stat(SI, False).dmg_mobile, 20.0, lower=1e-6)))
        target = (_bounded_int(j.get("intercept_base", 6), 6, 0, cap)
                  + finite_number(j.get("intercept_per_mp", 0.5), 0.5, lower=0.0)
                  * finite_number(board.opp_mp, 0.0, lower=0.0)) * _si_ratio
        count = min(int(round(target)), int(_bounded_int(j.get("intercept_max", 20), 20, 0, cap) * _si_ratio))
        interceptor_cost = finite_number(board.cfg.stat(SI, False).cost_mp, 0.0, lower=0.0)
        if interceptor_cost > 0.0:
            count = min(count, int(max(0.0, board.my_mp - demo_count * demo_cost)
                                   // interceptor_cost))
        tiles = [tuple(t) for t in j.get("intercept_tiles", [[13, 0], [14, 0]])
                 if isinstance(t, (list, tuple)) and len(t) >= 2]
        if not tiles:
            tiles = [(13, 0), (14, 0)]
        offense = []
        for index, tile in enumerate(tiles):
            n = count // len(tiles) + (1 if index < count % len(tiles) else 0)
            if n > 0:
                offense.append(("deploy", SI, int(tile[0]), int(tile[1]), n))
        for index in range(demo_count):
            tile = demo_tiles[index % len(demo_tiles)]
            offense.append(("deploy", EI, int(tile[0]), int(tile[1]), 1))
        defense = list(fortress_plan())
        for tile in j.get("channel_turrets", []):
            if isinstance(tile, (list, tuple)) and len(tile) >= 2:
                defense.append(("build", DF, int(tile[0]), int(tile[1])))
                defense.append(("upg", None, int(tile[0]), int(tile[1])))
        defense.extend(self._hard5_leftover_defense(board))
        return Candidate(defense, offense, "anti_jpaulson_interceptor")

    def _hard5_leftover_defense(self, board):
        """Encode hard5's post-fortress SP priority as a simulatable macro tail."""
        core = [(3, 10), (4, 10), (6, 10), (4, 9), (7, 9), (5, 8), (6, 7), (7, 6),
                (25, 11), (26, 12), (25, 12), (11, 4), (16, 4), (13, 6), (14, 6),
                (18, 6), (20, 7), (21, 9), (19, 8), (22, 10)]
        left_turrets = sum(1 for s in board.my_structs if s.t == DF and s.x < 14)
        right_turrets = sum(1 for s in board.my_structs if s.t == DF and s.x >= 14)
        weak_left = left_turrets <= right_turrets
        if self.scored_on:
            left_breaches = sum(1 for x, _y in self.scored_on if x < 14)
            right_breaches = len(self.scored_on) - left_breaches
            if left_breaches != right_breaches:
                weak_left = left_breaches > right_breaches
        extra = [(5, 9), (8, 7), (3, 12)] if weak_left else [(22, 9), (19, 7), (24, 11)]
        ops = []
        for x, y in core + extra:
            ops.append(("build", DF, x, y))
            ops.append(("upg", None, x, y))
        builds = [op for op in fortress_plan() if op[0] == "build"]
        # Match hard5's order: turrets, then walls, then a full upgrade sweep.  Existing supports
        # are upgraded by the final sweep but no extra support build is introduced here.
        for _kind, unit, x, y in builds:
            if unit == DF:
                ops.append(("build", DF, x, y))
        for _kind, unit, x, y in builds:
            if unit == FF:
                ops.append(("build", FF, x, y))
        for _kind, _unit, x, y in builds:
            ops.append(("upg", None, x, y))
        return ops

    def _columns(self, board):
        samples = sample_opponents(board, self.params,
                                   include_jpaulson=self._jpaulson_cannon_imminent(board))
        requested = self.cfr.get("threat_columns", [])
        if not isinstance(requested, list) or not requested or "all" in requested:
            kept = samples
        else:
            requested = [str(token).lower() for token in requested]
            kept = [sample for sample in samples
                    if any(token in sample.label.lower() for token in requested)] or samples[:1]
        n_columns = _bounded_int(self.cfr.get("n_threat_columns", len(kept)),
                                 len(kept), 1, 24)
        return kept[:n_columns]

    def _fit_matrix_budget(self, preps, candidates, safe_idx, n_cols):
        limit = _bounded_int(self.cfr.get("max_matrix_rollouts", 168), 168, 1, 512)
        if n_cols <= 0 or len(preps) * n_cols <= limit:
            return preps, candidates
        keep = max(1, limit // n_cols)
        indices = list(range(min(keep, len(preps))))
        if safe_idx not in indices:
            indices[-1] = safe_idx
            indices.sort()
        return [preps[i] for i in indices], [candidates[i] for i in indices]

    def _payoff_matrix(self, preps, columns, enemy_structs, enemy_sp, board, should_stop):
        matrix = []
        for prep in preps:
            row = []
            for column in columns:
                if should_stop():
                    return matrix, False
                state = build_state(board.turn, prep, board.my_hp, board.opp_hp, enemy_structs,
                                    column.mobiles, enemy_sp, column.mp_left)
                post, summary, _meta = simulate_action_phase_rs(
                    state, self.simcfg, max_frames=200, safe=True)
                row.append(self.valuefn.score(post, summary, prep.n_mobiles))
            matrix.append(row)
        return matrix, bool(matrix and all(len(row) == len(columns) for row in matrix))

    # ---- last-resort legal move ------------------------------------------
    def safe_fallback(self, game_state):
        try:
            game_state.attempt_spawn(self.sh_turret, [[3, 12], [24, 12], [13, 11], [14, 11]])
            game_state.attempt_spawn(self.sh_wall, [[0, 13], [27, 13], [13, 12], [14, 12]])
            game_state.attempt_upgrade([[3, 12], [24, 12]])
            game_state.attempt_spawn(self.sh_scout, [14, 0], 1)
        except Exception:
            pass

    def on_action_frame(self, turn_string):
        try:
            state = json.loads(turn_string)
            events = state.get("events", {})
            turn_info = state.get("turnInfo", [])
            turn = _bounded_int(turn_info[1] if len(turn_info) >= 2 else -1, -1, -1, 10000)
            for breach in events.get("breach", []):
                if len(breach) < 5 or turn < 0:
                    continue
                try:
                    loc = (int(breach[0][0]), int(breach[0][1]))
                    owner = int(breach[4])
                    # The breach unit id makes duplicate action-frame delivery
                    # harmless without collapsing two genuine same-tile scores.
                    event_id = (turn, owner, str(breach[3]), loc)
                except (TypeError, ValueError, IndexError):
                    continue
                seen = self._breach_event_ids.setdefault(turn, set())
                if event_id in seen:
                    continue
                seen.add(event_id)
                if owner == 2:
                    if loc not in self.scored_on:
                        self.scored_on.append(loc)
                        self.scored_on = self.scored_on[-12:]
                    if own_edge_or_tip(loc):
                        self._recent_enemy_edge_breaches.append((turn, loc))
                        self._recent_enemy_edge_breaches = self._recent_enemy_edge_breaches[-64:]
                elif owner == 1:
                    self._recent_our_breaches.append(turn)
                    self._recent_our_breaches = self._recent_our_breaches[-64:]
                    self._our_scoring_breaches = bounded_count(
                        self._our_scoring_breaches + 1, 1_000_000)
            if turn >= 0:
                scout_counts = self._opp_scout_spawns.setdefault(turn, {})
                mobile_counts = self._opp_mobile_spawns.setdefault(turn, {PI: 0, EI: 0, SI: 0})
                seen_ids = self._opp_mobile_spawn_ids.setdefault(turn, set())
                for spawn in events.get("spawn", []):
                    if len(spawn) < 4:
                        continue
                    loc, unit_type, _uid, owner = spawn[:4]
                    try:
                        unit_type = int(unit_type)
                        if int(owner) != 2 or unit_type not in (PI, EI, SI):
                            continue
                        tile = (int(loc[0]), int(loc[1]))
                    except (TypeError, ValueError, IndexError):
                        continue
                    uid = str(_uid)
                    if uid in seen_ids:
                        continue
                    seen_ids.add(uid)
                    mobile_counts[unit_type] = mobile_counts.get(unit_type, 0) + 1
                    self._opp_mobile_cumulative[unit_type] = bounded_count(
                        self._opp_mobile_cumulative.get(unit_type, 0) + 1, 1_000_000)
                    if unit_type == PI:
                        scout_counts[tile] = scout_counts.get(tile, 0) + 1
                # The detector only needs a small rolling window.  Bounded telemetry is part of
                # the deadline guarantee even if a malformed engine repeats action frames.
                for old_turn in sorted(self._opp_mobile_spawns)[:-64]:
                    self._opp_scout_spawns.pop(old_turn, None)
                    self._opp_mobile_spawns.pop(old_turn, None)
                    self._opp_mobile_spawn_ids.pop(old_turn, None)
                for old_turn in sorted(self._breach_event_ids)[:-64]:
                    self._breach_event_ids.pop(old_turn, None)
        except Exception:
            pass


if __name__ == "__main__":
    AlgoStrategy().start()
