# LIVE_META.md — Ranked Meta Synthesis from 10 Autopsies

Ground truth: `/Users/your-user/Dev/terminal/aegis_docs/live-config.json` (extracted from a ranked
replay header). The old assumed config was WRONG and is archived as `config-ASSUMED-WRONG.archive.json`.
Sample: 10 ranked games, aegis was **player1 (bottom half)** in all of them. Record 1-9 (the "win" was
a turn-99 compute-time tiebreak fluke, not a strategic win). Files: L13-31-{7,10,11,13,14,16,18,20,22},
W13-32-9.

> **THE HEADLINE FINDING (must be read first):** In **all 10 games**, aegis placed **ZERO structures**
> and spawned **ZERO mobile units**. Every "loss" is the *same* loss: a dead/no-op bot. Aegis's per-turn
> compute time was 0-18ms (mostly 5-6ms) with `crashed=False` and `timeout_death=False`. The bot is
> *alive and responsive* but emits an empty action string every turn. This is not a strategy problem —
> it is a **total execution failure** (empty algo / entrypoint returning no orders). Fix the no-op FIRST;
> everything below is meta intelligence for what to build *once aegis actually acts.*

---

## 1. Ranked Failure Modes (evidence counts)

Because aegis was a no-op in every game, the "failure mode" is uniform, but the *lethal vector* varies by
opponent. Counts are over the 9 non-tiebreak games (L-files) plus context from the 2 idle-vs-idle games.

| Failure mode | N | Mechanism | Seam(s) exploited |
|---|---|---|---|
| **Total no-op / empty algo** | **10/10** | Bot returns empty action list every turn; 0 SP spent, 0 MP spent, 5-6ms compute. `crashed=False`, `timeout_death=False`. Not a crash, not a timeout — a **logic/entrypoint bug** that emits nothing. | The entire board — no structure ever placed. |
| **Naked right-edge scout rush** | **4/9** (L7, L10, L11, L20) | Opp spawns scouts at top-center (13,27)/(14,27); with no walls they path straight along the bottom row and breach at **(27,13)** (aegis right corner). Occasionally routes to **(0,13)** (left corner) when opp's transient turrets flip the path (L11 T7). | Bottom row y=13, corners (27,13) and (0,13). |
| **Interior scout funnel** | **2/9** (L16, L22) | Scouts breach at a fixed *interior* tile — (1,12) in L16, (20,6)/(19,5) in L22 — once opp confirms zero defense and concentrates a center rush. | Left/center-interior seam tiles. |
| **Demolisher flank alternation** | **1/9** (L14) | Opp alternates L-flank (3,17) and R-flank (24,17) demolisher waves every ~6-8 turns; each walks the empty field and breaches deep at (8,5)/(15,1)/(12,1). | Both flanks, deep-interior breach. |
| **Center-left mixed corridor** | **1/9** (L13) | 1 demolisher (13,27) + 3 interceptors (5,19) *every turn*, all funneling to **(14,0)** on aegis's southern edge; a single seam that broke and stayed broken. | Center-left corridor → (14,0). |
| **Idle-vs-idle, lost on compute** | **1** (L18) | Both bots no-op to T99 @ 30-30 HP; **tiebreak = lower total compute time**. Aegis 519ms vs opp 7ms → aegis loses. | N/A — lost on 512ms overhead. |
| **Idle-vs-idle, won on compute** | **1** (W9) | Same as L18 but aegis 511ms vs opp 513ms → aegis wins by **2ms** (pure noise; opp ran turret-upgrade logic that cost 2ms more). | N/A — won on 2ms noise. |

**Aggregate damage taken across the 9 lethal games:** breaches on aegis = 41+32+41+32+35+35+41+33 (+ L13's 32
HP of demo/int) ; breaches dealt *by* aegis = **0** in every game. HP delta was one-sided in 9/9.

---

## 2. The Live Opponent Meta (what real ranked opponents actually do)

Coordinates below are **normalized to the opponent's own half** (they are player2, top half; y=14 is the
midline row on their side, y=27 is their back edge / spawn row). Aegis defends the bottom half (y=0-13).

### 2a. Turn 0-2 openings with 40 SP (observed layouts)

Opponents fall into a clear split. With 40 SP + 5 SP/turn income, here is what they build:

**Archetype A — "Turret Wall" (all-in static line at y=14).** Seen in L7, L16, W9 (and L10/L14 are wall-heavy
variants).
- **T0/T1:** dump ~all 40 SP into a solid row of **turrets at y=14** spanning x=0..27 (20 turrets = 40 SP),
  then fill the 5-7 gaps over T1-T3 to complete a **~27-turret continuous line**. SP is held at 5-10 the
  whole early game (near-total commit).
