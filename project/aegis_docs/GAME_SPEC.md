# Terminal Game Spec — Authoritative Build Reference
<!-- Sources: index.html, game-configs.json, navigation.py, game_state.py, game_map.py,
     unit.py, algocore.py, Terminal.md, replay economics analysis (aegis_docs/competition-config.json) -->
<!-- Competition config is at /Users/your-user/Dev/terminal/aegis_docs/competition-config.json -->
<!-- Last updated: 2026-07-15 -->

---

## 1. Rules & Mechanics

### 1.1 Arena Geometry

28×28 diamond grid. `ARENA_SIZE=28`, `HALF_ARENA=14`.
- Coordinates: `[x, y]`, origin bottom-left. x∈[0,27] left→right; y∈[0,27] bottom→top.
- Diamond bound: bottom half (y<14): valid x ∈ `[14-1-y, 14+y]`; top half symmetric.
- **Player 1** owns y∈[0,13] (bottom). **Player 2** owns y∈[14,27] (top).

**Four edges (14 tiles each):**

| Const | Value | Tiles |
|---|---|---|
| TOP_RIGHT | 0 | (14,27),(15,26),...,(27,14) |
| TOP_LEFT | 1 | (13,27),(12,26),...,(0,14) |
| BOTTOM_LEFT | 2 | (13,0),(12,1),...,(0,13) |
| BOTTOM_RIGHT | 3 | (14,0),(15,1),...,(27,13) |

**Mobile deploy zones:** P1 spawns on BOTTOM_LEFT ∪ BOTTOM_RIGHT only. P2 symmetric (TOP_LEFT ∪ TOP_RIGHT) — enforced engine-side; gamelib only validates P1.

**Target edge by spawn quadrant (fixed at spawn, never changes):**

| Spawn quadrant | Target edge |
|---|---|
| x<14, y<14 (P1 left) | TOP_RIGHT |
| x≥14, y<14 (P1 right) | TOP_LEFT |
| x<14, y≥14 (P2 left) | BOTTOM_RIGHT |
| x≥14, y≥14 (P2 right) | BOTTOM_LEFT |

---

### 1.2 Turn Structure

- **stateType 0** — Deploy Phase: engine sends full game state; algo must emit two JSON lines (build stack, deploy stack) before timeout.
- **stateType 1** — Action Frame: one simulation step. `turnInfo[2]` = frame index within action phase (0-based). Many frames per turn; algo receives each but is not required to respond.
- **stateType 2** — End Game: break loop.
- **Simultaneity:** Both players' deploy/build commands processed together each turn.
- **Turn numbering:** starts at 0 (`turnInfo[1]`).

**Protocol (stdout, two lines per deploy phase):**
```
[build/structure commands as JSON array]    ← line 1
[deploy/mobile commands as JSON array]      ← line 2
```
Each entry: `[shorthand, x, y]`. `submit_turn()` flushes both. **Never `print()` to stdout** — any extra stdout line corrupts engine parsing. Use `debug_write()` → stderr.

---

### 1.3 Action Phase Order of Operations

Events are encoded per-frame in `state["events"]` dict. **The JSON key listing order is NOT the engine execution order — this is unspecified.** Known event types:

1. `selfDestruct` — fires when path is blocked (after ≥5 steps taken)
2. `breach` — unit reaches opposite edge; scores 1 HP damage + attacker gains 1 SP
3. `damage` — any unit takes damage
4. `shield` — SUPPORT grants shield to passing mobile unit
5. `move` — unit moves one tile
6. `spawn` — new unit added
7. `death` — unit removed (destroyed, scored, or player-removed)
8. `attack` — unit attacks (does NOT include self-destructs)
9. `melee` — DEPRECATED, ignore

**CONFLICT/AMBIGUITY:** Within-frame sequencing (e.g., does shield apply before attack? does move precede attack?) is NOT stated anywhere. Do not assume ordering from JSON key order.

