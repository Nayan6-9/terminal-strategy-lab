# WORK ORDER — push CFR: recover jpaulson + strengthen (→ strat_zoo/cfr2)

## Roles
The reviewer is planner + INDEPENDENT verifier (runs the widened gate; you
do NOT self-grade). Read `strat_zoo/SPEC.md` + `strat_zoo/RESULTS.md` FIRST. Working dir
`/Users/your-user/Dev/terminal`. Target: **`strat_zoo/cfr2/`** (copy `strat_zoo/cfr/` first; leave the
verified `cfr/` untouched).

## Context
`strat_zoo/cfr` (matrix-game CFR+ mixed policy) **beats our submission hard5 6-0** (confirmed) but is
NON-TRANSITIVE: it **loses jpaulson_edge5 2-0**, which hard5 wins via its dedicated anti-jpaulson gate.
Goal: keep the hard5-beating strength AND recover the jpaulson family, so CFR beats the widened gate.

## Task
1. **Anti-jpaulson as a first-class CFR macro:** port hard5's anti-jpaulson response — the gated interceptor
   screen + channel turrets (`algos/search_v8_l00_hard5/algo_strategy.py` `_anti_cannon_turn` +
   `oracle/params.json` jpaulson block, and the `up>=11 AND dumps>=3 @turn<=21` detector in
   `_update_jpaulson_detection`) — as a CFR ROW (macro-action) AND add the jpaulson cannon as a strong
   THREAT COLUMN, so CFR *mixes into* the interceptor defense when it faces the cannon. The detector can
   also bias the prior. Verify CFR now beats jpaulson_edge5 without losing to spf51 (up~7, don't over-fire).
2. **Strengthen within budget:** more CFR+ iterations / better value scaling if it improves ranking, but
   keep **p99 turn time < 5s** (well under 15s) — instrument and report p50/p99/max turn time.
3. Keep it deterministic (fixed seed) and never-forfeit.

## Acceptance (the reviewer verifies on the widened 15-bot gate)
- `cfr2` beats jpaulson_edge5 (both sides) AND still beats hard5 (both sides), 0 crashes/timeouts, p99 < 5s.
- Report the FULL `params.json` diff vs `cfr/`, the anti-jpaulson wiring, and turn-time stats. Honest if the
  jpaulson fix costs the hard5 win (non-transitivity may bite — say so).

## Report → `strat_zoo/results/cfr2_report.md`.
## Constraints: write ONLY under `strat_zoo/cfr2/`, `strat_zoo/results/`. Reuse (don't modify) `sim/`, `algos/`.