- **T4+:** begin **upgrading** turrets one-to-two per turn (upgrade = 4 SP, dmg 5→16, range 4.5→**3.5**),
  cycling through the whole line by ~T25 (W9: all 27 upgraded by T25, 162 SP total = 27×2 + 27×4).
- **Zero walls, zero supports** in the pure version (L7, W9). L16 variant: 10 upgraded turrets on y=14-16
  staggered + 4-6 walls + a 4-support stack at (13-14, 24-25) behind them.
- Example L7 line (their-half coords): turrets at every x in 0..27 on **y=14**, upgrades starting at the
  center (13,14),(14,14),(15,14) then spreading.

**Archetype B — "Fortress" (dense wall curtain + upgraded turrets + support dome).** Seen in L10, L13, L14.
- **T0-T1:** spend ~32-39 SP in ONE turn. Build a **wall curtain across y=14-18** (17-31 walls forming a
  continuous front line x=0..27) plus **3-4 turrets upgraded to 16-dmg by end of T1**, sited on the flanks
  and center (e.g. L10: (25,16) R-flank, (2,16) L-flank, (14,18) center — all upgraded T1).
- **Support dome:** L13 opens with **6 supports** at (11,23),(12,24),(13,25),(14,25),(15,24),(16,22) — a
  shielded arc *behind* the wall; grows to 10-18 supports by T5-T22 (one new support/turn). L14 reaches
  18 supports by T22.
- **T3-T5:** finish the wall arc, upgrade all turrets (16 dmg) and key walls (40→120 HP), then pivot to
  **stacking supports every turn** and running a persistent **wall-cycling probe** at 1-2 tiles
  (e.g. (2,14) & (25,14)) — build+remove same turn to scout path routing.
- Diagonal-funnel variant: L13's wall chain (2,14)(4,16)(5,17)(6,18)(7,19)(8,20)(9,21)(10,22) is a
  **staircase** steering attackers into a turret/support kill-corridor.

**Wall-cycling openers (Archetype B tooling).** L11 is a pure wall-cycler: builds ~27 W/T pairs and
**removes them the same turn** (0.8 refund on walls → near-zero net SP; SP stays ~30-41 the whole game).
Removal takes **1 turn** per config, so same-turn build+remove is a *path-shaping probe*, not a defense.
This is a real, live technique aegis must expect and exploit (the transient turrets flip enemy pathing —
see L11 T7 routing left to (0,13)).

**Naked / no-defense openers.** L20 (and effectively L7/L10/L11/L22 for the first breaches): opponent
builds **zero defense** and goes pure scout rush, snowballing on the +1 SP/breach bonus (`metalForBreach=1`).
Against a defended opponent this is fragile — but against no-op aegis it is optimal and free.

### 2b. How they attack (5 MP/turn economy)

Two dominant offensive patterns:

- **Escalating scout waves (most common; L7, L10, L11, L16, L20, L22, and L13-ish).** Spawn from a single
  top-center tile (13,27) or (14,27). Wave sizes track the MP ramp: **~8 scouts early → 13 → 15** as MP
  banks (e.g. L10: 8/9/15 on T1/T3/T8; L20: 13/13/15 on T3/T7/T11). Scouts are 1 MP / 15 HP / 2 dmg / spd 1.
  A wave every 3-4 turns lets MP re-bank between rushes. Breach bonus (+1 SP/breach) snowballs the opp's SP.
  L16 *pivots* mid-game: multi-flank interceptors T0-T2, then switches to concentrated center-left **scout**
  rushes (5→8→9) once it confirms no defense.
- **Alternating demolisher flanks (L14).** 2 MP / 5 HP / 6 dmg / rng 4.5 / spd 0.5. Waves of **7→10→9→9**
  demolishers alternating L-flank (3,17) and R-flank (24,17), every ~6-8 turns, each wave ≥ prior as MP
  banks. Demolishers out-DPS turrets in a straight trade but are slow; against defense they need wall
  support, but vs empty aegis they walk in free.
- **Interceptor sprinkle (L13, L16).** 1 MP / 40 HP / 15 dmg / rng 4.5 / spd 0.25, **walker-only**. L13
  sends 3 interceptors + 1 demolisher *every turn* from (5,19) → (14,0). Used as a cheap durable
  chip-stream against an undefended lane, or (L16) as multi-flank early probes before the scout pivot.

**Timing signature:** first real wave lands **T1-T4**; lethal wave lands **T6-T22** depending on how fast
aegis's HP bleeds (fastest kill: L13/L22 by T6-T7; slowest lethal: L14/L11 ~T22/T11). A functioning aegis
must survive the **T1-T4 opening rush** to matter at all.

