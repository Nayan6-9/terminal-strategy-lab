# WORK ORDER — cfr2_snork: add an anti-snorkeldink counter to the 14/15 cfr2 → strat_zoo/cfr2_snork

## Roles
The reviewer is planner + INDEPENDENT verifier (gates on the REAL config
via the CLUSTER, never locally). Read `strat_zoo/SPEC.md`, `configs/special.json`, `STRATEGY_LOG.md`
entry #23h (the snorkeldink hard-counter analysis) FIRST. Working dir `/Users/your-user/Dev/terminal`.
Target: **`strat_zoo/cfr2_snork/`** (fork `algos/cfr2_tune/` — it's the CMA-ES-retuned cfr2 that scores
**14/15 on the special config, losing ONLY snorkeldink_v3_3 0-6**). Keep everything that makes it 14/15;
add ONLY an anti-snorkeldink mechanism. Leave cfr2_tune untouched.

## The one loss to fix
`cfr2_tune` is 14/15 (full-budget, n=3, decisive 6-0 everywhere) but loses `algos/zoo/snorkeldink_v3_3`
**0-6**. snorkeldink is the adaptive-funnel bot: it scores enemy left-vs-right defense (weights wall=1,
turret=6), opens its funnel toward YOUR WEAKER flank, reassesses every 4 turns, and floods
demolishers/shielded-scouts through the opening. It beat even hard5's fortress. The counter (from #23h):
**a SYMMETRIC/mirrored defense so there is no weaker flank to exploit**, + detect the flank-opening and
reinforce the targeted lane. Under special.json turrets are range-4.5 (dominant) so a symmetric
upgraded-turret wall on both flanks should deny snorkeldink its opening.

## Task
1. **Symmetrize the fortress** so left/right defensive value is equal (snorkeldink's flank-score picks the
   weaker side — make them equal so it can't find a soft flank). Config-relative; mirror any asymmetry.
2. **Detect + counter the funnel:** when the opponent's breach/damage concentrates on one flank
   (snorkeldink's signature), reinforce that lane (upgraded turret + wall) and/or interceptor-screen it.
   Reuse cfr2's existing reactive/interceptor machinery; size it config-relative (cfg interceptor damage).
3. Change NOTHING that isn't about beating snorkeldink — the other 14 matchups must stay wins. This is a
   surgical addition, not a re-tune.
4. Correctness: never-forfeit, monotonic deadline (soft 10s → budget off cfg `waitTimeBotSoft`),
   stdlib-only (no numpy), reuse the glibc-2.17 `.so`. Deterministic seed.

## Acceptance (the reviewer verifies on the CLUSTER, 15-bot gate under configs/special.json, n=3)
- `cfr2_snork` **beats snorkeldink_v3_3** (both sides) AND keeps all 14 other wins → **15/15**, 0
  crashes/timeouts, p99 < 8s. Report your design + which mechanism cracked snorkeldink. **HONEST if
  snorkeldink stays unbeaten** (it's a proven nemesis) — then cfr2's 14/15 stands and this is a documented
  negative result. Do NOT run heavy local games (a couple of quick smokes only); The reviewer gates on the cluster.

## Report → `strat_zoo/results/cfr2_snork_report.md`.
## Constraints: write ONLY under `strat_zoo/cfr2_snork/`, `strat_zoo/results/`. Reuse (don't modify)
`sim/`, `algos/`, `configs/`.
