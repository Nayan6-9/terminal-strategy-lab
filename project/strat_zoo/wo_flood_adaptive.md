# WORK ORDER — build `algos/flood_adaptive`: an ADAPTIVE edge-targeting scout-flooder (sparring boss)

## Roles
The reviewer is planner + verifier. Read `algos/scout_flood/algo_strategy.py`
(the simple flooder skeleton to build on), `configs/special.json` FIRST. Working dir
`/Users/your-user/Dev/terminal`. Write ONLY under `algos/flood_adaptive/`.

## Why (evidence from 4 real losses of our live submission)
Our submission (cfr2) BEATS every simple/center-spawn flooder we build (scout_flood 6-0, a replay bot 12-0),
but LOSES 4 real games to adaptive scout-flooders. Ground truth from the replays: the opponent floods
scouts down whichever SCORING PATH our fortress leaves open, and it VARIES per game to find the gap:
- r1: breaches at the SIDE corners [0,13]×21 and [27,13]×11.
- r2/r4: breaches at the CENTRAL bottom tip [14,0]×34-40.
- r3: [14,0] + lower-right [18,4]/[19,5].
The opponent also keeps a real defense (we never score on it — it holds 30 HP). The missing ingredient in
our sparring field is ADAPTIVITY: a flooder that scans OUR live defense and aims the flood at our weakest
edge. Build it so we can reproduce the loss and harden against it.

## Spec — `algos/flood_adaptive/`
1. **A real, economical defense** (unlike scout_flood's 2-turret shell): a compact funnel/fortress with a
   handful of turrets + walls (+ optionally 1-2 supports) so the challenger canNOT breach it quickly — the
   game must last 30+ turns so repeated floods accumulate. Keep it cheap enough to still bank heavy MP.
2. **Adaptive edge-targeting flood** (the core): bank 2-3 turns, then release ALL affordable scouts from the
   spawn tile whose scout PATH to a scoring edge crosses the FEWEST of the challenger's live turrets.
   - Consider ALL legal own back-edge spawn tiles (both corners AND center), not just center.
   - For each candidate, compute the static scout path (use gamelib find_path_to_edge) and sum the enemy
     turret damage along it (config-relative, like scout_flood's `_path_turret_damage`); pick the min-damage
     path that actually REACHES an enemy edge tile (a scoring path), preferring paths that reach a corner
     [0,13]/[27,13] or the tip [13,0]/[14,0] where our fortresses are typically thin.
   - This makes it hunt the open corner/central channel exactly like the real opponent.
3. **Probe + escalate**: track which target edge the last wave reached; if the challenger reinforces that lane
   (path damage rises), switch to the next-weakest edge next wave. Alternate sides to force a symmetric fix.
4. **(Optional, if cheap) support-shield** the wave: a support near the spawn so scouts get +shield and
   survive one extra turret shot — reproduces the real opponent's staying power. Config-relative
   (support.shieldPerUnit); skip if it forces overreach.
5. Deterministic (no RNG), stdlib-only, never-forfeit, monotonic deadline off `waitTimeBotSoft` (0.75 frac).
   It is an OPPONENT, not a submission — no need for the sim `.so`; pure gamelib is fine.

## Acceptance (the reviewer verifies on the CLUSTER, configs/special.json)
- `flood_adaptive` **BEATS base `algos/cfr2_tune` on at least one side** (reproduces the real weakness —
  reaches our edge for a lethal breach), 0 crashes, p99 < 4s. If it can't beat cfr2, report the closest it
  got (max damage dealt, which edge) — that's still the diagnostic we need.

## Report → `strat_zoo/results/flood_adaptive_report.md`.
## Constraints: write ONLY under `algos/flood_adaptive/`. Reuse `algos/scout_flood/gamelib`. No heavy local
games (quick smokes only); The reviewer gates on the cluster.
