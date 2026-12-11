"""Deadline-safe GT-CFR-lite matrix search with per-turn cache telemetry."""
from __future__ import annotations

import random
import sys
from pathlib import Path

_SIMDIR = Path(__file__).resolve().parent.parent / "simlib"
sys.path.insert(0, str(_SIMDIR))
from compiled_core import simulate_action_phase_rs  # noqa: E402
from state import Mobile, Player  # noqa: E402
from pathfinder import target_edge_for_spawn  # noqa: E402

from .adapter import PI, build_state, _affordable_pair, _upgrade_costs
from .precompute import TurnRolloutMemo
from .safety import bounded_count, finite_number


class SearchMetrics:
    """Aggregate (rather than per-rollout) counters emitted once at the end of a turn."""

    def __init__(self):
        self.matrix_target_cells = 0
        self.matrix_cells = 0
        self.root_rows = 0
        self.tree_expansions = 0
        self.forward_tree_expansions = 0
        self.node_expansions = 0
        self.rollout_requests = 0
        self.sim_rollouts = 0
        self.rollout_cache_hits = 0
        self.cfr_sweeps = 0
        self.sim_ms = 0.0
        self.deadline_hit = False
        self.raw_candidates = 0
        self.unique_prepared = 0
        self.samples = 0
        self.strategy_set = "all"
        self.restricted = False
        self.forward_modes = "bank,upgrade,retaliate"
        self.experts_scored = 0
        self.gate_shortlist = ""
        self.gate_prior = "fortress"
        self.gate_fallback = False
        self.gate_scores = ""
        self.phase_ms = {}

    @property
    def cache_misses(self):
        return self.sim_rollouts


class SearchResult:
    """Chosen row plus bounded planning diagnostics for debug logging."""

    def __init__(self, index=0, metrics=None, complete=False, note="fallback",
                 expert_name="fortress", expert_scores=None, g3_score=0.0,
                 cvpn_score=0.0, blended_score=0.0):
        self.index = index
        self.metrics = metrics or SearchMetrics()
        self.complete = complete
        self.note = note
        self.expert_name = expert_name
        self.expert_scores = dict(expert_scores or {})
        self.g3_score = float(g3_score)
        self.cvpn_score = float(cvpn_score)
        self.blended_score = float(blended_score)

    @property
    def rollouts(self):
        return self.metrics.sim_rollouts


class PolicyOracle:
    """Small deterministic prior used only to break short-horizon game-policy ties."""

    def __init__(self, board, samples):
        self.board, self.samples = board, samples
        self.enemy_pressure = sum(len(s.mobiles) for s in samples if getattr(s, "adversarial", False))

    def row_prior(self, label):
        label = label.lower()
        prior = 1.0
        if "fortress" in label or "reactive" in label:
            prior += min(1.0, self.enemy_pressure / 24.0)
        if "hold" in label and self.board.my_mp > self.board.cfg.mp_income(self.board.turn):
            prior += 0.25
        if "intercept" in label and self.enemy_pressure:
            prior += 0.30
        return prior


def _regret_match(regrets):
    positive = [max(0.0, value) for value in regrets]
    total = sum(positive)
    return [value / total for value in positive] if total > 1e-12 else [1.0 / len(regrets)] * len(regrets)


def _cfr_lite(matrix, sweeps, clip, should_stop):
    """Anytime regret matching: a valid average policy is available after every sweep."""
    n_rows, n_cols = len(matrix), len(matrix[0])
    row_regret, col_regret = [0.0] * n_rows, [0.0] * n_cols
    row_avg, col_avg = [0.0] * n_rows, [0.0] * n_cols
    completed = 0
    for _ in range(max(1, sweeps)):
        if should_stop():
            break
        p, q = _regret_match(row_regret), _regret_match(col_regret)
        row_u = [sum(matrix[i][j] * q[j] for j in range(n_cols)) for i in range(n_rows)]
        col_payoff = [sum(p[i] * matrix[i][j] for i in range(n_rows)) for j in range(n_cols)]
        value = sum(p[i] * row_u[i] for i in range(n_rows))
        for i in range(n_rows):
            row_regret[i] = max(-clip, min(clip, row_regret[i] + row_u[i] - value))
            row_avg[i] += p[i]
        for j in range(n_cols):
            col_regret[j] = max(-clip, min(clip, col_regret[j] + value - col_payoff[j]))
            col_avg[j] += q[j]
        completed += 1
    total = sum(row_avg)
    if total:
        return [value / total for value in row_avg], completed
    # Deadline before sweep zero: row minima are a deterministic best-so-far policy.
    floors = [min(row) for row in matrix]
    best = max(range(n_rows), key=lambda i: (floors[i], -i))
    return [1.0 if i == best else 0.0 for i in range(n_rows)], completed


