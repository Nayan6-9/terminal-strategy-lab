# WORK ORDER — cfr2 edge-hardening + burst-keyed interceptors (fix the REAL Rank-2 losses)

## Roles
The reviewer is planner + INDEPENDENT verifier (cluster only). Read
`STRATEGY_LOG.md` entry #24, `strat_zoo/cfr2_flood/` (current base: false-fire fixed, has interceptor-screen
machinery), `configs/special.json` FIRST. Fork the BASE into **`strat_zoo/cfr2_edge/`**. Working dir
`/Users/your-user/Dev/terminal`. Base = `strat_zoo/cfr2_flood` (already regression-safe on the field).

## The bug (measured, from 4 real losses — see #24)
Our submission loses to ADAPTIVE scout-floods that breach an under-defended SCORING EDGE-TILE, varying the
target to find our gap: side corners **[0,13]/[27,13]** (r1) OR the central channel to the bottom tip
**[13,0]/[14,0]** (r2/r3/r4), 34-40 scouts scoring there. We never breach them (they hold 30 HP) — it is a
pure DEFENSIVE loss: cfr2's fortress leaves a cheap scoring path open and 100+ scouts pour down it. cfr2's
existing flood detector keys on SPARSE opponent defense, so it does NOT fire on these DENSE funnel-flooders.

## HARD CONSTRAINTS from analyzing 6 WINS vs adapter bots (do NOT regress these)
Our WINS are decided by OUR OFFENSE out-breaching them 35-48×; our dense upgraded-turret core shuts out
their demolisher-lines/single-lane rushes (4 of 6 = zero-breach). So:
- **Our scout offense is the win condition — protect it.** Our scouts launch from the bottom-center and
  score via seams like the enemy left-ramp [1,15]/[2,16]/[3,17] and right-flank [16,25]/[17,24]. Before
  sealing ANY tile, VERIFY our own scout route (find_path_to_edge from our spawn) does not use it.
- **NEVER wall our own launch/central channel.** Cover the [13,0]/[14,0] approach with TURRET RANGE only
  (kill enemy scouts pathing there) — do NOT place walls that block our own scout egress from the tip.
- **Cap the interceptor MP bank so it can never gut a scoring turn.** Bank for interceptors ONLY when a
  flood is detected AND we are NOT successfully out-breaching (opp HP not dropping). One win (`...9`) was a
  tiebreak at -2 vs a 99-scout rush — volume floods are real, but our offense margin is thin, so don't
  starve it. Keep the dense turret core intact (don't thin the interior to pay for edge walls).
- **Corner walls on [0,13]/[27,13] must not block our turret firing arcs or our flank scout egress.**

## Fix (all cfg-relative; keep the 36/42 field; validate vs `algos/flood_adaptive` AND the 6-win regression)
1. **Seal the corner edge-tiles.** Guarantee coverage of the extreme edge corners so no immediate side-breach
   exists: e.g. a wall on [0,13]/[1,13] and [27,13]/[26,13] plus a turret whose range covers each corner
   approach. Mirror left/right (symmetry — the opponent hunts the weaker side). Make it part of the core
   build order so it is never skipped once affordable.
2. **Deny the central channel to the bottom tip.** Ensure no clear vertical lane lets scouts reach
   [13,0]/[14,0]: cover the central lower approach with turret coverage (and/or don't leave our own
   spawn-channel wide open when we are NOT attacking). The path to our tip must cross enough turret damage
   to kill a scout (cfg scout HP vs turret dmg).
3. **Burst-keyed interceptor screen (opponent-structure-AGNOSTIC).** Add a detector that fires on the
   universal flood tell — **≥2 large, ~pure-scout enemy bursts + a standing MP bank** — regardless of how
   many structures the opponent has (the real threat is DENSE, so do NOT require sparse defense). On an
   imminent burst, deploy an interceptor screen sized to the wave (cfg scout HP / interceptor dmg) positioned
   to cover OUR CURRENTLY-WEAKEST edge path (compute least-turret-coverage path to each of our edges; screen
   that one). Interceptors kill the flood regardless of which path it takes.
4. **Reactive breach reinforcement (edge AND interior).** Track our own breach tiles (breach history); the
   turn after ANY breach — edge corner, central tip, OR an interior seam — reinforce the area around that
   tile (turret+wall / upgrade covering that path) and prefer it in the interceptor screen placement. This
   also covers the observed non-edge interior seams (e.g. a demolisher/scout mix breaching mid-board at
   ~(7,6)/(23,9)), not just the corners. Keep it cfg-relative and bounded.
5. Keep it SURGICAL and gated so NON-flooders see ~base cfr2 behavior. Do NOT delete offense globally
   (that caused the 19/41 regression). Bank-for-screen only the exact turns a burst is imminent.
6. Correctness: never-forfeit, monotonic deadline off `waitTimeBotSoft` (0.75), stdlib-only, reuse the
   glibc-2.17 `.so`, deterministic seed.

## Acceptance (the reviewer verifies on the CLUSTER, configs/special.json)
- **Beats `algos/flood_adaptive` (the adaptive edge-targeting boss) both sides** — no lethal edge breach;
  we survive/win. AND
- **Full-42 gate ≥ 36/42** (matches the `cfr2_flood` base — no field regression), still beats scout_flood
  and flood_boss, 0 crashes, p99 < 4s. AND
- **OFFENSE-PRESERVATION**: still beats the adapter-family bots in the zoo by out-breaching (do not let the
  edge-hardening or interceptor-banking choke our own scoring). Report our scout-route check proving we did
  not seal our own launch path. HONEST if a target edge stays soft or if offense dropped.

## Report → `strat_zoo/results/cfr2_edge_report.md`.
## Constraints: write ONLY under `strat_zoo/cfr2_edge/`. Reuse (don't modify) `sim/`, `algos/`, `configs/`.
Quick smokes only — the reviewer gates on the cluster vs flood_adaptive + the full 41.
