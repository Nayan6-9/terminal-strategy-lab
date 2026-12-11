# AGENT_PLAN — Terminal (Citadel / C1Games)

> **Status (2026-07-15):** Historical pre-event planning document. Its dates and acceptance criteria describe
> intended work, not delivered capabilities or verified current results. Re-check the active config, source,
> and retained evaluation evidence before treating any item as current.

**Event:** Citadel "Terminal". Start ~2026-07-13 (event-specific ruleset drops then). AI use permitted.
**Mission:** A robust, adaptive Terminal algo + a scalable dev/sim engine, ready before the ruleset drops.

## Prime directive (from briefing §0)
Every event ships a **modified `game-configs.json`**. **Never hardcode a stat/cost/timing.** Read from
config at runtime or centralize in one tunable module. Engine = ground truth over docs.

## Acceptance criteria (definition of done)
- **A. Dev engine at scale**: run a match locally (✓); run N matches in parallel; parse replays → metrics;
  round-robin arena + Elo; parameter sweeps; **Slurm offload** to campus cluster (scavenger, CPU) for scale.
- **B. Action-phase simulator**: given both boards + hypothetical deploys, predict frame outcome
  (breaches, dmg dealt/taken, survivors, HP delta), **validated frame-by-frame vs engine replays** to match.
- **C. Strategies**: (1) a hardened *safe baseline* (0 crashes/timeouts), (2) ≥1 adaptive algo that beats
  starter + naive archetypes ≥90%, uses the simulator for attack EV + defense templates + opponent model.
- **D. Research corpus**: `/docs/meta.md` (archetypes+counters), catalog of top OSS algos in `/reference`,
  verified `/docs/mechanics.md` ([VERIFY] list burned down).
- **E. Discipline**: `STRATEGY_LOG.md` experiments table; regression gate before accepting any change;
  p99 turn time well under soft budget.

## Build order (briefing §3)
1. **Config layer** — parse `game-configs.json`, typed constants; one tunable-params file. → `engine/`
2. **Harness** — run/parallelize matches, parse replays, arena+Elo, sweeps; Slurm submit. → `engine/`
3. **Action-phase simulator** — the highest-leverage artifact; validate vs replays. → `sim/`
4. **Attack search** — enumerate (spawn × comp × wall-open × wave-split), score by sim, EV threshold.
5. **Defense manager** — templates, damage-aware rebuild, adaptive reinforcement, SP allocator, refunds.
6. **Opponent model** — MP tracking → attack-timing predictor; layout classifier → counter-template.
7. **Robustness** — global try/except + safe fallback; internal time cap; determinism; logging.
8. **Evaluation** — arena vs archetype bots + prior versions + OSS sparring; Elo ladder; regression gate.

## Research loop (briefing §4)
Verify → Mine → Hypothesize (falsifiable) → Implement (feature flag) → Evaluate (≥50 matches, both sides)
→ Decide & log. Standing artifacts: `mechanics.md`, `meta.md`, `STRATEGY_LOG.md`, experiments table, versioned algos.

## Compute policy
Local Mac = light only (1 match ≈ 6.8s). **Scale sims → campus cluster** (`~/dev/compute.md`): `scavenger`
partition, up to 128-core CPU nodes, no `-A`. Engine sims are CPU-bound & embarrassingly parallel — batch as
one job-array / multi-worker sbatch, not many tiny jobs. Compute nodes have no internet → stage code + JDK via login node.

## Day-0 checklist (when event config drops) — briefing §5
1. Diff event config vs public; enumerate every changed value/unit/mechanic.
2. Re-validate simulator under new config; fix divergences first.
3. Re-run sweeps under new economics; re-derive MP attack-timing curves.
4. Read event rules end-to-end (submission format/deadline, tiebreakers, replay visibility, **AI-assistance policy**).
5. Submit a safe baseline immediately; iterate upward.

## Status pointer
Live status in `PROGRESS.md`. Experiment ledger in `STRATEGY_LOG.md`.
