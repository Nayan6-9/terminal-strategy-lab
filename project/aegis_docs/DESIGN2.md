# AEGIS — Build-Ready Strategy Design v2 (LIVE CONFIG REVISION)

**Supersedes `DESIGN.md`.** Ground truth = `live-config.json` (extracted from a ranked replay
header); the old config was WRONG (`config-ASSUMED-WRONG.archive.json`). Evidence base =
`LIVE_META.md` (10 ranked autopsies, aegis 1-9, always player1). GAME_SPEC.md pathing/targeting/
protocol sections remain valid; its economy/stat tables are **superseded** by live-config.json.

**What survives from v1** (unchanged in spirit): the **Oracle** single-lane frame simulator,
**crash-safety** (try/except + `finally: submit_turn()`), **module structure**, and the
**config-key contract** (every stat derived from `config`; only coordinates + count-thresholds are
literals). **What is redesigned** (this doc): opening book, defense geometry, attack cadence math,
and — the headline addition — an **anti-turtle mandate** because the tiebreak is now KNOWN
(lower compute time) and is a coin flip we must never rely on.

> **P0 — the no-op bug.** In all 10 autopsies aegis placed ZERO structures and spawned ZERO units
> (`crashed=False`, `timeout_death=False`, 5-6ms/turn). It is *alive* but emits empty orders. This
> is an entrypoint/logic bug (§6), not strategy. **Fix the no-op first**; everything below is for a
> bot that actually acts.

---

## 0. Config-Key Contract (unchanged from v1 — the invariant that DERIVES everything)

At `on_game_start` build a `CFG` struct. **No stat is ever a numeric literal in strategy code.**
Numbers in this doc are the *current live values* for the reader, not source literals. The code must
**derive income/starting values from the `resources` keys** — never hardcode the schedule:

```
CFG.hp0        = resources.startingHP        # 30
CFG.sp0        = resources.startingCores     # 40
CFG.mp0        = resources.startingBits      # 5
CFG.sp_income  = resources.coresPerRound     # 5   (flat, no decay/ramp/cap)
CFG.mp_base    = resources.bitsPerRound      # 5
CFG.mp_growth  = resources.bitGrowthRate     # 1
CFG.mp_interval= resources.turnIntervalForBitSchedule   # 10
CFG.mp_decay   = resources.bitDecayPerRound  # 0.25
CFG.mp_cap     = resources.maxBits           # 150
CFG.metal_breach = unitInformation[Ping/EMP/Scrambler].metalForBreach   # 1 (attacker gains +1 SP/breach)
# income(t) = CFG.mp_base + (t // CFG.mp_interval) * CFG.mp_growth
# mp_next   = round((mp_now - spent)*(1 - CFG.mp_decay) + income(t), 1)
```
Per-unit fields (`CFG.turret_dmg/_dmg_up/_rng/_rng_up/_hp/_hp_up`, wall/support/mobile analogues,
`CFG.cost[u]`, `CFG.upg_cost[u]` = upgrade-dict `cost1` if present **else base `cost1`**,
`CFG.refund[u]`, `CFG.remove_turns[u]`, `CFG.sd_*`) are read exactly as in v1 §0. **`global_max_range`
= max `attackRange` over all units**, cached once. `build_cfg` raises on any missing key (fail loud).

**Live upgrade-cost semantics (verified against `live-config.json`):**
- **Turret upgrade HAS `cost1:4`** in its upgrade dict → **+4 SP** (dmg 5→16, range **4.5→3.5**).
- **Wall upgrade has NO `cost1`** → base-cost fallback → **+1 SP** (HP 40→120).
- **Support upgrade has NO `cost1`** → base-cost fallback → **+4 SP** (shield 2→4+0.3y, rng 2.5→7).

---

## 1. Live Facts That Broke v1 (the deltas that force a redesign)

