# WORK ORDER — FIX the SP-hoard: never sit on defense points while breachable (cfr2_edge in place)

## Roles
The reviewer is INDEPENDENT verifier (cluster only). Edit IN PLACE under
`strat_zoo/cfr2_edge/`. Read `oracle/enumerator.py` (`defense_atoms` L130, `_reactive` L101, `_skeleton`),
`algo_strategy.py` (candidate selection, ~L340), `oracle/value.py`, `configs/special.json` FIRST. Working
dir `/Users/your-user/Dev/terminal`.

## The bug (found in a live loss, replay 6-2-2026-17-29-4 — we are P1, we LOSE)
From the first breach (turn 23) onward our bot **HOARDS SP**: it climbs 12 → 41 → 50 → 60 → **72 unspent SP
by t35** while the opponent breaches us **29× at (27,13)** and we die. The opponent keeps SP low (spends it
on 79 turrets); we sit on 50-72 free defense points and DO NOT build defense at the breach. Root cause: the
defense candidates (`defense_atoms`) are a FIXED fortress skeleton, anchors, a bounded per-breach reactive,
or empty — once the skeleton is built there is NO candidate that spends surplus SP on more defense, so the
search hoards. (Also: `_reactive`'s diamond-snap `px=min(max(px,13-py),14+py)` pushes a corner-breach
turret INWARD to ~(25,11), so it doesn't even cover the (27,13) corner it's reacting to.)

## Fix — guarantee surplus SP is spent on defense where we're breached (never hoard)
1. **Diagnose first (briefly, in the report):** confirm whether `self.scored_on`/breaches actually contains
   the enemy breach tiles this game (P1: breach[4]==2 = enemy), whether the `reactive` atom is generated and
   why the search doesn't pick a spend-down plan, and whether the fortress tiles are already occupied.
2. **Add a surplus-SP defensive densifier** (the core fix): after the search commits its plan for the turn,
   if we still hold SP above a small reserve AND (we have recent enemy breaches OR a measurably weak lane),
   GREEDILY build additional turrets (+ their covering walls, + upgrades) until SP is ~exhausted (leave only
   `sp_reserve`). Placement priority: (a) tiles whose turret RANGE actually covers our recent breach tiles
   (fix the corner case — a (27,13) breach needs a turret within range of (27,13), e.g. (26,12)/(25,13)
   area, NOT snapped uselessly inward); (b) the weakest lane by least turret coverage; (c) upgrade existing
   turrets on those lanes. Config-relative (turret range/cost/HP from cfg). MUST NOT wall our own scout
   launch tiles [13,0]/[14,0] or block our offense path (verify with find_path_to_edge). This runs on EVERY
   turn we hold surplus SP — it is a standing guarantee, not gated on the flood signature.
3. Keep it deterministic, sim==live consistent (if a post-search sweep risks desyncing the scored plan,
   instead add it as a first-class defense atom/candidate that the search can pick — whichever keeps
   scoring honest). Never-forfeit, monotonic deadline, stdlib-only, glibc-2.17 `.so` unchanged.

## Acceptance (the reviewer verifies on the CLUSTER, configs/special.json)
- **No SP-hoard**: in games where we are breached, our end-of-turn SP stays near `sp_reserve` (we spend it
  on defense) instead of climbing to 40-70. (Report SP-over-turns from a smoke vs a fortress-flooder.)
- **Full-42/43 field ≥ 37** (no regression vs current cfr2_edge), still beats scout_flood/flood_adaptive,
  0 crashes, p99 < 4s. This is the hard gate — surplus-SP defense must not weaken our winning matchups.
- Report the placement logic + SP-spend trace + the field score.

## Report → `strat_zoo/results/cfr2_edge_spendsp_report.md`.
## Constraints: edit ONLY under `strat_zoo/cfr2_edge/`. Quick smokes only; The reviewer gates on the cluster.