**Action frame player_index convention:** In `on_action_frame` events, `1`=self, `2`=opponent. This differs from GameState's 0/1 convention.

---

### 1.4 Pathing — EXACT

Implemented in `ShortestPathFinder` (`navigation.py`). Three phases, re-run fresh every call (no caching).

**Phase 1 — Idealness BFS (forward from spawn):**
- FIFO BFS over all reachable (unblocked, in-bounds) tiles.
- Idealness per tile: if tile ∈ target edge → `sys.maxsize`; else:
  ```
  direction = sign of (target_edge_x - 14, target_edge_y - 14)
  idealness = 28 * (y if dir_y==+1 else 27-y) + (x if dir_x==+1 else 27-x)
  ```
  **y-axis weighted 28× over x-axis.** Deeply penetrating tiles always beat shallower ones; x is tiebreaker toward target corner.
- Output: `most_ideal` tile (edge tile if reachable, else best self-destruct tile).

**Phase 2 — Validate BFS (backward from most_ideal):**
- BFS from `most_ideal` (or all edge tiles if edge reachable), assigning `pathlength` (distance from goal). Root = 0.

**Phase 3 — Path extraction (greedy walk):**
- From spawn, pick neighbor with strictly lower `pathlength`.
- Tiebreak (`_better_direction`): alternate H/V movement.
  - Previous move HORIZONTAL → prefer vertical step; vice versa.
  - Initial step (no previous) → prefer vertical.
  - Both candidates on same axis → prefer step toward target edge direction.
- Net effect: **units zigzag** on equal-length paths.
- Terminates at `pathlength == 0`.

**Path recomputes every action frame** based on current board. SDK `find_path_to_edge` reflects deploy-phase board only.

**Self-destruct path:** If edge unreachable, path ends at `most_ideal` (not an edge tile). `find_path_to_edge` doc: "If final point is not on an edge, it is a self destruct path."
- `selfDestructStepsRequired: 5` — unit must have taken ≥5 steps before self-destruct fires.
- `selfDestructRange: 1.5` for all mobile unit types.

**AMBIGUITY — self-destruct trigger:** Exact trigger (fails to find next step vs. reaches most_ideal tile) is not specified. Behavior when path is blocked before 5 steps is also unspecified.

---

### 1.5 Targeting — EXACT

`get_target(attacking_unit)` priority chain, strict order (first differentiator wins):

1. **Mobile > Stationary** — prefer infantry (mobile units) over structures. Units with `damage_f==0` skip structures; `damage_i==0` skip mobile.
2. **Nearest (Euclidean)** — closer unit wins.
3. **Lowest health** — less remaining HP wins.
4. **Y-position** — P1 attacker prefers lower y; P2 attacker prefers higher y. Both prefer units that have penetrated LEAST far into attacker's territory (closest to attacker's own edge). **AMBIGUITY: docstring says "Lowest Y" but that's only correct for P1 attackers; P2 attackers prefer highest Y. The intent is "least-advanced enemy unit."**
5. **Closest to board x-center** — `|x - 13.5|` highest wins (furthest from center column).

**Range check:** `distance < attackRange + getHitRadius` (getHitRadius=0.01 for all units). Euclidean distance.

**Turret (DF):** `attackDamageTower=0` so it only ever targets mobile units (step 1 filters structures). `attackDamageWalker=6` base, 20 upgraded.

---

### 1.6 Resources — EXACT

**Two resources:** SP (Structure Points, index 0), MP (Mobile Points / bits, index 1).

**Starting values:** SP=8, MP=1, HP=40.

**SP mechanics:**
```
SP_start_of_T = SP_prev - SP_spent + coresPerRound(4) + enemy_HP_lost * coresForPlayerDamage(1)
```
- No decay, no cap issues in practice.
- `metalForBreach=1`: attacker gains 1 SP per unit that breaches (replaces deprecated `coresForPlayerDamage` for breach events).

