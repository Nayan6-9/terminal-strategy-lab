# WORK ORDER — fix cfr2_flood's false-fire regression (keep the 16-0, recover the field)

## Roles
The reviewer is planner + INDEPENDENT verifier (cluster gates, never local).
Read `strat_zoo/cfr2_flood/oracle/flood.py`, `strat_zoo/cfr2_flood/algo_strategy.py` (flood section
~L242-360), `configs/special.json` FIRST. Working dir `/Users/your-user/Dev/terminal`. Edit IN PLACE
under `strat_zoo/cfr2_flood/`.

## What happened (measured on the cluster, configs/special.json)
`cfr2_flood` **beats the scout flooder 16-0** (great) BUT **regressed the full 40-bot field to 19/41** —
it now LOSES 0-6 to 21 bots the base cfr2 BEAT (jpaulson_main/border, lostkids_2l, simon_5_5,
midwest_funnel, snorkeldink, etc.). Root cause = the flood detector FALSE-FIRES, and the blanket
"suppress ALL offense" turns each mis-detection into a 0-6 loss (we bank MP and never attack).

### Why it false-fires (in oracle/flood.py)
- `wave_estimate().banked` = opp_mp ≥ 2× income → true for ANY bot banking (fortress bots banking for
  cannons, anyone mid-build).
- `low_structure_investment` checks only THIS TURN's added SP → a fortress bot that finished building
  adds ~0 SP and passes as "quiet build" despite having ~25 structures.
- `confirmed_signature` latches on `observed_waves >= 1` → any bot that ever threw ONE scout wave.
- Net: nearly the whole field trips it → offense suppressed → 0-6.

## Fix — two changes, both required
### 1. Make the signature key on the PURE-FLOODER shape (cumulative, not per-turn)
A real flooder keeps a TINY fixed defense and spends ~everything on scouts, repeatedly. Require ALL of:
- **Low CUMULATIVE enemy structure investment**: opponent's total structures (count and/or SP-value of
  `board.opp_structs`) is far below a normal defense — e.g. below a cfg-relative fraction of what their
  cumulative SP income could have built, or an absolute low count. This ALONE excludes every
  fortress/funnel/adaptive bot (they have many structures). This is the key missing gate.
- **Scout-dominant mobile history**: the opponent's observed mobile spawns are ~entirely scouts (track
  demolisher/interceptor/PI counts from action frames; if they meaningfully use non-scouts, NOT a pure
  flooder).
- **Repeated flood**: `observed_waves >= 2` (raise `detect_min_prior_waves` default to 2), OR a genuine
  high bank (≥ ~3× income) with the low-structure + scout-dominant gates already true.
- Keep `banked` + `quiet_build`, but `quiet_build` must reflect the CUMULATIVE low-structure fact above,
  not just this turn's SP.

### 2. Stop the blanket offense suppression from causing losses
The interceptor SCREEN is the fix — keep it. The problem is the collateral. When flood mode is active:
- Do NOT globally zero out offense. Prefer: keep normal cfr2 offense/build, and ADD the reactive
  interceptor screen (+ at most a light, path-safe lane reinforcement) sized to the imminent wave. Only
  divert MP to the screen to the extent needed to survive the wave — never suppress to the point of never
  attacking. If banking is retained at all, cap it (e.g. only skip a poke the exact turn a wave is
  imminent, not persistently), and make the lane walls path-safe (must not break our own scout path or
  our normal fortress geometry).
- Net goal: against a NON-flooder the agent must play EXACTLY like base cfr2 (no behavior change);
  against a true flooder it deploys the screen and survives.

Everything cfg-relative (no hardcoded stats). Keep never-forfeit, monotonic deadline off `waitTimeBotSoft`
(0.75 → 3.75s), stdlib-only, the glibc-2.17 `.so`, deterministic seed.

## Acceptance (the reviewer verifies on the CLUSTER, configs/special.json)
- **Keeps 16-0 (or ≥ decisive win both sides) vs `scout_flood`.**
- **Full-41 gate ≥ base cfr2_tune's score on the identical gate** (the reviewer is measuring cfr2_tune's baseline
  now; target ≈ 34-36/41). NO 0-6 losses to jpaulson_main/border, lostkids_2l, simon_5_5, midwest_funnel,
  snorkeldink that base cfr2 wins. 0 crashes, p99 < 4s.
- Report the exact signature predicate + why it now excludes fortress/funnel/adaptive bots. HONEST if a
  matchup is still soft.

## Report → `strat_zoo/results/cfr2_flood_fix_report.md`.
## Constraints: edit ONLY under `strat_zoo/cfr2_flood/`. Reuse (don't modify) `sim/`, `algos/`, `configs/`.
Quick smokes only — NO heavy local games (the reviewer gates on the cluster).
