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
        self.gate_all_score = 0.0
        self.gate_margin = 0.0
        self.gate_override = False
        self.gate_baseline_row = -1
        self.specialist_rollout_bonus = 0
        self.gate_specialist_depth = 0
        self.gate_specialist_forward = False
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
           generalist_count=None, specialist_rollout_bonus=0, g3_weight=0.05,
           cvpn_weight=1.0, specialist_margin_abs=10.0, specialist_margin_rel=0.03,
           prior_expert="all", domain_budgets=None, specialist_forward_modes=None,
           specialist_rows_factory=None):
    """Run an exact SoG2 generalist search, then margin-gate bounded specialists.

    The baseline matrix and its CFR/forward choice finish before any specialist work begins.  This
    makes ``all`` an actual unrestricted SoG2 plan, rather than a catch-all label on a changed
    candidate pool. Specialist rows reuse the same rollout memo and CRN columns, but cannot spend
    the baseline rollout budget or perturb its selection.
    """
    # Copies make optional post-baseline specialist construction local to this search call.
    preps, candidates = list(preps), list(candidates)
    row_experts = list(row_experts or ())
    metrics = metrics or SearchMetrics()
    metrics.samples = len(samples)
    metrics.matrix_target_cells = len(preps) * len(samples)
    if not preps or not samples:
        return SearchResult(safe_index, metrics, False, "empty-matrix")

    max_rollouts = bounded_count(params.search.get("max_rollouts", 220), 4096)
    max_frames = bounded_count(params.search.get("max_frames", 200), 400) or 200
    forward_modes = tuple(forward_modes or ("bank", "upgrade", "retaliate"))
    baseline_count = len(preps) if not row_experts else max(
        1, min(len(preps), bounded_count(generalist_count if generalist_count is not None else len(preps),
                                         len(preps))))
    extra_rollouts = bounded_count(specialist_rollout_bonus, 512) if row_experts else 0
    specialist_limit = max_rollouts + extra_rollouts
    metrics.specialist_rollout_bonus = extra_rollouts
    random.Random(int(params.search.get("seed", 1337)) + int(board.turn))
    matrix, g3_matrix, posts = [], [], {}
    memo = TurnRolloutMemo()

    def evaluate_root(source_index, rollout_limit):
        """Append one complete root row, or return False without exposing a partial row."""
        local_index = len(matrix)
        prep = preps[source_index]
        row, g3_row = [], []
        for j, sample in enumerate(samples):
            if should_stop() or metrics.sim_rollouts >= rollout_limit:
                metrics.deadline_hit = metrics.deadline_hit or should_stop()
                break
            state = build_state(board.turn, prep, board.my_hp, board.opp_hp,
                                enemy_structs, sample.mobiles, sample.sp_left, sample.mp_left)
            post, summary, _ = memo.evaluate(state, cfg, max_frames, metrics, simulate_action_phase_rs)
            row.append(valuefn.score(post, summary, prep.n_mobiles))
            g3_row.append(3.5 * float(summary.get("p1_breaches", 0)) +
                          float(summary.get("p2_hp_delta", 0.0)))
            posts[(local_index, j)] = post
            metrics.matrix_cells += 1
        if len(row) != len(samples):
            return False
        matrix.append(row)
        g3_matrix.append(g3_row)
        metrics.root_rows += 1
        metrics.tree_expansions += 1
        return True

    # This loop intentionally has the exact SoG2 ordering and rollout cap. Do not fold the
    # specialists into it: doing so makes an ``all`` choice subtly different from SoG2.
    for source_index in range(baseline_count):
        if not evaluate_root(source_index, max_rollouts):
            break
    baseline_rows = len(matrix)
    if not matrix:
        return SearchResult(safe_index, metrics, False, "deadline-before-complete-row")

    oracle = PolicyOracle(board, samples)
    sweeps = bounded_count(params.search.get("cfr_sweeps", 24), 512)
    clip = finite_number(params.search.get("cfr_regret_clip", 1e6), 1e6, lower=1.0)
    policy, metrics.cfr_sweeps = _cfr_lite(matrix, sweeps, clip, should_stop)
    if should_stop():
        metrics.deadline_hit = True
    prior_weight = finite_number(params.search.get("policy_weight", 0.12), 0.12, lower=0.0, upper=1.0)
    ranked = sorted(range(baseline_rows), key=lambda i: (
        -(policy[i] + prior_weight * oracle.row_prior(candidates[i].label)), candidates[i].label, i))
    all_best = ranked[0]

    # Preserve SoG2's normal forward pass before specialists consume their separate allowance.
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
        if best_total is None or total > best_total:
            all_best, best_total = i, total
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
                all_best = i
                break

    baseline_complete = baseline_rows == baseline_count and not metrics.deadline_hit
    baseline_note = "cfr+forward" if did_forward else "cfr"
    if not row_experts:
        if not baseline_complete:
            baseline_note += "-anytime"
        return SearchResult(all_best, metrics, baseline_complete, baseline_note)

    g3_weight = finite_number(g3_weight, 0.05, lower=0.0)
    cvpn_weight = finite_number(cvpn_weight, 1.0, lower=0.0)

    def score_row(local_index, source_index):
        cvpn = sum(matrix[local_index]) / max(1, len(matrix[local_index]))
        g3 = sum(g3_matrix[local_index]) / max(1, len(g3_matrix[local_index]))
        return {"index": source_index, "plan_index": source_index, "g3": g3, "cvpn": cvpn,
                "blend": cvpn_weight * cvpn + g3_weight * g3}

    # ``all`` is scored as the *chosen full search plan*, not as the highest one-frame G3 row.
    expert_scores = {"all": score_row(all_best, all_best)}
    metrics.gate_baseline_row = all_best

    # Defer all optional specialist enumeration/resolution until the full SoG2 row exists. A
    # recoverable specialist construction failure is an all-only turn, never a reason to discard
    # that result. Alarm exceptions must still reach the outer hard-reserve handler.
    if specialist_rows_factory is not None and not should_stop():
        try:
            specialist_preps, specialist_candidates, specialist_names = specialist_rows_factory()
        except Exception as exc:
            if getattr(exc, "_terminal_deadline", False):
                raise
            specialist_preps, specialist_candidates, specialist_names = (), (), ()
        if len(specialist_preps) == len(specialist_candidates) == len(specialist_names) and \
                specialist_preps and not should_stop():
            preps.extend(specialist_preps)
            candidates.extend(specialist_candidates)
            row_experts.extend(specialist_names)
            metrics.matrix_target_cells = len(preps) * len(samples)
            metrics.raw_candidates = len(candidates)
            metrics.unique_prepared = len({getattr(prep, "sig", id(prep)) for prep in preps})

    # Appended specialist roots share memo/columns but each domain can draw only on its own
    # configured allowance. One domain therefore cannot spend another domain's rollout budget.
    budgets = domain_budgets if isinstance(domain_budgets, dict) else {}
    default_budget = budgets.get("default", {}) if isinstance(budgets.get("default", {}), dict) else {}

    def domain_budget(name):
        budget = budgets.get(name, default_budget)
        return budget if isinstance(budget, dict) else default_budget

    domain_caps, domain_used = {}, {}
    specialist_locals = []
    if not should_stop():
        for source_index in range(baseline_count, len(preps)):
            name = row_experts[source_index] if source_index < len(row_experts) else "all"
            if name == "all":
                continue
            cap = domain_caps.setdefault(name, bounded_count(
                domain_budget(name).get("rollout_bonus", 0), 128))
            if cap <= 0 or domain_used.get(name, 0) + len(samples) > cap:
                continue
            before = metrics.sim_rollouts
            if not evaluate_root(source_index, specialist_limit):
                break
            domain_used[name] = domain_used.get(name, 0) + metrics.sim_rollouts - before
            specialist_locals.append((len(matrix) - 1, source_index))

    for local_index, source_index in specialist_locals:
        name = row_experts[source_index] if source_index < len(row_experts) else "all"
        if name == "all":
            continue
        entry = score_row(local_index, source_index)
        previous = expert_scores.get(name)
        if previous is None or entry["blend"] > previous["blend"] + 1e-9 or (
                abs(entry["blend"] - previous["blend"]) <= 1e-9 and entry["index"] < previous["index"]):
            expert_scores[name] = entry

    all_score = expert_scores["all"]
    margin_abs = finite_number(specialist_margin_abs, 10.0, lower=0.0)
    margin_rel = finite_number(specialist_margin_rel, 0.03, lower=0.0, upper=1.0)
    margin = max(margin_abs, margin_rel * max(1.0, abs(all_score["blend"])))
    chosen_name, chosen_score = "all", all_score
    for name, entry in sorted(expert_scores.items()):
        if name == "all" or entry["blend"] <= all_score["blend"] + margin + 1e-9:
            continue
        if entry["blend"] > chosen_score["blend"] + 1e-9 or (
                abs(entry["blend"] - chosen_score["blend"]) <= 1e-9 and name < chosen_name):
            chosen_name, chosen_score = name, entry

    # A restricted winner receives an additional, domain-configured forward ply only after it
    # first clears the value margin. The extra rollout budget was reserved above; if it cannot
    # complete, conservatively retain the fully evaluated generalist rather than gambling away
    # the non-regression path.
    if chosen_name != "all":
        chosen_budget = domain_budget(chosen_name)
        specialist_depth = bounded_count(chosen_budget.get("max_depth", 2), 8)
        metrics.gate_specialist_depth = specialist_depth
        modes_by_name = specialist_forward_modes if isinstance(specialist_forward_modes, dict) else {}
        specialist_modes = tuple(modes_by_name.get(chosen_name, ("bank", "upgrade")))
        local_index = next((local for local, source in specialist_locals
                            if source == chosen_score["plan_index"]), None)
        if specialist_depth >= 3 and local_index is not None and specialist_modes and \
                domain_caps.get(chosen_name, 0) - domain_used.get(chosen_name, 0) >= len(specialist_modes) and \
                metrics.sim_rollouts + len(specialist_modes) <= specialist_limit and not should_stop():
            worst_j = min(range(len(samples)), key=lambda j: matrix[local_index][j])
            projected = _project_one_turn(
                posts[(local_index, worst_j)], cfg, valuefn, samples[worst_j], should_stop, max_frames,
                params.safety.get("max_mobiles_per_player", 160), memo, metrics, specialist_modes)
            if projected is not None:
                domain_used[chosen_name] = domain_used.get(chosen_name, 0) + len(specialist_modes)
                deepened = dict(chosen_score)
                deepened["blend"] = (cvpn_weight * (deepened["cvpn"] + forward_weight * projected) +
                                     g3_weight * deepened["g3"])
                if deepened["blend"] > all_score["blend"] + margin + 1e-9:
                    chosen_score = deepened
                    expert_scores[chosen_name] = deepened
                    metrics.gate_specialist_forward = True
                else:
                    chosen_name, chosen_score = "all", all_score
            else:
                chosen_name, chosen_score = "all", all_score
        elif specialist_depth >= 3:
            chosen_name, chosen_score = "all", all_score

    metrics.experts_scored = len(expert_scores)
    metrics.gate_all_score = all_score["blend"]
    metrics.gate_margin = margin
    metrics.gate_override = chosen_name != "all"
    metrics.gate_scores = ";".join(
        f"{name}:g3={entry['g3']:.2f},cvpn={entry['cvpn']:.2f},b={entry['blend']:.2f}"
        for name, entry in sorted(expert_scores.items()))
    note = ("moe2-override+" if metrics.gate_override else "moe2-all+") + baseline_note
    if not baseline_complete:
        note += "-anytime"
    return SearchResult(chosen_score["plan_index"], metrics, baseline_complete, note,
                        chosen_name, expert_scores, chosen_score["g3"], chosen_score["cvpn"],
                        chosen_score["blend"])