**MP mechanics (bits):**
```
# At end of turn T's action phase, before start of T+1 deploy phase:
MP = round(MP_unspent * (1 - 0.25) + income(T), 1)

income(T) = 1 + ramp(T)
ramp(T) = floor((T - 5) / 5) + 1  if T >= 5  else  0
```

**MP income schedule:**

| Turns | income/turn |
|---|---|
| 0–4 | 1 |
| 5–9 | 2 |
| 10–14 | 3 |
| 15–19 | 4 |
| 20–24 | 5 |
| 25–29 | 6 |
| 30–34 | 7 |

Rounding to 1 decimal is empirically confirmed (e.g., T1: 1.0×0.75+1=1.75→**1.8**; T8: 5.1×0.75+2=5.825→**5.8**).

**`project_future_MP` bug:** Default `current_MP=None` → uses live value. If you pass `current_MP=0`, `if not current_MP` is True → falls through to live value. Pass explicit non-zero float to avoid.

**MP cap:** 150 (rarely hit in practice due to 25% decay).

---

## 2. Competition Config

### 2.1 Canonical Config File

`/Users/your-user/Dev/terminal/aegis_docs/competition-config.json`

Apply to engine by copying to `C1GamesStarterKit/game-configs.json` before running matches. The engine reads `game-configs.json` from its working directory (repo root).

### 2.2 Base → Competition Patches Table

| Unit (shorthand) | Field | Base | Competition |
|---|---|---|---|
| Wall (FF) | `startHealth` | 60 | **40** |
| Support (EF) | `shieldPerUnit` | 3 | **2** |
| Support (EF) | `shieldRange` | 3.5 | **2.5** |
| Demolisher (EI) | `attackDamageWalker` | 8 | **6** |
| Demolisher (EI) | `attackDamageTower` | 8 | **6** |
| Demolisher (EI) | `cost2` | 3 | **2** |
| Interceptor (SI) | `attackDamageWalker` | 20 | **15** |

Upgrade sub-dicts are **not touched** by patches (wall upgrade startHealth=200, support upgrade shieldPerUnit=1/shieldRange=7/shieldBonusPerY=0.7 all unchanged).

### 2.3 Full Stats Tables (Competition / Patched Values)

**Structures:**

| Unit | shorthand | SP cost | HP base | HP upg | Upg SP cost | Atk rng base | Atk rng upg | Dmg/walker base | Dmg/walker upg | Dmg/tower | Shield rng base | Shield rng upg | Shield/unit base | Shield/unit upg | shieldBonusPerY upg | Refund% base | Refund% upg | turnsToRemove base | turnsToRemove upg |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Wall | FF | 1 | **40** | 200 | +2 | — | — | — | — | — | — | — | — | — | — | 90% | 80% | 2 | 3 |
| Support | EF | 4 | 1 | 40 | +2 | — | — | — | — | — | **2.5** | 7 | **2** | 1 | 0.7 | 90% | 80% | 2 | 3 |
| Turret | DF | 2 | 60 | 100 | +4 | 2.5 | 3.5 | 6 | 20 | 0 | — | — | — | — | — | 90% | 80% | 2 | 3 |

**Mobile Units:**

| Unit | shorthand | MP cost | HP | Atk rng | Dmg/walker | Dmg/tower | Speed (tiles/frame) | Breach dmg | SD dmg (W/T) | SD range | SD steps req | Metal/breach |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Scout | PI | 1 | 15 | 3.5 | 2 | 2 | 1 | 1 | 15/15 | 1.5 | 5 | 1 SP |
| Demolisher | EI | **2** | 5 | 4.5 | **6** | **6** | 0.5 | 1 | 5/5 | 1.5 | 5 | 1 SP |
| Interceptor | SI | 1 | 40 | 4.5 | **15** | 0 | 0.25 | 1 | 40/40 | 1.5 | 5 | 1 SP |

Speed: Scout moves every 1 frame; Demolisher every 2 frames; Interceptor every 4 frames. Structures: speed=0.