### 2c. How the turtles defend (the two that dragged to T99)

Both T99 games (L18, W9) were **idle stalemates** — one or both bots did nothing — so they give little
*defensive* signal. The real defensive intelligence comes from the fortress/wall openers (§2a Archetype B):
continuous y=14 wall + upgraded turrets + a growing support dome behind, with wall-cycling probes. That is
the layout aegis must be able to *crack* on offense. The T99 games mainly teach the **tiebreak lesson**:
at equal HP, **lower total compute time wins** — so aegis must be both effective AND time-lean.

---

## 3. Exactly What Aegis Did Wrong (per mode, with wasted-resource numbers)

Because aegis no-op'd, "what it did wrong" reduces to **it never acted** — but quantifying the *waste*
sizes the opportunity that was thrown away every game:

**Opening defense (0/10 games placed a single structure).**
- Never built the 2-3 turrets that would have shredded the opening scout waves. Unupgraded scouts (15 HP,
  2 dmg) die to a turret (5 dmg/shot, rng 4.5) in ~3 shots; 2-3 turrets on the bottom row would have
  neutralized every 8-15 scout wave that killed aegis.
- SP banked-and-wasted at death (never spent): L7=**145**, L10=**80**, L11=**95**, L13=**75**, L14=**150**,
  L16=**75**, L20=**95**, L22=**70**. In the T99 idle games, SP reached **535** unspent. A single turret
  is 2 SP — aegis died sitting on **35-75+ turrets' worth** of unspent SP every game.

**Attack policy (0/10 games spawned a mobile unit).**
- Dealt **0 breaches** to the opponent in all 10 games; opponent HP finished at **30/30** in 9 of 9 lethal
  games. Even a token counter-scout wave would have contested the compute tiebreak in the idle games.
- MP banked/spoiled and wasted (never spent): L7≈**25.6** banked, L10=**26.4 spoiled** +18.6 banked,
  L11≈**21.2**, L13=**18.1**, L14=**26.2**, L16=**18.1**, L20=**40.8 spoiled** +21.2 banked, L22≈**17.4**.
  In the T99 idle games, **dynamic_resource_spoiled = 908.1 MP** each — nearly a thousand MP decayed to
  nothing. 25%/turn decay means banked MP bleeds fast; hoarding is strictly dominated by spending.

**Passivity (the root).**
- 5-6ms compute/turn, empty action string, `crashed=False`/`timeout_death=False`. The algo executes but
  emits nothing — an **entrypoint / logic bug**, not a crash or timeout. Fixing this is P0. Every other
  finding here is downstream of the bot actually issuing orders.
- **Tiebreak self-harm:** even doing nothing, aegis's framework overhead (5-6ms/turn, 511-519ms total)
  is 70-500x the opponent's stub (7ms total). Aegis *lost* L18 purely on this 512ms gap and *won* W9 by a
  2ms fluke. A live aegis must keep total compute lean or forfeit equal-HP games.

---

## 4. The 2 Opponent Archetypes to Build as Mimic Sparring Partners

Build these two bots as sparring partners; between them they cover 9/9 lethal vectors.

### Sparring Partner A — "Turret-Wall Rusher" (covers L7, L10, L16, L20, W9)
**Defense build (their-half coords, y=14 = midline):**
- T0-T1: place turrets on **y=14** at every x in 0..27 as SP allows (20 at T0 = 40 SP), fill gaps T1-T3 to a
  continuous **27-turret line** (skip one column, e.g. x=13, if odd count).
- T4+: upgrade one turret/turn (4 SP each, dmg→16, rng→3.5), cycling the whole line by ~T25.
- Zero walls, zero supports (pure). Optional variant: stagger onto y=14-16 and add a 4-support stack behind.

**Attack waves (spawn top-center (13,27)):**
- T1: 8 scouts. T3: 9-13 scouts. T7-T8: 15 scouts. Then a 13-15 scout wave every ~4 turns as MP re-banks.
- Snowball the +1 SP/breach into more upgrades. No demolishers/interceptors in the pure version.

### Sparring Partner B — "Fortress + Demolisher Flanker" (covers L11, L13, L14)
**Defense build (their-half coords):**
- T0-T1: spend ~32-39 SP in one turn on a **wall curtain across y=14-18** (continuous x=0..27) plus **3-4
  turrets upgraded to 16 dmg** on flanks+center (e.g. (2,16),(14,18),(25,16)).
- Support dome: place **6 supports** behind the wall at (11,23),(12,24),(13,25),(14,25),(15,24),(16,22) on
  T0-T1; add **one new support every turn** thereafter (→18 by ~T22). Upgrade turrets and key walls (→120 HP).