def _next_turn(post, cfg, mode, retaliation, max_mobiles):
    """Create a config-priced forward child without mutating the cached root post-state."""
    nxt = post.clone()
    nxt.turn += 1
    nxt.p1 = Player(post.p1.hp, post.p1.sp + cfg.sp_per_round,
                    cfg.project_mp(post.p1.mp, post.turn, 1))
    nxt.p2 = Player(post.p2.hp, post.p2.sp + cfg.sp_per_round,
                    cfg.project_mp(post.p2.mp, post.turn, 1))
    # ``shielded_already`` is action-phase scratch in the Python reference simulator.  A forward
    # child represents the next action phase, so supports must be eligible to shield again.
    for structure in nxt.structures:
        if hasattr(structure, "shielded_already"):
            structure.shielded_already.clear()
    max_mobiles = max(1, bounded_count(max_mobiles, 4096))
    if mode == "upgrade":
        for structure in nxt.structures:
            if structure.player != 1 or structure.upgraded or structure.turn_start_removal is not None:
                continue
            base, upgraded = cfg.stat(structure.type_idx, False), cfg.stat(structure.type_idx, True)
            if not base.upgrade:
                continue
            cost_sp, cost_mp = _upgrade_costs(base)
            if _affordable_pair(nxt.p1.sp, nxt.p1.mp, cost_sp, cost_mp, 1) > 0:
                nxt.p1.sp -= cost_sp
                nxt.p1.mp -= cost_mp
                structure.upgraded = True
                structure.hp += upgraded.health - base.health
                break
    elif mode == "retaliate":
        stats = cfg.stat(PI, False)
        cost_sp = finite_number(stats.cost_sp, 0.0, lower=0.0)
        cost_mp = finite_number(stats.cost_mp, 0.0, lower=0.0)
        occupied = {structure.xy for structure in nxt.structures}
        spawn = (13, 0) if (13, 0) not in occupied else (14, 0)
        count = min(4, _affordable_pair(nxt.p1.sp, nxt.p1.mp, cost_sp, cost_mp,
                                        max_mobiles - len(nxt.mobiles)))
        next_uid = 100000 + max([mobile.iuid for mobile in nxt.mobiles] +
                                [structure.iuid for structure in nxt.structures] + [0])
        for _ in range(max(0, count)):
            nxt.mobiles.append(Mobile(
                xy=spawn, type_idx=PI, hp=cfg.full_hp(PI, False), shield=0.0,
                uid=str(next_uid), player=1, spawn_xy=spawn,
                target_edge=target_edge_for_spawn(*spawn)))
            next_uid += 1
            nxt.p1.sp -= cost_sp
            nxt.p1.mp -= cost_mp
    next_uid = 200000 + max([mobile.iuid for mobile in nxt.mobiles] +
                            [structure.iuid for structure in nxt.structures] + [0])
    for spec in retaliation.mobiles:
        if len(nxt.mobiles) >= max_mobiles:
            break
        stats = cfg.stat(spec.t, False)
        cost_sp = finite_number(stats.cost_sp, 0.0, lower=0.0)
        cost_mp = finite_number(stats.cost_mp, 0.0, lower=0.0)
        if _affordable_pair(nxt.p2.sp, nxt.p2.mp, cost_sp, cost_mp, 1) <= 0:
            break
        nxt.mobiles.append(Mobile(
            xy=(spec.x, spec.y), type_idx=spec.t, hp=cfg.full_hp(spec.t, False),
            shield=spec.shield, uid=str(next_uid), player=2, spawn_xy=(spec.x, spec.y),
            target_edge=target_edge_for_spawn(spec.x, spec.y)))
        next_uid += 1
        nxt.p2.sp -= cost_sp
        nxt.p2.mp -= cost_mp
    nxt._trusted_core_input = True
    return nxt