**Upgrade Shield Formula (EF upgraded, shieldBonusPerY=0.7):**
```
shield_per_unit = 1 + 0.7 * y   (y = row coord of mobile unit receiving shield)
```
y=0 (own edge): 1 HP/support; y=7 (mid): 5.9 HP/support; y=13 (center): 10.1 HP/support.

**Refund math (exact):**
- Base Wall: 0.9×1 = 0.9 SP (engine rounding unknown — may floor to 0)
- Base Turret: 0.9×2 = 1.8 SP
- Base Support: 0.9×4 = 3.6 SP
- Upg Wall: 0.8×3 = 2.4 SP
- Upg Turret: 0.8×6 = 4.8 SP
- Upg Support: 0.8×6 = 4.8 SP

**Removal timing:** `turnsRequiredToRemove=2` → issue remove turn T; structure active through turn T+1; gone at start of T+2. Upgraded = 3 turns. Cannot build on pending-removal tile.

---

## 3. SDK Reference

### 3.1 Lifecycle / Protocol

```
AlgoStrategy.start()
├── on_game_start(config: dict)   ← fully parsed JSON dict (NOT string)
├── on_turn(turn_state: str)      ← raw JSON string; must call submit_turn()
│   └── GameState(self.config, turn_state)
└── on_action_frame(frame: str)   ← raw JSON string; optional; pass or analyze events
```

`on_turn` **must** call `game_state.submit_turn()` (or engine hangs). Default base implementation sends `"[]\n[]\n"`.

### 3.2 GameState API

**Constructor:**
```python
GameState(config: dict, serialized_string: str)
```
Creates fresh `_build_stack=[]`, `_deploy_stack=[]`, `_shortest_path_finder` (uninitialized).

**Key attributes:**

| Attr | Type | Notes |
|---|---|---|
| `game_map` | GameMap | `[x,y]` → `list[GameUnit]` |
| `turn_number` | int | 0-based |
| `my_health` | float | p1Stats[0] |
| `enemy_health` | float | p2Stats[0] |
| `my_time` | float | prev turn submit time (ms) |
| `SP` | int | **0** (resource type constant) |
| `MP` | int | **1** (resource type constant) |

**Resource methods:**
```python
get_resource(resource_type, player_index=0) -> float
get_resources(player_index=0) -> [SP_val, MP_val]   # SP first, MP second
number_affordable(unit_type) -> int
type_cost(unit_type, upgrade=False) -> [sp_cost, mp_cost]
project_future_MP(turns_in_future=1, player_index=0, current_MP=None) -> float
```
Gotcha: `SP=0`, `MP=1` — MP is index 1, not 0.

**Spawn/build methods:**
```python
can_spawn(unit_type, location, num=1) -> bool
attempt_spawn(unit_type, locations, num=1) -> int   # returns spawned count; None on bad args
attempt_remove(locations) -> int                     # does NOT remove from local map
attempt_upgrade(locations) -> int
```
`attempt_remove` flags for removal but local `game_map` still shows the unit — plan accordingly.
`attempt_spawn` deducts resources immediately from local state; breaks inner loop on first failure.

**Pathing methods:**
```python
find_path_to_edge(start_location, target_edge=None) -> list[[x,y]] | None
get_target_edge(start_location) -> int
contains_stationary_unit(location) -> GameUnit | False
```
Returns `None` if start is blocked. No caching — every call is a full BFS.

**Combat query methods:**
```python
get_target(attacking_unit: GameUnit) -> GameUnit | None
get_attackers(location, player_index) -> list[GameUnit]
```

### 3.3 GameMap API

```python
game_map[x, y]           # -> list[GameUnit]
game_map.in_arena_bounds(location) -> bool
game_map.get_edge_locations(edge_const) -> list[[x,y]]
game_map.get_locations_in_range(location, radius) -> list[[x,y]]
game_map.distance_between_locations(loc1, loc2) -> float  # Euclidean
```

