# Citadel Terminal — Implementation-Ready Reference Spec

**Purpose.** A self-contained blueprint for building our own fast Python action-phase simulator
and a search-driven agent for the **live 2026 Citadel ruleset** (`configs/competition.json`),
distilled from the archived top-5/1000 repo at
`reference/clones/CitadelTerminal` (GitHub `TahaKhanM/CitadelTerminal`). That repo reverse-engineered
`engine.jar` (CFR-decompiled) and shipped a Rust action-phase simulator with documented replay
parity, plus a pure-search agent. This document lets us reimplement both **without re-reading their
code**. Every claim is cited to a file + line in the reference clone.

> **Read-only source.** Nothing in `reference/` was modified. All paths below are relative to
> `reference/clones/CitadelTerminal/` unless prefixed with our repo's `docs/`, `configs/`, etc.

---

## 0. TL;DR of the reverse-engineering, and what it locks in

- The game engine resolves each turn in discrete **frames**; every frame runs **7 systems in a fixed
  order** (move → collision → shield-decay → shield-give → breach → self-destruct → attack) followed
  by `clear_destroyed` and `remove_own_unit`. Order is bytecode-verified from
  `Game.java:167-182 gameEngineLoop`.
- The engine keeps **4 persistent `PathFinder` instances** (one per target edge), each holding a
  **per-cell distance field (`pathlength[]`)** updated **incrementally** on wall add (`put`) / remove
  (`remove`) with **lazy re-validation** inside `getStep`. The stock gamelib `navigation.py` does a
  **stateless full-BFS every call** with a **different neighbor iteration order** → it diverges from
  the engine on mid-turn wall-death re-routing. **We must reimplement the engine model, not reuse
  stock navigation.**
- The reference's Rust port hit **19 exact-zero parity metrics across 87,677 engine frames** and
  **13,319/13,319 byte-identical fuzz frames** vs its own Python reference. Residual 0.30% traces to
  JVM HashSet iteration order (game-semantically irrelevant). This is the correctness bar to aim for.
- The agent is **pure search**: enumerate ~2,500 (defense×offense) candidate plans, sample K
  opponent replies from a replay-trained prior, roll every pair through the fast sim, commit the
  max-EU plan. No opening book, no scripted play.

---

## 1. Target ruleset constants (from `configs/competition.json`)

Verified by dumping `configs/competition.json` (extracted from a real ranked replay header,
`final_v11_vs_1654_elo_win.replay`). Unit index order is fixed everywhere: `0 FF Wall, 1 EF Support,
2 DF Turret, 3 PI Scout, 4 EI Demolisher, 5 SI Interceptor, 6 RM Remove, 7 UP Upgrade`.

### Resources (`resources` block)

| Key | Value | Meaning |
|---|---|---|
| `startingHP` | 40 | player health |
| `startingCores` (SP) | 8 | starting Structure Points |
| `startingBits` (MP) | 1 | starting Mobile Points |
| `coresPerRound` (SP) | 4 | base SP income/round |
| `bitsPerRound` (MP) | 1 | base MP income/round |
| `bitDecayPerRound` | 0.25 | 25% of carried MP lost before income |
| `maxBits` | 150 | MP cap (never binds in practice) |
| `roundStartBitRamp` | 5 | MP ramp start turn |
| `turnIntervalForBitSchedule` | 5 | MP ramp interval |
| `bitGrowthRate` | 1 | MP added per ramp step |
| `metalForBreach` | 1 | SP granted per **breaching mobile** |
| `coresForPlayerDamage` | 1 | **legacy — NOT applied by post-season-5 engine** (§5) |

### Structures (`unitInformation`)

| | Wall FF | Support EF | Turret DF |
|---|---|---|---|
| SP cost (base) | 1 | 4 | 2 |
| SP cost (upgrade) | **+2** | **+2** ⚠️ (see §10.1) | **+4** |
| HP base → upg | 60 → 200 | 1 → 40 | 60 → 100 |
| attack range base → upg | — | — | 2.5 → 3.5 |
| dmg-vs-mobile base → upg | — | — | 6 → 20 |
| dmg-vs-structure | — | — | 0 (mobile-only) |
| shieldPerUnit base → upg | — | 3 → 1 | — |
| shieldRange base → upg | — | 3.5 → 7 | — |
| shieldBonusPerY base → upg | — | 0 → 0.7 | — |
| refundPercentage base / upg | 0.9 / 0.8 | 0.9 / 0.8 | 0.9 / 0.8 |
| turnsRequiredToRemove base / upg | 2 / 3 | 2 / 3 | 2 / 3 |

### Mobiles (`unitInformation`)

| | Scout PI | Demolisher EI | Interceptor SI |
|---|---|---|---|
| MP cost | 1 | 3 | 1 |
| HP | 15 | 5 | 40 |
| attackRange | 3.5 | 4.5 | 4.5 |
| dmg vs mobile (`attackDamageWalker`) | 2 | 8 | 20 |
| dmg vs structure (`attackDamageTower`) | 2 | 8 | **0** |
| speed (`1/framesPerTile`) | 1.0 (every frame) | 0.5 (every 2) | 0.25 (every 4) |
| selfDestructDamageWalker/Tower | 15 | 5 | 40 |
| selfDestructRange | 1.5 | 1.5 | 1.5 |
| selfDestructStepsRequired | 5 | 5 | 5 |
| playerBreachDamage | 1 | 1 | 1 |
| metalForBreach | 1 | 1 | 1 |

`getHitRadius ≈ 0.01` for all units; range checks use `dist <= range` (the sim uses squared distance
plus a `+1e-9` epsilon — see §3.2). Interceptor cannot damage structures (`attackDamageTower=0`).

---

## 2. Action-phase frame loop (the heart)

**Source of truth:** `algos/athena/sim_rs/src/sim.rs:80-144` (`simulate_action_phase`) and
`algos/athena/sim_rs/src/systems.rs` (each system), which mirror `Game.java:167-182 gameEngineLoop`
+ `GameMain.runLoop:268-318`.

### 2.1 Precondition

`state` already reflects the **deploy phase**: all structures placed/upgraded/marked-for-removal and
all mobiles spawned (with `move_buildup=0, steps_taken=0, last_move=SPAWNED(0),
finished_navigating=false, reached_target=false, breached=false, shield=0`). Each mobile carries a
`target_edge` computed at spawn from its spawn tile (§4.6). Resources were already deducted at
deploy.

### 2.2 Per-frame ordered steps

