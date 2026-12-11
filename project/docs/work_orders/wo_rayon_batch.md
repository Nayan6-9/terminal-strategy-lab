# WORK ORDER — rayon `simulate_batch` entry for the compiled sim core (bulk throughput)

## Roles
You are the IMPLEMENTATION EXECUTOR. The reviewer is the planner/manager + independent verifier.
Implement rigorously; report HONESTLY with evidence; do NOT overclaim. **A fast-but-WRONG bulk sim is
worse than useless — the parity gate is the whole job.** Working dir: `/Users/your-user/Dev/terminal`.

## Engineering intent
`engine/bulk_sim.py` (ProcessPool over the compiled core) gets ~750 sims/core on the cluster vs ~4,200
single-core, because each rollout pays Python-call + `state.clone()` overhead. A rayon-parallel
`simulate_batch(states, config)` that runs a slice of pre-action states **in ONE PyO3 call** amortizes
that and uses all cores in-process. Goal: recover toward the single-core rate × cores (~5× the current
per-core throughput), with BYTE-EXACT parity preserved.

## Read first
- `sim/sim_rs/src/lib.rs` (the crate; currently exposes only the single `simulate` PyFunction), `sim/sim_rs/Cargo.toml`.
- `sim/compiled_core.py` (loader), `tools/experiments/compiled/{parity_bench.py,build_core.sh,cluster_build_test.sh}`.
- `sim/COMPILED_CORE.md`, `sim/BULK_SIM.md` (if present), `engine/bulk_sim.py`.

## Task
1. Add a `simulate_batch` PyFunction to `sim/sim_rs/src/lib.rs`: takes a list of pre-action states (+ config), runs them with `rayon::par_iter` (add `rayon` to `Cargo.toml`), returns the same per-state results the single `simulate` returns. Keep the single `simulate` unchanged. Release the GIL around the parallel section (`Python::allow_threads`).
2. Rebuild the `abi3-py39` `.so` on **Mac** (dev) via `build_core.sh` AND on the **cluster** (linux-x86_64, the ship target) via `cluster_build_test.sh` (or an sbatch). Confirm both import.
3. Wire `simulate_batch` into `engine/bulk_sim.py` (add a batched path; keep the ProcessPool path as fallback).

## Acceptance criteria (ALL; report each with evidence)
1. **PARITY (non-negotiable):** `simulate_batch(states)` results are **byte-exact identical** to calling the single
   `simulate` on each state, AND to the pure-Python sim — on ≥5,000 random states (reuse `parity_bench._rand_state`)
   + all 6 controlled scenarios. Report max HP err (must be 0.0) and any mismatch count (must be 0). If ANY mismatch,
   the batch entry is REJECTED — report it and stop.
2. **Throughput:** re-run the bulk benchmark with the batch path and report sims/core + aggregate vs the current
   ProcessPool numbers (single-core Mac ~4,194; cluster ProcessPool ~750/core). Show the measured improvement.
3. Both `.so`s (Mac + linux-x86_64) build and import; the linux one runs on the cluster's python3.9.
4. `engine/bulk_sim.py` gains a batched `bulk_evaluate`/`bulk_run` path, still parity-correct.

## Verification protocol
- Write your final report to **`results/wo_rayon_batch_report.md`**: the parity result (mismatch count — must be 0),
  the measured throughput before/after (Mac + cluster), the build/import confirmation on both platforms, and an
  HONEST note on any caveat (e.g., batch-size sweet spot, memory). If parity fails, REPORT it and do not ship the batch path.

## Constraints
Write ONLY under `sim/sim_rs/`, `sim/compiled_core.py` (loader only if needed), `engine/bulk_sim.py`,
`tools/experiments/compiled/`, and the report. Do NOT modify `sim/simulator.py`/`pathfinder.py`/`state.py`
(the Python oracle) except read-only. Do NOT touch `algos/`. Preserve the 3-tier fallback (core absent → pure Python).
