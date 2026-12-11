# Terminal Mechanics — Verified Reference

> ⚠️ **The numeric values below are the STARTER-KIT (season-5) config.** The **live Citadel 2026
> competition config is different** (tight economy, **shielding** Support, 15s/turn) — see
> **`docs/live_config.md`** and `configs/competition.json`. This file's *mechanics* (pathing,
> targeting, frame resolution, self-destruct) are config-independent and hold for both; the
> *numbers* (costs/HP/income) must be read from the target config. Build for the live config.

**Ground truth = the engine.** Every fact below is either **[SRC]** (read directly from
`C1GamesStarterKit` source / `game-configs.json`, this repo's clone) or **[VERIFY]** (needs an
empirical engine/replay test). When the event config drops, re-derive everything marked with a
config value — the numbers below are the **public season-5 config** and *will* change.

Sources read: `game-configs.json`, `python-algo/gamelib/{game_state,navigation,unit,game_map,algocore}.py`,
starter `algo_strategy.py`, a real replay file.

---

## Board & coordinates [SRC]
- 28×28 **diamond** grid, coords `[x, y]`. `HALF_ARENA = 14`.
- **You** own `y < 14` (bottom). **Enemy** owns `y >= 14` (top).
- `in_arena_bounds`: row `y<14` spans `x ∈ [14-(y+1), 14-(y+1)+2(y+1)-1]`; mirror for top half. Corners are the four diamond tips.
- **Edges** (`get_edges`, order matters):
  - `TOP_RIGHT`(0): `[14+n, 27-n]` for n=0..13
  - `TOP_LEFT`(1): `[13-n, 27-n]`
  - `BOTTOM_LEFT`(2): `[13-n, n]`
  - `BOTTOM_RIGHT`(3): `[14+n, n]`
- **Mobile units spawn ONLY on your two bottom edges** (BOTTOM_LEFT + BOTTOM_RIGHT). Structures anywhere on `y<14` that's unblocked.

## Resources [SRC — season-5 values, WILL change per event]
- **Health / startingHP = 40.0** (historical guides say 30 — season-5 is 40).
- **SP** (Structure Points; `cost1`, index 0): start `startingCores=40`, `+coresPerRound=5`/turn. Buys/upgrades structures.
- **MP** (Mobile Points; `cost2`, index 1): start `startingBits=5`, income below, **cap `maxBits=150`**. Buys mobile units.
- **MP income + decay** (exact, from `GameState.project_future_MP`):
  ```
  each turn:  MP = MP * (1 - bitDecayPerRound)      # decay 0.25 = 25% of UNSPENT MP lost
              MP += bitsPerRound + bitGrowthRate * (turn // turnIntervalForBitSchedule)
              MP = round(MP, 1)                       # → 5, 6 (turn≥10), 7 (turn≥20)...
  ```
  So base MP income = **5 + floor(turn/10)**. Decay is applied to carried MP *before* income. **Banking MP costs 25%/turn — this is the核 attack-timing pressure.**
- `coresForPlayerDamage = 1.0` **[VERIFY]** — likely SP granted when you take player damage (comeback mechanic) OR to scorer. Confirm sign & recipient via replay.
- `metalForBreach = 1.0` on all mobile units **[VERIFY]** — MP bonus to the owner when a unit scores (reaches enemy edge). Confirm.

## Units [SRC — season-5 `unitInformation`, index order fixed]
Index order (used everywhere): `0 FF Wall`, `1 EF Support`, `2 DF Turret`, `3 PI Scout`, `4 EI Demolisher`, `5 SI Interceptor`, `6 RM Remove`, `7 UP Upgrade`.