```
function simulate_action_phase(state, config, max_frames=200):
    f = 0
    while f < max_frames:
        system_move(state)            # 1. movement by speed cadence
        system_collision(state)       # 2. NO-OP in this config
        system_shield_decay(state)    # 3. NO-OP (shieldDecay=0)
        system_shield_give(state)     # 4. supports shield newly-in-range friendly mobiles
        system_breach(state)          # 5. finished & reached_target → score + refund + destroy
        system_self_destruct(state)   # 6. finished & !reached & steps>=5 → AOE + destroy
        system_attack(state)          # 7. every damaging unit fires once (turrets then mobiles)
        clear_destroyed(state)        # remove hp<=0 structures (pf.remove each) + hp<=0 mobiles
        system_remove_own_unit(state) # process pending removals whose delay elapsed → refund
        f += 1
        if state.p1.hp <= 0 or state.p2.hp <= 0: break   # engine processEndGame(false)
        if state.mobiles is empty:                 break   # engine walkersAlive scan
    return  # p{1,2} damage dealt = start_hp - end_hp (clamped >=0)
```

Notes bytecode-verified in `research/engine_decompiled/GOTCHAS.md`:
- The termination gates are checked **after** the full frame (systems + both cleanups), matching
  `GameMain.runLoop`. GOTCHAS #10: the HP≤0 gate ends the phase even if walkers remain — FAST mode
  originally missed this and ran extra frames.
- `clear_destroyed` in the engine runs at **start and end** of `gameEngineLoop`; collapsing it to
  once-per-frame-at-end is equivalent because end-of-frame-N == start-of-frame-(N+1). The very first
  frame needs no pre-clear (deploy produces no dead units).
- `max_frames=200` is a SimCore safety cap; the engine has none (it terminates on the two real
  gates). The PyO3 entry uses 200 (`lib.rs:221`).

### 2.3 system_move — cadence + one step (`systems.rs:215-256`)

Per navigating mobile (skip if `hp<=0` or `finished_navigating`):
```
buildup += speed                       # Scout 1.0, Demo 0.5, Interceptor 0.25
if buildup < 0.9999: continue          # MOVE_THRESHOLD
buildup -= 1.0
(nx, ny) = pathfinder[target_edge].get_step(x, y, last_move)   # §4
last_move = HORIZONTAL if ny == y else VERTICAL
if (nx,ny) == (x,y):                    # stuck → done navigating
    finished_navigating = true
    reached_target = (x,y) in edge_tiles(target_edge)   # SPECIFIC edge, not "any edge"
    continue                            # do NOT move
else:
    (x,y) = (nx,ny); steps_taken += 1
```
GOTCHAS #6: `finished_navigating` is set **only on a same-tile return** (delta 0). Moving one tile,
even to the last reachable one, never sets it. GOTCHAS #7: `reached_target` checks the mobile's
**own** target-edge tile set, not any edge.

### 2.4 Simultaneity / ordering rules (crucial for exactness)

- **Within a system, effects apply sequentially** in a deterministic order, not globally
  simultaneously. Damage from attacker A is applied before attacker B fires, so B sees A's kill.
- **Attacker order (`system_attack`):** all live turrets first (in game-object insertion order),
  then all mobiles (insertion order). Each attacker fires **exactly once**.
- **A unit killed earlier in the frame still gets to fire** its own attack this frame (engine gate
  `isEnabled() || attackWhenDestroyed`). Concretely: a mobile reduced to hp≤0 by a turret earlier in
  `system_attack`, or one that self-destructed in `system_self_destruct`, still attacks in the mobile
  phase. **Only `breached` mobiles are excluded from attacking** (`systems.rs:1014-1017`,
  `attacker_mobile_idxs` gate is `!breached`).
- **Self-destruct + attack in the same frame:** a stuck unit self-destructs (deals AOE) in step 6 and
  *also* deals its normal attack in step 7. Its hp is set to 0 in step 6 but it is not `breached`, so
  it still fires. It is removed in `clear_destroyed`.
- **Death is realized at `clear_destroyed`** (hp≤0 units popped), but a unit with hp≤0 is treated as
  dead **immediately** by later target scans (they skip `hp<=0`).
- **Overkill is discarded:** a 5-HP unit taking 8 damage loses no carry-over to another unit.

---

## 3. Combat systems in detail

### 3.1 Damage application (`apply_damage`, `systems.rs:107-118`; `HealthComponent.java:62-89`)

```
apply_damage(hp, shield, dmg) -> (new_hp, new_shield, died):
    if dmg <= 0: return (hp, shield, false)
    old_hp = hp
    if shield >= dmg:                       # shield fully absorbs
        return (hp, shield - dmg, false)
    new_hp = hp - (dmg - shield)            # spillover hits HP; shield wiped
    died = (new_hp <= 0.001) and (old_hp > 0.0)   # DEATH_EPS = 0.001f
    return (new_hp, 0.0, died)
```
`died` fires only on the first alive→dead transition. All arithmetic in **f32** (see §6.3).

### 3.2 Targeting cascade (`pick_target_*`, `systems.rs:656-887`; `TargetAndAttackSystem.java:38-97`)

