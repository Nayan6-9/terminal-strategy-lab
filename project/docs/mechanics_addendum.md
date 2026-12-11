# Mechanics Addendum — Resolutions to the season-5 [VERIFY] queue + missing mechanics

Ground-truth priority used: **live `engine.jar` replay output > this repo's `game-configs.json` > gamelib source > json-docs field definitions > (now-offline) rules page / forum snippets**. Two facts below were newly confirmed **empirically** this session by dumping the engine's own replay (`C1GamesStarterKit/replays/p1-06-07-2026-*.replay`, `seasonCompatibilityMode 5`).

## A. Resolutions to `docs/mechanics.md` open [VERIFY] queue

**1. Support resource-generation semantics — RESOLVED (empirical + json-docs).**
Per json-docs field definitions, `generatesResource1` = **MP generated per round**, `generatesResource2` = **SP generated per round**. Confirmed against the engine's own replay: Support/EF has `generatesResource1:1` (base -> **+1 MP/round**), upgrade block `generatesResource2:2` (-> **+2 SP/round when upgraded**). `shieldRange:0` and `shieldPerUnit` absent -> **shields are OFF; Support is a pure economy building this season.** Source: `game-configs.json` + engine replay line-1; json-docs Structure Config (https://docs.c1games.com/json-docs.html). Build the action-phase shield frame-step as a **no-op** for this config.

**2. `coresForPlayerDamage` & `metalForBreach` — RESOLVED (json-docs).**
`metalForBreach` = "the amount of SP you earn when this unit scores" -> **1 SP to the SCORER's owner** on reaching the enemy edge (each mobile unit carries `metalForBreach:1`). `coresForPlayerDamage` = "**Deprecated, replaced by metalForBreach**" — even though it still appears in the `resources` block (value 1.0), it is dead; do not double-count. Source: json-docs `resources` / `metalForBreach`. (Sign/recipient: economy on *scoring*, to the attacker's owner — not a comeback mechanic for the defender.)

**3. Refund HP-scaling — STILL [UNVERIFIED].**
json-docs only defines `refundPercentage:0.75` as a flat "percentage of resources recovered." The hypothesized `0.75 * cost * hp/maxHp` HP-scaling is **not stated** anywhere fetchable. Resolve empirically: measure the SP delta on a turn where a partially-damaged structure is marked for removal (`turnsRequiredToRemove:1`, refund lands next turn), or diff against CitadelTerminal's sim which has replay parity.