| Unit (old name) | sh | Cat | Cost | HP | dmg→mobile | dmg→struct | range | speed | notes |
|---|---|---|---|---|---|---|---|---|---|
| Wall (Filter) | FF | struct | **1 SP** | 75 | – | – | – | – | pure blocker |
| Support (Encryptor) | EF | struct | **7 SP** | 30 | – | – | shieldRange 0 | – | **generates resources, NO shield this season** |
| Turret (Destructor) | DF | struct | **2 SP** | 90 | 5 | 5* | 2.5 | – | *`attackDamageWalker` only listed; hits mobile. See note. |
| Scout (Ping) | PI | mobile | **1 MP** | 15 | 2 | 2 | 3.5 | 1.0 | primary scorer; selfDestruct 15 |
| Demolisher (EMP) | EI | mobile | **3 MP** | 5 | 6 | 6 | 4.5 | 0.5 | long-range structure clearer; selfDestruct 5 |
| Interceptor (Scrambler) | SI | mobile | **1 MP** | 40 | 20 | **0** | 3.5 | 0.25 | anti-mobile screen; **cannot damage structures**; selfDestruct 40 |

Notes:
- **Turret** `attackDamageWalker=5` (vs mobile). It has **no `attackDamageTower`**, so `damage_f=0` → in `get_target`, a turret **skips stationary targets** (`attacking_unit.damage_f == 0 and is_stationary`). Turrets attack mobile units only. [SRC]
- **Interceptor** `attackDamageWalker=20`, no tower dmg → `damage_f=0` → can't hit structures. [SRC]
- **speed** = "moves once every `1/speed` frames" [SRC unit.py]: Scout every frame, Demolisher every 2, Interceptor every 4. Slower = more turret volleys absorbed per tile.
- `getHitRadius = 0.01` (all): range check is `euclidean_distance < range + 0.01`. [SRC]
- **Support has `shieldPerUnit` ABSENT** (=0) this config → shielding disabled; `generatesResource1:1` (base) + upgrade `generatesResource2:2`. Semantics of resource generation are engine-side (gamelib doesn't read these fields) → **[VERIFY]** what/how much it generates and to whom.

## Upgrades [SRC]
- **Wall**: HP 75 → 150 (SP cost = base 1, `type_cost(upgrade=True)` returns upgrade.cost1 or falls back to base → verify upgrade SP cost; config lists no upgrade.cost1 for wall so upgrade costs **1 SP** via fallback). **[VERIFY]** engine upgrade cost.
- **Turret**: upgrade `cost1=4` (costs **4 SP** to upgrade), range 2.5 → **3.5**, dmg 5 → **15**. Huge power spike. [SRC]
- **Support**: adds `generatesResource2:2` when upgraded. [SRC/VERIFY semantics]
- `unit.upgrade()` merges upgrade dict onto base; cost of upgrade action = `type_cost(type, upgrade=True)`. [SRC]

## Removal / Refund [SRC + VERIFY]
- `refundPercentage = 0.75`, `turnsRequiredToRemove = 1`.
- Mark removal during deploy (`attempt_remove`); refund arrives next turn. **Refund likely scales with remaining HP** (historical ~0.75 × cost × hp/maxHP) — **[VERIFY]** exact formula from replay (spend delta).
- Enables dynamic re-walling and intentional lane-opening for your own attacks.

## Pathing [SRC — `navigation.ShortestPathFinder`, fully deterministic]
The single most strategy-defining system. Algorithm (exact):
1. Build `blocked` grid from all stationary units (both players share one graph).
2. **Idealness BFS** from spawn (FIFO queue, neighbor order **`[[x,y+1],[x,y-1],[x+1,y],[x-1,y]]`** = up,down,right,left): find the reachable tile with max **idealness**. `idealness = 28*(progress toward target y) + (progress toward target x)`; an endpoint = `sys.maxsize`. → the "pocket target": the edge if reachable, else the deepest self-destruct tile.
3. **Validation BFS** from ideal tile(s): set `pathlength` = BFS graph distance to target.
4. **Path reconstruction** (`_choose_next_move`): from current tile step to the neighbor with strictly lower `pathlength`; break ties with **`_better_direction`** (zigzag):
   - Prefer a move that **changes movement axis** vs the previous move (H→V or V→H).
   - If forced onto the same axis, prefer the move **toward the target direction**.
   - Neighbor iteration order (up,down,right,left) resolves remaining ties.
- **Target edge** (`get_target_edge`): spawn in bottom-left quadrant (x<14,y<14) → **TOP_RIGHT**; bottom-right (x≥14,y<14) → **TOP_LEFT**. Units aim for the edge diagonally opposite their spawn.
- Paths **recompute mid-action-phase** whenever a structure is created/destroyed. [SRC docstring + engine]
- **Implication:** your walls steer *enemy* paths (funnel into turrets); your wall *removals* open *your* attack lanes.

## Self-destruct [SRC config + VERIFY behavior]
- If no path to target edge exists, unit walks to deepest-idealness tile and self-destructs.
- `selfDestructRange = 1.5`, `selfDestructStepsRequired = 5`: deals `selfDestructDamage{Walker,Tower}` to units within 1.5, **only if it has moved ≥5 tiles** (else no damage). [SRC config]
- selfDestruct dmg: Scout 15, Demolisher 5, Interceptor 40. An **offensive tool** (breach a wall on purpose), not only a failure mode. **[VERIFY]** exact trigger, whether it also fires on reaching edge, friendly-fire rules.

## Targeting priority [SRC — `GameState.get_target`]
Among enemy units within `attackRange` (`dist < range + 0.01`), pick by, in order:
1. **Mobile > stationary** (infantry first).
2. **Nearest** (min euclidean distance).
3. **Lowest current health.**
4. **Most advanced**: for a player-0 attacker prefer **lower y** (deeper into our half); mirror for player 1.
5. **Closest to a side edge**: max `|13.5 - x|`.
Units attack **once per frame**. Attack range check + friendly-fire exclusions per source.

## Turn structure [SRC + briefing]
1. **Restore**: both gain SP + MP (decay applied to carried MP).
2. **Deploy** (simultaneous, hidden): place/upgrade structures, mark removals, spawn mobile units. You never see the opponent's *current-turn* deploy → **prediction matters**.
3. **Action**: deterministic frame-by-frame resolution until all mobile units die/score/self-destruct.

## Win / tiebreak [SRC endStats + VERIFY]
- Reduce enemy health to 0 → win. Else at **turn cap (historically 100)** higher health wins. Confirm cap + tiebreak (computation time?) from event rules. **[VERIFY]**
- `endStats.winner` ∈ {1,2}. Per-player stats: `points_scored, crashed, timeout_death, stationary/dynamic_resource_spent, dynamic_resource_destroyed, dynamic_resource_spoiled (MP decayed), stationary_resource_left_on_board, time_damage_taken, total_computation_time`.

## Timing [SRC]
- `waitTimeBotSoft = 5000ms` (soft per-turn budget), `playWaitTimeBotSoft = 10000`, `waitTimeBotMax = 35000`. Exceed → forfeit turn/match. Engineer a hard internal cap ~60-70% of soft. [VERIFY event value]

## Replay / frame format [SRC — parsed a real replay]
- Newline-delimited JSON. **Leading blank line(s)**, then **config line**, then frames, then a final line containing `endStats`.
- Frame keys: `turnInfo [stateType, turnNumber, actionFrame, frameCount]` (stateType 0=deploy, 1=action, 2=end), `p1Stats [health, SP, MP, time]`, `p2Stats`, `p1Units`, `p2Units`, `events`.
- `pXUnits`: list indexed by unit type `[FF,EF,DF,PI,EI,SI,RM,UP]`; each entry `[x, y, hp, unitId]`.
- `events`: `spawn, move, attack, damage, death, breach, selfDestruct, shield, melee`. **Frame-by-frame ground truth for validating the simulator.**
- `breach` event: index `[4]==1` means the breaching unit is player-1's (self in raw-frame convention). Starter tracks `scored_on_locations` from these. [SRC]

---
### Open [VERIFY] queue (burn down first — blocks simulator correctness)
1. Support resource-generation semantics (what resource, how much, base vs upgraded, per-turn timing).
2. `coresForPlayerDamage` & `metalForBreach` — recipient & sign (economy on scoring / on being scored).
3. Refund formula (HP scaling) — measure SP delta on a marked-removal turn.
4. Self-destruct exact trigger + friendly-fire + does-it-fire-on-edge-arrival.
5. Wall/Support upgrade SP costs (fallback path in `type_cost`).
6. Turn cap + tiebreak rule (need event rules doc).
7. Attack/damage frame ordering (simultaneous? attacker-death-before-damage?) — needed for exact sim.