Candidate set = all enemy units in range. **Range test uses squared distance:**
`dx*dx + dy*dy <= range*range + 1e-9` (integer tiles make squared f32 exact; provably equivalent to
the engine's `sqrt` comparison — see `systems.rs:738-745`). Priority filters, applied in order,
first survivor wins:

1. **Walkers (mobiles) before structures.** An attacker only targets structures if **no mobile is in
   range**. (A mobile attacker with `attackDamageTower=0` — Interceptor — and a Turret
   (`attackDamageTower=0`) therefore **never** target structures at all.)
2. **Nearest** — smaller squared distance.
3. **Lowest `currentHP + shieldHP`** — the engine uses `getCurrentHP()+getShieldHP()`, **not** raw
   HP (GOTCHAS #3 corrected the docs). For structures (no shield) this is just HP.
4. **Closest to the attacker's OWN edge** — minimize `|target.y − attackerStartY|`, where
   `attackerStartY = 0` for player-1 (bottom) attackers and `28` for player-2. GOTCHAS #3:
   this is *closest to the attacker's edge*, not "deepest into your half".
5. **Farther from centerline** — **larger** `|x − 13.5|` (GOTCHAS #4; CFR masked the direction).
6. **Larger integer UID** — `Integer.parseInt(uid)` (GOTCHAS #5). UIDs are monotone so this is
   usually the most-recent spawn, but the comparison is strictly the parsed int.

Damage is applied immediately after selection via `apply_damage`. HIGH priority = walker target;
if none, LOW priority = structure target (only if attacker has `attackDamageTower>0`).

### 3.3 Shields (`system_shield_give`, `systems.rs:297-386`; `ShieldSystem.java:28-57`)

Runs **after** movement (GOTCHAS "assumptions wrong" #2 corrected the docs — old docs had shields
before movement). Per live Support with `shieldPerUnit>0`:

- **Amount:** `amount = shieldPerUnit + (13.5 − |13.5 − support.y|) * shieldBonusPerY`.
  - Base support: `shieldPerUnit=3, shieldBonusPerY=0, range=3.5` → flat **3**.
  - Upgraded support: `shieldPerUnit=1, shieldBonusPerY=0.7, range=7`. For a bottom-half support
    (`y ≤ 13`) this reduces to **`1 + 0.7·y`** (at y=13 → 10.1). The `13.5 − |13.5 − y|` form makes
    it symmetric so both players get shield scaled by depth-from-own-edge.
- **Who:** only **friendly mobiles** currently within `shieldRange` (Euclidean, `dist <= range +
  1e-9`). Structures are never shielded.
- **Once per (support, mobile) pair for the whole action phase.** Each support keeps a
  `shielded_already` list of mobile UIDs (persists across frames). A mobile re-entering range is not
  re-shielded by the same support (`systems.rs:348-352`).
- **Stacking:** unbounded across *different* supports. A scout passing 4 back-row upgraded supports
  gains ~40 shield.
- **Overflow above max HP:** shield is a separate pool added on top of HP (raises effective health
  above `startHealth`). It is consumed first by `apply_damage`. **No decay** (`shieldDecay=0`).

### 3.4 Breach (`system_breach`, `systems.rs:398-441`; `BreachSystem.java:21-37`)

Gate: `finished_navigating AND reached_target`. Effects, in order:
- Enemy `HP -= playerBreachDamage` (=1).
- Owner `SP += metalForBreach` (=1), then `round01` (§5.3). **Immediate**, not next-turn.
- Emit Death event; set `breached=true`, `hp=0` (so `system_self_destruct` and `system_attack` skip
  it). Removed in `clear_destroyed`.

### 3.5 Self-destruct (`system_self_destruct`, `systems.rs:462-636`; `SelfDestructSystem.java:24-63`)

Gate: `finished_navigating AND NOT reached_target AND NOT breached`. Snapshot the set of qualifying
mobiles first (new deaths inside the loop don't rescind an SD). For each:
- If `steps_taken >= selfDestructStepsRequired` (=5): deal `selfDestructDamageWalker` to every enemy
  **mobile** within `selfDestructRange` (=1.5, Euclidean) and `selfDestructDamageTower` to every
  enemy **structure** within range. Iterate mobiles then structures in insertion order; apply damage
  immediately (structures have shield 0). Deaths inside are immediate.
- If `steps_taken < 5`: **no AOE** — the unit is wasted.
- **Always destroyed** regardless (hp=0), then removed in `clear_destroyed`.
- Event emission: one `GlobalSelfDestruct` when walker-dmg == tower-dmg (always true here since both
  equal the unit's starting HP), else two. Damage/Death events per victim precede it.

Tactical: a trapped Interceptor deep in enemy lines is a 40-damage bomb; intentional dead-end trap
pathing is a known strategy.

### 3.6 Cleanup + own-unit removal

- **`clear_destroyed`** (`systems.rs:1395-1420`): pop every structure with `hp<=0` (call
  `pathfinder.remove(x,y)` on **all 4** pathfinders, and drop from `pending_removal`); `retain` only
  `hp>0` mobiles. Sets a `structures_dirty` flag if any structure died (invalidates cached
  attack/shield scratch lists).
- **`system_remove_own_unit`** (`systems.rs:1435-1517`; `RemoveOwnUnitSystem.java:20-34`): for each
  structure marked for removal at turn `t_start`, if `t_start + turnsRequiredToRemove <=
  current_turn`, refund SP (§5.2), emit Death(removed=true), pop it, and `pathfinder.remove`.

---

## 4. Pathfinder — the engine's persistent incremental model

**Sources:** `research/engine_decompiled/PATHFINDER_SPEC.md` (behavioral spec with `PathFinder.java`
line cites), `algos/athena/sim_rs/src/pathfinder.rs` (993-line bit-exact port). This is the single
place where the stock gamelib diverges from the engine; **reimplement this model, do not reuse
`navigation.py`.**

### 4.1 Instance model

- **4 PathFinder instances per game**, one per target edge (TR=0, TL=1, BL=2, BR=3). A mobile's
  navigation points at the instance matching its spawn-derived `target_edge`.
- Each instance holds **persistent per-cell state** across frames, updated **incrementally** by
  `put`/`remove`, never rebuilt from scratch. Arrays of length `dimension²` = 784 (28×28):
  - `status[]` (byte): `INVALID=0, OPEN=1, WALL=2`.
  - `pathlength[]` (short): BFS distance to the nearest edge (perfect) tile for an OPEN cell; 0 for
    edge cells. **This is the persistent distance field.**
  - `idealness[]` (int): packed `(yIdealness<<16)|xIdealness`; edge cells = `Integer.MAX_VALUE`.
  - `parentDirection[]` (short bitmask), `visited[]`, `explored[]`, `perfectLookup[]`.
  - `board_invalid` (bool): flips true on first `remove` since last validate; triggers a global
    sweep.
- **Construction** (`pathfinder.rs:193-261`): pre-mark the 4 triangular off-diamond corners as WALL;
  mark each edge (perfect) tile OPEN with `pathlength=0, idealness=MAX`; mark initial walls WALL.
- **Neighbor order matters for tie-breaks:** `NEIGHBOR_X=[+1,-1,0,0], NEIGHBOR_Y=[0,0,+1,-1]` =
  (RIGHT, LEFT, DOWN, UP); `PARENT_DIRECTION=[LEFT,RIGHT,DOWN,UP]`.

### 4.2 `put(x,y)` — wall added (`pathfinder.rs:381-434`; `PathFinder.java:82-119`)

1. If already WALL → no-op. Else mark WALL.
2. Push the 4 orthogonal **OPEN** neighbors into a queue.
3. BFS outward: for each popped cell, check whether its `pathlength` is still achievable via some
   neighbor with `pathlength == self-1`. If yes → keep. If no → set INVALID and push its OPEN
   neighbors (cascading invalidation). Edge cells (pathlength 0) are always kept.
4. `put` does **not** recompute distances — it only invalidates cells that lost their shortcut.
   Re-validation is deferred to the next `getStep` (§4.5).

### 4.3 `remove(x,y)` — wall destroyed (`pathfinder.rs:438-466`; `PathFinder.java:121-141`)

1. If not WALL → no-op.
2. If the tile is an edge (idealness MAX) → set OPEN, pathlength 0. Else set INVALID.
3. If `board_invalid` was false → set it true **and wipe every non-edge OPEN cell to INVALID** (a
   full sweep). Rationale: after a wall dies, virtually every non-edge cell's cached distance is
   suspect until re-validated. This global sweep is the key behavior the stock BFS misses.

### 4.4 `idealness_search` + `validate` (`pathfinder.rs:486-659`; `PathFinder.java:143-309`)

Lazy re-validation, run from `getStep` on the tiles that might be INVALID (unit's own tile + any
INVALID neighbor):
- `idealness_search(tx,ty)`: BFS outward across all non-WALL cells tracking the best `idealness`
  reachable; builds `parentDirection[]` back-pointers and collects `start_search_at` = all cells that
  tie the best-idealness-at-best-pathlength. OPEN cells act as cheap distance anchors; INVALID cells
  contribute their raw idealness.
- `validate`: from the anchor seeds, BFS back along `parentDirection` pointers in layers, assigning
  `pathlength = current_layer` and `idealness = searchedBestIdealness` to each cell until the target
  tile is reached. This restores a consistent OPEN distance field lazily.

### 4.5 `get_step(x, y, prev_direction)` — one step (`pathfinder.rs:707-836`; `PathFinder.java:345-412`)

The 6-stage pipeline (see `PATHFINDER_SPEC.md §6`):
1. **Candidates:** push self, then each non-WALL neighbor in (RIGHT, LEFT, DOWN, UP) order. Push any
   INVALID neighbor + self into `requires_validation`, then run `validate` (§4.4).
2. **Filter #1 (min pathlength, compaction):** `s = INT_MAX`; scan candidates front-to-back, keep
   each whose `pathlength <= s` and update `s = pathlength`. (Bytecode confirms `s` inits to
   `Integer.MAX_VALUE` — `PATHFINDER_SPEC.md §6.7`; CFR mislabeled the slot.)
3. **Filter #2 (strict equality):** keep only candidates with `pathlength == s`.
4. **Filter #3 (zigzag, only if >1 survivor):** drop a candidate whose axis matches the previous
   move — `prev==VERTICAL && sx==x` (drop), `prev==HORIZONTAL && sy==y` (drop), `prev==SPAWNED &&
   sy==y` (drop → first move prefers vertical). "Stay put" always matches, so it's dropped unless it
   is the sole candidate.
5. **Filter #4 (toward target, only if >1):** keep a candidate only if `sx == x + dir.x` **or**
   `sy == y + dir.y` (target-edge direction vector).
6. **Return:** first remaining survivor; if none, return `(x,y)` (stuck → triggers finish/SD). With
   ties still remaining, the **push order** (self, +x, −x, +y, −y restricted to survivors) decides.

**Self-destruct target selection (destination fallback):** when the target edge is unreachable, the
idealness search naturally routes the unit to the reachable tile with best idealness (deepest into
enemy territory, biased to the target corner). When it can step no further, `get_step` returns the
same tile → `finished_navigating=true, reached_target=false` → self-destruct next-frame (§3.5). There
is no separate "find SD tile" routine; it falls out of the same idealness machinery.

### 4.6 Spawn → target edge (`state_adapter.py:60-72`, `pathfinder.rs:865-874`)

```
bottom-left  spawn (x<14, y<14)  -> target TOP_RIGHT    (0)   dir (+1,+1)
bottom-right spawn (x>=14, y<14) -> target TOP_LEFT     (1)   dir (-1,+1)
top-left     spawn (x<14, y>=14) -> target BOTTOM_RIGHT (3)   dir (+1,-1)
top-right    spawn (x>=14,y>=14) -> target BOTTOM_LEFT  (2)   dir (-1,-1)
```
Edge tiles: TR `(41−y, y)` y∈[14,28); TL `(y−14, y)`; BL `(13−y, y)` y∈[0,14); BR `(y+14, y)`.

### 4.7 Where stock `navigation.py` diverges (reuse vs reimplement)

`algos/oracle_pure/gamelib/navigation.py:116` returns neighbors as
`[[x,y+1],[x,y-1],[x+1,y],[x-1,y]]` = **(UP, DOWN, RIGHT, LEFT)**, and it runs a **stateless full BFS
from scratch every call** (`navigate_multiple_endpoints`). The engine uses **(RIGHT, LEFT, DOWN, UP)**
neighbor order and a **persistent, incrementally-maintained** distance field with lazy validation and
the `remove` global sweep. Consequences:
- **Different tie-break order** → different chosen next-tile when multiple minima exist.
- **Mid-turn wall death** (a structure destroyed during the action phase) triggers the engine's
  global INVALID sweep + lazy re-validation, which produces a specific re-route. Stock BFS just
  recomputes fresh with the wrong neighbor order → **different ultimate path → different damage
  distribution.** This was the exact residual the reference fixed (`PATHFINDER_SPEC.md §10`, turns
  m15303042/70 and m15302627/50). After porting the engine model, `validate.py` reported
  `max_hp_err = 0` on every turn.

**Decision: reimplement the engine PathFinder (persistent put/remove/getStep). Do NOT reuse stock
navigation.** It is the load-bearing correctness component and the single biggest perf cost.

### 4.8 Measured pathfinder/sim speedups (§ their perf work)

- Pathfinder dominated Python runtime (~66% per cProfile). The Rust port is the real lever.
- With a per-`(x,y,last_move)` **step cache invalidated by a generation counter** on any put/remove
  (O(1) invalidation), and a **walk-warmup** that primes only the tiles each mobile will query, the
  Rust sim hit ~14,300 sims/s single-core. A naive full-arena `prewarm_step_cache` corrupted
  pathfinder state on some wall mazes (6/10,000 fuzz configs) — **do not prewarm by scanning every
  tile; walk each live mobile's path from spawn to stuck instead** (`systems.rs:170-195`).

---

## 5. Economy & scoring

### 5.1 Restore phase (start of each turn > 0), order

1. **MP decay:** `mp = round01(mp * (1 − bitDecayPerRound))` = `mp * 0.75` snapped to nearest 0.1.
2. **Base income:** `SP += 4`; `MP += mp_income(turn)` (formula below); `MP` capped at `maxBits=150`.
3. **Breach SP** was already credited **immediately** during the action phase (§3.4), not here.
4. Resource-generating supports: **none in this config** (upgraded EF shields, does not generate).

### 5.2 Exact MP income (`GameMain.calculateFoodGivenForTurn`; `GAME_RULES.md §3.1`)

```
if turn + 1 < roundStartBitRamp(5):  mp_income = bitsPerRound(1)
else:  mp_income = bitsPerRound + ((turn+1 - roundStartBitRamp)/turnIntervalForBitSchedule + 1) * bitGrowthRate
     = 1 + ((turn+1-5)//5 + 1) * 1
```
Buckets: **turns 0–3 → +1, 4–8 → +2, 9–13 → +3, 14–18 → +4 …** These shift **one turn earlier** than
the common `1 + turn//5` approximation. **Use the exact formula** — the approximation is wrong at
bucket boundaries (their own depth-2 projection uses the approximation and is knowingly slightly off,
`search.py:143`).

### 5.3 Refund (`system_remove_own_unit`, `systems.rs:1474-1477`)

```
total_cost = base_cost_sp + (upgrade_cost_sp if upgraded else 0)
hp_pct     = current_hp / max_hp(upgrade-state)          # damaged structures refund less
refund     = round01(total_cost * hp_pct * refund_pct)   # base 0.9, upgraded 0.8
```
Credited when `turn_start_removal + turnsRequiredToRemove <= current_turn` — **base 2 turns,
upgraded 3 turns**. You do not get the structure back; you get delayed SP. Upgrade-then-remove is
lossy (0.8 vs 0.9). Refund is deferred, so you cannot pivot defense in a single turn via
remove-and-replace.

### 5.4 `coresForPlayerDamage` — legacy, DO NOT double-count (GOTCHAS #1)

The `resources` block contains `coresForPlayerDamage: 1`, but `Config.java:311` only reads it in the
**pre-season-5** mechanics branch. Under the live season config the engine's only SP-bonus mechanism
is `BreachSystem.addToMetal(metalForBreach)` = **+1 SP per breaching mobile**. Because every mobile's
`playerBreachDamage=1`, this is numerically identical to "+1 SP per HP damage dealt", but the
mechanism is **breach-based** (per breacher, credited at breach time). The reference sim loads the key
(defaulting to 1.0) but **never applies it** (`config.rs:399-406`; only `metal_for_breach` is used).
**Our sim must credit SP once per breacher and must not add a separate per-HP bonus.**

### 5.5 Win / tiebreak

- Reduce opponent HP 40 → 0 → immediate win. Else higher HP at end of **round 100** wins.
- HP tie at round 100 (or both hit 0 same frame) → **lower total computation time** wins. Do not
  waste time budget when even.
- Economic asymmetry: every HP the opponent loses → you gain +1 SP next turn; every HP you lose →
  opponent gains +1 SP. Letting scouts through is a bigger economic loss than it looks.

---

## 6. Simulator engineering notes (for our Python build)

### 6.1 State schema (the PyO3 dict, `lib.rs:80-203`, `sim_eval.py:82-111`)

```
state = {
  "turn": int,
  "p1": {"hp": f, "sp": f, "mp": f},        # p1 = bottom, p2 = top
  "p2": {"hp": f, "sp": f, "mp": f},
  "structures": [ {"xy":[x,y], "type_idx":int, "upgraded":bool, "hp":f,
                   "uid":str(int), "player":1|2, "turn_start_removal":int|None} ],
  "mobiles":    [ {"xy":[x,y], "type_idx":int, "hp":f, "shield":f, "uid":str(int),
                   "player":1|2, "spawn_xy":[x,y], "target_edge":0..3,
                   "steps_taken":int, "move_buildup":f, "last_move":0|1|2,
                   "finished_navigating":bool, "reached_target":bool, "breached":bool} ],
}
```
Structures are keyed by `(x,y)` in an **insertion-ordered map** (they use `IndexMap`); mobiles are a
list in spawn order. UIDs are numeric strings parsed to int. Attacker/target ordering depends on this
insertion order — **preserve it** (Python `dict` is insertion-ordered; use a list for mobiles).

### 6.2 Applying deploys to build the pre-action state (`plan.py:206-335`)

`apply_to_state_dict` mutates a state dict per a plan: spawn structures (full HP, new UID, deduct SP);
mark upgrades (`upgraded=true`, bump HP to upgraded startHealth scaled by current damage fraction,
deduct upgrade SP); mark removals (`turn_start_removal = current_turn`); spawn mobiles (full HP,
`shield=0`, `target_edge` from spawn tile, deduct MP per unit until budget runs out). Resource
deducts are `round(_, 1)`. This is how a search candidate becomes a simulatable state.

### 6.3 Float precision (GOTCHAS #8, #9; `config.rs`, `systems.rs:75-80`)

- **All combat arithmetic in `float32`.** The engine is Java 32-bit float. Python must pin
  `np.float32` (or a `struct`-based round-trip) at every arithmetic site or accept 1-ULP drift.
- `round01(x) = float(round(x*10)/10)` cast through f32. Java `Math.round` is half-up; Python `round`
  is half-to-even — but SP/MP deposits land on whole tenths so no halfway inputs occur in practice.
  Still, route resource mutations through a single `round01` helper.
- **Config copy-then-patch** (`config.rs:195-257`; `Config.java:99-189`): build the base unit fields,
  then build the upgrade variant by **cloning the fully-populated base and overlaying only the keys
  present in the `upgrade` dict**. Missing upgrade keys inherit the base value. This is exactly why
  the EF upgrade cost is ambiguous (§10.1) — implement the inheritance faithfully.

### 6.4 JVM HashSet non-determinism (GOTCHAS #8) — the only non-exact residual

`ProximityArena` uses a `HashSet<Pair>` whose iteration order depends on JVM identity hashes. This
permeates 4 event buckets (`event_damage`, `event_selfDestruct`, `p1_mobiles`, `p2_mobiles`) —
per-player **totals, attack counts, deaths, and HP are identical**, only the *distribution* of a
same-multiset differs. Accept this as a ≤1-ULP / same-multiset band (0.30% of frames). Our sim will
be deterministic; do not chase byte-parity on these 4 columns against the JVM.

### 6.5 Perf targets (reference-measured)

| Impl | Throughput | Note |
|---|---|---|
| Python reference (mypyc + Cython `_fastsim`) | ~336 sims/s | pathfinder is the bottleneck |
| Rust FAST, 1 core | ~14,300 sims/s | ~43× Python |
| Rust FAST, 10 threads | ~75,000 sims/s | rayon; allocator contention caps per-core efficiency |
| Rust INSTRUMENTED, 1 core | ~14,300 sims/s | events elided via cfg when not needed |

**Implication for us:** pure Python (~300–400 sims/s) supports only a *few hundred* rollouts inside
15 s. To search thousands of plans we need either (a) a compiled core (Rust/PyO3, Cython, or numba)
for the frame loop + pathfinder, or (b) aggressive candidate culling (§7). The reference's verdict:
pathfinder + attack inner loops must be compiled; everything else can stay Python.

---

## 7. Agent architecture (what made it top-5)

**Shipped agent:** `algos/smart_oracle_F2/` (search engine + adaptive layer). **Search engine:**
`algos/oracle_pure/oracle_core/`. Philosophy (README): *every* move is the output of a search loop;
no hand-tuned rules, no opening book, no scripted mid/endgame.

### 7.1 Turn loop (`smart_oracle_F2/algo_strategy.py`, `oracle_core/search.py`)

```
on_turn:
  1. base_state = adapt_game_state(live_gamestate)          # → sim dict (§6.1)
  2. candidates = enumerate_plans(...)                      # up to ~2,500 (defense×offense)
  3. opp_samples = opp_model.sample(k)                      # replay-trained prior + adversarial
  4. Phase-1 cull: score every candidate vs k_opp_phase1(=1) opp samples → mean utility
  5. Phase-2 confidence: top phase2_top_n(=30) candidates re-scored vs k_opp(=6) samples
  6. Depth-2 (optional): top depth2_top_n(=3) get a +1-turn projection; combined = 0.6*s1 + 0.4*s2
  7. Commit argmax-EU plan; apply to live game_state; submit
```
The **hold-all-MP** plan and the **do-nothing defense** plan are always candidates, so **bank-vs-
commit falls out of the search**: an attack is committed only when its simulated EU beats banking.
There is no explicit EV threshold constant — it is the max over the candidate set.

### 7.2 Candidate generation (`enumerator.py`)

- **Defense atoms** (each a priority-ordered list, greedily placed while SP allows): full skeleton
  (anchor turrets + inner-corner turrets + sidelane + outer + diag + wall row + edge walls),
  anchor-only, walls-only (k∈{2,4,6,8,12}), diag-reinforce, side-biased (left/right heavy), support
  back-row, second-ring, upgrades-only (k∈{2,4,8,16} most-valuable structures), refund-and-replace
  (damaged turrets <40% HP), reactive patches near recent breach tiles, and **empty**.
- **Offense atoms:** scout rushes from many launchers × batch sizes {4,6,8,10,12,16,max}; demolisher
  rushes; interceptor screens (off-axis launchers); mixed waves (1–2 demo + 4–8 scouts); two-prong
  splits; and **hold-all-MP**.
- **Product:** `enumerate_plans` = defense × offense, capped at `max_plans` (2,500 for F2). Every
  atom is gated by **tile legality + budget feasibility** before inclusion. Distinct plans only
  (dedup by op signature).

### 7.3 Value function (`oracle_pure/oracle_core/value.py`)

Scores a **post-action** state from our perspective. Exact terms/weights (`VALUE_WEIGHTS`):
```
U = 100·(my_hp − opp_hp)                                  # HP differential DOMINATES
  + 1.0·(my_struct_value − opp_struct_value)              # defensive-contribution, NOT refund
  + 0.5·(sat(my_sp) − sat(opp_sp)) + 0.5·(sat(my_mp) − sat(opp_mp))   # saturating resources
  + 25·(Δbreaches_self − Δbreaches_opp)                   # per-breach swing
  + 2.0·(#upgraded_supports)·min(#my_mobiles, 8)          # support-scout synergy
```
- **HP weight 100** because the turn-100 tiebreak is HP; anything costing HP is enormously expensive.
- **Structure value = defensive contribution**, not refund value (refund biases toward liquidation).
  Per-(type,upgraded) coefficient, scaled by HP fraction, halved if marked for removal:
  Wall 1.5/6.0, Turret 4.0/12.0, Support 0.5/10.0 (base/upgraded). Walls were raised 3× because a
  1-turn sim understates their multi-turn tanking role.
- **`sat(x)`**: linear up to 10, then `10 + 10·ln(1+(x−10)/10)` — **discourages hoarding** past ~1
  turn of income.
- Anti-symmetric: `U(state, p=1) = −U(state, p=2)` for HP/struct/tactical terms.

### 7.4 Opponent model (`opponent_model.py`)

- **Prior**: offline-built from **427 ranked replays** (`tools/build_opp_model.py`), cached JSON,
  bucketed by `(turn_band, opp_mp_band, our_mp_band, breach_band)`. Each bucket holds
  `(action_signature, weight)` pairs. A signature = `(scout_count, demo_count, int_count, +launcher
  bucket per type)`; launcher buckets map x-position to `{L_corner, L_mid, L_diag, center, R_diag,
  R_mid, R_corner}`.
- **Posterior**: updated live from the opponent's observed spawn events (`on_action_frame`). Posterior
  dominates once ≥3 observations exist in a bucket, else the prior dominates.
- **Adversarial injection**: always add a "no-offense" sample plus max-MP scout rushes from center +
  all four corners/mids, and demolisher pushes (if opp MP≥3), so the search defends threats the prior
  never saw (`opponent_model.py:319-351`). This is what keeps a purely empirical prior from being
  exploited by adaptive opponents.
- **Sampling** returns k materialized `ActionPlan`s (top-weighted, or weighted-with-replacement),
  filtered to opp's MP budget.

### 7.5 Adaptive layer (F2 only) — gate, don't decide

- **`opp_classifier.py`**: over a rolling 10-turn window, measures spawn-tile concentration and
  unit-type diversity → labels opponent `single_archetype` (concentration ≥0.6 and ≤2 types) or
  `multi_archetype` (concentration ≤0.4 and ≥3 types), else `None`. Deliberately conservative.
- **`funnel_detector.py`**: tracks tiles where the opponent keeps breaching. Declares a funnel zone
  (LEFT x≤7 / RIGHT x≥20 / CENTER) when ≥6 of the last 12 breaches concentrate in one zone **and**
  ≥40% land on a single tile.
- **Gate:** the funnel response fires **only** when the detector fires **and** the classifier says
  `single_archetype`. When engaged, `funnel_target` reshapes search inputs — it filters opp samples
  to those attacking that zone and injects zone-focused defense templates — **but the search still
  decides**. A wrong read never makes the agent worse; it just forgoes a specialization. README:
  "the model only gates and the search decides — that's why adaptation added wins without costing
  any."

### 7.6 Time management (15 s budget)

- `TURN_WATCHDOG_S = 13` (SIGALRM, 2 s margin under the 15 s cap); `SEARCH_BUDGET_S = 11.0`.
- The search **checks the deadline before every sim call** and returns best-so-far; it never does
  "fixed work then score". Phase-1 culls cheaply (1 opp sample each), phase-2 spends the confidence
  budget on the top 30, depth-2 on the top 3.
- On watchdog fire or any exception → a **weak** safe fallback (4 corner turrets + scout rush). It is
  intentionally weak so it never substitutes for the search.

### 7.7 Why it finished top-5 (README + variant reports)

1. **Exact fast simulator** → the search evaluates thousands of real futures per turn instead of
   trusting heuristics.
2. **Search owns every decision** → no unhandled-opponent holes that rule-sets have.
3. **Adversarial opp sampling + prior** → robust to unseen attacks.
4. **Adaptation as a gate, not a decider** → specialization with zero regression (12-0 final local
   benchmark, gated on keeping every prior win).
5. **Loss-driven iteration** (vd → F → F2): each ranked loss was replayed frame-by-frame; fixes
   lowered the funnel trigger, added a center-drill vector, and placed templates at the exact loss
   tiles.

---

## 8. Validation harness (how they proved parity, and how WE should)

**Reference:** `algos/athena/sim/SIM_PARITY.md`, `validate.py`, `cross_validate.py`, `fuzz.py`,
`invariants.py`, `metamorphic.py`, `PARITY_REPORTS/`.

### 8.1 Their gate ("C-tight-coherent")

- **STRICT — 19 columns @ exact zero** across every action-phase frame of 23 ranked replays (87,677
  frames): `p{1,2}_hp/sp/mp`, `p{1,2}_structures/removal/upgrade`, and events
  `attack/breach/death/melee/move/shield/spawn`. Any nonzero frame = regression.
- **CASCADE — 4 columns** (`p{1,2}_mobiles`, `event_damage`, `event_selfDestruct`) accepted under
  multiset-equality + ≤1-ULP-f32, <1% of corpus, 100% JVM-HashSet-attributable (§6.4). Measured
  262/87,677 = 0.30%.
- **Python↔Rust cross-validation:** 13,319/13,319 fuzz frames + 3,319 ranked frames byte-identical
  under canonical-key ordering. 42/42 Rust unit tests. Two 1,000,000-config fuzz runs (seeds 42, 17),
  0 failures. 75 invariants over 1,486 ranked turn-starts + 10,000 fuzz configs. 4 metamorphic
  relations (e.g. determinism) over ~45,944 runs.

### 8.2 How to build OUR validation against `engine.jar`

We have `engine.jar` locally (per `docs/live_config.md`). Recommended pipeline:

1. **Replay parser.** A `.replay` file is newline-delimited JSON: leading blank line(s), then the
   **config line (line-1 of the header is the live server config — use it, see §10.1)**, then per-
   frame states, then `endStats`. Each frame has `turnInfo [stateType, turnNumber, actionFrame,
   frameCount]` (stateType 0=deploy,1=action,2=end), `p1Stats [hp, sp, mp, time]`, `p2Stats`,
   `p1Units`/`p2Units` (indexed by type `[FF,EF,DF,PI,EI,SI,RM,UP]`, each `[x,y,hp,unitId]`), and
   `events` (`spawn, move, attack, damage, death, breach, selfDestruct, shield, melee`).
2. **Frame-exact replay parity.** For each ranked replay: reconstruct the pre-action state at each
   turn from the last deploy frame, run our sim, and diff **every action frame** against the replay's
   frames on the 19 STRICT columns (max_err = 0) and the 4 CASCADE columns (multiset/1-ULP band).
   **Beware `player_index` conventions:** starter gamelib uses 0=self/1=opp; raw action-frame JSON
   uses 1=self/2=opp (GOTCHAS-adjacent; `CLAUDE.md` note 6).
3. **Engine round-trip (stronger).** Drive `engine.jar` with scripted deploys (via the starter kit's
   `run_match.py` / `test_algo_*`) and diff full action frames — this exercises states the ranked
   corpus doesn't cover.
4. **Fuzz + invariants.** Random legal boards + deploys, assert conservation invariants (HP monotone
   non-increasing, SP/MP non-negative, shield-once-per-support, breach⇒reached_target, etc.), and run
   metamorphic checks (determinism, mirror symmetry).
5. **Optional: diff against their Rust sim** as a fast oracle. We can run their `sim_stdio`/PyO3
   binding on the same states — but license (§9) means treat it as a *checking oracle*, not code to
   ship.

Target gate for us: **19 STRICT columns at 0 error across all local ranked replays**, matching their
bar, before trusting the sim for search.

---

## 9. Port vs reimplement + LICENSE

### 9.1 LICENSE status — IMPORTANT

- **The `CitadelTerminal` repo has NO license file** (verified: no `LICENSE*` at repo root; only
  `C1GamesStarterKit-master/License.md` exists, which is Correlation One's license for the *starter
  kit*, not this author's code). Its git origin is a public GitHub repo (`TahaKhanM/CitadelTerminal`).
- **No license ⇒ "all rights reserved" by default.** We may **read it for reference/learning**, but
  **copying their Rust/Python source verbatim into our repo is not clearly permitted.** The C1
  starter-kit `gamelib` (game_state/game_map/navigation/unit/util) is separately covered by the C1
  license (non-commercial, no-redistribution-as-competing-product) and is the same gamelib we already
  have.
- **Recommendation: clean-room reimplement from THIS spec.** Do not paste their code. Use their files
  as a behavioral reference and cite this doc. This also aligns with the task ("build our own").

### 9.2 What's worth porting (as behavior, reimplemented), by leverage

| Component | Reference file | Port? | Why |
|---|---|---|---|
| PathFinder (put/remove/getStep, persistent fields) | `sim_rs/src/pathfinder.rs`, `PATHFINDER_SPEC.md` | **Reimplement exactly** | Load-bearing correctness + top perf cost; stock gamelib diverges. |
| Frame loop + 7 systems | `sim_rs/src/sim.rs`, `systems.rs` | **Reimplement exactly** | The whole simulator; order + tiebreaks are the parity contract. |
| Config copy-then-patch loader | `sim_rs/src/config.rs`, `sim/config.py` | **Reimplement** | Inheritance semantics resolve the EF-cost ambiguity (§10.1). |
| Damage/shield/targeting rules | `systems.rs` §3 | **Reimplement exactly** | 6-tiebreak cascade + f32 + shield-once. |
| Search loop (2-phase + depth-2) | `oracle_pure/oracle_core/search.py` | **Adopt design** | Clean, deadline-driven; reimplement to our state types. |
| Enumerator / value / opp-model | `enumerator.py`, `value.py`, `opponent_model.py` | **Adopt design, retune** | Templates + weights are a strong starting point; retune on our data. |
| Adaptive gate (classifier + funnel) | `smart_oracle_F2/oracle_core/*` | **Adopt later** | Add after the base search wins; it's a zero-regression add-on. |
| Compiled sim core | `sim_rs/` (Rust/PyO3) | **Build our own** (Rust+PyO3 or Cython/numba) | Pure Python (~350 sims/s) can't search thousands of plans in 15 s. |

### 9.3 Recommendation

Build a clean-room Python (or Rust+PyO3) action-phase simulator to **this spec**, validated to the
**19-STRICT-column = 0** bar against our local ranked replays + `engine.jar`. Wrap it with a
2-phase deadline-driven search using the enumerator/value/opp-model designs (retuned on our own
data). Add the classifier-gated funnel adapter only after the base search is winning. Treat the
reference repo strictly as a spec/oracle, not a code donor.

---

## 10. Contradictions to flag against our existing docs

### 10.1 ⚠️ Support-upgrade cost: `configs/competition.json` says +2 SP, reference says the LIVE engine charges +4 SP

- Our `configs/competition.json` (and `docs/live_config.md`) has `unitInformation[1].upgrade.cost1 =
  2` → support upgrade = **2 SP**. `_source` = extracted from
  `replays/final_v11_vs_1654_elo_win.replay` header.
- The reference's `GOTCHAS.md #1/#2` + `config.rs` docstring claim the **live server config OMITS
  `EF.upgrade.cost1`**, so under the engine's copy-then-patch loader the upgrade **inherits base
  `cost1 = 4`** → support upgrade = **4 SP**. Their loader reads a snapshot that lacks the key.
- **These cannot both be true of the same config.** Either (a) the true server config includes
  `cost1:2` (our file is right, support upgrade is 2 SP), or (b) the file we hold is the hand-derived
  "local competition config" that mis-added the key (support upgrade is really 4 SP).
- **Resolution (do this before relying on it):** we have `engine.jar`. Empirically upgrade a Support
  in a scripted match under `configs/competition.json` and read the SP deducted from the replay
  frames. Whatever `engine.jar` + our config actually charges is authoritative for us (the server
  runs the same engine.jar; the only question is which config it delivers). Also re-dump line-1 of a
  freshly downloaded event replay and check for the presence of `unitInformation[1].upgrade.cost1`.
  **Note both Wall (`+2`) and Turret (`+4`) upgrade costs are explicit in our config and unambiguous;
  only Support is in question.**

### 10.2 `docs/mechanics.md` is starter-kit (season-5) numbers — do not use its values

`docs/mechanics.md` explicitly carries the old public season-5 config (Wall 75 HP, Support 30 HP as a
resource-generator with no shield, Turret 90 HP/5 dmg, MP income `5 + turn//10`, refund 0.75 /
1-turn, etc.). Its **mechanics prose is fine**, but every **number** is superseded by §1 here /
`configs/competition.json`. Its open `[VERIFY]` queue is answered by this spec:
- Support shields again (§3.3); `coresForPlayerDamage` is legacy (§5.4); refund is HP-scaled 0.9/0.8
  over 2/3 turns (§5.3); self-destruct requires 5 steps and fires with a same-frame attack (§3.5);
  turn cap 100 + compute-time tiebreak (§5.5); attack ordering is sequential turrets-then-mobiles
  (§2.4).

### 10.3 `docs/mechanics.md` targeting + pathing prose has season-5 errors

- Targeting tiebreak in `mechanics.md` says "lowest current health" and only 5 levels. **Correct
  (§3.2):** it's **HP + shield**, and there are 6 levels ending in the **integer-UID** tiebreak;
  tiebreak-4 is **min `|y − attackerStartY|`** and tiebreak-5 is **larger `|x−13.5|`**.
- Pathing neighbor order in `mechanics.md` is the stock-gamelib `(up,down,right,left)`; the **engine**
  uses `(right,left,down,up)` with a persistent incremental field (§4). Pathing does **not** "recompute
  every step from scratch" — it lazily re-validates a persistent field.

### 10.4 MP income wording

`docs/live_config.md` uses `1 + floor(turn/5)`. The exact engine formula (§5.2) puts the +2/+3/+4
bucket boundaries **one turn earlier** (turns 4/9/14, not 5/10/15). Minor, but use the exact form in
the sim.

---

## Appendix A — key file map in the reference clone

| Topic | File |
|---|---|
| Frame loop driver | `algos/athena/sim_rs/src/sim.rs` |
| All 7 systems + cleanup | `algos/athena/sim_rs/src/systems.rs` |
| PathFinder (bit-exact) | `algos/athena/sim_rs/src/pathfinder.rs` |
| Config copy-then-patch | `algos/athena/sim_rs/src/config.rs` |
| PyO3 bridge + state schema | `algos/athena/sim_rs/src/lib.rs` |
| Pathfinder behavioral spec | `research/engine_decompiled/PATHFINDER_SPEC.md` |
| Bytecode gotchas | `research/engine_decompiled/GOTCHAS.md` |
| Parity report + gates | `algos/athena/sim/SIM_PARITY.md` |
| Python reference sim | `algos/athena/sim/pysim.py`, `pathfinder.py`, `config.py` |
| Validators | `algos/athena/sim/{validate,cross_validate,fuzz,invariants,metamorphic}.py` |
| Rules & units (their distilled) | `docs/game/GAME_RULES.md`, `docs/game/UNITS_REFERENCE.md` |
| Search loop | `algos/oracle_pure/oracle_core/search.py` |
| Candidate enumerator | `algos/oracle_pure/oracle_core/enumerator.py` |
| Value function | `algos/oracle_pure/oracle_core/value.py` |
| Opponent model | `algos/oracle_pure/oracle_core/opponent_model.py` |
| Plan apply (deploy→state) | `algos/oracle_pure/oracle_core/plan.py` |
| Live→sim state adapter | `algos/oracle_pure/oracle_core/state_adapter.py` |
| Shipped agent turn loop | `algos/smart_oracle_F2/algo_strategy.py` |
| Classifier + funnel adapter | `algos/smart_oracle_F2/oracle_core/{opp_classifier,funnel_detector}.py` |
