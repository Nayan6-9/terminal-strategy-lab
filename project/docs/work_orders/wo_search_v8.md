# WORK ORDER — search_v8: matrix-game planner with a belief-independent worst-case floor

## Roles (READ THIS)
You are the **IMPLEMENTATION EXECUTOR**. The reviewer is the planner/manager and will
INDEPENDENTLY verify your cluster result and make the final accept/reject judgment. Your job is to
implement rigorously and report **HONESTLY with evidence** — do NOT self-confirm. If the local sanity
is weak or something doesn't work, SAY SO plainly. Overclaiming is the failure mode we are avoiding.
Working directory: `/Users/your-user/Dev/terminal`.

## Engineering intent (the hypothesis under test)
A past top finisher's planner is a per-turn **matrix game** — my macro-actions × their macro-actions —
scored by simulation, committing `argmax` of **`(1-λ)·EV + λ·worst_case`**, where the `worst_case` term
is a **one-layer floor that IGNORES the opponent belief entirely** (min over the opponent's threat set).
Hypothesis: the belief-independent floor improves ROBUSTNESS vs opponents that exploit a wrong belief
(adaptive / lane-rotating bots), at low cost to average performance. `search_v7` already blends EV with a
*belief-weighted* maximin term (`maximin_weight`); the refinement is a CLEAN belief-INDEPENDENT floor.

## Read first
- `algos/search_v7/` (copy → `algos/search_v8/`) — current #1 agent; `oracle/{search,opponent_model,value,enumerator,params}.py`; vendored compiled core `simlib/compiled_core.py` (~4,200 sims/s, parity-exact).
- `docs/citadel_reference_spec.md` §7; `docs/strategy_bank/game_theory.md`; `docs/elite_analysis.md`.

## Task
1. Copy `algos/search_v7` → `algos/search_v8`.
2. Reformulate the per-turn decision (`oracle/search.py` + `oracle/opponent_model.py` + `oracle/value.py`):
   - **My macro-actions** = the filtered defense×offense atoms (keep the 2-phase cull / pruning).
   - **Their macro-action SET** (config-relative, belief-INDEPENDENT threat set): {no-attack/bank; scout rush
     from each key lane; demolisher line at attack depth; both-corner ping; max-MP shielded wave at the
     least-damage lane}.
   - Build the **payoff matrix** `cell[i][j] = value(sim(my_macro_i, their_macro_j))` via the compiled core,
     using **common random numbers** (same seed/state across cells).
   - Commit `argmax_i` of **`(1-λ)·EV_belief(row_i) + λ·worst_case(row_i)`** where `EV_belief` = belief-weighted
     expectation over their macros (opponent-model belief as weights) and `worst_case` = **MIN over ALL their
     macros in the set (belief-independent)**. Expose **λ** as `lambda_floor` in `params.json`.
   - Keep depth ≤ 2, never-crash wrapper, time-safety (deadline before every sim), the compiled core, config-relative.

## Acceptance criteria (ALL must hold; report each with evidence)
1. `algos/search_v8/` is self-contained and runs: local smoke `python3 engine/harness.py run algos/search_v8 algos/baseline --config configs/competition.json` → `ok:true`, no crash, no timeout.
2. The planner code implements the explicit `(1-λ)EV + λ·worst_case` matrix game with a **belief-independent** floor; `lambda_floor` is read from `params.json`.
3. **Local sanity** (paste the REAL outputs): `search_v8` vs `search_v7`, `jpaulson_edge5`, `demen_lam_new4` — 1 game each side under `configs/competition.json` via `engine/harness.py`. Report winners, confirm 0 crashes/timeouts and per-turn time well under 15s.
4. **Cluster validation SUBMITTED** (do not wait for it to finish; just submit + report the name): build a jobspec — `search_v8` vs {`search_v7`,`search_v6`,`baseline`,`jpaulson_edge5`,`accel_def`,`owenz_sakura_v4`,`demen_lam_new4`,`simon_5_5`,`ericxin_horizon3`,`mymg70_pinkvenom`}, both sides, n=2, under `configs/competition.json` — AND a **λ-frontier**: repeat for `lambda_floor ∈ {0.0, 0.3, 0.6, 1.0}` (e.g. 4 param variants `algos/search_v8_l{00,03,06,10}` or a sweep). Submit via `python3 engine/slurm.py run --jobspec <spec> --cpus 48 --workers 16 --timeout 600 --time 00:40:00 --name searchv8_val` (see `/tmp/*.json` and `tools/experiments/searchv6/` for jobspec format). REPORT the job name(s).

## Verification protocol
- Write your final report to **`results/wo_search_v8_report.md`**: (a) the matrix-game formulation you implemented + where λ lives; (b) the local-sanity table with REAL numbers; (c) the cluster job name(s) + the exact `collect` command; (d) an HONEST self-assessment — is the local sanity promising or not, and any concerns/risks. **Do NOT claim v8 beats v7** — that verdict is the reviewer's, from the cluster result.
- If you hit a blocker, document it precisely (exact command + error) in the report and stop cleanly.

## Constraints
Write ONLY under `algos/search_v8*/`, `tools/experiments/searchv8/`, `results/`, and this report. Do NOT modify `sim/` or `algos/search_v1..v7`. Preserve never-crash, time-safety, compiled-core 3-tier fallback, config-relative (no hardcoded stats).
