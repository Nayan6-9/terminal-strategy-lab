# C1 Terminal — Action-Phase Semantics Spec (season-5 config)

**Purpose.** Implementable ground-truth spec for a faithful Python action-phase simulator, reverse-
engineered by running controlled experiments on the real Java engine (`engine.jar`) under
`C1GamesStarterKit/game-configs.json`. **Engine = ground truth.** Every claim below cites the
experiment (`tools/experiments/expNN_*.py`) and the specific frames that prove it. All numbers are
season-5 config values and will change per event — read them from config, never hardcode.

Coordinate note: replays are in ABSOLUTE board coords. In events, **`owner` field = 1 (P1, bottom,
`y<14`) or 2 (P2, top, `y>=14`)**, which maps to gamelib's `player_index` 0 and 1 respectively.

## Event payload shapes (empirical, exp00/exp01/exp05)
```
move        : [[fromX,fromY],[toX,toY],[0,0], unitType, unitId, owner]
attack      : [[atkX,atkY],[tgtX,tgtY], damage, unitType, attackerId, targetId, owner]
damage      : [[x,y], amount, unitType, unitId, owner]          # damage RECEIVED by unit at [x,y]
death       : [[x,y], unitType, unitId, owner, removedByPlayer]  # bool: True=owner-removed, else False
breach      : [[x,y], playerBreachDamage, unitType, unitId, owner]
selfDestruct: [[x,y], [ [ax,ay], ... ], damage, unitType, unitId, owner]   # 2nd = list of hit tiles
shield      : (never observed this config)
```
unitType index: `0 FF wall, 1 EF support, 2 DF turret, 3 PI scout, 4 EI demolisher, 5 SI interceptor`.
Frame `turnInfo=[stateType,turn,actionFrame,frameCount]`; stateType 0=deploy(turn boundary),1=action.
The `pXUnits` snapshot in a frame is the **post-resolution** state of that frame (deaths already
removed, HP already reduced). `unitId` is a string; the engine assigns ids in creation order.

---

## THE PER-FRAME RESOLUTION LOOP (answers Q1, Q2)

Each action frame `af` (0-indexed within a turn) resolves in this exact order. This ordering is
validated end-to-end by **exp12 (102/102 attacks reproduced)** plus the traces below.

```
def action_frame(af, units):                       # units alive at start of frame
    # ---- 1. MOVE (throttled by speed) ----
    for u in units (mobile):
        if is_move_eligible(u, af):                 # see cadence rule below
            nxt = next_path_tile(u)                 # ShortestPathFinder (gamelib, verbatim)
            if nxt is not None:
                u.pos = nxt                          # advance ONE tile
            else:
                u.flag_endpoint = True               # at final path tile -> breach/SD later THIS frame
        # non-eligible units do NOT move this frame (but still attack below)

    # ---- 2. SHIELD ----  (NO-OP this config: shieldPerUnit absent; 0 shield events ever — exp07)

    # ---- 3. ATTACK (every unit, EVERY frame, regardless of move cadence — exp13C) ----
    for u in sorted(units, key=lambda u: int(u.unitId)):   # ASCENDING unit-id order (exp12)
        if not u.can_attack: continue
        tgt = get_target(u, [e for e in units if e.hp > 0])  # skip units already at <=0 hp
        if tgt is not None:
            tgt.hp -= (u.dmg_struct if tgt.stationary else u.dmg_mobile)   # applied IMMEDIATELY

    # ---- 4. BREACH / SELF-DESTRUCT (units flagged at their path endpoint) ----
    for u in units with u.flag_endpoint and u.hp > 0:
        if u.pos on u.target_edge:
            enemy_player.health -= playerBreachDamage(u)      # =1.0 all mobile
            u.owner_player.SP    += coresForPlayerDamage      # =1.0 -> +1 SP to SCORER (exp08)
            emit breach; remove u
        else:                                                 # no path to edge
            if u.tiles_moved >= selfDestructStepsRequired:    # =5
                for e in enemies within selfDestructRange(=1.5):
                    e.hp -= (selfDestructDamageTower if e.stationary else selfDestructDamageWalker)
                emit selfDestruct
            remove u                                          # moved<5 -> silent removal, no damage

    # ---- 5. REMOVE DEAD (from step-3 damage) ----
    remove all u with u.hp <= 0
```

