# WORK ORDER — turret5: a turret-4.5-native fortress agent for the special config → strat_zoo/turret5

## Roles
The reviewer is planner + INDEPENDENT verifier (gates on the REAL config via
`tools/run_gate.py <agent> --config configs/special.json`; you do NOT self-grade). Read `strat_zoo/SPEC.md`,
`configs/special.json` (the EXACT special-competition config, replay-verified), and
`docs/special_config_adaptation.md` FIRST. Working dir `/Users/your-user/Dev/terminal`. Target:
**`strat_zoo/turret5/`** (fork `algos/search_v8_l00_hard5/` — reuse its search/sim/safety/never-forfeit;
retune the STRATEGY + value for the turret-4.5 meta). Leave hard5 untouched.

## The special-competition meta (all stats read from cfg — NEVER hardcode)
`configs/special.json` (replay-verified): **Turret range 4.5** (upgrade 3.5, dmg 5→16, HP 75), Wall HP 40
(upgrade 120), **Support HP 30** shield 2/range 2.5 (upgrade 4/range 7/+0.3Y), Demolisher cost 2 dmg 6,
Interceptor dmg 15, refund 0.75-0.8, turnsRequiredToRemove 1, timing soft 10s/hard 40s.
**Turret range 4.5 is the dominant fact**: turrets now OUTRANGE scouts (3.5) and MATCH demolishers (4.5),
so a dense UPGRADED-turret fortress is the strongest structure on the board. hard5 (tuned for the old
range-2.5 weak turret) UNDER-builds turrets and scores only 4/15 on this config. Your job: an agent whose
value + build policy treat turrets as the primary defensive asset.

## Task
1. **Value: make turrets primary.** In `oracle/value.py`/`params.json` `struct_coeff` (currently
   turret=[2.0,12.0], wall=[3.3905,6.0]), raise turret base+upgraded coefficients well above walls; walls
   are cheap funnel/chip-blockers now (HP 40). Reward UPGRADING turrets early (range 3.5 focused + dmg 16).
   All config-relative (scale off cfg turret range/damage where possible).
2. **Fortress geometry for range 4.5.** Turrets no longer need to hug the front — at range 4.5 a turret
   covers far more tiles. Build a layered upgraded-turret killzone with walls funneling attackers through
   it. Symmetric (no exploitable flank). Config-relative placement.
3. **Offense adapted to turret walls + cheaper demolishers.** Shielded-scout cannons work again (support
   HP 30 survives to shield); demolishers are cheap (2 MP) but turrets (range 4.5) shred them — so offense
   must overwhelm or exploit a funnel. Keep the interceptor screen but size it config-relative to cfg
   interceptor DAMAGE (15 now vs the 20 hard5 assumed → needs ~1.33× units; see the fix in
   `algos/search_v8_l00_hard5/algo_strategy.py` interceptor block — `intercept_dmg_ref`).
4. **Correctness:** never-forfeit + monotonic deadline (soft is now 10s → budget off cfg
   `waitTimeBotSoft`), stdlib-only (no numpy), reuse the glibc-2.17 `.so`. Deterministic seed.

## Acceptance (the reviewer verifies on the 15-bot gate under configs/special.json)
- `turret5` runs 0 crashes/timeouts under special.json, p99 turn < 8s. **Beats hard5's 4/15 on the real
  config by a clear margin** (target ≥ 9/15; the more the better). Report your own field run + the
  build/value diff; The reviewer's independent gate is authoritative. Honest about which archetypes it still loses.

## Report → `strat_zoo/results/turret5_report.md`.
## Constraints: write ONLY under `strat_zoo/turret5/`, `strat_zoo/results/`. Reuse (don't modify) `sim/`,
`algos/`, `configs/`. Gate ONLY under `configs/special.json` (the special ruleset).