| # | v1 assumption (WRONG) | Live config (TRUE) | Consequence |
|---|---|---|---|
| A | Start 40 HP / 8 SP / 1 MP | **30 HP / 40 SP / 5 MP** | Full turn-0 fortress affordable; enemy can rush **5 scouts on T1**. Less HP margin (30). |
| B | SP income 4, MP income ramps at T5 by +1/5 turns | **SP +5/turn**; **MP = 5 + floor(t/10)** (T0-9=5, T10-19=6…) | Bursts start big and stay big; hoarding still punished by 25% decay. |
| C | Demolisher rng 4.5 **> turret rng 3.5** (outranges) | **Base turret rng 4.5 = demolisher 4.5** (parity). **Upgrade SHRINKS turret to 3.5.** | Demolishers no longer free-siege base turrets — but **upgrading a turret loses the demo trade.** Keep anti-demo turrets at BASE range. |
| D | Turret 60 HP, 6→20 dmg, upgrade +4 | **75 HP, 5→16 dmg, upgrade +4** (range 4.5→3.5) | Slightly tankier; upgrade is a scout-killer (1-frame), NOT a demo tool. |
| E | Wall 40→**200** HP, upgrade +2, 90% refund, **2-turn** removal | Wall 40→**120** HP, upgrade **+1** (2 SP total), **80%** refund, **1-turn** removal | 120 HP walls are the **cheap bulk**; **wall-cycling is LEGAL & cheap** (1-turn remove, 0.8 refund). v1's "wall-cycling BANNED" rule is REVERSED. |
| F | Support shield 3→1+0.7y, rng 3.5→7 | Support **2→4+0.3y**, rng **2.5→7**, 75% refund upg | Upgraded support = **+7 HP/scout at y=10-13** (verified 7.0-7.9). Still an offense multiplier, weaker per-unit. |
| G | Turn limit / tiebreak **UNVERIFIED**; "never rely on it" | **VERIFIED: turn limit ~100; equal-HP tiebreak = LOWER total compute time** | The tiebreak is a **coin flip** (won W9 by 2ms, lost L18 by 512ms). **Anti-turtle mandate** (§4): never let a game reach it. |
| H | Removal 2 turns → pending-removal SOLID-this-turn/gone-in-2 | **Removal 1 turn** (upg too) → SOLID-this-turn / **gone-NEXT** | Sim's pending-removal accounting changes to 1-turn; corridor open/close is a 1-turn action. |

---

## 2. Opening Book — Turn-0 Fortress for 40 SP / 30 HP

