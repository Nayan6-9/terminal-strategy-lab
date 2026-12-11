# Strat-zoo + self-play/RL build — plan

Goal: a **strat zoo** (diverse agents to spar/learn against) + a **self-play → RL improvement loop**,
grounded on our fast parity-exact sim (`sim/`) + harness (`engine/`) + config set (`configs/`).

## Division of labor
- **Implementation and verification are separate roles.** executor builds the new strat-zoo
  agents from structured work orders (below); reviewer verifies each on the real engine (harness) — the
  executor does NOT self-grade. Work orders in `strat_zoo/wo_*.md`, shared build contract in `strat_zoo/SPEC.md`.
- **reviewer (parallel):** self-play pipeline (`pipelines/selfplay/`), RL/self-play scaffolding
  (`pipelines/rl/`, heavy runs → cluster), and the baseline-heuristic boundary + optimization-pattern
  base template (`strat_zoo/template/`, `docs/baseline_heuristic.md`).

## Strat zoo contents
1. **Our lineage** (23 algos: `algos/{baseline, search_v1..v9, hard*, def, cr, rnr, l0*}`) — cataloged in
   `strat_zoo/manifest.json` (no re-implementation; they already run).
2. **Frankenstein heuristic** (`strat_zoo/frankenstein/`) — a composite hand-heuristic distilled from the
   strongest OSS/zoo bots' ideas (jpaulson funnel+cannon, lostkids arc, pangdx maze, demen econ) + our own
   defense-bias, tunable, no search. Also the **base template** for hand-heuristics.
3. **CFR attempt** (`strat_zoo/cfr/`) — regret-matching / CFR over the per-turn simultaneous macro-game
   (our enumerated macro-actions × opponent threat columns, payoffs from `sim/`), producing a mixed policy.
4. **SoG attempt** (`strat_zoo/sog/`) — a Student-of-Games-style agent: growing-tree search (GT-CFR-lite)
   with a cheap learned/heuristic counterfactual value+policy, safe test-time search over `sim/` rollouts.

## Acceptance (each new agent)
Runnable in the real engine (`run.sh` + gamelib), 0 crashes/timeouts under the 15s/turn budget, plays
legal moves, and **evaluated by reviewer** via `engine/harness.py rr` vs {baseline, starter, jpaulson_edge5,
search_v8_l00_hard5} on competition config, both sides. Report win% + p99 turn time; honest if weak.

## Self-play / RL
- `pipelines/selfplay/` — drive N games between agents (harness + configs), extract (state, action, outcome)
  data + replays; produce a leaderboard (Elo/Nash via `engine/`).
- `pipelines/rl/` — self-play RL loop: fast `sim/` rollouts → policy/value net (small, CPU-cheap at
  inference) → self-play data → train (GPU on `eng-research-gpu`, acct jimeng-cs-eng) → re-eval. Bootstrap
  from imitation of `search_v8_l00_hard5` (MimicBot lesson). Per-config models don't transfer (EA-SEED) →
  train per config / on the config distribution. HEAVY runs offload to the cluster.

## Status: see PROGRESS.md. One workstream followable at the top; parallel agents within.
