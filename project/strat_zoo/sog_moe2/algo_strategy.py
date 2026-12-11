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
from oracle.experts import available_expert_sets, resolve_expert_set
from oracle.moe_gate import MoEGate
from oracle.opponent_model import predict_defense, sample_opponents
from oracle.params import Params
from oracle.precompute import static_patterns
from oracle.safety import bounded_count, finite_number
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
        # The all/generalist pool preserves SoG2's de-duplicated 12-event history. The MoE gate
        # keeps its richer multiplicity signal separately for the D3 rush specialist.
        self.generalist_scored_on = []
        self._latencies_ms = []
        self._last_metrics = SearchMetrics()
        self._static = {}
        self.moe_gate = MoEGate(self.seed)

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
            self.moe_gate = MoEGate(self.seed)
            self.scored_on = []
            self.generalist_scored_on = []
            self._ready = True
            gamelib.debug_write(
                f"[sog_moe2] START backend={self.backend} budget_s={self.turn_budget_s:.2f} "
                f"alarm_s={self.alarm_after_s:.2f} experts={','.join(available_expert_sets())} "
                f"precompute=fortress_ops:{self._static['fortress_ops']},"
                f"fortress_tiles:{self._static['fortress_tiles']},"
                f"macro_skeletons:{self._static['macro_skeletons']},"
                f"crn_columns:{self._static['threat_column_skeletons']}")
        except Exception:
            self._ready = False
            gamelib.debug_write("[sog_moe2] startup error:\n" + traceback.format_exc()[:1200])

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
            gamelib.debug_write("[sog_moe2] turn error:\n" + traceback.format_exc()[:1200])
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
        # The generalist is deliberately enumerated before (and separately from) specialist rows.
        # With expert rows disabled this is byte-for-byte the unrestricted SoG2 candidate source
        # and ordering, so choosing ``all`` preserves the baseline search rather than merely a
        # union of restricted domains.
        decision = phase("gate_features", lambda: self.moe_gate.decide(board, self.scored_on, self.params))
        metrics.gate_shortlist = ",".join(decision.names)
        metrics.gate_prior = decision.prior
        metrics.restricted = False
        metrics.strategy_set = "moe2:" + metrics.gate_shortlist
        metrics.forward_modes = "bank,upgrade,retaliate"
        generalist_candidates = phase(
            "enumerate_all", lambda: enumerate_candidates(
                board, self.params, self.generalist_scored_on, shielded,
                enemy_pred=enemy_structs, cannon_threshold=cannon_gate,
                expert_context={"open_flank": decision.open_flank},
                include_expert_rows=False))
        if should_stop():
            metrics.deadline_hit = True
            self._safe_fallback(game_state)
            return "deadline-after-enumeration"

        candidate_cap = int(finite_number(self.params.search.get("n_candidates", len(generalist_candidates)),
                                           len(generalist_candidates), lower=1.0,
                                           upper=float(max(1, len(generalist_candidates)))))
        generalist_candidates = generalist_candidates[:candidate_cap]
        if not generalist_candidates:
            # The baseline enumerator always includes fortress+hold in a valid game.  Preserve a
            # fail-closed explicit fallback if a malformed live config violates that invariant.
            fortress = resolve_expert_set("fortress", restricted=True)
            generalist_candidates = phase("fortress_fallback_enumerate", lambda: enumerate_candidates(
                board, self.params, self.generalist_scored_on, shielded,
                enemy_pred=enemy_structs, cannon_threshold=cannon_gate,
                label_filter=fortress.allows, expert_context={"open_flank": decision.open_flank},
                include_expert_rows=False))
            metrics.gate_fallback = True
            metrics.strategy_set = "moe2:fortress_fallback"

        moe_cfg = getattr(self.params, "moe", {})
        candidates = list(generalist_candidates)
        generalist_count = len(generalist_candidates)
        metrics.raw_candidates = len(candidates)
        if should_stop() or not candidates:
            metrics.deadline_hit = metrics.deadline_hit or should_stop()
            self._safe_fallback(game_state)
            return "deadline-or-no-candidates"

        cap = self.params.safety.get("max_mobiles_per_player", 160)
        preps = phase("resolve", lambda: [
            resolve_my_plan(board, candidate.defense_ops, candidate.offense_ops, max_mobiles=cap)
            for candidate in candidates])
        metrics.unique_prepared = len({prep.sig for prep in preps})
        # Generalist rows remain owned by ``all`` even when their labels happen to match a
        # specialist. Specialist construction is deliberately deferred until the unrestricted
        # SoG2 matrix/CFR/forward result exists, so it cannot preempt that baseline.
        row_experts = ["all"] * generalist_count
        safe_index = next((i for i, candidate in enumerate(generalist_candidates)
                           if candidate.label == "fortress+hold"), 0)
        if should_stop():
            metrics.deadline_hit = True
            # A legal fortress row remains available during the alarm reserve; the outer wrapper
            # is still the final never-forfeit boundary if replay itself fails.
            apply_ops_live(game_state, preps[safe_index].ops)
            metrics.gate_fallback = True
            return "all-deadline-after-resolve"
        samples = phase("columns", lambda: sample_opponents(board, self.params, enemy_sp, enemy_mp))
        if should_stop() or not samples:
            metrics.deadline_hit = metrics.deadline_hit or should_stop()
            self._safe_fallback(game_state)
            return "deadline-before-search"
        domain_budgets = moe_cfg.get("domain_budgets", {})
        default_budget = domain_budgets.get("default", {}) if isinstance(domain_budgets, dict) else {}
        specialist_rollout_bonus = 0
        for name in decision.names:
            if name == "all":
                continue
            budget = domain_budgets.get(name, default_budget) if isinstance(domain_budgets, dict) else {}
            if not isinstance(budget, dict):
                budget = default_budget
            specialist_rollout_bonus += bounded_count(budget.get("rollout_bonus", 0), 128)
        specialist_rollout_bonus = bounded_count(specialist_rollout_bonus, 256)

        def specialist_rows_factory():
            # Keep a meaningful submit reserve before doing optional MoE work. Returning an empty
            # set is a valid all-only turn; it never changes the already-computed generalist row.
            reserve = finite_number(moe_cfg.get("specialist_reserve_s", 0.15), 0.15,
                                    lower=0.02, upper=max(0.02, self.turn_budget_s))
            if time.monotonic() >= deadline - reserve:
                return (), (), ()
            specialist_candidates = enumerate_candidates(
                board, self.params, self.scored_on, shielded,
                enemy_pred=enemy_structs, cannon_threshold=cannon_gate,
                label_filter=decision.allows_specialist,
                expert_context={"open_flank": decision.open_flank},
                include_legacy_rows=False)
            known_plans = {(tuple(candidate.defense_ops), tuple(candidate.offense_ops))
                           for candidate in generalist_candidates}
            unique_specialists = []
            specialist_cap = bounded_count(moe_cfg.get("max_specialist_candidates", 16), 32)
            for candidate in specialist_candidates:
                key = (tuple(candidate.defense_ops), tuple(candidate.offense_ops))
                if key in known_plans:
                    continue
                known_plans.add(key)
                unique_specialists.append(candidate)
                if len(unique_specialists) >= specialist_cap:
                    break
            if time.monotonic() >= deadline - reserve or not unique_specialists:
                return (), (), ()
            specialist_preps = [
                resolve_my_plan(board, candidate.defense_ops, candidate.offense_ops, max_mobiles=cap)
                for candidate in unique_specialists]
            if time.monotonic() >= deadline - reserve:
                return (), (), ()
            specialist_names = tuple(decision.row_expert(candidate.label)
                                     for candidate in unique_specialists)
            # Keep the caller's committed-row arrays in sync with the local copies that
            # ``choose`` extends. A specialist result index is therefore directly committable.
            preps.extend(specialist_preps)
            candidates.extend(unique_specialists)
            row_experts.extend(specialist_names)
            return tuple(specialist_preps), tuple(unique_specialists), specialist_names

        result = phase("search", lambda: choose(
            preps, candidates, board, enemy_structs, samples, self.valuefn, self.simcfg,
            self.params, should_stop, safe_index, metrics,
            None, row_experts=row_experts, generalist_count=generalist_count,
            specialist_rollout_bonus=specialist_rollout_bonus,
            g3_weight=moe_cfg.get("g3_weight", 0.05),
            cvpn_weight=moe_cfg.get("cvpn_weight", 1.0),
            specialist_margin_abs=moe_cfg.get("specialist_margin_abs", 10.0),
            specialist_margin_rel=moe_cfg.get("specialist_margin_rel", 0.03),
            prior_expert="all", domain_budgets=domain_budgets,
            specialist_forward_modes={
                name: resolve_expert_set(name, restricted=True).forward_modes
                for name in decision.names if name != "all"},
            specialist_rows_factory=specialist_rows_factory))
        # ``choose`` has already selected the best complete row when the cooperative deadline
        # trips; commit it during the alarm reserve rather than discarding useful work.
        metrics.deadline_hit = metrics.deadline_hit or should_stop()
        chosen_index = max(0, min(result.index, len(preps) - 1))
        chosen = preps[chosen_index]
        phase("commit", lambda: apply_ops_live(game_state, chosen.ops))
        scores = metrics.gate_scores or "none"
        gamelib.debug_write(
            f"[sog_moe] GATE t={board.turn} shortlist={','.join(decision.names)} "
            f"prior={decision.prior} chosen={result.expert_name} "
            f"g3={result.g3_score:.2f} cvpn={result.cvpn_score:.2f} blend={result.blended_score:.2f} "
            f"experts_scored={metrics.experts_scored} scores={scores} "
            f"all_score={metrics.gate_all_score:.2f} margin={metrics.gate_margin:.2f} "
            f"override={int(metrics.gate_override)} baseline_row={metrics.gate_baseline_row} "
            f"specialist_rollout_bonus={metrics.specialist_rollout_bonus} "
            f"specialist_depth={metrics.gate_specialist_depth} "
            f"specialist_forward={int(metrics.gate_specialist_forward)} "
            f"why={','.join(decision.reasons)} features="
            f"front:{decision.features['front_density']}/{decision.features['front_threshold']},"
            f"flank:{decision.open_flank}:{decision.features['flank_asymmetry']:.1f},"
            f"rush:{int(decision.features['rush'])},mp:{decision.features['mp']}")
        return (f"{result.note} expert={result.expert_name} row={chosen_index} "
                f"label={candidates[chosen_index].label}")

    def _emit_metrics(self, game_state, note, latency_ms):
        self._latencies_ms.append(max(0.0, latency_ms))
        del self._latencies_ms[:-512]
        p50, p95, p99, maximum = self._latency_percentiles()
        metric = self._last_metrics
        phases = ",".join(f"{name}:{value:.1f}" for name, value in sorted(metric.phase_ms.items())) or "none"
        try:
            gamelib.debug_write(
                f"[sog_moe] METRIC t={getattr(game_state, 'turn_number', '?')} note={note} "
                f"latency_ms={latency_ms:.1f} p50_ms={p50:.1f} p95_ms={p95:.1f} "
                f"p99_ms={p99:.1f} max_ms={maximum:.1f} "
                f"tree_expansions={metric.tree_expansions} "
                f"forward_tree_expansions={metric.forward_tree_expansions} "
                f"node_expansions={metric.node_expansions} root_rows={metric.root_rows} "
                f"matrix_cells={metric.matrix_cells}/{metric.matrix_target_cells} "
                f"cfr_sweeps={metric.cfr_sweeps} rollout_requests={metric.rollout_requests} "
                f"sim_rollouts={metric.sim_rollouts} cache_hits={metric.rollout_cache_hits} "
                f"cache_misses={metric.cache_misses} sim_ms={metric.sim_ms:.1f} "
                f"raw_candidates={metric.raw_candidates} unique_prepared={metric.unique_prepared} "
                f"samples={metric.samples} strategy_set={metric.strategy_set} "
                f"restricted={int(metric.restricted)} forward_modes={metric.forward_modes} "
                f"experts_scored={metric.experts_scored} gate_shortlist={metric.gate_shortlist or 'none'} "
                f"gate_prior={metric.gate_prior} gate_fallback={int(metric.gate_fallback)} "
                f"gate_all_score={metric.gate_all_score:.2f} gate_margin={metric.gate_margin:.2f} "
                f"gate_override={int(metric.gate_override)} gate_baseline_row={metric.gate_baseline_row} "
                f"specialist_rollout_bonus={metric.specialist_rollout_bonus} "
                f"gate_specialist_depth={metric.gate_specialist_depth} "
                f"gate_specialist_forward={int(metric.gate_specialist_forward)} "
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
                # Preserve multiplicity: D3 is Counter.most_common(breach) -> path trace ->
                # high-y reinforcement, so deduplicating would erase its signal.
                self.scored_on.append(loc)
                if loc not in self.generalist_scored_on:
                    self.generalist_scored_on.append(loc)
            del self.scored_on[:-24]
            del self.generalist_scored_on[:-12]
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