def _project_one_turn(post, cfg, valuefn, retaliation, should_stop, max_frames, max_mobiles,
                      memo, metrics, modes):
    """Expand the three policy children, abandoning the row cleanly when time expires."""
    leaves = []
    for mode in modes:
        if should_stop():
            metrics.deadline_hit = True
            return None
        nxt = _next_turn(post, cfg, mode, retaliation, max_mobiles)
        post_child, summary, _ = memo.evaluate(nxt, cfg, max_frames, metrics, simulate_action_phase_rs)
        leaves.append(valuefn.score(post_child, summary, 0))
    return max(leaves) if leaves else None


def choose(preps, candidates, board, enemy_structs, samples, valuefn, cfg, params,
           should_stop, safe_index=0, metrics=None, forward_modes=None, row_experts=None,
           g3_weight=1.0, cvpn_weight=0.02, prior_expert="fortress"):
    """Evaluate a shared-column matrix and return the best row evaluated before the deadline."""
    metrics = metrics or SearchMetrics()
    metrics.samples = len(samples)
    metrics.matrix_target_cells = len(preps) * len(samples)
    if not preps or not samples:
        return SearchResult(safe_index, metrics, False, "empty-matrix")

    max_rollouts = bounded_count(params.search.get("max_rollouts", 220), 4096)
    max_frames = bounded_count(params.search.get("max_frames", 200), 400) or 200
    forward_modes = tuple(forward_modes or ("bank", "upgrade", "retaliate"))
    random.Random(int(params.search.get("seed", 1337)) + int(board.turn))
    matrix, g3_matrix, posts = [], [], {}
    memo = TurnRolloutMemo()

    for i, prep in enumerate(preps):
        row, g3_row = [], []
        for j, sample in enumerate(samples):
            if should_stop() or metrics.sim_rollouts >= max_rollouts:
                metrics.deadline_hit = metrics.deadline_hit or should_stop()
                break
            state = build_state(board.turn, prep, board.my_hp, board.opp_hp,
                                enemy_structs, sample.mobiles, sample.sp_left, sample.mp_left)
            post, summary, _ = memo.evaluate(state, cfg, max_frames, metrics, simulate_action_phase_rs)
            row.append(valuefn.score(post, summary, prep.n_mobiles))
            # G3 (Terminus/Team-6): each own mobile that reaches enemy base is worth 3.5,
            # plus exact enemy-core damage from the action-phase simulator.
            g3_row.append(3.5 * float(summary.get("p1_breaches", 0)) +
                          float(summary.get("p2_hp_delta", 0.0)))
            posts[(i, j)] = post
            metrics.matrix_cells += 1
        if len(row) != len(samples):
            break
        matrix.append(row)
        g3_matrix.append(g3_row)
        metrics.root_rows += 1
        metrics.tree_expansions += 1

    if not matrix:
        return SearchResult(safe_index, metrics, False, "deadline-before-complete-row")

    usable = len(matrix)
    oracle = PolicyOracle(board, samples)
    sweeps = bounded_count(params.search.get("cfr_sweeps", 24), 512)
    clip = finite_number(params.search.get("cfr_regret_clip", 1e6), 1e6, lower=1.0)
    policy, metrics.cfr_sweeps = _cfr_lite(matrix, sweeps, clip, should_stop)
    if should_stop():
        metrics.deadline_hit = True
    prior_weight = finite_number(params.search.get("policy_weight", 0.12), 0.12, lower=0.0, upper=1.0)
    ranked = sorted(range(usable), key=lambda i: (
        -(policy[i] + prior_weight * oracle.row_prior(candidates[i].label)), candidates[i].label, i))
    best = ranked[0]

    # MoE G3 gate.  One shared CRN matrix gives every specialist exactly the same opponent
    # columns, shared memo, deadline, and physical-rollout budget.  We aggregate each restricted
    # domain's best completed row, blending raw G3 with a deliberately normalized CVPN value so
    # the historical HP*100 scale cannot drown out a real breach.
    expert_scores = {}
    if row_experts:
        g3_weight = finite_number(g3_weight, 1.0, lower=0.0)
        cvpn_weight = finite_number(cvpn_weight, 0.02, lower=0.0)
        for i in range(usable):
            name = row_experts[i] if i < len(row_experts) else "fortress"
            cvpn = sum(matrix[i]) / max(1, len(matrix[i]))
            g3 = sum(g3_matrix[i]) / max(1, len(g3_matrix[i]))
            blend = g3_weight * g3 + cvpn_weight * cvpn
            previous = expert_scores.get(name)
            entry = {"index": i, "plan_index": i, "g3": g3, "cvpn": cvpn, "blend": blend}
            if previous is None or blend > previous["blend"] + 1e-9 or (
                    abs(blend - previous["blend"]) <= 1e-9 and i < previous["index"]):
                expert_scores[name] = entry
        # G3 selects the expert; inside its domain, keep SoG2's CFR/value policy to select the
        # committed row. This is the intended hierarchical portfolio split, and avoids turning a
        # one-frame breach bonus into a replacement for the bounded game-tree policy itself.
        for name, entry in expert_scores.items():
            domain_rows = [i for i in range(usable)
                           if (row_experts[i] if i < len(row_experts) else "fortress") == name]
            entry["plan_index"] = max(domain_rows, key=lambda i: (
                policy[i] + prior_weight * oracle.row_prior(candidates[i].label), -i))
        if expert_scores:
            ordered = sorted(expert_scores.items(), key=lambda kv: (
                -kv[1]["blend"], 0 if kv[0] == prior_expert else 1, kv[0], kv[1]["index"]))
            chosen_name, chosen_score = ordered[0]
            best = chosen_score["plan_index"]
            # Front-load the selected G3 row for the bounded optional forward pass, preserving
            # SoG2's useful one-turn lookahead under the expert's restricted forward modes.
            ranked = [best] + [i for i in ranked if i != best]
            metrics.experts_scored = len(expert_scores)
            metrics.gate_scores = ";".join(
                f"{name}:g3={entry['g3']:.2f},cvpn={entry['cvpn']:.2f},b={entry['blend']:.2f}"
                for name, entry in sorted(expert_scores.items()))

    max_depth = bounded_count(params.search.get("max_depth", 2), 8)
    expansion_budget = bounded_count(params.search.get("expansion_budget", 3), len(ranked))
    top_k = min(len(ranked), expansion_budget,
                bounded_count(params.search.get("forward_top_k", 3), len(ranked)))
    forward_weight = finite_number(params.search.get("forward_weight", 0.16), 0.16, lower=0.0, upper=1.0)
    best_total, did_forward = None, False
    for i in ranked[:top_k] if max_depth >= 2 else ():
        if should_stop() or metrics.sim_rollouts + len(forward_modes) > max_rollouts:
            metrics.deadline_hit = metrics.deadline_hit or should_stop()
            break
        worst_j = min(range(len(samples)), key=lambda j: matrix[i][j])
        projected = _project_one_turn(
            posts[(i, worst_j)], cfg, valuefn, samples[worst_j], should_stop, max_frames,
            params.safety.get("max_mobiles_per_player", 160), memo, metrics, forward_modes)
        if projected is None:
            break
        metrics.forward_tree_expansions += 1
        metrics.tree_expansions += 1
        total = matrix[i][worst_j] + forward_weight * projected + prior_weight * oracle.row_prior(candidates[i].label)
        if not row_experts and (best_total is None or total > best_total):
            best, best_total = i, total
        did_forward = True

    raw_search = params.raw.get("search", {}) if isinstance(getattr(params, "raw", None), dict) else {}
    final_policy = raw_search.get("sample_vs_argmax", raw_search.get(
        "final_policy", params.search.get("sample_vs_argmax", "argmax")))
    if final_policy in ("seeded_mixed", "sample", "mixed") and not should_stop():
        draw = random.Random(int(params.search.get("seed", 1337)) + int(board.turn)).random()
        acc = 0.0
        for i, probability in enumerate(policy):
            acc += probability
            if draw <= acc:
                best = i
                break
    complete = usable == len(preps) and not metrics.deadline_hit
    note = "cfr+forward" if did_forward else "cfr"
    result_name, result_score = "fortress", {"g3": 0.0, "cvpn": 0.0, "blend": 0.0}
    if row_experts and expert_scores:
        result_name = row_experts[best] if best < len(row_experts) else "fortress"
        result_score = expert_scores.get(result_name, result_score)
        note = "g3-moe+" + note
    if not complete:
        note += "-anytime"
    return SearchResult(best, metrics, complete, note, result_name, expert_scores,
                        result_score["g3"], result_score["cvpn"], result_score["blend"])