**Design law (verified geometry).** You **cannot** cover all 28 bottom-edge tiles with turrets —
the deep-south apex tiles (13,0),(14,0) and mid-flank tiles (8,5),(19,5) are unreachable from any
y=11-12 turret at rng 4.5. **So you do not try to cover the edge — you WALL the flanks and funnel
every attacker into a central kill-corridor that deep base turrets fully cover** (verified: 3
central turrets at (11,11),(13,11),(16,11) cover 12/12 throat tiles; a scout crossing y=13 spends
**9 frames** in one turret's range = 45 potential dmg, enough for 3 scouts/turret/pass).

**Why "fewer, deeper" turrets:** range is 4.5 now (was 3.5), so a deep turret at y=11-12 still
covers x 9..17 of the y=13 lane exactly as well as a shallow one, **and** it survives longer behind
the wall curtain. Depth buys survivability for free. Upgrading shrinks range to 3.5 — so the
opening turrets stay **BASE** (range 4.5) to keep demolisher parity; upgrades come later and only
on scout-facing tiles.

**Turn 0 (SP 40) — the full fortress in one turn** (config-keyed counts; coords are literals):

```
Central kill-corridor turrets (BASE, rng 4.5):   [11,11] [13,11] [16,11]        3 DF = 6 SP
Flank anchor turrets (BASE, cover corners):      [3,12]  [24,12]                2 DF = 4 SP
Corner-plug + funnel WALL curtain (y=13 front):  [0,13][1,13][2,13]  [25,13][26,13][27,13]
                                                 [7,13][8,13]  [19,13][20,13]   10 FF = 10 SP
Central corridor mouth walls (y=12, leave gap):  [10,12][12,12][14,12][17,12]   4 FF = 4 SP
Upgrade the 2 flank anchor walls behind corners: UP [0,13][27,13]->120HP        2 UP = 2 SP
Bank / reserve:                                  40-(6+4+10+4+2) = 14 SP
```
Spend the 14 SP reserve **only** on: (a) filling the funnel gap the enemy actually pushes (read
T0-1 spawn tiles), and (b) a 6th turret on the threatened flank. This stops **all** observed
opening vectors: naked corner scout rush (walled corners force scouts into the central turret
corridor), interior scout funnel (central turrets cover x 9..17), demolisher flanks (base-range
turrets shoot 5-HP demo bodies 1/frame — see §3), and the T1 5-scout rush (each base turret gets 9
frames = kills 3 scouts alone).

**Opening invariant (end of T0):** 5 base turrets (all rng 4.5), a corner-plugged funnel wall
curtain steering attackers into the 3-turret central throat, 2 upgraded 120-HP corner walls, and
**0 MP spent** (bank the 5 MP; a lone scout dies to any turret and buys nothing). T1 rush meets a
finished fortress, not two base turrets.

---

## 3. Defense Architecture

**Geometry: flank-walled central funnel.** Idealness weights y 28× over x (spec §1.4), so a wall
one row deeper reliably redirects sideways. We exploit that: the y=13 corner/flank walls make the
central throat (x 9..17, y 11-13) the **only** low-idealness path to our edge, and 5 base turrets
own that throat. Every enemy mobile is dragged across the turret face.

### 3.1 Anti-demolisher rule (the range-parity fix — NEW, load-bearing)

Demolisher: 2 MP / **5 HP** / 6 dmg / **rng 4.5** / spd 0.5 (moves every 2 frames). A **base**
turret (rng 4.5, 5 dmg) fires the **same frame** the demolisher enters range and **one-shots the
5-HP body**. An **upgraded** turret (rng **3.5**) lets the demolisher shoot first — **do NOT
upgrade turrets that face a demolisher lane.** Screening rule: place an **ablative wall 1 tile in
front** of each anti-demo turret. Demolishers target the **nearest structure** = the wall, so they
shell the wall (120 HP upg = 20 demo-frames to break) while the base turret behind kills each demo
body at 1/frame. This is how turrets "shoot demolishers before being shot" under range parity.

### 3.2 Priority queue (spend SP top-down each deploy phase until the reserve)

1. **Repair-reserve first:** always keep `CFG.cost[DF] + CFG.upg_cost[DF]` (= 6 SP) banked to
   rebuild the most-valuable turret in one turn.
2. **Rebuild any DEAD throat/anchor turret** on an active lane (same tile, immediately).
3. **Anti-demo screen:** on any lane where a demolisher line is detected, ensure a base turret +
   a fronting wall exist (§3.1) **before** upgrades. Screen walls are **ablative — rebuild fresh on
   death, never remove-and-replace.**
4. **≥2 turrets per active threat lane** (guarantee ≥2 kill-attempts/frame).
5. **Upgrade order (strict, scout-facing only):** throat turrets facing pure-scout lanes → their
   fronting walls to 120 HP → flank anchors **iff** that flank shows no demolishers. **Never
   upgrade a turret on a demolisher lane** (loses rng parity). Because upgrade does NOT heal (Q5),
   **only upgrade healthy structures.**
6. **Funnel/corner walls** to keep the throat the only viable path; upgrade corner walls to 120 HP.
7. **Support pair** (§4.5) only after defense is stable AND we attack regularly.

### 3.3 Repair / replace policy (removal is now **1 turn**, refund 0.8 wall / 0.75 turret+support)

- **Removal takes 1 turn** (SOLID this turn, GONE next). This makes **wall-cycling viable** for
  opening/closing our own launch corridor (§4.6) — v1's ban is REVERSED.
- **Never proactively remove a healthy defensive structure to reposition** — a 1-turn hole is still
  a free enemy breach window, and refund is only 0.8/0.75.
- **Front walls are ablative** — rebuild on death, don't remove-and-replace.
- **Damaged turret (HP>0):** leave it — still 1 kill-attempt/frame. Only replace if HP<20% and we
  can rebuild same turn.
- **Pending-removal accounting:** a tile flagged for removal is **SOLID this turn, GONE next** —
  the Oracle (§4.3) treats it exactly that way (1-turn, not v1's 2).
- **Hysteresis:** any funnel re-tooling needs **2 consecutive confirming turns** of the signal.

### 3.4 SP budget curve (verified income: SP(t)=40+5t, no decay/ramp/cap)

| Phase | Turns | Defense SP | Offense/support SP | Notes |
|---|---|---|---|---|
| Fortress | 0 | 100% (26 SP built, 14 reserve) | 0% | full turn-0 fortress; bank 5 MP |
| Consolidate | 1-9 | ~75% | ~25% | fill funnel gap, upgrade scout-lane turrets/walls; first bursts |
| Snowball | 10-24 | ~55% | ~45% | breach-SP reinvested into supports + extra throat turrets |
| Convert | 25+ | ~45% | ~55% | escalating lethal bursts (§4); **never idle toward the tiebreak** |

---

## 4. Attack Policy — Rich-MP Cadence + Anti-Turtle Mandate

**Doctrine.** MP starts at 5 and income is 5 + floor(t/10) — the richest resource in the game. With
25% decay, **hoarding is strictly dominated** (an idle bot spoiled 908 MP over 100 turns). We burst
on a decay-optimal cadence at the enemy's proven-weakest lane; scouts are the snowball engine;
demolishers crack turtles under range parity; interceptors are the reactive scout-killer.

### 4.1 Unit roles (from live config)

- **Scout (PI, 1 MP, 15 HP, 2 dmg, spd 1, +1 SP/breach):** the MP→breach-SP converter. Base turret
  needs **3 frames** to kill it; upgraded turret **1 frame** — so scout waves must be **sized to
  overwhelm** the enemy's per-frame kill capacity, not trickled.
- **Demolisher (EI, 2 MP, 5 HP, 6 dmg, **rng 4.5 = turret parity**, spd 0.5):** turtle-cracker.
  Now trades **evenly** with base turrets on range. Fired **only behind a scout/wall screen** that
  eats the first turret-frames; on the enemy's **weakest x-band** it out-DPS's a lone turret
  (6 dmg vs 75 HP turret = 13 frames) if the screen keeps it alive. Never SD work (SD=5).
- **Interceptor (SI, 1 MP, 40 HP, 15 dmg, rng 4.5, spd 0.25, walker-only):** reactive anti-rush —
  one-shots a 15-HP scout; 40 HP tanks 8 base-turret frames. Placed on the predicted chokepoint
  (§4.4). Also a **SD bomb** (SD=40, radius 1.5) into a walled corner when `find_path_to_edge`
  returns a non-edge endpoint — situational finisher only.

### 4.2 Burst cadence math under 25% decay (VERIFIED)

Income = 5 + floor(t/10); banked pool decays 25%/turn on the leftover, then adds income. Verified
idle curve: **T0=5.0, T1=8.8, T3=13.7, T8=18.5, T21=24.8**; steady-state banked cap ≈ **4×income**
(20 @ inc5, 24 @ inc6, 28 @ inc7). Retention of raw income by bank length (verified):

| Bank turns | 1 | 2 | **3** | 4 | 5 |
|---|---|---|---|---|---|
| Income retained | 100% | 88% | **77%** | 68% | 61% |

**Cadence = fire, bank 3, fire** (77% retention; never bank 5 → 61%). Burst size ≈ the current
banked MP at fire time (scouts cost 1 MP): **~5 scouts at T1, ~9 at T3, ~14 at T8, ~15+ later** —
tracking the observed opponent waves exactly. **Because we START with 5 MP and 40 SP, we can be
aggressive from T1** while the fortress holds — the T1 window is real, not a bank-only turn.

### 4.3 The Oracle — single-lane frame simulator (SURVIVES from v1, re-tuned)

Stdlib, deterministic, correctly-signed per-lane frame sim (the v1 concept, kept whole). Models:
exact pathing (spec §1.4, `collections.deque`, idealness `28·(y or 27−y)+(x or 27−x)`, backward
BFS, zigzag tiebreak); per-frame turret damage using the **exact** targeting chain (spec §1.5) and
**actual per-turret config damage** (base 5 dmg = 3 frames/scout, upg 16 = 1 frame); unit movement
by speed; breach-on-edge-contact (exposure < full path); **upgraded support shields**
`shield = base ? CFG.support_shield : CFG.support_shield_up + CFG.support_ybonus_up·y` (= 4+0.3y,
verified 7.0-7.9 at y=10-13, applied on entry to rng-7 support range); SD on non-edge endpoints.

**Range-parity update:** the sim must respect that a turret's range depends on its upgrade state
(4.5 base, 3.5 upg) so demolisher-vs-turret ordering is modeled correctly.

**Pending-removal update:** tiles flagged for removal are SOLID this turn, GONE **next** (1-turn).

**Safety-buffer launch rule (hedges Q1 ordering + hidden DPS with one knob).** Launch **only if**
the candidate nets positive breaches when modeled with **one extra frame of turret fire per
engagement**. This covers the within-frame ordering ambiguity (Q1, ±1 frame) and a hidden set-back
turret / reactive interceptor.

**Candidate set (≤4 + NULL, static board):**
```
for spawn in {primary_corner, secondary_corner}:
  for mix in {scout_only, scout+screened_demolisher}:
    candidate = (spawn, mix, count = floor(MP / CFG.cost[unit]))
+ NULL (spawn nothing, bank)
```
**Scoring:** `value = w_breach·breaches + w_hp·enemy_HP + w_sp·my_SP_gain − w_mp·MP_spent −
penalty(units_lost_for_0_breach)`. `w_breach` dominates (a breach is +1 HP **and** +1 SP). Pick
argmax; launch only if it clears the safety buffer, else NULL — **unless the anti-turtle mandate
(§4.5) overrides**.

**Compute budget:** ≤4 candidates × (1 deque-BFS ≈3k ops + ≤50 frames × ≤20 units × in-range scan
with cached `global_max_range`) ≈ tens of ms on 1 CPU. **A wall-clock guard inside the candidate
loop returns best-so-far** — and per §5, compute leanness is a *win condition* now, not just
hygiene.

### 4.4 Q-DEF — predicted-path interceptor placement (SURVIVES)

Run the engine role-swapped on the enemy's last-observed mix/spawn tiles over the current board to
predict which tiles their next wave occupies on which frames; place 1-2 interceptors on the
earliest-intersecting chokepoint (15-dmg one-shots scouts pre-breach). Low confidence → default to
the central throat covering both funnel mouths. Guardrail: ≤2 MP/turn on interceptors unless a
lethal-to-us wave is predicted.

### 4.5 ANTI-TURTLE MANDATE (NEW — the headline addition)

**The tiebreak is lower total compute time — a coin flip (won W9 by 2ms, lost L18 by 512ms). We
must NEVER let a game reach it.** Two mechanisms:

**(1) Forced-attack escalation.** Track `dry_windows` = consecutive attack windows where the Oracle
certified NULL (nothing breaches even with the buffer). If `dry_windows ≥ K` (default **K=3**):
- **Relax the safety buffer to 0 frames** (accept the naive breach estimate) and force the
  **best-EV non-NULL candidate** regardless of buffer.
- **Escalate wave size** each subsequent dry window: `wave = min(banked_MP, base_wave · (1 +
  ESCALATE_STEP · (dry_windows − K + 1)))` with `ESCALATE_STEP = 0.5` — i.e. +50% units per extra
  dry window, capped by banked MP. Add a **screened demolisher** to the mix once `dry_windows ≥
  K+2` (crack the turtle's weakest x-band under range parity, §4.1).
- Continue escalating until a breach lands (resets `dry_windows=0`) or MP is exhausted that turn.

**(2) Compute-lean discipline (so we win the tiebreak we forced ourselves out of, if it ever
happens).** Per-turn compute must stay low: `on_action_frame` is O(1) bookkeeping only; the Oracle
runs ≤4 candidates with the wall-clock guard; no `find_path_to_edge` in loops (cache by
start+board-hash). Target **< a few ms/turn framework overhead**. The idle aegis burned 511-519ms
total; a stub is 7ms — we must be effective AND lean.

**Rationale:** a certified break-even wave under a relaxed buffer that lands 1 breach is worth **+1
HP and +1 SP and progress toward the kill** — strictly better than a coin-flip tiebreak. Forcing
EV-positive-but-uncertain attacks is correct when the alternative is a 50/50 on compute noise.

### 4.6 Wall-cycling our own launch corridor (NEW — now legal & cheap)

Removal is **1 turn**, wall refund **0.8**. To launch a burst we **open a 1-tile corridor** in our
own funnel: issue `RM` on the corridor wall on turn T (SOLID T, GONE T+1), spawn the burst on T+1
through the open tile, then **rebuild the wall on T+2** (net cost ≈ 0.2 SP per cycle). Keep the
corridor on the side the Oracle picks. Run `find_path_to_edge` before **every** deploy to ensure
our own units aren't self-destructing on a wall we forgot to open.

---

## 5. Economy Plan

**SP (verified `SP(t) = 40 + 5t`, flat, no decay/ramp/cap):** T0=40, T8=80, T21=145, T99=535.
Breach snowball is **still +1 SP/breach** (`metalForBreach=1`, enjoyed by the *breacher*) — every
scout that reaches the enemy edge is +1 HP dealt **and** +1 SP to us. A 5-scout breach doubles that
turn's SP income. **Denying the enemy's breach is worth as much as landing ours** (symmetric loop).

**SP allocation (defense vs supports):**
- **T0:** 26 SP fortress + 14 SP reserve (§2). Defense-first, always.
- **T1-9 (income 5/turn):** repair-reserve (6 SP) held; ~2-3 turrets/walls upgraded on scout lanes;
  supports **not yet** (defense must be stable).
- **T10+ (snowball):** once ≥2 breaches/game are landing, reinvest breach-SP into **upgraded
  supports** beside the launch corridor (§4.5-v1 geometry, corrected): supports on the **x≥13 side**
  of a BOTTOM_LEFT→TOP_RIGHT lane at e.g. [13,10],[14,10], upgraded (rng 7, +7 HP/scout at y=10-13)
  so each scout survives one extra turret-frame — flipping marginal waves to breaching. Supports are
  built **only when the ±1-buffer Oracle proves the shield flips a wave from vetoed to breaching.**
- **Support economics:** 4 SP + 4 SP upgrade = 8 SP/support, 30 HP. Fragile — place **behind** the
  wall curtain (y≤10), never exposed. One support-pair (16 SP) is affordable by T3 but deferred to
  the snowball phase to keep defense-first.

**MP (verified income 5+floor(t/10), 25% decay, cap 150):** spend the turn you get it (§4.2). Never
bank 5 turns. Size waves to banked MP. The +1 SP/breach cross-feeds the SP curve — offense funds
defense funds offense.

---

## 6. Crash-Safety & Fallback (SURVIVES from v1 — with the P0 no-op fix)

Crash / garbage / hang = forfeit; the no-op bug lost 10/10. Guards:

1. **Whole `on_turn` wrapped in try/except with `finally: submit_turn()`** — any exception still
   emits a legal build+deploy stack and submits **exactly once**. **This is where the P0 no-op
   died: the entrypoint must actually append build/deploy commands before submit.** A regression
   test asserts the emitted turn string is **non-empty on a fresh board** (would have caught the
   no-op).
2. **Oracle wrapped in its own try/except + wall-clock guard** in the candidate loop → return
   best-found-so-far (or heuristic) on exception/timeout.
3. **Heuristic fallback (pure, no sim):** run the §3 defense queue; then if `MP ≥ BURST_FLOOR` and
   `enemy_health < my_health` (or `dry_windows ≥ K`, per anti-turtle), spawn `floor(MP/CFG.cost[PI])`
   scouts at the primary corner; else rebuild any dead fortress tile. Never raises, never empty.

**Invariants:** every stat from `config` at `on_game_start`; `global_max_range` cached once; all
pathing via `collections.deque`; pending-removal tiles SOLID-this-turn/gone-**next** (1-turn) in
every sim; `on_action_frame` O(1) only; **the emitted turn is never empty** (anti-no-op assertion).

---

## 7. Module Architecture (SURVIVES from v1 — same files, live-config semantics)

| File | Responsibility (deltas vs v1 in **bold**) |
|---|---|
| `algo_strategy.py` | Lifecycle glue: build `CFG`, DefensePlanner→AttackPlanner, try/except+`finally: submit_turn()`, O(1) frame bookkeeping. **Regression test: emitted turn non-empty on fresh board (anti-no-op).** |
| `config_cache.py` | `build_cfg(config)→CFG`. **Derives income from `resources` keys (5+floor(t/10), decay 0.25); upgrade cost = upgrade-dict `cost1` else base `cost1` (turret +4, wall +1, support +4).** Raises on missing key. |
| `board_reader.py` | O(1)/frame counters; per-turn cheap scans; hysteretic mode classification (2 confirming turns); **`dry_windows` counter for the anti-turtle mandate**; enemy-MP estimate via decay model. |
| `pathing.py` | `collections.deque` reimpl of spec §1.4. **Pending-removal = solid-this-turn/gone-NEXT (1-turn).** |
| `oracle.py` | Single-lane frame sim: exact targeting, **per-turret range depends on upgrade state (4.5 base / 3.5 upg)**, **upgraded shield 4+0.3y / rng 7**, breach-on-edge, +1-frame safety buffer, Q-DEF, wall-clock guard. |
| `defense.py` | §3 priority queue: **anti-demo base-turret + ablative screen (never upgrade demo-lane turrets)**, repair-reserve, dead-turret rebuild, scout-lane upgrades only, funnel/corner walls, deferred supports. Healthy-only upgrades (Q5). |
| `attack.py` | ≤4+NULL candidates, Oracle scoring, safety-buffer launch, **3-turn cadence, anti-turtle forced-escalation (§4.5), wall-cycled launch corridor (§4.6)**, Q-DEF interceptors, SD-bomb, pre-deploy self-destruct check. |
| `fallback.py` | §6.3 pure heuristic: defense queue + conditional scout line + fortress rebuild. Never empty, never raises. |

**Build order:** `config_cache` → `pathing` → `oracle` → (`board_reader`, `defense`, `fallback`
parallel) → `attack` → `algo_strategy` glue.

**Sparring partners** (from LIVE_META §4, config-driven, stdlib-only): **A "Turret-Wall Rusher"**
(y=14 turret line, upgrade 1/turn, 8→13→15 scout waves from (13,27); covers L7/L10/L16/L20/W9) and
**B "Fortress + Demolisher Flanker"** (wall curtain y=14-18, 3-4 upg turrets, support dome,
wall-cycling probe, 7→10→9→9 demolishers alternating (3,17)/(24,17); covers L11/L13/L14). Both
implement the compute-lean tiebreak lesson.

---

## 8. Tunable Parameters (behavioral knobs only — stats come from `CFG`)

| Name | Default | Rationale (verified where noted) |
|---|---|---|
| `BURST_FLOOR` | 3 | Min units to exceed a lane's per-frame kill capacity (base turret = 3 frames/scout). |
| `BANK_TURNS` | 3 | Decay-optimal (**77% retained**, verified; 5 turns→61%). |
| `SAFETY_BUFFER_FRAMES` | 1 | Extra turret-fire frames modeled pre-launch; hedges Q1 + hidden DPS. |
| `ANTITURTLE_K` | 3 | Consecutive dry (NULL-certified) windows before forcing an EV-positive attack (§4.5). |
| `ESCALATE_STEP` | 0.5 | +50% wave size per extra dry window past K, capped by banked MP. |
| `HYSTERESIS_TURNS` | 2 | Confirming turns before a mode/funnel flip. |
| `SEAM_THICKEN_HITS` | 2 | Enemy breaches on a tile before reinforcing it. |
| `MAX_CANDIDATES` | 4 | Attack-sim cap; bounds per-turn compute. |
| `INTERCEPTOR_MP_CAP` | 2 | Max MP/turn on interceptors unless a lethal-to-us wave is predicted. |
| `REPAIR_RESERVE` | `CFG.cost[DF]+CFG.upg_cost[DF]` (=6) | SP kept to rebuild the top turret in one turn. |
| `SUPPORT_MIN_PHASE` | 10 | Earliest turn for supports (defense-first; income is only 5/turn early). |
| `W_BREACH` | 2.0 | Oracle weight on breaches (double: +SP and +HP). |
| `W_HP` | 1.0 | Enemy HP dealt. |
| `W_SP` | 0.5 | Our SP gained. |
| `W_MP` | 0.7 | Per-MP-spent penalty (decay opportunity cost). |
| `WALLCLOCK_MS` | 2000 | Oracle abort budget — **lowered from v1's 8000: compute time is now the tiebreak** (§5). |
| `NO_DEMO_UPGRADE` | true | Never upgrade a turret on a demolisher lane (rng 4.5→3.5 loses parity). |

---

*Every stat referenced comes from a `CFG.*` config key derived at `on_game_start`; the only literals
in code are grid coordinates and the §8 count-thresholds. The tiebreak (compute time) is VERIFIED
and treated as a coin flip we force ourselves never to reach (§4.5). The win condition is an HP-to-0
kill driven by the breach-SP snowball, backstopped by anti-turtle forced escalation.*
