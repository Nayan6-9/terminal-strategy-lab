# WORK ORDER — `algos/flood_wall`: a SEAMLESS-WALL, HIGH-VOLUME adaptive scout-flooder (the real boss)

## Roles
The reviewer is planner + verifier. Read `algos/flood_adaptive/algo_strategy.py`
(has the adaptive lane-scan — reuse it) FIRST. Working dir `/Users/your-user/Dev/terminal`. Write ONLY
under `algos/flood_wall/`. This is an OPPONENT/sparring bot, NOT a submission.

## Why (measured)
Our submission cfr2 BEATS every flooder we've built (scout_flood, flood_boss, flood_adaptive all score ~0 —
cfr2 holds 30 HP). But it LOST 4 real games to scout-floods AND a real 99-scout rush drove us to -2 HP
(won only on tiebreak). The gap = the synthetic bots can't (a) SURVIVE cfr2's offense long enough to bank a
big wave, and (b) generate the VOLUME (60-99 scouts) that saturates cfr2's turrets and breaches our edge.
cfr2 easily eats 15-20 scout waves; it drowns under 60-99. Build a bot that reproduces that.

## Spec — `algos/flood_wall/`
1. **SEAMLESS defense (the key):** build a COMPLETE, gap-free front wall across your front row plus a
   second staggered layer, backed by turrets, so cfr2 has NO seam to exploit and scores ~0 on you. cfr2 wins
   its games by finding a one-tile seam ([1,15]/[2,16]/[3,17] ramps) and grinding it — deny that: the wall
   must be continuous (no single-tile gap), and repair/rebuild any wall cfr2's demolishers break, every turn,
   BEFORE spending mobile points. Survive 40+ turns. All cfg-relative (wall HP/cost).
2. **MAX-VOLUME banked floods:** bank mobile points for MANY turns (aim for waves of 40-70+ scouts, not
   15-20). Fire when the bank buys a saturating wave (e.g. ≥ ~1.5x the number of turret-shots cfr2 can
   deliver on the path). Reuse flood_adaptive's adaptive lane scan to aim each wave down cfr2's
   least-turret-damage path to a SCORING EDGE (corner [0,13]/[27,13] or the central tip), switching edges
   when one hardens. Oversized `attempt_spawn(scout, spawn, 1000)`; engine caps it.
3. Deterministic, stdlib-only, never-forfeit, monotonic deadline off `waitTimeBotSoft` (0.75). Pure gamelib
   (no sim `.so` needed). Reuse `algos/flood_adaptive/gamelib`.

## Acceptance (the reviewer verifies on the CLUSTER, configs/special.json, vs base `algos/cfr2_tune`)
- `flood_wall` **lands real breaches on cfr2's scoring edge** (ideally BEATS cfr2 on ≥1 side, but the primary
  bar is: it survives 30+ turns AND scores ≥10 breaches on cfr2's edge — enough to be a real defensive test).
  Report breaches-on-cfr2 count + which edge + survival turns. 0 crashes, p99 < 4s. HONEST about volume
  achieved. If cfr2 still shuts it out, report the max wave size reached + where the scouts died.

## Report → `strat_zoo/results/flood_wall_report.md`.
## Constraints: write ONLY under `algos/flood_wall/`. Reuse `algos/flood_adaptive/`. Quick smokes only.
