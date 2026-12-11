"""Small deterministic CFR+ solver for the exact per-turn rollout matrix.

The simulator supplies the expensive payoffs; this module deliberately stays stdlib-only and
tiny.  A bounded opponent-prior mix retains observed-threat information without making a single
bad belief column an irreversible live-policy branch.
"""
from __future__ import annotations


def _normal(values):
    clean = [max(0.0, float(v)) for v in values]
    total = sum(clean)
    return [v / total for v in clean] if total > 1e-12 else ([1.0 / len(clean)] * len(clean) if clean else [])


def solve(matrix, weights, iterations, should_stop, prior_mix=0.15):
    rows = len(matrix)
    cols = len(matrix[0]) if rows else 0
    if rows <= 0 or cols <= 0 or any(len(r) != cols for r in matrix):
        return [], 0.0, False, 0
    prior = _normal(weights)
    if len(prior) != cols:
        prior = [1.0 / cols] * cols
    mix = min(1.0, max(0.0, float(prior_mix)))
    rr, cr = [0.0] * rows, [0.0] * cols
    rsum = [0.0] * rows
    ran = 0
    complete = True
    for turn in range(1, max(1, int(iterations)) + 1):
        if turn & 15 == 0 and should_stop():
            complete = False
            break
        rp, cp = _normal(rr), _normal(cr)
        col = [(1.0 - mix) * cp[j] + mix * prior[j] for j in range(cols)]
        rv = [sum(matrix[i][j] * col[j] for j in range(cols)) for i in range(rows)]
        value = sum(rp[i] * rv[i] for i in range(rows))
        for i in range(rows):
            rr[i] = max(0.0, rr[i] + rv[i] - value)
            rsum[i] += turn * rp[i]
        cv = [-sum(rp[i] * matrix[i][j] for i in range(rows)) for j in range(cols)]
        cvalue = sum(cp[j] * cv[j] for j in range(cols))
        for j in range(cols):
            cr[j] = max(0.0, cr[j] + cv[j] - cvalue)
        ran = turn
    policy = _normal(rsum) if sum(rsum) > 1e-12 else _normal(rr)
    value = sum(policy[i] * prior[j] * matrix[i][j]
                for i in range(rows) for j in range(cols))
    return policy, value, complete, ran


def choose(policy):
    """Deterministic argmax, preferring the earlier canonical candidate on an exact tie."""
    return max(range(len(policy)), key=lambda i: (policy[i], -i)) if policy else 0
