# WORK ORDER — CFR / regret-matching agent for the per-turn simultaneous game

## Roles
The reviewer is planner + INDEPENDENT verifier. Read `strat_zoo/SPEC.md`
FIRST. Working dir `/Users/your-user/Dev/terminal`. Target: `strat_zoo/cfr/`.

## Task
Model each Terminal turn as a **one-shot simultaneous-move matrix game** and solve it with
**regret matching / CFR**, producing a MIXED strategy over our macro-actions (then deploy one sample,
seeded for determinism). This is the principled version of our current argmax matrix-game search.

- **Actions (rows):** enumerate our macro-actions — reuse `algos/search_v8_l00_hard5/oracle/enumerator.py`
  (defense atoms × offense families × lanes) to get a small candidate set (cap ~16-24).
- **Opponent (cols):** the belief-independent threat set + belief prior — reuse
  `oracle/opponent_model.py` (its threat columns + belief weights).
- **Payoffs M[i,j]:** simulate each (our row, their col) with CRN via `sim/compiled_core.simulate_action_phase_rs`
  and score with `oracle/value.py` (or a simpler HP-delta + breach value). Deterministic given a seed.
- **Solver:** regret matching (or CFR+ if you iterate an internal game) on M to get a mixed policy x*;
  optionally the opponent's y* too. Commit by sampling x* with a fixed per-turn seed (or argmax for a
  deterministic variant — ship both as a param). Add the never-forfeit + deadline wrapper from SPEC.
- Keep the anti-jpaulson interceptor plan available as one macro-action so CFR can mix into it.

Reference our earlier findings (STRATEGY_LOG): a naive belief-independent worst-case floor HURT, and
"eval quality dominates online" — so keep the value function good and the game small; don't over-solve.

## Acceptance (evidence)
1. Runs in the real engine, 0 crashes/timeouts, **p99 turn time < 15s** even under CPU contention
   (the CFR loop must fit the budget — cap iterations + a deadline). Deterministic given a seed.
2. Evaluated vs {baseline, starter, jpaulson_edge5, search_v8_l00_hard5}, competition config, both sides
   — report win% + whether the mixed policy beats a pure-argmax ablation. Honest if it's ≈ argmax.
3. A `params.json` exposing: n_candidates, threat columns, CFR iterations, sample-vs-argmax, seed.

## Report → `strat_zoo/results/cfr_report.md`: the matrix-game formulation, solver, iteration/turn-time budget, eval table, mixed-vs-argmax finding.
## Constraints: write ONLY under `strat_zoo/cfr/`, `strat_zoo/results/`. Reuse (don't modify) `sim/`, `algos/search_v8_l00_hard5/{oracle,simlib}`.
