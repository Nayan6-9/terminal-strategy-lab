"""Deadline-aware Student-of-Games-style one-ply game-matrix planner.

Rows are our resolved macro actions and columns are deterministic opponent threat actions.
Every cell is an exact compiled action-phase rollout.  The compact GT-CFR loop treats the
matrix as zero-sum, applies regret matching to both players, and returns the average row policy.
The highest-policy rows receive one bounded, passive next-turn action-phase projection; this is
deliberately small enough to remain a useful anytime planner under the 15 second soft limit.
"""
from __future__ import annotations

import math
import random
import sys
from pathlib import Path

_SIMDIR = Path(__file__).resolve().parent.parent / "simlib"
sys.path.insert(0, str(_SIMDIR))
from compiled_core import simulate_action_phase_rs  # noqa: E402
from state import Mobile, Player  # noqa: E402
from pathfinder import target_edge_for_spawn  # noqa: E402

from .adapter import PI, build_state, _affordable_pair, _upgrade_costs
from .safety import bounded_count, finite_number


class SearchResult:
    """Chosen row plus bounded-planning diagnostics for debug logging."""

    def __init__(self, index=0, rollouts=0, complete=False, note="fallback"):
        self.index, self.rollouts, self.complete, self.note = index, rollouts, complete, note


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
    positive = [max(0.0, r) for r in regrets]
    total = sum(positive)
    return [p / total for p in positive] if total > 1e-12 else [1.0 / len(regrets)] * len(regrets)


def _cfr_lite(matrix, sweeps, clip):
    """Run deterministic regret-matching sweeps on a complete zero-sum payoff matrix."""
    n_rows, n_cols = len(matrix), len(matrix[0])
    row_regret, col_regret = [0.0] * n_rows, [0.0] * n_cols
    row_avg, col_avg = [0.0] * n_rows, [0.0] * n_cols
    for _ in range(max(1, sweeps)):
        p, q = _regret_match(row_regret), _regret_match(col_regret)
        row_u = [sum(matrix[i][j] * q[j] for j in range(n_cols)) for i in range(n_rows)]
        col_payoff = [sum(p[i] * matrix[i][j] for i in range(n_rows)) for j in range(n_cols)]
        value = sum(p[i] * row_u[i] for i in range(n_rows))
        for i in range(n_rows):
            row_regret[i] = max(-clip, min(clip, row_regret[i] + row_u[i] - value))
            row_avg[i] += p[i]
        for j in range(n_cols):
            # The column player maximizes -payoff.
            col_regret[j] = max(-clip, min(clip, col_regret[j] + value - col_payoff[j]))
            col_avg[j] += q[j]
    total = sum(row_avg)
    return [x / total for x in row_avg] if total else [1.0 / n_rows] * n_rows


def _next_turn(post, cfg, mode, retaliation, max_mobiles):
    """Create one policy child: bank, config-priced upgrade, or scout retaliation.

    The opponent response is regenerated from the worst root threat column.  This keeps the
    second action phase a real simultaneous counterfactual rather than a passive replay.
    """
    nxt = post.clone()
    nxt.turn += 1
    nxt.p1 = Player(post.p1.hp, post.p1.sp + cfg.sp_per_round,
                    cfg.project_mp(post.p1.mp, post.turn, 1))
    nxt.p2 = Player(post.p2.hp, post.p2.sp + cfg.sp_per_round,
                    cfg.project_mp(post.p2.mp, post.turn, 1))
    max_mobiles = max(1, bounded_count(max_mobiles, 4096))
    if mode == "upgrade":
        # An upgrade is a real one only if its live-config cost is affordable.  Health follows
        # the same delta rule used by adapter.resolve_my_plan.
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
        # The scout identity and pricing are config-backed; only the legal bottom spawn geometry
        # is fixed.  Four is a bounded tree-width choice, not a game-stat assumption.
        stats = cfg.stat(PI, False)
        cost_sp = finite_number(stats.cost_sp, 0.0, lower=0.0)
        cost_mp = finite_number(stats.cost_mp, 0.0, lower=0.0)
        occupied = {s.xy for s in nxt.structures}
        spawn = (13, 0) if (13, 0) not in occupied else (14, 0)
        count = min(4, _affordable_pair(nxt.p1.sp, nxt.p1.mp, cost_sp, cost_mp,
                                        max_mobiles - len(nxt.mobiles)))
        next_uid = 100000 + max([m.iuid for m in nxt.mobiles] + [s.iuid for s in nxt.structures] + [0])
        for _ in range(max(0, count)):
            nxt.mobiles.append(Mobile(xy=spawn, type_idx=PI, hp=cfg.full_hp(PI, False), shield=0.0,
                                      uid=str(next_uid), player=1, spawn_xy=spawn,
                                      target_edge=target_edge_for_spawn(*spawn)))
            next_uid += 1
            nxt.p1.sp -= cost_sp
            nxt.p1.mp -= cost_mp
    # Regenerate a bounded counter-wave from the selected adversarial root column using exactly
    # its unit identities/spawn geometry and current config prices.
    next_uid = 200000 + max([m.iuid for m in nxt.mobiles] + [s.iuid for s in nxt.structures] + [0])
    for spec in retaliation.mobiles:
        if len(nxt.mobiles) >= max_mobiles:
            break
        stats = cfg.stat(spec.t, False)
        cost_sp = finite_number(stats.cost_sp, 0.0, lower=0.0)
        cost_mp = finite_number(stats.cost_mp, 0.0, lower=0.0)
        if _affordable_pair(nxt.p2.sp, nxt.p2.mp, cost_sp, cost_mp, 1) <= 0:
            break
        nxt.mobiles.append(Mobile(xy=(spec.x, spec.y), type_idx=spec.t, hp=cfg.full_hp(spec.t, False),
                                  shield=spec.shield, uid=str(next_uid), player=2,
                                  spawn_xy=(spec.x, spec.y),
                                  target_edge=target_edge_for_spawn(spec.x, spec.y)))
        next_uid += 1
        nxt.p2.sp -= cost_sp
        nxt.p2.mp -= cost_mp
    nxt._trusted_core_input = True

    return nxt