**Iterator:** `for loc in game_map` — NOT re-entrant. Nested iteration corrupts outer loop. Iterator state is mutable on GameMap object.

**`get_locations_in_range`:** uses Wall's `getHitRadius` (0.01) globally — potential bug if other units have different values (all currently 0.01).

### 3.4 Unit Constants (shorthand strings from config)

```python
WALL = "FF"        # unitInformation[0]
SUPPORT = "EF"     # unitInformation[1]
TURRET = "DF"      # unitInformation[2]
SCOUT = "PI"       # unitInformation[3]
DEMOLISHER = "EI"  # unitInformation[4]
INTERCEPTOR = "SI" # unitInformation[5]
REMOVE = "RM"      # unitInformation[6]
UPGRADE = "UP"     # unitInformation[7]
STRUCTURE_TYPES = [WALL, SUPPORT, TURRET]
ALL_UNITS = [SCOUT, DEMOLISHER, INTERCEPTOR, WALL, SUPPORT, TURRET]
```

### 3.5 Navigation Divergences from True Engine

- SDK path reflects **deploy-phase board** only. In the action phase, structures destroyed mid-frame shift paths; `find_path_to_edge` does NOT track this.
- SDK uses `queue.Queue` (has threading lock overhead); custom code can use `collections.deque` for ~2× speedup.
- SDK is documented as accurate but "top players may want to write their own pathfinding."

### 3.6 Performance Traps

| Trap | Cost | Mitigation |
|---|---|---|
| `find_path_to_edge` in loop | O(784 alloc + 2×BFS) per call, no caching | Batch paths; cache results keyed by (start, board_hash) |
| `get_attackers` | Re-computes `global_max_range` from config every call | Cache max_range once at init |
| `game_map` nested iteration | Corrupts outer loop | Materialize to list first |
| `on_action_frame` heavy work | Called hundreds of times per turn | Limit to O(1) bookkeeping per frame |
| `project_future_MP(current_MP=0)` | Silently uses live MP (falsy zero bug) | Pass non-zero float explicitly |
| `print()` to stdout | Corrupts engine protocol | Always use `debug_write()` → stderr |

**Timing budget:** Soft limit 15 s; hard kill 35 s. On 1-CPU container, targeting <1 s per deploy phase is prudent for complex algos.

---

## 4. Local Match & Packaging Runbook

### 4.1 Running Matches

**Prerequisites:** Java 10+ on PATH. Engine at `C1GamesStarterKit/engine.jar`. Config at `C1GamesStarterKit/game-configs.json`.

```bash
# Preferred — from repo root:
python3 ./scripts/run_match.py <algo1_dir> <algo2_dir>
python3 ./scripts/run_match.py python-algo python-algo          # mirror match

# Shell wrapper (unix):
scripts/run_match.sh python-algo python-algo/algo-target

# Raw Java (all wrappers resolve to this):
cd C1GamesStarterKit && java -jar engine.jar work <algo1>/run.sh <algo2>/run.sh
```

Config is read from CWD (`C1GamesStarterKit/game-configs.json`). To run competition rules, ensure the competition-config.json is copied there first.

### 4.2 Packaging

**Required layout:**
```
my-algo/
├── algo_strategy.py    # MANDATORY — must be this filename (platform requires it)
├── run.sh              # calls python3 -u algo_strategy.py; do NOT rename
├── algo.json           # {"language": "python"}
├── gamelib/            # full gamelib package
└── .zipignore          # exclude patterns (gitignore syntax)
```

**Zip for upload:**
```bash
# macOS:
./scripts/zipalgo_mac my-algo/ my-algo.zip

# Linux:
./scripts/zipalgo_linux my-algo/ my-algo.zip
```

**Runtime constraints (competition container):**
- 1 CPU, 3.5 GB RAM, amd64 Docker, glibc 2.17
- **No numpy** — stdlib-only Python or forfeit. Any compiled `.so` must target glibc 2.17.
- Python: `python3` (unix). Entry: `algo_strategy.py` via `run.sh`.

