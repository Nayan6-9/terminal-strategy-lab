# WORK ORDER — SoG-MoE: mixture-of-experts gate over SoG2 (→ strat_zoo/sog_moe)

## Roles
The reviewer is planner + INDEPENDENT verifier (runs the widened 15-bot
gate via `tools/run_gate.py`; you do NOT self-grade). Read **`strat_zoo/moe_experts.md`** (the expert
catalog — this is your spec), `strat_zoo/SPEC.md`, and `strat_zoo/results/sog2_report.md` FIRST.
Working dir `/Users/your-user/Dev/terminal`. Target: **`strat_zoo/sog_moe/`** (copy `strat_zoo/sog2/`
first; leave the verified `sog2/` untouched).

## Context
`sog2` = anytime GT-CFR-lite + heuristic CVPN + a **pluggable expert hook** (`oracle/experts.py`:
`ExpertSet(name, matcher, forward_modes)` + `register_expert_set` + fail-closed `resolve_expert_set`).
It ships `all/fortress/aggressive/reactive/economy` and per-strat domain restriction
(`experts.restricted=true`), verified p99 147.8ms, 12/24 (6/6 baseline+starter, 0/6 edge5/hard5).
Now turn that substrate into a real **MoE**: concrete experts from OSS winners + a per-turn gate.

## Task
1. **Build the experts** (from `strat_zoo/moe_experts.md`) as registered `ExpertSet`s with real
   macro-action domains + `forward_modes`:
   - Offensive: `siege` (O1 demolisher-line), `scout_rush` (O2), `siege_flanked` (O3 coupled to gap).
   - Defensive: `maze` (D1 — you MUST synthesize the wall layout and validate pathing with the fast
     sim; the legacy "9-11-13" tiles are NOT in the source), `funnel_v` (D2), `reactive` (D3, fill
     with the frumblesnatch most-common-breach → path-trace → reinforce algorithm), `adaptive_gap`
     (D4 snorkeldink weak-flank funnel — this is the archetype hard5 LOSES to; building it should
     help us recover snorkeldink/owenz/mymg on the gate).
   - `economy` = self-disabling stub (our config has no Factory — detect via `cfg` and no-op).
   - **Config-relative, never hardcode.** Add a `revalidate(cfg)` that recomputes every coordinate's
     legality and every threshold (MP wave sizes, SP budgets) from the live config. Note our config:
     Turret range 2.5 (NOT legacy 3.5) → demolisher outrange gap is larger; Wall hp 60.
2. **The MoE gate (default = G3 simulate-and-score):** each turn, (a) build the admissible expert
   shortlist from public-state features (front-row density, enemy flank asymmetry, rush detection,
   our MP band), (b) for each shortlisted expert run SoG2's **domain-restricted** bounded rollout and
   score it with `G3-score = 3.5×units_reaching_enemy_base + cores_damage_dealt` blended with the CVPN
   value, (c) pick argmax and commit its plan. Under deadline pressure fall back to **G1** (the
   starter hard-gate: turn<5 stall → front-density>10 ? siege : scout_rush) as a cheap prior. Keep
   G2's MP-band randomization available as an optional exploration flag (default off, deterministic).
3. **Bcounded + never-TLE:** reuse sog2's telemetry + monotonic deadline + Unix-alarm reserve. The
   gate's per-expert rollouts MUST share the single turn budget (anytime: return best-scored expert so
   far at the deadline). Instrument: per-turn chosen expert, #experts scored, expansions, latency
   p50/p95/p99/max. Absolute: **p99 turn < 8s**, 0 timeouts even under 4-worker contention.
4. **Determinism + never-forfeit:** fixed seed; empty admissible set must fall back to `fortress`
   (never an empty-domain forfeit — sog2's restrict() already fails closed; keep that invariant).

## Acceptance (the reviewer verifies on the widened 15-bot gate via `tools/run_gate.py strat_zoo/sog_moe`)
- **Beats sog2's field coverage**: sog2 wins 6/6 baseline+starter but 0 on the strong field. sog_moe
  must **win strictly more of the 15-bot widened gate than sog2** (target: recover at least the
  adaptive-funnel family — snorkeldink and/or owenz/mymg — via the `adaptive_gap`+`maze` experts),
  0 crashes/timeouts, **p99 < 8s** (report the full per-opponent table + latency + per-turn chosen-expert
  histogram). Honest if the gate helps some matchups but costs others (non-transitivity may bite — say so).
- The gate must be **inspectable**: log which expert was chosen each turn and why (the scores), so the
  verifier can confirm the gate is actually switching (not collapsing to one expert every game).

## Report → `strat_zoo/results/sog_moe_report.md`: expert list + domains, the gate algorithm + G3-score
wiring, the per-turn chosen-expert histogram on 2-3 representative opponents, latency/expansion table,
and the widened-gate self-run (the reviewer re-verifies independently).
## Constraints: write ONLY under `strat_zoo/sog_moe/`, `strat_zoo/results/`. Reuse (don't modify)
`sim/`, `algos/`, `strat_zoo/sog2/`. Read stats from `cfg`; validate all geometry with the fast sim.