### Key ordering facts (with evidence)
- **Move happens BEFORE attack, same frame.** exp01 af#45: two demolishers at [24,11]/[24,16]
  (dist 5, out of range) both *move* to [24,12]/[24,15] (dist 3), *then* both attack from the new
  positions. (Also: at dist 5 on af#43 there was no attack → confirms range 4.5.)
- **Attacking is "simultaneous" for a dying unit but damage is applied sequentially/immediately.**
  exp01 af#45: mutual demolisher kill — BOTH deal 6 and BOTH die the same frame → a unit that dies
  this frame still deals its damage. This works because a unit reduced to ≤0 HP is **not removed
  until step 5**, so it still takes its own attack action.
- **BUT targeting excludes units already ≤0 HP this frame (over-kill avoidance).** exp12/af#23:
  attacker `12` deals exactly-lethal 2 dmg to turret `3` (hp 2); the higher-id attackers `13,14,15,16`
  then **skip the (now-dead-but-not-removed) nearer turret 3 and spill onto turret 2**. This is the
  single most important correction to a naive "simultaneous batch" model: implement the attack step
  as an in-order loop with immediate HP mutation and a `hp>0` filter in `get_target`.
- **Breach/self-destruct fire the frame AFTER a unit reaches its final tile, on its next
  move-eligible frame, AFTER that frame's attack.** exp03: scout moves onto edge [27,14] on af#27
  (still alive, a live combatant), breaches on af#28 (no move). exp13B: scout reaches SD tile
  [27,13] on af#26, then on af#27 it *attacks* (2 dmg) *and* self-destructs (15). exp13C: a
  demolisher (moves every 2 frames) reaches its tile on af#53 and self-destructs on af#**55** (its
  next move-eligible frame), NOT af#54 → the endpoint check lives in the move step.

### Movement cadence (Q2) — exp02
A unit of speed `s` moves once every `round(1/s)` frames; it moves on action frame `af` iff
`(af + 1) % round(1/s) == 0`:
| unit | speed | period | moves on af | first move |
|---|---|---|---|---|
| Scout PI | 1.0 | 1 | 0,1,2,3,… (every frame) | af 0 |
| Demolisher EI | 0.5 | 2 | 1,3,5,7,… | af 1 |
| Interceptor SI | 0.25 | 4 | 3,7,11,15,… | af 3 |
Attacking is independent of this and happens **every** frame (exp13C). Natural single-unit paths
follow the classic zig-zag (alternate axis each step) — matches gamelib exactly (see Q10).

---

## TARGETING PRIORITY (Q3) — exp11/exp12, 100% validated
Among enemy units the attacker can damage and that are in range (`euclidean_dist < attackRange +
0.01`, using `getHitRadius=0.01`) **and have current HP > 0**, pick the max under this lexicographic
key (smaller wins):
1. **Mobile > stationary** (`0` if mobile else `1`). Confirmed a scout picks a farther mobile over a
   nearer structure (exp11 micro-test: mobile=3, structure=0).