### 4.3 Testing Without Full Match

```bash
# Test algo against a replay (fast crash detection):
./scripts/test_algo_mac python-algo/
./scripts/test_algo_mac python-algo/ ~/Downloads/crash.replay

# Parse replay results:
python3 scripts/contributions/get_results.py -f replays/my_match.replay -v

# Batch tournament (cluster use, set -b to CPU count):
python3 scripts/contributions/run_arena.py -a -b 8
```

Replay output: `C1GamesStarterKit/replays/` (format: `p1-DD-MM-YYYY-HH-MM-SS-<hash>.replay`). View at `https://terminal.c1games.com/playground`. Suppress with `replaySave: 0` in game-configs.json.

---

## 5. Open Questions / Ambiguities

All confirmed unresolved after exhausting all available sources. Listed by build impact (high → low).

**[HIGH] Q1 — Within-frame event execution order**
Shield before attack? Move before attack? The JSON schema lists `selfDestruct, breach, damage, shield, move, spawn, death, attack` but this is NOT the execution order. Impact: affects whether interceptors can absorb damage from structures they pass before attacking, and whether shields land before hits on a unit.

**[HIGH] Q2 — Turn limit and tiebreak**
No maximum turn count exists in any source. Tiebreak (who wins if both players reach 0 HP simultaneously, or game goes on indefinitely) is unspecified. Impact: cannot reason about endgame positions or time-as-resource.

**[HIGH] Q3 — Soft time penalty formula**
`time_damage_taken` field exists in endStats but HP-per-ms formula over the 15 s soft limit is not in any source. Impact: cannot model HP cost of expensive turns.

**[MEDIUM] Q4 — Exact self-destruct trigger**
Whether self-destruct fires (a) when unit reaches `most_ideal` non-edge tile, or (b) when it fails to find a next step from that tile. Also: behavior when path is blocked from turn 1 (step count < 5 requirement). Impact: affects wall placement strategies intended to block/trigger self-destructs.

**[MEDIUM] Q5 — HP on structure upgrade**
Code sets `max_health` to upgrade value but does NOT reset `health`. Implication: current HP is preserved through upgrade (HP is not refilled), but the new `max_health` cap applies. Documentation does not confirm this. Impact: upgrade timing — upgrading damaged structures does NOT heal them.

**[MEDIUM] Q6 — Y-targeting tiebreak semantics**
Docstring says "Lowest Y position" but this only matches P1 attacker behavior. P2 attackers prefer highest Y. Both prefer the least-advanced enemy. Confirmed by code but not by documentation. Impact: turret placement for maximizing focus-fire on isolated scouts.

**[LOW] Q7 — Pending removal cancellation**
Whether a structure flagged `pending_removal` can be un-flagged (cancel remove command) before the turns elapse. Not addressed in any source.

**[LOW] Q8 — `roundStartBitRamp` (value=5)**
Config field exists; `project_future_MP` uses `turnIntervalForBitSchedule` (=5) for ramp calculation, not `roundStartBitRamp`. Empirically, income ramp starts at T=5 (matching `roundStartBitRamp=5`), but the field is not referenced in Python code. May be engine-internal. Impact: `project_future_MP` may be inaccurate if these diverge in a future config.

**[LOW] Q9 — Base Wall refund rounding**
`0.9 × 1 SP = 0.9 SP` — unclear if engine floors to 0 or rounds to 1. No source specifies rounding behavior for refund amounts.

**[INFO] Q10 — Deprecated fields (confirmed dead)**
`coresForPlayerDamage`, `turnIntervalForBitCapSchedule`, `bitRampBitCapGrowthRate` are marked deprecated in index.html. `coresForPlayerDamage=1` is still in config and empirically confirmed active (replay shows SP gain on breach = 1 per unit that breaches via `metalForBreach`). Do not rely on `coresForPlayerDamage` for per-turn HP-damage bonuses.

---
<!-- END GAME_SPEC.md -->
