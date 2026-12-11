# CONSULT — strategic call on the SP-hoard fix (you = 5.6 sol, PI/expert advisor)

You are advising, NOT coding. Read STRATEGY_LOG.md (entries #24-#27), strat_zoo/results/*report*.md, and this
brief. Give a crisp strategic recommendation. Working dir /Users/your-user/Dev/terminal.

## Situation
We run a live Terminal (C1 tower-defense) submission `1c` = cfr2 (a CFR-search Python fortress bot; heavy
sim already in Rust; 3.75s/turn watchdog; real container = 1 CPU / 3.5GB). We fell rank 2 -> 5.

Confirmed from ~14 real loss replays (exact HP=breach accounting):
- MOST losses (8/10 early, 3/4 later): adaptive PURE-SCOUT floods breaching our under-defended SCORING
  EDGE tiles (corners [0,13]/[27,13], central tip [14,0]). We fixed this ("v3" = 37/43 on our 43-bot zoo,
  clean strict-superset): a dense-flood interceptor screen (MP) gated on a strict seamless-flood signature.
  v3 is packaged/validated and SAFE TO SHIP.
- A DEEPER bug the user spotted: we HOARD structure points (SP) — up to 72-128 SP idle — while being
  breached, instead of building/upgrading defense (our fortress is a FIXED plan; once built, no candidate
  spends surplus SP). SP funds defense, MP funds offense; they are SEPARATE (spending SP never costs offense).

## The measurement problem (the crux)
Every attempt to SPEND the surplus SP on defense either regresses our zoo field or can't be validated:
- The zoo opponents DON'T breach us (cfr2 wins them by out-racing on offense). So on the zoo, extra defense
  is wasted and any turret UPGRADE (range 4.5->3.5 tradeoff) LOSES coverage -> regression. Brute-forced
  variants: aggressive-upgrade 10/15, wall-tank 11/15, second-ring 12/15, base-density 13/15 (tie), baseline
  13/15 — NONE improved.
- The SP-fix's REAL benefit is only vs the STRONG real floods, which are NOT in our zoo, and we CANNOT build
  a synthetic bot that breaches cfr2 (4 attempts failed — cfr2's gaps only open under real top-tier pressure).
- A cheap geometry-safe densifier (terra) that adds pre-vetted turrets = 34/44 (regressed 5 via geometry +
  1 timeout). Upgrade-only avoids geometry regression but the range tradeoff can lose coverage.

## The question
Given we CANNOT measure the SP-fix's upside on our zoo and every spend-SP attempt risks a measurable
field regression: what is the optimal strategy? Options (critique + pick, or propose better):
(A) Ship v3 alone (accept the SP-hoard; simplest, zero regression risk).
(B) Ship v3 + a provably geometry-NEUTRAL densifier (base turrets only, range 4.5 preserved, pre-vetted
    tiles that don't reroute offense; spends the hoard on faith it helps vs real floods, neutral on zoo).
(C) Invest in a faithful strong-flood boss / better eval oracle first, then optimize with measurement.
(D) Something else (e.g., a targeted fix that only spends SP when actually edge-breached, so it's a no-op
    on the zoo but active vs real floods — matching the v3 flood-signature gate).

Consider: we're bleeding rank NOW; regression risk is real; the SP-hoard is logically a real weakness but
unmeasurable; we have infinite cheap spark compute for brute-force + a cluster. Give a decisive
recommendation with reasoning, the single highest-value next action, and how to de-risk it.

## Output → strat_zoo/results/sol_strategy.md (recommendation + reasoning + next action).
