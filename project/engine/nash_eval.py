"""Nash-averaged skill rating for Terminal agents (discovery plan E0).

Raw Elo / win% is INCOHERENT on non-transitive games (Terminal has real RPS cycles — we measured
ρ=0.77 config transfer and cyclic zoo results). Nash-averaging (Balduzzi et al. 2018, "Re-evaluating
Evaluation") scores each agent by its payoff vs the max-entropy Nash mixture of the antisymmetric
win-rate payoff matrix — invariant to padding the field with redundant/weak bots (which inflates Elo).

This is the ACCEPT metric for the optimization phase: rank agent versions by Nash skill vs the pool,
NOT by raw win% (which rewards beating redundant weak opponents).

Usage:
  python engine/nash_eval.py results/zoo_comp/results.json
  python engine/nash_eval.py results/zoo_comp/results.json results/zoo_starter/results.json  # pooled
"""
from __future__ import annotations
import sys
import json
from pathlib import Path
from collections import defaultdict


def winrate_matrix(match_lists):
    """Build W[a][b] = P(a beats b) and the agent list from one or more results.json match lists."""
    wins = defaultdict(lambda: defaultdict(int))
    games = defaultdict(lambda: defaultdict(int))
    agents = set()
    for matches in match_lists:
        for m in matches:
            if not m.get("ok") or m.get("winner") is None:
                continue
            a, b = m["algo1"], m["algo2"]
            agents.add(a); agents.add(b)
            w = a if m["winner"] == 1 else b
            games[a][b] += 1; games[b][a] += 1
            wins[w][a if w != a else b] += 1
    agents = sorted(agents)
    n = len(agents)
    idx = {a: i for i, a in enumerate(agents)}
    W = [[0.5] * n for _ in range(n)]
    for a in agents:
        for b in agents:
            if a == b:
                continue
            g = games[a][b]
            W[idx[a]][idx[b]] = (wins[a][b] / g) if g else 0.5
    return agents, W


def nash_skill(agents, W):
    """Max-entropy-ish Nash rating of the symmetric zero-sum game A = W - W^T (skew-symmetric)."""
    n = len(agents)
    A = [[W[i][j] - W[j][i] for j in range(n)] for i in range(n)]  # skew-symmetric, in [-1,1]
    try:
        from scipy.optimize import linprog
        # maximize v s.t. sum_i p_i A[i][j] >= v  ∀j ; sum p = 1 ; p>=0
        # vars x = [p_0..p_{n-1}, v]; minimize -v
        c = [0.0] * n + [-1.0]
        A_ub = []
        b_ub = []
        for j in range(n):
            row = [-A[i][j] for i in range(n)] + [1.0]  # -sum p_i A[i][j] + v <= 0
            A_ub.append(row); b_ub.append(0.0)
        A_eq = [[1.0] * n + [0.0]]
        b_eq = [1.0]
        bounds = [(0.0, 1.0)] * n + [(None, None)]
        res = linprog(c, A_ub=A_ub, b_ub=b_ub, A_eq=A_eq, b_eq=b_eq, bounds=bounds, method="highs")
        p = list(res.x[:n]) if res.success else [1.0 / n] * n
    except Exception:
        # replicator-dynamics fallback (no scipy)
        p = [1.0 / n] * n
        for _ in range(20000):
            Ap = [sum(A[i][j] * p[j] for j in range(n)) for i in range(n)]
            avg = sum(p[i] * Ap[i] for i in range(n))
            newp = [max(1e-12, p[i] * (1.0 + 0.05 * (Ap[i] - avg))) for i in range(n)]
            s = sum(newp); p = [x / s for x in newp]
    # skill_i = (A p)_i = expected antisymmetric payoff of pure i vs the Nash mixture
    skill = [sum(A[i][j] * p[j] for j in range(n)) for i in range(n)]
    return p, skill, A


def main():
    paths = sys.argv[1:] or ["results/zoo_comp/results.json"]
    match_lists = [json.loads(Path(p).read_text()) for p in paths]
    agents, W = winrate_matrix(match_lists)
    p, skill, A = nash_skill(agents, W)
    # raw win% for comparison
    raw = []
    n = len(agents)
    for i in range(n):
        vals = [W[i][j] for j in range(n) if j != i]
        raw.append(sum(vals) / len(vals) if vals else 0.0)
    order = sorted(range(n), key=lambda i: -skill[i])
    print(f"pool: {n} agents from {', '.join(paths)}\n")
    print(f"{'agent':<22}{'NashSkill':>10}{'NashSupp%':>11}{'rawWin%':>9}")
    print("-" * 52)
    for i in order:
        print(f"{agents[i]:<22}{skill[i]:>+10.3f}{p[i]*100:>10.1f}%{raw[i]*100:>8.1f}%")
    print("\nNashSkill: expected win-margin vs the Nash mixture (0 = equal to the equilibrium meta).")
    print("NashSupp%: weight in the equilibrium meta (which agents you MUST be able to beat).")


if __name__ == "__main__":
    main()
