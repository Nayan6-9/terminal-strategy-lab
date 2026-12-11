# WORK ORDER — anti-scout-flood: (1) a scout-flood sparring bot, (2) fix cfr2's flood defense

## Roles
The reviewer is planner + INDEPENDENT verifier (gates on the CLUSTER, never
locally — the harness leaks 100%-CPU orphans). Read `strat_zoo/SPEC.md`, `configs/special.json` FIRST.
Working dir `/Users/your-user/Dev/terminal`.

## Context: our LIVE Rank-2 submission (`algos/cfr2_tune`, packaged as `1c`) LOSES to a mass-scout flood
Analysis of 3 real competition losses (all on `configs/special.json`): the opponent banks MP and releases
**~100+ scouts in waves** (nothing else). Each wave chips through our walls/turrets (scout does 2 to
structures) AND breaches our edge (−1 HP each). We build a solid fortress (~21 turrets, 29 walls) but
**deploy only ~4 interceptors the entire game** — because our interceptor screen is gated behind the
anti-CANNON (jpaulson) detector, which does NOT fire against a pure scout flood. Interceptors do 15 dmg
(the anti-mobile unit); 4 can't stop 100 scouts. We also keep spending MP on offense that never scores
(opponent stays at 30 HP). We die ~turn 31.

## SMOKING GUN (4th loss replay, confirms the diagnosis — timing matters)
P2 banks MP then bursts scout waves at t1:8, t7:16, t11:15, t18:20 (pure scouts). We deploy interceptors
ONLY at t0 (4 units, opening) and NEVER react to the t7/t11/t18 waves → each wave breaches an undefended
edge (−11/−7/−14 HP) → dead t18. THE FIX MUST FIRE PER-WAVE: at the START of our turn, when enemy MP is
banked high (≥ ~2× their per-turn income, or ≥ a cfg-relative threshold that buys a damaging wave), the
opponent will likely RELEASE this turn — deploy the interceptor screen THAT SAME turn (our deploy phase
resolves in the same action phase as their scouts). Not a one-time t0 screen — a recurring reactive screen
every turn the flood signature is hot. Interceptors must be POSITIONED where the scout lane feeds our edge.

## Task
### Part A — `algos/scout_flood/` (a sparring bot mimicking the opponent, for tuning/testing)
A simple, deterministic bot: minimal cheap defense (a few turrets/walls), **bank MP for 2-3 turns, then
release ALL affordable scouts** (`attempt_spawn(PI, best_lane, 1000)`) from the least-turret-damage
back-center lane ([13,0]/[14,0]), repeat. Config-relative (read scout cost from cfg). This reproduces the
~100-scout flood. Keep it stdlib-only + never-forfeit. It is an OPPONENT, not a submission.

### Part B — `strat_zoo/cfr2_flood/` (fork `algos/cfr2_tune`; add flood defense, keep the 36/40 strength)
1. **Scout-flood detector** (independent of the cannon detector): flag when the opponent is banking MP
   with scout-heavy, low-structure-investment behavior (e.g. enemy MP well above income for its turn,
   few new enemy structures, prior-turn scout waves observed). Config-relative thresholds.
2. **On flood detection, deploy a LARGE interceptor screen** sized to the incoming wave — count derived
   from enemy banked MP / scout cost and our interceptor damage (cfg), placed on the scouts' path
   (least-damage lane feeds toward our edge). This is the anti-mobile counter. ALSO reinforce/upgrade
   turrets on the threatened lane and prefer WALL+TURRET density over offense.
3. **Stop wasting MP on non-scoring offense vs a flooder**: when flood is active AND we haven't breached
   the opponent recently, BANK MP for the interceptor screen instead of committing scouts/demolishers.
4. Change NOTHING else — the 36/40 zoo strength + 14/15 gate must hold. Surgical addition gated on the
   flood signature. Reuse cfr2's existing interceptor machinery; size everything from cfg (no hardcoded stats).
5. Correctness: never-forfeit, monotonic deadline off `waitTimeBotSoft` (5s → ~3.75s budget), stdlib-only,
   reuse the glibc-2.17 `.so`, deterministic seed.

## Acceptance (the reviewer verifies on the CLUSTER under configs/special.json)
- `cfr2_flood` **beats `scout_flood` both sides** (survives the flood — even a survive-to-100 tie beats a
  loss, but aim to win), AND holds the full-40 zoo (≥ cfr2's 36/40) + 15-gate (≥14/15), 0 crashes, p99<4s.
  Report the design + the cluster gate. Honest if the flood defense costs other matchups.

## Reports → `strat_zoo/results/{scout_flood,cfr2_flood}_report.md`.
## Constraints: write ONLY under `algos/scout_flood/`, `strat_zoo/cfr2_flood/`, `strat_zoo/results/`.
Reuse (don't modify) `sim/`, `algos/cfr2_tune/`, `configs/`. Do NOT run heavy local games (quick smokes only).
