# WORK ORDER — cfr2_edge v2: make the flood-response a STRICT SUPERSET (recover 36/42, keep flood hardening)

## Roles
The reviewer is INDEPENDENT verifier (cluster only). Edit IN PLACE under
`strat_zoo/cfr2_edge/`. Read your own `strat_zoo/cfr2_edge/algo_strategy.py` + `oracle/flood.py` +
`strat_zoo/results/cfr2_edge_report.md` FIRST. Working dir `/Users/your-user/Dev/terminal`.

## The problem (measured on the cluster, configs/special.json, full-42 field)
`cfr2_edge` scored **32/42**, a REGRESSION from the base `cfr2_flood` **36/42**. It lost 0-6 to FOUR bots the
base BEATS, with ZERO field gains:
  **dwei_zeta_v10, jpaulson_edge5, lostkids_2l, sebdixon_gretchen.**
Root cause: the new flood-response (burst detector → interceptor screen and/or reactive breach upgrades)
FALSE-FIRES against ordinary scout-using bots — it diverts MP/SP from our winning offense so we stop
out-breaching them and lose. Our wins come from OUR offense; when the flood-response steals resources against
a non-lethal-flooder, we lose the race.

## Fix — gate ALL flood-response on the EXACT loss condition (make it a strict superset of base)
The submission must play EXACTLY like base `cfr2_flood` against the whole field, and add flood-response ONLY
when genuinely under a lethal scout-flood. Define a strict `under_scout_flood` predicate that requires ALL:
1. **Pure-scout aggressor**: cumulative enemy mobile spend is ~all scouts (e.g. ≥90% scouts; demolisher/
   interceptor share ~0). (The 6 real floods were demo=0 intc=0.)
2. **We are actually being edge-breached**: the enemy has scored on us (enemy-owned breach in on_action_frame)
   at an edge/tip tile within the last few turns. If we're not being breached, do NOTHING new.
3. **We are NOT winning the race**: we are not out-scoring them — our recent breaches on them ≤ their breaches
   on us (or opponent HP is ~flat while ours is dropping). If we're out-breaching, KEEP ATTACKING (base
   behavior) — never divert.
Only when `under_scout_flood` holds may cfr2_edge: deploy the interceptor screen, add tip/corner turret
reinforcement, and do reactive breach upgrades. Otherwise it is byte-for-byte base behavior (no screen, no
extra structures, no MP/SP diversion). Keep the interceptor sizing/placement logic you already built; just
gate WHEN it runs.

Additionally: the interceptor screen must still be **decoupled from the jpaulson upgrade-count latch** (the
real floods have ≤2 upgraded structures — the screen must fire on the scout-flood signature regardless of
enemy structure/upgrade count). Verify condition (2)/(3) don't re-introduce an upgrade dependency.

## Correctness
Never-forfeit, monotonic deadline off `waitTimeBotSoft` (0.75), stdlib-only, glibc-2.17 `.so` unchanged,
deterministic seed. Surgical — do not touch the CFR core or the offense.

## Acceptance (the reviewer verifies on the CLUSTER, configs/special.json)
- **Full-42 field ≥ 36/42** — specifically RECOVER all four: dwei_zeta_v10, jpaulson_edge5, lostkids_2l,
  sebdixon_gretchen. 0 crashes, p99 < 4s.
- Still beats scout_flood + flood_adaptive + flood_boss (the existing floods).
- Report: the exact `under_scout_flood` predicate, and a STRUCTURAL self-check — when it fires, confirm the
  deployed defense/screen covers the real loss tiles (turret range over corners [0,13]/[27,13] and the tip
  approach [13,0]/[14,0], interceptors on the breached edge). We cannot reproduce the real top-competitor
  flood in-sim, so this structural coverage + zero field regression is the acceptance bar.

## Report → `strat_zoo/results/cfr2_edge_v2_report.md`.
## Constraints: edit ONLY under `strat_zoo/cfr2_edge/`. Quick smokes only; The reviewer gates on the cluster.
