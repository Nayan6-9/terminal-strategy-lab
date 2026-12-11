# WORK ORDER — optimize + instrument SoG (→ strat_zoo/sog2): tree-expansions, latency, precompute, per-strat

## Roles
The reviewer is planner + INDEPENDENT verifier. Read `strat_zoo/SPEC.md` +
`strat_zoo/results/sog_report.md` FIRST. Working dir `/Users/your-user/Dev/terminal`. Target:
**`strat_zoo/sog2/`** (copy `strat_zoo/sog/` first; leave the verified `sog/` untouched).

## Context
`strat_zoo/sog` = GT-CFR-lite + heuristic CVPN oracle (beats baseline+starter, loses jpaulson_edge5 + hard5).
Push its strength AND make it measurably fast & TLE-proof. (MoE/strategy-expert variants come in a follow-up
WO once a deep-research strategy catalog lands — leave a clean hook for a pluggable "expert set".)

## Task
1. **INSTRUMENT (measure everything):** per-turn — tree/node EXPANSIONS, CFR sweeps, sim rollouts, and
   latency (p50 / p95 / p99 / MAX). Log to the algo's debug stream so The reviewer can grep it. Absolute hard
   requirement: **NEVER TLE** — a monotonic deadline that always returns a legal move well under the 35s
   hard cap (target p99 < 8s) even under CPU contention. Report the measured expansion/latency table.
2. **PRECOMPUTED PATTERNS (cache):** precompute + cache the invariant work — the CRN opponent threat
   columns, the enumerated macro-action skeletons, the fortress geometry, and reusable action-phase
   rollouts (memoize by state hash within a turn). Report the speedup (expansions/sec or turns/sec before→after).
3. **PER-STRAT search restriction:** support a "restricted" mode — search only within a chosen strategy's
   macro-action SUBSET (domain restriction / bounding), which cuts branching + latency and enforces a
   coherent plan. Expose the strategy set + the restriction as params. This is also the substrate the MoE
   gate (follow-up) will pick over.
4. **Anytime + depth/iteration knobs:** make the search anytime (return the best-so-far at the deadline),
   with `max_depth`, `cfr_sweeps`, `expansion_budget`, `deadline_s` in `params.json`. Show the
   strength-vs-turn-time tradeoff (a small sweep).

## Acceptance (the reviewer verifies)
- `sog2` runs the widened field with 0 crashes/timeouts, **p99 turn < 8s** under contention (report p50/p95/p99/max
  + expansion counts). Beats sog's baseline strength (≥ vs baseline/starter; report the full table).
- A clean pluggable "expert set" hook (for the MoE follow-up) + the precompute speedup number + the per-strat mode.

## Report → `strat_zoo/results/sog2_report.md`: the instrumentation table (expansions + latency), precompute speedup, per-strat mode, tradeoff sweep.
## Constraints: write ONLY under `strat_zoo/sog2/`, `strat_zoo/results/`. Reuse (don't modify) `sim/`, `algos/`.
