# WORK ORDER — HARD adversarial audit + hardening + optimization of the submission agent

## Roles
You are the IMPLEMENTATION EXECUTOR. The reviewer is planner/manager + INDEPENDENT
verifier + final judgment. Be ADVERSARIAL and RIGOROUS — your job is to BREAK our agent, then fix what
you break. Report HONESTLY with evidence; do NOT hide a bug because it's inconvenient; do NOT claim
"hardened" without the adversarial test battery passing. A found-and-fixed bug is a win; a hidden one is
a competition loss. Working dir: `/Users/your-user/Dev/terminal`.

## Target
`algos/search_v8_l00_def` — our **#1 submission** for a LIVE ranked competition (Citadel/C1 Terminal). It's a
search-driven agent (matrix-game planner + config-relative defense-bias + gated anti-jpaulson counter) on a vendored
compiled sim core. Read `docs/{elite_analysis,live_config,DAY0_RUNBOOK}.md`, `PROGRESS.md`, `STRATEGY_LOG.md`, and the
agent's `algo_strategy.py` + `oracle/*` + `simlib/*`. The engine enforces **15s soft / 35s hard per-turn**; a crash or
timeout in `on_turn` = forfeit. Every event ships a MODIFIED config → nothing may be hardcoded.

## Task
### A. ADVERSARIAL AUDIT — systematically try to break it, document every issue with severity + evidence:
1. **Crash modes:** feed degenerate/extreme states (empty board, fully-walled board, no mobiles, max mobiles, units
   at illegal tiles, both players at 1 HP, huge structure counts). Use `tools/scenario_lab.py` + `engine/harness.py` +
   direct state construction. Does `on_turn` ever throw past the safety wrapper? Does the vendored sim ever panic/NaN?
2. **TLE / timeout:** CONSTRUCT adversarial boards that MAXIMIZE per-turn search cost (dense structures + many mobiles
   + long pathing + the deepest branches). Measure worst-case turn time. Test **under CPU contention** (run several
   matches concurrently so each turn gets less CPU — the real risk) and confirm the watchdog + never-forfeit fallback
   ALWAYS submit under the hard 35s cap. Report the worst p100 turn time observed.
3. **Config edge cases:** run under EXTREME configs (0 SP income, huge income, no shields, shields on everything,
   turret range 0, giant maps-worth of stats — synthesize a few `configs/adversarial_*.json` from competition.json).
   Does it crash, hang, or misbehave (e.g. divide-by-zero, empty candidate set, negative budget)? It must degrade gracefully.
4. **Exploits / gate abuse:** can a crafted opponent break it? Probe the anti-jpaulson detector (spurious fire / miss),
   the defense-bias trigger, and the cannon commit — construct opponents that exploit each.
5. **Non-determinism & correctness:** is it deterministic given a fixed seed (needed for reproducible tests)? Does the
   vendored compiled core still match the pure-Python sim on the weird states the agent actually drives toward (deep
   self-destruct traps, full boards)? Spot-check parity on adversarial states.

### B. HARDEN — fix every issue found. Prefer a NEW variant `algos/search_v8_l00_hard` (copy of `_def`) so the current
submission is untouched until the reviewer accepts. Crash-safety (always submit), TLE-proofing (deadline + fallback that
provably fits 35s even under contention), config-edge-case guards (empty candidate set → safe fallback; no NaN/negatives),
gate robustness. NO hardcoded stats.

### C. OPTIMIZE — where safe: turn-time headroom, memory, and any strength optimization the audit reveals — but strength
changes must be validated (below), not assumed.

## Acceptance criteria (each with evidence)
1. **Audit report:** a table of every issue found (repro command + severity + whether fixed). Empty is suspicious — dig harder.
2. **Adversarial battery passes on `_hard`:** 0 crashes, 0 timeout-deaths across the full battery (extreme boards + the
   adversarial configs + concurrent-contention runs); worst-case turn time reported and under 35s with margin; deterministic under a fixed seed.
3. **NO STRENGTH REGRESSION:** `search_v8_l00_hard` vs the elite field {search_v8_l00_def, search_v7, baseline,
   jpaulson_edge5, accel_def, owenz_sakura_v4, demen_lam_new4, ericxin_horizon3, mymg70_pinkvenom}, competition config,
   both sides, n=2, via `engine/slurm.py run --cpus 48 --workers 16 --timeout 600`. `_hard` must stay ≈ `_def`'s ~96% (report the table + job name).

## Verification protocol
- Write the final report to **`results/wo_adversarial_audit_report.md`**: the audit issue table, the fixes applied,
  the adversarial-battery results (with the worst-case turn time under contention), the no-regression cluster job name,
  and an HONEST assessment of residual risk. Do NOT claim it's "bulletproof" — the reviewer judges the battery + the cluster table.

## Constraints
Write ONLY under `algos/search_v8_l00_hard/`, `configs/adversarial_*.json`, `tools/experiments/audit/`, `results/`, and
the report. Do NOT modify `sim/`, `algos/search_v1..v8*` (except the new `_hard` copy). Preserve compiled-core 3-tier fallback.