2. **Nearest** — min euclidean distance.
3. **Lowest current HP** (the mid-frame, already-damaged HP).
4. **Most advanced** — attacker owner 1 (P1/player0) prefers **lower y**; owner 2 (P2/player1)
   prefers **higher y** (deeper into the attacker's own half).
5. **Closest to a side edge** — max `|13.5 - x|`.
6. **Tie (all equal):** engine picks the **higher unit-id**; simulation-irrelevant because fully-
   tied units are identical (same tile/HP) and evolve identically.

Damageability filter (from unit damage fields):
- Turret `DF`: `attackDamageWalker=5`(→mobile), no `attackDamageTower` → **cannot target structures**
  (exp04: 0 attacks on an in-range enemy wall). Upgraded: dmg 15.
- Interceptor `SI`: `attackDamageWalker=20`, no tower dmg → **0 damage to structures** (exp04).
- Scout/Demolisher hit both mobile and structures.

gamelib's `GameState.get_target` implements criteria 1–5 correctly, **but does NOT model the
sequential `hp>0` exclusion** (it targets pre-damage HP and never skips ≤0 units). So to match the
engine you must run the in-order attack loop above; do not call `get_target` on a static snapshot.

---

## TURRETS (Q4) — exp04
| | base | upgraded |
|---|---|---|
| range | **2.5** (hits at dist 2.0/2.236, misses at 3.0) | **3.5** (hits at 3.162) |
| damage | **5** | **15** |
Targets **mobile only** (see above). Range test uses `dist < range + 0.01`.

---

## SELF-DESTRUCT (Q5) — exp05, exp05c, exp13B
- **Trigger:** a mobile unit whose target edge is unreachable walks to its max-idealness tile and,
  on its next move-eligible frame at that endpoint, self-destructs (after attacking that frame).
  Does **NOT** fire on reaching the edge — that path is a **breach/score**, not a self-destruct
  (exp03 shows a `breach` event, never `selfDestruct`, at the edge).
- **`selfDestructStepsRequired = 5`:** a trapped unit that has moved **< 5 tiles** is removed
  **silently** — a `death` event with **no `selfDestruct` event and no damage** (exp05 RUN B: a
  boxed scout, 0 moves, just dies on af#0). ≥5 tiles → it explodes (exp05 RUN A / exp05c).
- **Damage:** `selfDestructDamage{Walker,Tower}` = Scout 15, Demolisher 5, Interceptor 40 (Walker→
  mobile, Tower→structure), to all **enemy** units within **`selfDestructRange = 1.5`**.
  exp05c: SD at [27,13] hit enemy walls at [27,14] (dist 1.0) and [26,14] (dist 1.414) for 15 each,
  did **not** hit [25,14] (dist 2.236) → radius 1.5 confirmed.
- **Friendly-fire: NONE.** exp05c: two scouts stacked on the SD tile (dist 0) + a friendly wall at
  dist 1.0 → empty affected list, wall HP unchanged. Self-destruct damages **enemies only**.
- **Structures ARE hit** (confirmed). **Enemy mobile:** inferred hit (config `selfDestructDamage
  Walker`; identical application path as structures) but *geometrically rare* — the wall that traps
  the unit always sits between it and any enemy mobile (min separation ≥ 2 > 1.5), so a self-destruct
  in practice damages the enemy **structures** that trapped it. (This is the one residual: a direct
  enemy-mobile SD hit could not be staged; strong inference, not a direct measurement.)
- A trapped unit also deals its **normal attack** to in-range enemy structures each frame while
  trapped, including the SD frame (exp13B: 2 dmg attack + 15 SD on the same wall).

---

## SUPPORT / ENCRYPTOR — resource generation (Q6) — exp06, exp07
- **No shielding** this config (`shieldPerUnit` absent): **0 `shield` events** across all runs (exp07).
- **Base support generates +1 MP/turn** to its owner (`generatesResource1:1` → MP). SP unaffected
  beyond the 7-SP build cost. exp06: with a support, owner MP recurrence gains a constant +1/turn.
- **Upgraded support generates +1 MP/turn AND +2 SP/turn** (`generatesResource2:2` → SP; the base
  MP generation stays). exp06: upgraded-support owner SP income becomes 5→**7**/turn; MP identical to
  base support. So **Resource1 = MP (bits), Resource2 = SP (cores)** in this engine.
- **Timing:** generation is applied at the **turn-start restore** for every support alive on the
  board, first taking effect the turn **after** the support is built.
- Upgrade cost (engine) = **5 SP** (exp06/exp07) — note this **diverges** from gamelib's `type_cost`
  fallback, which would compute 7.

---

## REFUND (Q7) — exp07
`refund = refundPercentage(0.75) × total_invested_cost × (current_hp / max_hp)`, credited at the
**turn after** removal is marked (`turnsRequiredToRemove=1`). `total_invested_cost` includes upgrades.
- Full HP: turret(cost 2)→**1.5**, upgraded turret(cost 6)→**4.5**, wall(cost 1)→**0.75**.
- Damaged: upgraded wall at **30/150 HP**, cost 2 → refund **0.3** = `0.75·2·30/150` (flat 0.75·2=1.5
  is ruled out). HP-scaling confirmed.

---

## BREACH / SCORING ECONOMY (Q8) — exp08, exp03
Per unit that reaches the enemy edge (per breach), applied on the **breach frame**:
- **Scorer gains +1 SP** (`coresForPlayerDamage = 1.0` → cores to the player dealing player damage).
- **Victim loses 1 health** (`playerBreachDamage = 1.0`).
- **`metalForBreach = 1.0` has NO observable effect** — neither player's MP changes on a breach
  (exp03: scorer MP 7.8→7.8; exp08: victim MP unchanged vs idle). Appears unused this build.
- Scales linearly: 3 scouts scoring → scorer +3 SP, victim −3 health (exp08).

---

## RESOURCE RESTORE — MP decay/income & SP income (Q9) — exp06
At each turn `T` start (before deploy):
```
SP += coresPerRound (=5)                                   # no decay; integer + fractional refunds/gen
MP  = round_half_up( MP*(1 - bitDecayPerRound[0.25]) + (bitsPerRound[5] + floor(T/10)), 1 )
```
Then add support generation and refunds (above). Verified across turns 0–13. **Use round-half-up to
1 decimal, NOT Python `round()`** — the engine rounds 18.05→18.1 and 20.25→20.3 (banker's rounding
gives 18.0/20.2 and mismatches). SP is likewise stored to 1 decimal (refund made SP show 59.8 =
round-half-up of 59.75). MP income schedule: `5 + floor(T/10)` (=5 for T<10, 6 for 10≤T<20, …).

---

## PATHFINDER FIDELITY (Q10) — exp10
**VERDICT: reuse gamelib `ShortestPathFinder` verbatim.** It reproduces the engine's move events
**exactly** on all 3 non-trivial mazes tested, including:
- self-destruct/target-tile selection when the edge is unreachable (m1 ends at [19,5], m2 at [17,3] —
  both matched tile-for-tile), and
- a full 35-tile zig-zag path threading two wall holes into enemy territory (m3, exact match).

Method: build `gamelib.GameState` from a replay **deploy frame** (which contains the walls) and call
`find_path_to_edge(spawn)`; compare to the P1 move events. Target edge: bottom-left spawn (x<14,y<14)
→ TOP_RIGHT; bottom-right → TOP_LEFT. **Caveat to implement:** the engine recomputes paths
mid-action-phase whenever a structure is created/destroyed; the simulator must re-run the same
pathfinder against the updated blocked-grid on such frames (algorithm unchanged, just re-invoked).

---

## Constants (season-5) to read from config
`startingHP 40, startingCores(SP) 40, startingBits(MP) 5, coresPerRound 5, bitsPerRound 5,
bitDecayPerRound 0.25, bitGrowthRate 1 / turnIntervalForBitSchedule 10 (→ MP income 5+floor(T/10)),
maxBits 150, coresForPlayerDamage 1, metalForBreach 1(inert), refundPercentage 0.75,
turnsRequiredToRemove 1, getHitRadius 0.01, selfDestructRange 1.5, selfDestructStepsRequired 5.`
Costs: wall 1(+1 upg), support 7(+5 upg engine), turret 2(+4 upg), scout 1, demolisher 3, interceptor 1.

---

## Verified answers to mechanics [VERIFY] queue
Mapping each open `[VERIFY]` item in `docs/mechanics.md` to its resolution.

1. **Support resource-generation semantics** — **CONFIRMED/RESOLVED.** Base = **+1 MP/turn**;
   upgraded = **+1 MP + 2 SP/turn**; applied at turn-start restore for on-board supports, first
   effective the turn after build; no shielding (0 shield events). (exp06/exp07)
2. **`coresForPlayerDamage` & `metalForBreach` recipient/sign** — **CONFIRMED (and CORRECTED).**
   `coresForPlayerDamage` = **+1 SP to the SCORER** per breach (not the victim). `metalForBreach`
   has **no observable effect** (mechanics.md's "MP bonus to owner" guess is wrong — no MP is
   granted to anyone). Victim loses 1 health. (exp08/exp03)
3. **Refund formula (HP scaling)** — **CONFIRMED.** `0.75 × total_cost × hp/max_hp`, credited next
   turn. Flat-0.75×cost is ruled out (30/150-HP wall refunded 0.3, not 1.5). (exp07)
4. **Self-destruct trigger + friendly-fire + edge behavior** — **CONFIRMED (and CORRECTED).** Fires
   only when trapped (no path), on the next move-eligible frame at the endpoint; needs ≥5 tiles moved
   or it's a silent removal (no explosion); radius 1.5; **no friendly fire** (enemies only); hits
   enemy structures (mobile inferred, geometrically rare); does **not** fire on edge arrival (that's
   a breach). (exp05/exp05c/exp13B)
5. **Wall/Support upgrade SP costs (fallback path)** — **CONFIRMED (Support CORRECTED).** Wall
   upgrade **1 SP** (matches config fallback), turret **4 SP**, **support upgrade 5 SP** — which does
   NOT match gamelib's `type_cost` fallback of 7. (exp07)
6. **Turn cap + tiebreak rule** — **STILL-UNKNOWN.** Out of scope for the action-phase questions;
   not tested here (needs the event rules doc / a full-length idle game to the cap).
7. **Attack/damage frame ordering (simultaneous? attacker-death-before-damage?)** — **CONFIRMED.**
   Per-frame: move → attack → breach/SD → remove-dead. Attacks run as an **in-order loop over
   ascending unit-id with immediate HP mutation**; deaths are deferred to end-of-frame, so a dying
   unit still deals its damage (mutual kills happen), yet later attackers **skip ≤0-HP units**
   (over-kill avoidance / damage spillover). (exp01/exp12)

Additional finding (not in the queue): the `death` event's 5th field is **True iff the structure was
removed by its owner** (decommission), **False** for damage-death / self-destruct / breach. (exp13A)

---

## Reproducing
All experiments live in `tools/experiments/expNN_*.py` and import `_helpers.py`. Each runs 1 short
engine match via `tools/scenario_lab.py`. Run e.g. `python3 tools/experiments/exp12_attack_model.py`.
Full validators: `exp10_pathfinder.py` (path fidelity) and `exp12_attack_model.py` (attack model,
102/102) are the two strongest end-to-end checks a simulator should also pass.
