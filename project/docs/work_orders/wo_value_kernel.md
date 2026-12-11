# WORK ORDER — Rust value/summary kernel for bulk sim (the ~5×+ throughput unlock)

## Roles
You are the IMPLEMENTATION EXECUTOR. The reviewer is planner/manager + INDEPENDENT verifier.
Implement rigorously, report HONESTLY with evidence, do NOT overclaim. **Parity is the gate — a
fast-but-wrong bulk sim is worse than useless.** Working dir: `/Users/your-user/Dev/terminal`.

## Engineering intent
The rayon `simulate_batch` (already shipped, parity-clean) only got ~2× because the bottleneck is
**PyO3 marshaling of FULL per-state results** across the boundary — not the sim. For bulk optimization
(payoff-matrix precompute, stochastic tuning) we DON'T need full post-states; we need a compact numeric
**outcome summary** per rollout. Returning only that (a small numeric tuple / Vec) should recover most
of the single-core×cores throughput (target ≥4× the current batch path).

## Read first
- `sim/sim_rs/src/lib.rs` (has `simulate` + `simulate_batch`), `sim/compiled_core.py`, `engine/bulk_sim.py`.
- `sim/simulator.py` — the Python sim's `summary` fields (what a rollout's outcome contains: p1/p2 hp delta,
  breach counts each way, survivor counts, sp gained, etc.). `tools/experiments/compiled/parity_bench.py`.

## Task
1. Add `simulate_batch_summary(states, config, max_frames=200) -> Vec<summary_tuple>` to `sim/sim_rs/src/lib.rs`:
   runs the batch with rayon (GIL released) and returns, per state, ONLY a compact numeric summary tuple
   (e.g. `(p1_hp_end, p2_hp_end, p1_breaches, p2_breaches, p1_survivors, p2_survivors, p1_sp_gain, p2_sp_gain)` —
   match the exact fields the Python sim's `summary`/post exposes so parity is checkable). NO full State return.
2. Rebuild the `abi3-py39` `.so` on Mac AND the cluster (linux-x86_64) via the existing build scripts; confirm both import + expose `simulate_batch_summary`.
3. Wire it into `engine/bulk_sim.py`: a `bulk_summarize(states, cfg) -> [summary,...]` path (keep the existing batch/process paths as fallback), and a `--mode summary` benchmark.

## Acceptance criteria (ALL; each with evidence)
1. **PARITY (non-negotiable):** the summary tuples from `simulate_batch_summary` are **exactly equal** to the
   Python sim's summary (+ the single `simulate`) on ≥5,000 random states (reuse `parity_bench._rand_state`) +
   the 6 controlled scenarios. Report mismatch count (MUST be 0) and max numeric error (MUST be 0). If ANY
   mismatch, the kernel is REJECTED — report and stop.
2. **Throughput:** benchmark `--mode summary` vs the current `--mode batch` (Mac + cluster, same board). Report
   the measured speedup. Target ≥4× the batch path's per-core rate; report whatever you actually get, honestly.
3. Both `.so`s build/import on both platforms; the linux one runs on the cluster's python3.9. 3-tier fallback intact.

## Verification protocol
- Write the final report to **`results/wo_value_kernel_report.md`**: parity result (mismatch count = 0),
  throughput before/after (Mac + cluster), build/import confirmation, and an HONEST caveat on any residual
  bottleneck. If parity fails, REPORT and do not ship.

## Constraints
Write ONLY under `sim/sim_rs/`, `sim/compiled_core.py` (loader only if needed), `engine/bulk_sim.py`,
`tools/experiments/compiled/`, and the report. Do NOT modify `sim/simulator.py`/`pathfinder.py`/`state.py`
except read-only. Do NOT touch `algos/`. Preserve the 3-tier fallback + the existing `simulate`/`simulate_batch` entries.
