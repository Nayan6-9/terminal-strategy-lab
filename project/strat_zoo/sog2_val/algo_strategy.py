"""SoG2: instrumented, cache-aware, deadline-safe GT-CFR-lite research agent."""
from __future__ import annotations

import json
import math
import os
import random
import signal
import sys
import time
import traceback
from pathlib import Path

import gamelib

from oracle.adapter import EF, apply_ops_live, read_board, resolve_my_plan
from oracle.enumerator import enumerate_candidates
from oracle.experts import available_expert_sets, resolve_expert_set, restrict_candidates
from oracle.opponent_model import predict_defense, sample_opponents
from oracle.params import Params
from oracle.precompute import static_patterns
from oracle.safety import finite_number
from oracle.sog_search import SearchMetrics, choose
from oracle.value import ValueFn

sys.path.insert(0, str(Path(__file__).resolve().parent / "simlib"))
from compiled_core import backend as sim_backend, core_available  # noqa: E402
from config_sim import SimConfig  # noqa: E402


class _TurnDeadline(RuntimeError):
    """Alarm exception that must escape a simulator safe-fallback path."""
    _terminal_deadline = True


class AlgoStrategy(gamelib.AlgoCore):
    """A self-contained planner whose telemetry is written to the engine debug stream."""

    def __init__(self):
        super().__init__()
        self.seed = int(os.environ.get("TERMINAL_SEED", "1337"))
        random.seed(self.seed)
        self._ready = False
        self.turn_budget_s = 1.0
        self.alarm_after_s = 1.25
        self.hard_turn_s = 35.0
        self.scored_on = []
        self._latencies_ms = []
        self._last_metrics = SearchMetrics()
        self._static = {}

    def on_game_start(self, config):
        self.config = config
        try:
            self.params = Params.load()
            self.params.search["seed"] = self.seed
            self.simcfg = SimConfig(raw=config)
            self.valuefn = ValueFn(self.simcfg, self.params)
            units = config.get("unitInformation", [])
            if len(units) < 6:
                raise ValueError("expected the six Terminal unit definitions")
            self.sh_wall, self.sh_turret, self.sh_interceptor = (
                units[0]["shorthand"], units[2]["shorthand"], units[5]["shorthand"])

            timing = config.get("timingAndReplay", {})
            soft_s = finite_number(timing.get("waitTimeBotSoft", 15000), 15000, lower=0.0) / 1000.0
            self.hard_turn_s = max(0.05, finite_number(
                timing.get("waitTimeBotMax", 35000), 35000, lower=50.0) / 1000.0)
            reserve = finite_number(self.params.safety.get("submit_reserve_s", 0.75), 0.75,
                                    lower=0.05, upper=self.hard_turn_s)
            # The user-tunable deadline remains bounded by a 6.5 s planning ceiling.  This is
            # intentionally far below the 35 s engine hard cap and leaves a separate alarm/submit
            # reserve so a slow Python fallback remains an anytime search rather than a forfeit.
            planner_ceiling = finite_number(self.params.safety.get("max_turn_budget_s", 6.5), 6.5,
                                             lower=0.05, upper=max(0.05, self.hard_turn_s - reserve))
            requested = min(
                finite_number(self.params.search.get("turn_budget_cap_s", planner_ceiling), planner_ceiling,
                              lower=0.05, upper=planner_ceiling),
                finite_number(self.params.search.get("deadline_s", planner_ceiling), planner_ceiling,
                              lower=0.05, upper=planner_ceiling),
            )
            self.turn_budget_s = max(0.01, min(requested, planner_ceiling,
                                                max(0.01, soft_s - reserve),
                                                max(0.01, self.hard_turn_s - reserve)))
            alarm_reserve = finite_number(self.params.safety.get("alarm_reserve_s", 0.25), 0.25,
                                          lower=0.02, upper=self.hard_turn_s)
            self.alarm_after_s = max(0.01, min(self.hard_turn_s - reserve,
                                                self.turn_budget_s + alarm_reserve,
                                                planner_ceiling + alarm_reserve))

            core_available()  # avoid first-extension-load jitter inside the turn deadline
            self.backend = sim_backend()
            self._static = static_patterns()
            self._ready = True
            gamelib.debug_write(
                f"[sog2] START backend={self.backend} budget_s={self.turn_budget_s:.2f} "
                f"alarm_s={self.alarm_after_s:.2f} experts={','.join(available_expert_sets())} "
                f"value_net={self.valuefn.learned_status} "
                f"value_net_weight={self.valuefn.value_net_weight:.3f} "
                f"precompute=fortress_ops:{self._static['fortress_ops']},"
                f"fortress_tiles:{self._static['fortress_tiles']},"
                f"macro_skeletons:{self._static['macro_skeletons']},"
                f"crn_columns:{self._static['threat_column_skeletons']}")
        except Exception:
            self._ready = False
            gamelib.debug_write("[sog2] startup error:\n" + traceback.format_exc()[:1200])

    def on_turn(self, turn_state):
        """Plan under dual watchdogs and always submit a legal two-line payload."""
        started = time.monotonic()
        game_state, note = None, "empty-fallback"
        self._last_metrics = SearchMetrics()
        alarm_state = self._arm_alarm()
        try:
            game_state = gamelib.GameState(self.config, turn_state)
            game_state.suppress_warnings(True)
            if not self._ready:
                raise RuntimeError("startup was incomplete")
            note = self._plan_turn(game_state, started)
        except _TurnDeadline:
            self._last_metrics.deadline_hit = True
            note = "deadline-fallback"
            if game_state is not None:
                self._safe_fallback(game_state)
        except Exception:
            note = "error-fallback"
            gamelib.debug_write("[sog2] turn error:\n" + traceback.format_exc()[:1200])
            if game_state is not None:
                self._safe_fallback(game_state)
        finally:
            self._disarm_alarm(alarm_state)
            self._submit_safely(game_state)
            self._emit_metrics(game_state, note, (time.monotonic() - started) * 1000.0)

    def _plan_turn(self, game_state, started):
        deadline = started + self.turn_budget_s
        metrics = self._last_metrics

        def should_stop():
            return time.monotonic() >= deadline

        def phase(name, fn):
            t0 = time.monotonic()
            try:
                return fn()
            finally:
                metrics.phase_ms[name] = metrics.phase_ms.get(name, 0.0) + (time.monotonic() - t0) * 1000.0

        board = phase("board", lambda: read_board(game_state, self.simcfg))
        if should_stop():
            metrics.deadline_hit = True
            self._safe_fallback(game_state)
            return "deadline-before-enumeration"
        enemy_structs, enemy_sp, enemy_mp = phase(
            "prediction", lambda: predict_defense(board, self.params))
        if should_stop():
            metrics.deadline_hit = True
            self._safe_fallback(game_state)
            return "deadline-after-prediction"
        shielded = self.simcfg.stat(EF, False).shield_per_unit > 0 or \
            self.simcfg.stat(EF, True).shield_per_unit > 0
        cannon_gate = self.simcfg.mp_income(board.turn) * finite_number(
            self.params.search.get("cannon_income_multiple", 3.0), 3.0, lower=0.0)
        expert_cfg = getattr(self.params, "experts", {})
        strategy_set = expert_cfg.get("strategy_set", "all")
        restricted = bool(expert_cfg.get("restricted", False))
        expert = resolve_expert_set(strategy_set, restricted)
        all_candidates = phase(
            "enumerate", lambda: enumerate_candidates(
                board, self.params, self.scored_on, shielded,
                enemy_pred=enemy_structs, cannon_threshold=cannon_gate,
                label_filter=expert.allows if restricted else None))
        metrics.raw_candidates = len(all_candidates)
        if should_stop():
            metrics.deadline_hit = True
            self._safe_fallback(game_state)
            return "deadline-after-enumeration"
        candidates, expert = restrict_candidates(all_candidates, strategy_set, restricted)
        metrics.strategy_set = expert.name
        metrics.restricted = restricted
        metrics.forward_modes = ",".join(expert.forward_modes) if restricted else "bank,upgrade,retaliate"
        candidate_cap = int(finite_number(self.params.search.get("n_candidates", len(candidates)),
                                           len(candidates), lower=1.0,
                                           upper=float(max(1, len(candidates)))))
        candidates = candidates[:candidate_cap]
        if should_stop() or not candidates:
            metrics.deadline_hit = metrics.deadline_hit or should_stop()
            self._safe_fallback(game_state)
            return "deadline-or-no-candidates"

        cap = self.params.safety.get("max_mobiles_per_player", 160)
        preps = phase("resolve", lambda: [
            resolve_my_plan(board, candidate.defense_ops, candidate.offense_ops, max_mobiles=cap)
            for candidate in candidates])
        metrics.unique_prepared = len({prep.sig for prep in preps})
        if should_stop():
            metrics.deadline_hit = True
            self._safe_fallback(game_state)
            return "deadline-after-resolve"
        samples = phase("columns", lambda: sample_opponents(board, self.params, enemy_sp, enemy_mp))
        if should_stop() or not samples:
            metrics.deadline_hit = metrics.deadline_hit or should_stop()
            self._safe_fallback(game_state)
            return "deadline-before-search"
        safe_index = next((i for i, candidate in enumerate(candidates)
                           if candidate.label == "fortress+hold"), 0)
        result = phase("search", lambda: choose(
            preps, candidates, board, enemy_structs, samples, self.valuefn, self.simcfg,
            self.params, should_stop, safe_index, metrics,
            expert.forward_modes if restricted else None))
        # ``choose`` has already selected the best complete row when the cooperative deadline
        # trips; commit it during the alarm reserve rather than discarding useful work.
        metrics.deadline_hit = metrics.deadline_hit or should_stop()
        chosen_index = max(0, min(result.index, len(preps) - 1))
        chosen = preps[chosen_index]
        phase("commit", lambda: apply_ops_live(game_state, chosen.ops))
        return f"{result.note} row={chosen_index} label={candidates[chosen_index].label}"

    def _emit_metrics(self, game_state, note, latency_ms):
        self._latencies_ms.append(max(0.0, latency_ms))
        del self._latencies_ms[:-512]
        p50, p95, p99, maximum = self._latency_percentiles()
        metric = self._last_metrics
        phases = ",".join(f"{name}:{value:.1f}" for name, value in sorted(metric.phase_ms.items())) or "none"
        try:
            gamelib.debug_write(
                f"[sog2] METRIC t={getattr(game_state, 'turn_number', '?')} note={note} "
                f"latency_ms={latency_ms:.1f} p50_ms={p50:.1f} p95_ms={p95:.1f} "
                f"p99_ms={p99:.1f} max_ms={maximum:.1f} "
                f"tree_expansions={metric.tree_expansions} "
                f"forward_tree_expansions={metric.forward_tree_expansions} "
                f"node_expansions={metric.node_expansions} root_rows={metric.root_rows} "
                f"matrix_cells={metric.matrix_cells}/{metric.matrix_target_cells} "
                f"cfr_sweeps={metric.cfr_sweeps} rollout_requests={metric.rollout_requests} "
                f"sim_rollouts={metric.sim_rollouts} cache_hits={metric.rollout_cache_hits} "
                f"cache_misses={metric.cache_misses} sim_ms={metric.sim_ms:.1f} "
                f"net_enabled={metric.net_enabled} "
                f"net_evals={metric.net_evals} "
                f"net_cache_hits={metric.net_cache_hits} "
                f"net_ms={metric.net_ms:.3f} "
                f"raw_candidates={metric.raw_candidates} unique_prepared={metric.unique_prepared} "
                f"samples={metric.samples} strategy_set={metric.strategy_set} "
                f"restricted={int(metric.restricted)} forward_modes={metric.forward_modes} "
                f"deadline_hit={int(metric.deadline_hit)} "
                f"phase_ms={phases}")
        except Exception:
            pass

    def _latency_percentiles(self):
        values = sorted(self._latencies_ms)
        if not values:
            return 0.0, 0.0, 0.0, 0.0

        def percentile(q):
            return values[min(len(values) - 1, max(0, int(math.ceil(q * len(values)) - 1)))]

        return percentile(0.50), percentile(0.95), percentile(0.99), values[-1]

    def _safe_fallback(self, game_state):
        try:
            game_state.attempt_spawn(self.sh_turret, [[3, 12], [24, 12]])
            game_state.attempt_spawn(self.sh_wall, [[0, 13], [27, 13], [3, 13], [24, 13]])
            game_state.attempt_upgrade([[3, 12], [24, 12]])
            game_state.attempt_spawn(self.sh_interceptor, [13, 0], 2)
        except Exception:
            pass

    def on_action_frame(self, turn_string):
        try:
            events = json.loads(turn_string).get("events", {})
            for breach in events.get("breach", []):
                if len(breach) < 5 or int(breach[4]) != 2:
                    continue
                loc = (int(breach[0][0]), int(breach[0][1]))
                if loc not in self.scored_on:
                    self.scored_on.append(loc)
            del self.scored_on[:-12]
        except Exception:
            pass

    def _arm_alarm(self):
        if not hasattr(signal, "setitimer") or not hasattr(signal, "SIGALRM"):
            return None
        try:
            old_handler, old_timer = signal.getsignal(signal.SIGALRM), signal.getitimer(signal.ITIMER_REAL)

            def fire(_signum, _frame):
                raise _TurnDeadline("SoG2 deadline reserve reached")

            signal.signal(signal.SIGALRM, fire)
            signal.setitimer(signal.ITIMER_REAL, self.alarm_after_s)
            return old_handler, old_timer
        except (ValueError, OSError):
            return None

    @staticmethod
    def _disarm_alarm(state):
        if state is None:
            return
        try:
            signal.setitimer(signal.ITIMER_REAL, 0.0)
            old_handler, old_timer = state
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


if __name__ == "__main__":
    AlgoStrategy().start()