- Run a **wall-cycling probe**: each turn build+remove 1-2 tiles (e.g. (2,14),(25,14)) to shape enemy paths
  (removal takes 1 turn; 0.8 wall refund makes it ~free).

**Attack waves (alternate flanks):**
- Demolisher stream: **7→10→9→9** demolishers alternating L-flank (3,17) and R-flank (24,17) every ~6-8 turns.
- Interceptor+demo trickle option (L13 mode): each turn send 1 demolisher (13,27) + 3 interceptors (5,19)
  funneling to a single southern seam.

Both partners must **also** implement the compute-tiebreak lesson: keep per-turn time low; when a game
reaches equal HP at T99, the leaner bot wins.

---

## 5. Derived Live Economy Formulas (from the HP/SP/MP curves)

All confirmed against `live-config.json` and the per-turn banks logged in the autopsies.

**Starting state:** HP=30, SP=40, MP=5.0 (`startingHP=30`, `startingCores=40`, `startingBits=5`).

**Structure income (SP / "cores"):** `coresPerRound=5`. Linear, no decay, no ramp, no cap:
```
SP(t) = 40 + 5·t   (before any spend)     e.g. T0=40, T8=80, T21=145, T99=535
```
Confirmed exactly by every game's idle SP curve. **+1 SP per enemy breach against you? No** — `metalForBreach`
applies to the *breacher's* resource; the +1 SP/breach snowball is enjoyed by the *attacker* (seen in opp SP
curves, e.g. L20/L22). SP does NOT carry over between games and there is no board-refund at game end.

**Mobile income (MP / "bits") — ramp + decay:** `bitsPerRound=5` base, `bitGrowthRate=1` per
`turnIntervalForBitSchedule=10` turns, `bitDecayPerRound=0.25` on the *savings* (banked, un-spent) each round,
`maxBits=150`, `roundStartBitRamp=10`. Per-round update on the banked pool:
```
income(t)    = 5 + floor(t / 10)              # +1 every 10 turns: 5 (T0-9), 6 (T10-19), 7 (T20-29)...
MP_after(t)  = (MP_before(t) − spent) · (1 − 0.25) + income(t)     # decay hits the leftover, THEN add income
```
Idle (spent=0) curve this reproduces (matches every autopsy to 0.1):
```
T0=5.0  T1=8.8  T2=11.6  T3=13.7  T4=15.3  T5=16.5  T6=17.4  T7=18.1  T8=18.6  T9=19.0
T10=20.3 T11=21.2 ... T20=24.8 ... asymptote ≈ income/0.25 = 4·income
```
Steady-state banked cap if you never spend ≈ **4 × income** (20 at income 5, 24 at income 6, 28 at income 7).
This is why hoarding is a trap: an idle bot spoils ~908 MP over 100 turns (`dynamic_resource_spoiled=908.1`
in both T99 games). **Spend MP the turn you get it** — decay strictly punishes banking.

**Wave-size implication:** because scouts cost 1 MP, the largest all-in scout wave at turn t ≈ the current
banked MP. Observed opp waves (8 @ T1, 13 @ T3-T7, 15 @ T11) track `MP_after(t)` closely — opponents empty
their pool each rush. A live aegis should size its own waves the same way, and time rushes to let MP re-bank
toward the ~4×income cap between them.

**Combat / cost cheat-sheet (from config, for planning):**
- Turret (DF): 2 SP, 75 HP, rng 4.5, 5 dmg → **upgrade 4 SP** → 16 dmg, **rng 3.5** (upgrade SHRINKS range).
- Wall (FF): 1 SP, 40 HP → upgrade (+1 SP, base cost fallback) → 120 HP.
- Support (EF): 4 SP, 30 HP, shield 2 / rng 2.5 → upgrade (+4 SP, base fallback) → shield 4 + 0.3·y / rng 7.
- Scout (PI): 1 MP, 15 HP, 2 dmg, spd 1, breach dmg 1. Demolisher (EI): 2 MP, 5 HP, 6 dmg, rng 4.5, spd 0.5.
  Interceptor (SI): 1 MP, 40 HP, 15 dmg, rng 4.5, spd 0.25, walker-only.
- Removal: 1 turn, refund 0.8 (wall) / 0.75 (turret+support). metalForBreach=1 (attacker gains +1 SP/breach).
- **Demolishers NO LONGER outrange turrets** (both rng 4.5 base). A single un-upgraded turret trades evenly
  on range with demolishers and interceptors — the range edge the old config assumed is gone.

**Tiebreak (verified from two T99 ranked games):** at equal HP after the ~100-turn limit, **lower total
computation time wins**. Aegis's idle overhead is 511-519ms; a stub opponent is 7ms. Keep compute lean.