def _project_one_turn(post, cfg, valuefn, retaliation, should_stop, max_frames, max_mobiles):
    """Expand bank/upgrade/retaliation children and return the policy-oracle leaf value/calls."""
    leaves = []
    for mode in ("bank", "upgrade", "retaliate"):
        if should_stop():
            return None, len(leaves)
        nxt = _next_turn(post, cfg, mode, retaliation, max_mobiles)
        nxt._trusted_core_input = True
        after, summary, _ = simulate_action_phase_rs(nxt, cfg, max_frames=max_frames, safe=True)
        leaves.append(valuefn.score(after, summary, 0))
    # The child policy oracle supplies a deterministic max over our legal macro choices after
    # the fixed enemy retaliation.  Root CFR remains the simultaneous equilibrium mechanism.
    return max(leaves) if leaves else None, len(leaves)


def choose(preps, candidates, board, enemy_structs, samples, valuefn, cfg, params,
           should_stop, safe_index=0):
    """Evaluate the simultaneous macro matrix and choose a deterministic legal prepared plan."""
    if not preps or not samples:
        return SearchResult(safe_index, note="empty matrix")
    max_rollouts = bounded_count(params.search.get("max_rollouts", 220), 4096)
    max_frames = bounded_count(params.search.get("max_frames", 200), 400) or 200
    # Instantiate the seed even though the current CRN column generator is deterministic; this
    # fixes future tie/random extensions and documents the reproducibility contract.
    random.Random(int(params.search.get("seed", 1337)) + int(board.turn))
    matrix, posts, rollouts = [], {}, 0
    for i, prep in enumerate(preps):
        row = []
        for j, sample in enumerate(samples):
            if should_stop() or rollouts >= max_rollouts:
                break
            state = build_state(board.turn, prep, board.my_hp, board.opp_hp,
                                enemy_structs, sample.mobiles, sample.sp_left, sample.mp_left)
            post, summary, _ = simulate_action_phase_rs(state, cfg, max_frames=max_frames, safe=True)
            row.append(valuefn.score(post, summary, prep.n_mobiles))
            posts[(i, j)] = post
            rollouts += 1
        if len(row) == len(samples):
            matrix.append(row)
        else:
            break
    if not matrix:
        return SearchResult(safe_index, rollouts, False, "deadline before complete row")
    # Only fully evaluated rows enter CFR; this avoids treating unvisited cells as evidence.
    usable = len(matrix)
    oracle = PolicyOracle(board, samples)
    sweeps = bounded_count(params.search.get("cfr_sweeps", 24), 512)
    clip = finite_number(params.search.get("cfr_regret_clip", 1e6), 1e6, lower=1.0)
    policy = _cfr_lite(matrix, sweeps, clip)
    prior_weight = finite_number(params.search.get("policy_weight", 0.12), 0.12, lower=0.0, upper=1.0)
    ranked = sorted(range(usable), key=lambda i: (-(policy[i] + prior_weight * oracle.row_prior(candidates[i].label)),
                                                    candidates[i].label, i))
    best = ranked[0]

    # Forward expansion evaluates a few equilibrium-supported rows against their lowest payoff
    # column.  Its second action phase carries forward exact state/resources, then applies only
    # config-derived income; no fabricated opponent units or hardcoded statistics enter it.
    max_depth = bounded_count(params.search.get("max_depth", 2), 8)
    expansion_budget = bounded_count(params.search.get("expansion_budget", 3), len(ranked))
    top_k = min(len(ranked), expansion_budget,
                bounded_count(params.search.get("forward_top_k", 3), len(ranked)))
    forward_weight = finite_number(params.search.get("forward_weight", 0.16), 0.16, lower=0.0, upper=1.0)
    best_total, did_forward = None, False
    for i in ranked[:top_k] if max_depth >= 2 else []:
        # Exactly three child modes are expanded per supported row.
        if should_stop() or rollouts + 3 > max_rollouts:
            break
        worst_j = min(range(len(samples)), key=lambda j: matrix[i][j])
        projected, child_rollouts = _project_one_turn(
            posts[(i, worst_j)], cfg, valuefn, samples[worst_j], should_stop, max_frames,
            params.safety.get("max_mobiles_per_player", 160))
        if projected is None:
            break
        rollouts += child_rollouts
        total = matrix[i][worst_j] + forward_weight * projected + prior_weight * oracle.row_prior(candidates[i].label)
        if best_total is None or total > best_total:
            best, best_total = i, total
        did_forward = True
    # Default is an argmax commitment.  Experiments can request reproducible mixed-policy play;
    # its sampling stream is isolated by configured seed and turn, hence CRN runs remain repeatable.
    raw_search = params.raw.get("search", {}) if isinstance(getattr(params, "raw", None), dict) else {}
    final_policy = raw_search.get("sample_vs_argmax", raw_search.get(
        "final_policy", params.search.get("sample_vs_argmax", "argmax")))
    if final_policy in ("seeded_mixed", "sample", "mixed"):
        draw = random.Random(int(params.search.get("seed", 1337)) + int(board.turn)).random()
        acc = 0.0
        for i, probability in enumerate(policy):
            acc += probability
            if draw <= acc:
                best = i
                break
    return SearchResult(best, rollouts, usable == len(preps), "cfr+forward" if did_forward else "cfr")
