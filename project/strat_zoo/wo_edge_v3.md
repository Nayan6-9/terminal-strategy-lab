# WORK ORDER — cfr2_edge v3: add a SEAMLESS-defense requirement to the flood gate (recover sebdixon → 36/42)

## Roles
The reviewer is INDEPENDENT verifier (cluster only). Edit IN PLACE under
`strat_zoo/cfr2_edge/`. Read your `_under_scout_flood` in `strat_zoo/cfr2_edge/algo_strategy.py` +
`oracle/flood.py` FIRST. Working dir `/Users/your-user/Dev/terminal`.

## Problem (measured, full-42, configs/special.json)
cfr2_edge v2 = **35/42**. It recovered dwei_zeta_v10, jpaulson_edge5, lostkids_2l — but STILL loses
**sebdixon_gretchen 0-6**, the ONLY remaining regression vs the base cfr2_flood (36/42). sebdixon is a
scout-flooder, but one we can BEAT BY OUT-RACING (cfr2_flood wins it on offense). cfr2_edge's flood-response
fires (correctly detecting the scout flood) and diverts to defense, so we lose the race we would have won.

## Root cause
The gate condition "we are not out-scoring" is a RECENT-WINDOW comparison (`our_breaches <= enemy_breaches`
over ~3 turns). Early on a flooder breaches us before we ramp, so it trips even against a flood we can
out-race. The REAL losses differ in a specific, measurable way: the opponent's defense is **SEAMLESS** — we
score ~0 on them over the WHOLE game (the 6 confirmed losses: cumulative we_scored_on_them = 0,1,4,0,9,0).
Against sebdixon we out-score them substantially. So the missing discriminator is CUMULATIVE seamlessness.

## Fix — add a cumulative "we cannot breach them" (seamless) requirement to `_under_scout_flood`
Keep the existing conditions (pure-scout spend + fresh enemy edge/tip breach). REPLACE/augment the
recent-window race check with a CUMULATIVE seamless test: the flood-response (interceptor screen, lane
reinforcement, reactive breach upgrade) may fire ONLY if, in addition, **we have been unable to breach the
opponent** — cumulative count of OUR scoring breaches on them (breach[4]==1 in on_action_frame, tracked over
the whole game) is ≤ a small cfg threshold (default ~4) AND the game is past an early grace window (e.g.
turn ≥ ~12, so we've had a chance to score). If we HAVE breached them more than the threshold, we are
out-racing → DO NOT fire the flood-response; keep normal cfr2 offense (base behavior). This makes sebdixon
(out-raceable) fall through to base offense while the seamless real floods (we score ~0) still trigger the
defense.

Everything else stays: dense-flood screen decoupled from the jpaulson upgrade latch; screen sizing/placement;
never-forfeit; monotonic deadline; stdlib-only; glibc-2.17 `.so` unchanged; deterministic seed.

## Acceptance (the reviewer verifies on the CLUSTER, configs/special.json)
- **Full-42 = 36/42** — RECOVER sebdixon_gretchen while keeping dwei_zeta_v10/jpaulson_edge5/lostkids_2l and
  the whole field (no NEW regression). 0 crashes, p99 < 4s.
- Still beats scout_flood, flood_adaptive, flood_boss.
- Report: the exact new predicate + confirm the seamless-threshold value and grace turn, and that the real
  6-loss seamless signature (we_score ≤4) still trips it while sebdixon (we out-score) does not.

## Report → `strat_zoo/results/cfr2_edge_v3_report.md`.
## Constraints: edit ONLY under `strat_zoo/cfr2_edge/`. Quick smokes only; The reviewer gates on the cluster.