**4. Self-destruct trigger + friendly-fire + edge-arrival — RESOLVED (json-docs + navigation).**
- **Trigger:** fires ONLY when the unit's path is blocked (no path to target edge). `find_path_to_edge` docstring: "If final point is not on an edge, it is a self destruct path." Reaching the edge is a `breach`/score event, **NOT** a self-destruct. So it does **not** fire on edge arrival.
- **Friendly fire:** `selfDestructDamageWalker` = "damage this unit's self destruct deals to **enemy mobile units in range**" -> **enemy-only, no friendly fire.** (Doc has a copy-paste typo: `selfDestructDamageTower` reuses the "enemy mobile units" text but by field name applies to structures.)
- **Threshold:** deals damage only after `selfDestructStepsRequired:5` steps (else 0 damage), within `selfDestructRange:1.5`.
- Damage: Scout 15, Demolisher 5, Interceptor 40. Source: json-docs Mobile Unit Config + selfDestruct event; navigation.py. *(Exact AoE application order vs the attack step was debated on [self-destruct-question/1101](https://forum.c1games.com/t/self-destruct-question/1101); confirm the precise ordering against CitadelTerminal's parity sim.)*

**5. Wall / Support upgrade SP costs — RESOLVED (gamelib `type_cost`).**
`type_cost(unit, upgrade=True)` returns `[upgrade.cost1 or base cost1, upgrade.cost2 or base cost2]`. Our config: Wall's upgrade block has **no `cost1`** -> falls back to base -> **Wall upgrade = 1 SP** (HP 75 -> 150). Support's upgrade block has only `generatesResource2` (no `cost1`) -> **Support upgrade = 7 SP** (adds +2 SP/round). Turret upgrade block has `cost1:4` -> **Turret upgrade = 4 SP** (range 2.5 -> 3.5, dmg 5 -> 15). Source: gamelib `game_state.py type_cost` + `game-configs.json`.

**6. Turn cap + win tiebreak — STILL [UNVERIFIED].**
Not present in json-docs, `resources`, or gamelib. `endStats` exposes `winner ∈ {1,2}`, `turns`, and per-player `points_scored` (total player-health dealt), but **no cap/tiebreak rule**. The "cap 100, higher health wins" figure was only ever on the now-offline rules page. Weak hint: `project_future_MP` guards "turns 1–99" (a projection guard, not a rule). Resolve by finding a replay that hit the cap, or check CitadelTerminal's config/decompiled spec.

**7. Attack/damage frame ordering (simultaneity; does a dying unit still deal its frame's damage?) — STILL [UNVERIFIED], but resolvable via CitadelTerminal.**
Not in any fetchable official doc (was only on the rules page). Official constraints: units "attack once each frame" (`get_target` docstring); `attack` and `death` are separate per-frame event lists sharing a `turnInfo[2]` frame index. Canonical per-frame order to replicate (corroborated from gamelib + TC1 + CitadelTerminal's decompiled spec): **(1) support/shield [no-op this config] -> (2) movement (units step on their cadence frame) -> (3) attacks (turrets + mobiles fire) -> (4) edge-score + self-destruct -> (5) remove dead (HP <= 0).** TC1's loop confirms `move -> damage -> remove_dead`. Whether attacks in a frame are strictly simultaneous and whether a unit dying this frame still lands its damage: **diff directly against CitadelTerminal's replay-parity sim** (19 metrics @ 0 error) rather than guessing. Threads: [turn-simulation/566](https://forum.c1games.com/t/turn-simulation/566).

## B. Mechanics we were missing / newly surfaced

**B1. `turnInfo` is 4 elements, not 3 — CONFIRMED empirically.**
json-docs documents a 3-element `turnInfo`, but the real engine replay emits **4**: `[0, 0, -1, 0]` = `[stateType(0=Deploy,1=Action,2=EndGame), turnNumber(from 0), actionFrame(0-based each action phase, -1 outside action), globalFrameCounter]`. The 4th field (a global/engine frame counter) IS present in engine output — parse it. Source: `C1GamesStarterKit/replays/p1-06-07-2026-*.replay`.

**B2. Engine pathfinder keeps PERSISTENT per-edge state — CRITICAL for sim fidelity.**
The engine's `PathFinder` maintains **persistent per-edge distance state updated incrementally on wall add/remove**. The starter gamelib `navigation.py` is a **stateless BFS** and does NOT match the engine on wall-death-mid-turn scenarios (units re-path when a structure dies mid-action). Do NOT use `navigation.py` as a pathing oracle; implement incremental per-edge distance fields. Source: CitadelTerminal `research/engine_decompiled/PATHFINDER_SPEC.md` (https://github.com/TahaKhanM/CitadelTerminal/blob/HEAD/research/engine_decompiled/PATHFINDER_SPEC.md). This corroborates our idealness-BFS -> validation-BFS description while warning about the stateless-BFS trap.

**B3. Movement cadence from `speed` — config-confirmed values, cadence interpretation to verify.**
Config `speed`: Scout 1.0, Demolisher 0.5, Interceptor 0.25 (a "tiles-per-frame" encoding — the RECIPROCAL of TC1's old frames-per-step). Standard reading (matches our `docs/mechanics.md`): **one step per `1/speed` frames** -> Scout every frame, Demolisher every 2 frames, Interceptor every 4 frames (slower = more turret volleys absorbed per tile). Confirm by counting `move` events per frame in a replay. Note: TC1's `speed` (ping 2, emp 4) is a different (old) encoding — do not copy it.

**B4. MP-cap likely RAMPS with turn — LIKELY-MISSED mechanic, verify.**
The config has a SEPARATE cap schedule alongside the income ramp: `turnIntervalForBitCapSchedule:10`, `bitRampBitCapGrowthRate:5`. This strongly implies **`maxBits` grows +5 every 10 turns** (from base 150), not a flat 150. The common `project_future_MP` model only decays + adds income and caps at flat 150 — it would **under-cap** late-game MP if the cap ramps. Verify from a long replay (does a player ever hold >150 MP?) or engine.jar. Income ramp itself is confirmed: `MP += bitsPerRound + bitGrowthRate*(turn // turnIntervalForBitSchedule)` = 5 + floor(turn/10), applied AFTER 25% decay on carried MP.

**B5. `coresForPlayerDamage` still in the `resources` block.** It reads `1.0` in our config but is deprecated (see A2). Ignore it; scoring economy is `metalForBreach` on the mobile unit.

## C. Confirmed-unchanged (engine-level, config-independent) — safe to lock

These come from gamelib source / json-docs and do NOT vary with the season config values:
- **Frame/replay JSON format & event set** (`selfDestruct, breach, damage, shield, move, spawn, death, attack`; `melee` + `move[2]` deprecated); exact array indices per json-docs. `breach.playerDamage` always **1** (breach = 1 HP).
- **Stat indices:** `pXStats = [health, SP, MP, timeMs]`; unit stats `[x, y, health, id]` (for REMOVE, health slot = turns-until-removal).
- **Unit index order:** `0 FF Wall, 1 EF Support, 2 DF Turret, 3 PI Scout, 4 EI Demolisher, 5 SI Interceptor, 6 RM Remove, 7 UP Upgrade`.
- **Pathing:** idealness BFS (`idealness = 28*y-progress + x-progress`; endpoints maximal) -> validation BFS (`pathlength` = distance from ideal tile) -> zigzag reconstruction; neighbor order `[[x,y+1],[x,y-1],[x+1,y],[x-1,y]]` (up,down,right,left); target edge = diagonally-opposite (`get_target_edge`). Edge constants `TOP_RIGHT=0, TOP_LEFT=1, BOTTOM_LEFT=2, BOTTOM_RIGHT=3`.
- **Targeting priority:** Infantry(mobile) > Nearest > Lowest Health > Lowest Y (most advanced, relative to attacker's player_index) > Closest to edge (max `|13.5 - x|`). Turrets & Interceptors have `damage_f == 0` -> **cannot damage structures** (skip stationary targets).
- **Timing:** WORK-MODE `waitTimeBotSoft:5000` / `waitTimeBotMax:35000` ms (soft = starts taking `time_damage`; max = turn skipped -> `timeout_death`). PLAY-MODE 10000/40000. Local engine uses WORK-MODE.

## D. ⚠️ SEASON-VARIANCE FLAG — reconcile before locking the Support mechanic

The above is verified for **`seasonCompatibilityMode 5`** (the team's local starter kit + engine.jar). A second, replay-verified source disagrees for the **live 2026 Citadel competition server**: CitadelTerminal's `docs/game/UNITS_REFERENCE.md` (verified against line-1 config of an official downloaded replay, 2026-04-23) reports:

| Field | Our season-5 config (starter kit + engine.jar replay) | CitadelTerminal (live 2026 Citadel replay) |
|---|---|---|
| **Support/EF role** | Economy — `shieldRange 0`, `generatesResource1:1`, upgrade `generatesResource2:2`, no `shieldPerUnit` | **Shielder** — shield 3 base, `1 + 0.7*Y` upgraded, range 3.5 -> 7 |
| **Support cost** | 7 SP (upgrade 7 SP) | 4 SP base, +4 SP upgrade (HP 1 -> 40) |
| **Wall HP** | 75 -> 150 (upgrade 1 SP) | 60 -> 200 (upgrade +2 SP) |
| **Demolisher dmg** | 6 (range 4.5) | 8 (range 4.5) |
| **Interceptor** | 1 MP, HP 40, range 3.5, dmg 20, no structure dmg | 1 MP, HP 40, range 4.5, dmg 20, no structure dmg ✓ |

**Reading:** these are genuinely **two different rulesets** — the 2026 Citadel "special-competition ruleset" vs the generic `seasonCompatibilityMode 5` starter config. For the team's stated target (the local season-5 config that `engine.jar` runs and emits in replays), **economy-Support is authoritative** — it's literally what the engine outputs. But if the deliverable algo will be submitted to the **live 2026 Citadel competition**, dump line 1 of an actual downloaded competition `.replay` (`json.loads(open(f).readline())['unitInformation']`) and rebuild ALL unit constants + re-enable the shield frame-step before locking. Economy-vs-shielder is a fundamental combat-phase divergence. Points of agreement across both sources: Interceptors deal **0 structure damage**, and the pathing pipeline (idealness -> validation BFS, persistent per-edge state) matches the decompiled `PathFinder.java` spec.

*Note:* CitadelTerminal's `UNITS_REFERENCE.md` was truncated before its Turret section, so its replay-verified Turret numbers could not be cross-checked against our "Turret upgrade 4 SP, dmg 5->15, range 2.5->3.5" — our values are from our own config/engine and are reliable for the local ruleset.