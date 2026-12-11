# WORK ORDER — Student-of-Games-style agent (GT-CFR-lite + safe test-time search)

## Roles
The reviewer is planner + INDEPENDENT verifier. Read `strat_zoo/SPEC.md`
FIRST. Working dir `/Users/your-user/Dev/terminal`. Target: `strat_zoo/sog/`. This is a research
PROTOTYPE / attempt — a faithful, runnable approximation, NOT the full DeepMind SoG.

## Task
Build a **Student-of-Games-style** agent: a growing-tree search that unifies MCTS-style expansion with
CFR-style regret updates at simultaneous-move nodes, guided by a cheap counterfactual value+policy
oracle, run safely at test time within the 15s budget over the fast `sim/`.

Core pieces (keep each simple and CPU-cheap):
1. **Simultaneous-move nodes** at the turn boundary: our macro-actions (from `oracle/enumerator.py`) ×
   opponent threat columns (from `oracle/opponent_model.py`); payoffs via `sim/compiled_core.simulate_action_phase_rs`.
2. **GT-CFR-lite**: start from a small node set, iteratively (a) run a few regret-matching sweeps to get
   per-player policies, (b) EXPAND the most-visited / highest-regret action by projecting +1 turn forward
   (bank/upgrade/retaliation) and re-simulating, (c) repeat until the deadline. Bounded depth (≤2-3).
3. **Counterfactual value+policy oracle (CVPN-lite)**: at leaf/unexpanded nodes, estimate value + a prior
   policy cheaply — start HEURISTIC (`oracle/value.py` + a hand prior). Optionally add a tiny learned MLP
   later (bootstrap from `search_v8_l00_hard5` self-play data if the pipeline provides it) — but the
   shipped default must be the heuristic oracle (no GPU / no training needed to run).
4. **Safe search + commit**: Hannan-consistent selection (regret matching / Exp3), CRN, a monotonic
   deadline that always returns a legal move, and the never-forfeit wrapper. Commit the search's mixed
   policy (sample w/ fixed seed) or its maximizing macro-action.

Cite the design intent (SoG: Schmid et al. 2023; GT-CFR; CVPN) in the report. Terminal has no persistent
private state after a turn resolves, so determinization/ISMCTS is unnecessary — the only hidden thing is
the opponent's simultaneous current move, which the threat columns + regret handle.

## Acceptance (evidence)
1. Runs in the real engine, 0 crashes/timeouts, **p99 turn time < 15s** under contention, always submits.
   Deterministic given a seed. The heuristic-oracle default needs no training to run.
2. Evaluated vs {baseline, starter, jpaulson_edge5, search_v8_l00_hard5}, competition config, both sides —
   report win% + how depth/iterations trade off vs turn time. Honest: a working prototype that's ≈ or
   below our search is a fine result; document what a learned CVPN would need to improve it.
3. `params.json`: n_candidates, cfr_sweeps, expansion budget, max_depth, deadline_s, sample-vs-argmax, seed.

## Report → `strat_zoo/results/sog_report.md`: architecture (nodes, GT-CFR-lite loop, oracle), the eval table, turn-time/depth tradeoff, and the learned-CVPN next step.
## Constraints: write ONLY under `strat_zoo/sog/`, `strat_zoo/results/`. Reuse (don't modify) `sim/`, `algos/search_v8_l00_hard5/{oracle,simlib}`.
