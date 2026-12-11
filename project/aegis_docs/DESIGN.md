# AEGIS — Build-Ready Strategy Design

**Angle:** Economy/Tempo winner (breach-SP snowball), grafted with the ADAPTIVE Oracle,
FORTRESS anti-siege, and OFFENSE support-lane multipliers. All flaws from the judge tally
are fixed below (each fix is tagged `[FIX]`). Every stat is read from `config` at
`on_game_start` (key names in `CFG.*`); the ONLY literals in code are coordinates and
integer count-thresholds.

> **Config-key contract.** At `on_game_start` we cache a `CFG` struct: `CFG.turret_dmg`
> (`unitInformation[2].attackDamageWalker`), `CFG.turret_dmg_up`
> (`...upgrade.attackDamageWalker`), `CFG.turret_rng`/`CFG.turret_rng_up`
> (`attackRange`), `CFG.turret_hp`/`_up` (`startHealth`), `CFG.wall_hp`/`_up`,
> `CFG.support_shield`/`_up` (`shieldPerUnit`), `CFG.support_rng`/`_up` (`shieldRange`),
> `CFG.support_ybonus_up` (`shieldBonusPerY`), `CFG.scout_hp`/`_dmg`/`_speed`,
> `CFG.demo_hp`/`_dmg`/`_rng`/`_speed`/`_cost`, `CFG.intcp_hp`/`_dmg`/`_rng`/`_speed`,
> `CFG.sd_dmg[unit]`/`CFG.sd_range`/`CFG.sd_steps`, `CFG.cost[unit]`, `CFG.upg_cost[unit]`,
> `CFG.refund`/`_up`, `CFG.remove_turns`/`_up`, `CFG.mp_decay` (`bitDecayPerRound`),
> `CFG.cores_per_round`, `CFG.metal_for_breach`, `CFG.hit_radius`, and
> `CFG.global_max_range = max attackRange over all units` (cached once). No stat is ever
> written as a numeric literal in strategy code. Numbers shown in this doc (6, 20, 40, 200,
> 0.25, …) are the *current config values* for the reader, not source literals.

---

## 1. Thesis & Win Condition

**Thesis.** This ruleset exposes exactly one compounding resource loop and one hard tempo
constraint, and the winner exploits both:

1. **Breach-SP snowball (asymmetric positive feedback).** `metalForBreach=1`: every mobile
   unit that reaches the enemy edge deals 1 HP *and* hands us +1 SP on top of the flat
   `coresPerRound=4`. A 5-unit breach is +5 SP — that turn's SP income more than doubles.
   SP buys turret-frames and support-shields, which buy more breaches. Nothing symmetric
   exists for the opponent unless *they* breach. **Denying the enemy's first breach is worth
   as much as landing our own**, because the loop is symmetric — so the win condition has two
   equal halves: ignite our loop, smother theirs.

2. **MP decays 25%/turn (`bitDecayPerRound`); turrets kill a bounded number of units/frame.**
   A trickle of units is fully eaten; only a *burst* exceeding a lane's kill-capacity punches
   through. Banking a 3-turn burst retains ~77% of raw income (verified: T5 raw 6 → banked 4.6);
   a 5-turn bank collapses to ~61%. So attacks are **3-turn bursts, never trickles** — a forced
   conclusion, not a style.

**Win condition (verified, no reliance on unverified rules).**
The primary and sufficient win path is **reduce enemy HP to 0** via accumulated breaches while
never losing our own core. Because Q2 (turn limit / HP tiebreak) is **UNVERIFIED** in the spec,
the design **never leans on an HP-at-limit tiebreak to close a game.** `[FIX: winner flaw #1, #9]`
Instead, the late game has an explicit **kill-conversion mandate**: once we hold an SP lead we
convert it into *escalating* breach pressure (support-boosted scout floods sized by the Oracle)
until enemy HP hits 0. The "Bunker/Convert" mode (§5) is a **defensive holding pattern used only
while we are simultaneously assembling the next lethal burst** — it is not a win condition by
itself. If the snowball stalls against a defensively-even opponent, §4's finisher path
(support-shield lane + demolisher crack of the single weakest x-band) is the closer; we keep
raising burst size every 3 turns until a lane breaks, which the compounding SP lead guarantees
we can out-fund. We win by kill, or we are not yet done.

---

## 2. Opening Book (Turns 0–3, exact)

Start: SP=8, MP=1, HP=40. Default axis is a **symmetric double-cheek** funnel (mirror-agnostic).
`[FIX: winner flaws #2, #5, #6 — no single-lane commitment, no mid-lane seam, no 2-scout probe]`

The old winner's T0 (two corner turrets only) left the center/mid seams covered by a single
base turret until ~T4 and committed to one lane. Base turrets are 6 dmg and need **3 frames**
to kill a 15-HP scout, so a T3–5 wide double-scout rush leaked both lanes. We fix this by
covering **both shoulder seams with a turret from T0** and by front-loading the **first
upgrade onto whichever seam the enemy actually threatens** (not a fixed lane), and by
**never firing a sub-3 burst**.

**Turn 0 (SP 8, MP 1).** Build the two-cheek frame; bank MP.
- Turrets `DF`: `[3,12]`, `[24,12]` → 4 SP. (Left + right shoulder anchors.)
- Turret `DF`: `[13,11]` → 2 SP. (Central spine — closes the mid seam the old design left open.)
- Wall `FF`: `[13,12]` → 1 SP. (Caps the central corridor mouth so mid-entry is funnelled, not free.)
- Bank 1 SP; **hold MP** (1 MP = 1 scout that dies to any turret and buys no info).

**Turn 1 (SP ≈ 5, MP ≈ 1.8).** Widen coverage; keep banking.
- Turret `DF`: `[14,11]` → 2 SP. (Central mirror; now 3 spine/shoulder turrets cover all seams.)
- Walls `FF`: `[12,12]`, `[15,12]` → 2 SP. (Extend the central cap outward; force lateral drag.)
- Bank ≈1 SP; **hold MP.** (No lane is a single-turret seam anymore.)

**Turn 2 (SP ≈ 5, MP ≈ 2.6).** First upgrade goes to the **threatened** shoulder.
- **Upgrade the shoulder turret on the side the enemy has massed toward** (read from T0–1 spawn
  events; default `[3,12]` if no signal): +4 SP → 20 dmg / range 3.5 / 100 HP. This is the first
  1-frame scout-killer.
- Bank remainder; **hold MP** unless the Oracle greenlights a ≥3 burst (it cannot yet — MP<3).

**Turn 3 (SP ≈ 5, MP ≈ 3.4).** Second upgrade + first *real* attack window.
- **Upgrade the opposite shoulder turret** → both shoulders now 1-frame kill. `[FIX: winner flaw #4]`
- Bank remainder.
- **First attack decision (Oracle-gated, §4):** MP≈3.4 now clears the 3-burst floor. The Oracle
  runs the single-lane frame sim on ≤4 candidates. **Launch only if it predicts ≥1 breach with a
  +1-frame turret-fire safety buffer, else bank to T4–5.** We **never** "dump 2 scouts" —
  a sub-3 probe into any covered lane is the exact wasted-MP / feed-enemy-SP play the thesis bans.
  `[FIX: winner flaws #6, #7]`

**Opening invariant.** By end of T3: 4 turrets (2 upgraded shoulders + 2 base spine) covering
every entry seam, a central wall cap, and **zero MP spent** unless the Oracle proved a
net-positive breach. A wide double-lane rush at T3–5 now meets *two upgraded 1-frame killers*
plus reactive interceptors, not two base 3-frame turrets. `[FIX: adversarial #1]`

---

## 3. Defense Architecture

**Geometry: symmetric double-cheek funnel** on y≤13, path-lengthening to drag enemy mobiles
laterally across the whole turret face (idealness weights y 28× over x, per §1.4 of the spec, so
a wall one row deeper reliably redirects sideways — we exploit that to maximize
turret-frames-on-target). `[GRAFT: fortress path-lengthening funnel]`

**Target end-state coordinates (built priority-first, not all at once):**
```
Shoulder turrets (upgrade first):   [3,12]  [24,12]
Spine turrets (upgrade 2nd):        [13,11] [14,11]
Second ring (built + upgraded 3rd): [5,11]  [22,11]   (deepen focus-fire on each seam)
Anti-siege SCREEN walls (200HP):    directly in FRONT of each set-back turret on any
                                    lane where a demolisher line appears (see below)
Funnel/cap walls:                   [12,12][13,12][14,12][15,12]  +  left skirt
                                    [1,13][2,13][3,13][4,13]  + right skirt [26,13]..[23,13]
Launch corridor (ours, kept OPEN):  a single unwalled column on the side we attack from
Supports (late, upgraded):          placed ON the x>=13 side of the outbound lane (see §4)
```

### 3.1 Priority queue (spend SP top-down each turn until broke)

Re-evaluated every deploy phase:

1. **Repair-reserve first.** Always keep enough SP banked to rebuild the single most-valuable
   upgraded turret in one turn (`CFG.cost[DF] + CFG.upg_cost[DF]`). `[GRAFT: fortress repair-reserve]`
2. **Rebuild any DEAD seam turret** on an active enemy lane (same tile, immediately).
3. **Anti-siege screens.** If a demolisher line is detected on a lane (§5), place/upgrade a
   **200HP wall directly in front of the set-back turret** on that lane *before* anything else.
   `[GRAFT: fortress 200HP screens — the canonical turtle-buster]`
4. **Two turrets per active threat lane** (guarantee ≥2 kill-attempts/frame there).
5. **Upgrade order (strict):** threatened shoulder turret → opposite shoulder → spine turrets →
   second-ring turrets → their fronting walls to 200HP → supports.
   Because upgrade does **not** heal (Q5), we upgrade **only healthy turrets** — never a damaged
   one, which would waste the +HP headroom. `[FIX: honors Q5]`
6. **Funnel/skirt walls** to lengthen the enemy path across the turret face.
7. **Support pair** (§4) once SP surplus clears the repair-reserve AND we are attacking regularly.

### 3.2 Repair / replace policy (removes take 2 turns — `CFG.remove_turns`)

- **Never proactively remove a healthy structure to reposition.** A remove opens a 2-turn hole =
  a free enemy breach window. Removal refund is only 90% (`CFG.refund`) and takes 2 turns.
- **Front walls are ablative — never mourn a wall.** When a screen wall dies, **rebuild it fresh
  on the same tile next turn**; do not remove-and-replace. `[GRAFT: fortress ablative-wall rule]`
- **Damaged turret (HP>0):** leave it — it still contributes 1 kill-attempt/frame. Only remove if
  HP < 20% *and* we can rebuild+upgrade the same turn (so the tile is "soft" only for the 2 removal
  turns, then instantly hard again). Prefer building a *fresh* backstop turret one row deeper.
- **Wall-cycling for attacks is BANNED this season.** `[GRAFT: economy ban]` 90% refund + 2-turn
  hole makes it strictly net-negative; we use a *permanent* open launch corridor instead.
- **Hysteresis:** any funnel re-tooling (moving the launch corridor / re-funneling a lane) requires
  **2 consecutive confirming turns** of the triggering signal before we commit, because our own
  removes cost 2–3 turns and we must not thrash SP on noise. `[GRAFT: adaptive/economy hysteresis]`
- **Pending-removal accounting:** a tile flagged for removal is **SOLID this turn, GONE in 2** —
  the attack simulator (§4) treats it exactly that way. `[GRAFT: adaptive pending-removal rule]`

### 3.3 SP budget curve

| Phase | Turns | Defense SP | Offense/econ SP |
|---|---|---|---|
| Foundation | 0–4 | 100% | 0% (MP banked) |
| Consolidate | 5–11 | ~75% | ~25% (supports once defense stable) |
| Snowball | 12–24 | ~55% | ~45% (supports + extra turrets bought with breach-SP) |
| Convert | 25+ | ~45% | ~55% (assemble escalating lethal bursts; hold HP with 200HP walls) |

---

## 4. Attack Policy (with the Oracle single-lane simulator)

**Doctrine.** Burst on a 3-turn cadence at the enemy's *proven-weakest* lane; scouts are the
snowball engine; demolishers are the behind-a-screen turtle-cracker; interceptors are the
reactive scout-killer (and situational SD bomb). We **never launch a losing attack** — the
Oracle vetoes with a strict safety buffer that hedges the OPEN Q1 within-frame-order ambiguity.

### 4.1 Unit roles (from config economics)

- **Scout (PI, cost 1, breaches → +1 SP):** the only efficient MP→breach-SP converter. Attack
  currency. 15 HP; a base turret needs **3 frames** to kill it, an upgraded turret **1 frame**.
- **Demolisher (EI, cost 2, range 4.5 > every turret's 3.5):** siege. HP 5 = any turret one-shots
  it once in range, so demolishers are fired **only behind a scout/wall screen** that absorbs the
  first turret-frames (units path toward the edge and will NOT hover at the standoff tile, so we
  never rely on a demolisher "sitting" at 4.5). `[GRAFT: offense/adaptive screened demolisher]`
- **Interceptor (SI, cost 1, HP 40, dmg 15, mobile-only):** reactive anti-rush screen — one-shots
  a 15-HP scout. Placed **on the enemy's predicted path chokepoint** (Q-DEF, §4.4), never blind-deep.
  Also a deliberate **self-destruct demolition bomb** (SD=40, radius 1.5) into a fully-walled corner
  when `find_path_to_edge` returns a non-edge endpoint adjacent to a dense enemy cluster —
  situational finisher only. `[GRAFT: offense TRIDENT interceptor-SD bomb]`
  **We never use demolishers (SD=5) for SD work.**

### 4.2 MP thresholds & cadence

- **Attack floor = 3 units.** Below 3, a 2-turret lane eats the burst. Fire only when MP ≥ 3
  **and** the Oracle predicts survivors ≥ 1 *with the safety buffer* (§4.3).
- **Cadence = fire, bank 3 turns, fire.** 3-turn retention ~77% (verified); never bank 5 turns
  (~61%). `[GRAFT: economy MP-decay banking model]` Burst size scales with income: T5 ~5 scouts,
  later 8–12+.
- **Never trickle.** If we cannot afford a ≥3 burst that the Oracle certifies as breaching, we
  bank. The **null attack (spawn nothing)** is always a candidate. `[GRAFT: adaptive null-attack discipline]`

### 4.3 The Oracle — custom action-phase single-lane frame simulator

A stdlib, deterministic, **correctly-signed** per-lane frame simulator. It replaces the old
winner's broken "1 kill/turret/frame regardless of upgrade" scorer, which conflated base
(3-frame) vs upgraded (1-frame) kill-rate and over-counted kills on un-upgraded lanes.
`[FIX: winner flaws #4, #11, #12 — the biggest fix]`

**Inputs (per candidate):** the deploy-phase board (both players' structures, with
pending-removal tiles treated as SOLID), our cached `CFG`, a spawn tile, a unit type, and a count.

**What it MODELS:**
1. **Exact pathing** — reimplemented from spec §1.4 with `collections.deque` (idealness
   `28·(y or 27−y)+(x or 27−x)`, backward pathlength BFS, `_better_direction` zigzag tiebreak).
   A wrong path = a wrong attack, so this is load-bearing. `[GRAFT: adaptive correct-signed sim]`
2. **Per-frame turret damage to our column** using the **EXACT targeting chain** (spec §1.5:
   mobile>nearest>lowest-HP>least-advanced>furthest-from-center) and range test
   `dist < attackRange + CFG.hit_radius`. Crucially, damage-per-frame uses the **actual per-turret
   config damage** (`CFG.turret_dmg` base **or** `CFG.turret_dmg_up` if that turret is upgraded) —
   so a base turret correctly takes **3 frames** to remove a scout, an upgraded turret **1 frame**.
   This kills the "1 kill/frame everywhere" over-count at the root. `[FIX: winner flaw #4, #11]`
3. **Unit movement by speed** (`CFG.*_speed`): scout 1 tile/frame, demolisher every 2,
   interceptor every 4. Integer frame stepping.
4. **Breach on target-edge contact** — the moment a unit touches the target edge it breaches and
   leaves the fight, so per-lane exposure is often **< full path length**; we count only the frames
   actually spent in each turret's range, not an optimistic fixed count.
   `[FIX: winner flaw #12 — no fixed-7-frame over-count]`
5. **Our support shields** applied on entry to each support's range, using
   `shield = CFG.support_shield_up ? (1 + CFG.support_ybonus_up·y) : CFG.support_shield`.
6. **Self-destruct**: if the path endpoint is a non-edge tile and steps ≥ `CFG.sd_steps`, model the
   SD hitting adjacent structures (opens the first wall crack only).

**What it IGNORES (deliberately, for speed — with the safety buffer covering the error):**
- Mid-frame structure destruction beyond the first SD crack, and enemy mobile interception
  placed reactively at our exit chute. These can make it *over*-estimate survivors.
  `[FIX: winner flaws #3, #10, #13 — see safety buffer]`
- Q1 within-frame ordering (shield-vs-attack, move-vs-attack).

**The safety-buffer launch rule (hedges every ignored factor with one knob).**
Launch **only if** the candidate nets positive breaches *when modeled with ONE extra frame of
turret fire per engagement* (i.e., assume each engaged turret gets a bonus frame). This directly
covers: (a) the Q1 ordering ambiguity (±1 frame), and (b) an enemy reactive interceptor / hidden
set-back turret adding roughly one engagement of extra fire the static sim didn't see.
`[GRAFT: adaptive safety buffer]` `[FIX: adversarial #2 — the "hidden second-ring turret" bait
now costs the attacker at most the buffer, and a wave that only breaks even in the naive sim is
correctly vetoed]`

**Candidate set (≤4, on the STATIC board — bounded, not adaptive's over-ambitious full re-path):**
`[GRAFT: economy ≤4-candidate cap]`
```
for spawn in {primary_corner, secondary_corner}:          # 2 launch tiles
  for mix in {scout_only, scout+screened_demolisher}:     # 2 mixes
    candidate = (spawn, mix, count = floor(MP / unit_cost))
+ the NULL candidate (spawn nothing, bank)
```

**Scoring.**
```
value = w_breach·breaches + w_hp·enemy_HP_dealt + w_sp·my_SP_gain
        − w_mp·MP_spent − penalty(units_lost_for_zero_breach)
```
`w_breach` dominates (breach double-counts as +1 SP *and* +1 HP toward the kill). Pick argmax;
launch only if it clears the safety-buffer rule, else NULL.

**Per-turn compute budget.** ≤4 candidates × (1 deque-BFS path ≈ ~3k ops + ≤50 frames ×
≤20 units × in-range-turret scan with cached `CFG.global_max_range` ≈ ~10k ops) + 1–2 Q-DEF sims
≈ **~60–70k Python ops ≈ tens of ms** on 1 CPU. A **wall-clock guard inside the candidate loop**
returns the best-found-so-far if it trips (§6). Well under the 15 s soft limit.

### 4.4 Q-DEF — predicted-path interceptor placement

Instead of blind reactive drops, we run the same engine **role-swapped** on the enemy's
**last-observed unit mix at their last-observed spawn tiles** (from `on_action_frame`
bookkeeping) over the current board, to predict *which tiles their next wave occupies on which
frames*. We place 1–2 interceptors on the tiles that **intersect that predicted path earliest**
(a chokepoint), so 15-dmg one-shots land on scouts before they breach. `[GRAFT: adaptive Q-DEF]`
`[FIX: adversarial #1 — the wide double-lane rush is met by interceptors placed where the wave
actually is, plus the symmetric §2 double-cheek coverage; if Q-DEF confidence is low, interceptors
default to the central spine tile that covers both lanes' entry funnel.]`
Guardrail: never spend > 2 MP/turn on interceptors unless Q-DEF predicts a lethal-to-us wave.

### 4.5 Support-shield launch lane (offense multiplier — CORRECTED geometry)

To turn a marginal wave into a breaching one, we build **upgraded supports beside our own
outbound lane**. Upgraded shield = `1 + CFG.support_ybonus_up·y` (~8–10 HP/support at y=10–13),
enough to buy each scout an extra turret-frame of survival. `[GRAFT: offense/economy support-first
multiplier]`

`[FIX: winner support-geometry error]` The old design placed supports at `[5,10]/[6,10]` to shield
scouts launching from BOTTOM_LEFT `[13,0]` → TOP_RIGHT, but those scouts path toward **increasing
x** (away from x=5–6), so the shield never landed on the corridor. **Correct rule: supports must sit
on the `x ≥ 13` side of the outbound lane, along the scouts' actual up-and-right corridor.** Concrete
placement for a BOTTOM_LEFT→TOP_RIGHT launch: supports at e.g. `[13,10]`, `[14,10]` (behind the
launch gap, on the path's x≥13 side), upgraded so shields land at y≈10–13 where the wave passes.
Supports are built **only after defense is stable and only when the ±1-buffer Oracle shows the
shield flips a wave from vetoed to breaching** — never as a primary SP sink.

### 4.6 Spawn geometry & self-destruct safety

- Primary bursts spawn at the **deep corner** of our chosen attack side (longest clean diagonal to
  the target edge). Secondary/feint at the other corner.
- **Keep the central demolisher lane (x∈{13,14}) physically open**, and run `find_path_to_edge`
  before **every** deploy to detect a self-destruct path (non-edge endpoint). If found, choose the
  other corridor or remove the offending wall next turn. `[GRAFT: offense open-central-lane +
  pre-deploy path check]`

---

## 5. Adaptation & Opponent-Reading

All heavy reads happen in the deploy phase; `on_action_frame` does **O(1) bookkeeping only**
(append breach/spawn/death tiles into counters, update the enemy-MP estimate).
`[GRAFT: universal O(1) frame bookkeeping]`

**Per-turn reads:**
- **Our-breach tile** (where *our* units broke through) → enemy's weakest lane → next burst aims there.
- **Enemy-breach tile** (where *they* broke *us*) → repair/reinforce priority #1 (heat-map; thicken
  a seam only after 2 hits, per hysteresis).
- **Enemy MP** (`get_resource(MP, player_index=1)`) + decay model → predict their max next burst
  `≈ (1−CFG.mp_decay)·MP_enemy + income_enemy`. If that ≥ a lane's kill-capacity, pre-place a Q-DEF
  interceptor / add a turret there this turn (accept a skipped attack — denying their breach ≈
  landing ours). `[FIX: adversarial #1 mitigation]`
- **Enemy structure-count trend + turret density per x-band** → layout classification.

**Modes (switching is hysteretic — 2 confirming turns before flipping):**

| Mode | Trigger | Response |
|---|---|---|
| **Snowball (default)** | enemy has ≥1 soft lane | 3-turn scout bursts at min-turret lane; reinvest breach-SP into supports+turrets |
| **Siege** | dense turrets everywhere, no breaches landing, esp. a demolisher line | 200HP screens in front of set-back turrets; our own demolishers behind a scout screen crack the weakest x-band |
| **Reactive-D** | predicted enemy burst > our lane capacity | spend the turn on Q-DEF interceptors + a turret on the threatened lane; skip our attack |
| **Convert** | we are HP-ahead late | **do NOT idle on a tiebreak** (Q2 unverified). Hold with 200HP walls *while* the Oracle assembles the next escalating lethal burst; keep raising burst size every 3 turns until enemy HP → 0 `[FIX: winner flaw #1, #9]` |

`[FIX: adversarial #3 — the 200HP-wall demolisher turtle.]` A demolisher targets the **nearest
structure** (our screen wall), not the set-back turret, and outranges 3.5 — so a patient siege
tries to shell from 4.5. Our answer is **not** to win an HP-at-limit game (unverified). Instead:
(a) the 200HP screen forces ~34 demolisher-frames per wall while the 5-HP demolisher bodies sit in
our turret range and die 1/frame; (b) we **out-fund** the exchange via the snowball and, in Convert
mode, **assemble a demolisher-behind-scout-screen counter-siege** on the turtle's own weakest
x-band to force a breach and end on the kill, rather than waiting out a clock we cannot verify exists.

---

## 6. Crash-Safety & Fallback Behavior

Crash / garbage output / hang = forfeit. Three nested guards, all grafted from the ADAPTIVE
scaffolding: `[GRAFT: adaptive + universal crash-safety]`

1. **Whole `on_turn` wrapped in try/except with `finally: submit_turn()`** — ANY exception still
   emits a legal build+deploy stack and calls `submit_turn()` **exactly once** (never garbage,
   never hang, never a second submit).
2. **Oracle wrapped in its own try/except + a wall-clock guard inside the candidate loop.** On any
   exception or if the wall-clock budget trips, discard the sim and **return the best candidate
   found so far** (or the heuristic if none). The guard checks elapsed time each candidate iteration.
3. **Heuristic fallback (pure, no sim):** run the §3 defense build queue, then — *if* MP ≥ the
   3-burst floor AND enemy_health < my_health — spawn `floor(MP / CFG.cost[PI])` scouts at the
   primary corner; else save. Rebuild the T0 skeleton on any dead skeleton tile.

**Invariants:** every stat read from `config` at `on_game_start` (only coords + count-thresholds
are literals); `CFG.global_max_range` cached once; all pathing uses `collections.deque` BFS;
pending-removal tiles are SOLID-this-turn / gone-in-2 in every sim; `on_action_frame` is O(1) only.

---

## 7. Module Architecture (one engineer per module)

Standard kit layout under `aegis/`. Filename `algo_strategy.py` is mandatory. Each module below is
sized for one engineer, with its unit-test plan (all tests use a **mocked config dict** = the
competition config, so no numeric literal leaks into tests either).

| File | Class / functions | Responsibility | Unit tests (mocked config) |
|---|---|---|---|
| `algo_strategy.py` | `AlgoStrategy(gamelib.AlgoCore)`: `on_game_start`, `on_turn`, `on_action_frame` | Lifecycle glue only. Builds `CFG` at start; calls DefensePlanner then AttackPlanner; the try/except+`finally: submit_turn()` guard (§6.1); O(1) frame bookkeeping into `BoardReader`. | Feeds a canned turn-string → asserts `submit_turn` called exactly once; asserts an injected exception still submits a legal turn; asserts frame handler is O(1) (no path/range calls). |
| `config_cache.py` | `CFG` dataclass + `build_cfg(config) -> CFG` | Read EVERY stat from `config["unitInformation"]/["resources"]` into named fields; compute `global_max_range`. Single source of truth; zero literals elsewhere. | Assert each field equals the competition-config value; assert `global_max_range == max attackRange`; assert missing-key raises (fail loud, not silent default). |
| `board_reader.py` | `BoardReader`: `note_frame_event`, `enemy_mp_estimate`, `our_breach_tiles`, `enemy_breach_tiles`, `enemy_last_mix`, `layout_class`, `turret_density_by_band` | O(1)/frame counters + per-turn cheap board scans + hysteretic mode classification (needs 2 confirming turns). | Replay a synthetic event stream → assert breach/spawn/death counters; assert hysteresis needs 2 turns to flip; assert min-density band identified. |
| `pathing.py` | `find_path(board, start, target_edge)`, `_idealness`, `_pathlength_bfs`, `_better_direction` | `collections.deque` reimplementation of spec §1.4 (idealness 28·y+x, backward BFS, zigzag). Treats pending-removal tiles as solid. | Golden-path tests vs hand-computed paths on tiny boards; assert zigzag tiebreak; assert self-destruct endpoint when edge unreachable; assert pending-removal tile blocks. |
| `oracle.py` | `Oracle`: `simulate_wave(board, spawn, unit, count) -> WaveResult`, `_targeting(unit, candidates)`, `q_def_predict(board) -> path`, wall-clock guard | The §4.3 single-lane frame sim with EXACT targeting chain and correct per-turret (base vs upgraded) damage; +1-frame safety-buffer variant; role-swapped Q-DEF. | Assert base turret needs 3 frames / upgraded 1 frame to kill a scout; assert targeting chain order on a crafted multi-unit case; assert breach-on-edge-contact ends exposure early; assert shield adds correct HP; assert safety-buffer vetoes a break-even wave; assert wall-clock guard returns partial. |
| `defense.py` | `DefensePlanner`: `plan(gs, board, mode) -> build_actions` | The §3 priority queue: repair-reserve, dead-turret rebuild, 200HP anti-siege screens, 2-turret-per-lane, strict upgrade order (healthy only), funnel walls, supports. Honors 2-turn removes + ablative-wall rebuild. | Assert queue order under fixed SP; assert repair-reserve never fully spent; assert screen wall placed in front of set-back turret when demolisher-line flag set; assert damaged turret NOT upgraded (Q5); assert no proactive healthy-remove. |
| `attack.py` | `AttackPlanner`: `plan(gs, board, oracle, board_reader) -> deploy_actions` | Candidate generation (≤4 + null), Oracle scoring, safety-buffer launch rule, 3-turn cadence gate, support-lane sizing, screened-demolisher siege, interceptor SD-bomb + Q-DEF interceptor placement, pre-deploy self-destruct path check. | Assert null chosen when no candidate breaches with buffer; assert ≥3-burst floor enforced (no 2-scout probe); assert cadence banks 3 turns; assert Q-DEF interceptor placed on predicted chokepoint; assert self-destruct path triggers corridor switch. |
| `fallback.py` | `heuristic_turn(gs, cfg, board) -> (build, deploy)` | The §6.3 pure heuristic: defense queue + scout line iff `MP≥floor` and `enemy_health<my_health`; rebuild T0 skeleton. No sim, no exceptions escape. | Assert legal non-empty output on an empty/garbage-ish board; assert scout-line condition; assert never raises. |

**Build order for the team:** `config_cache` → `pathing` → `oracle` → (`board_reader`, `defense`,
`fallback` in parallel) → `attack` → `algo_strategy` glue.

---

## 8. Sparring Partners (3 simple, self-contained opponent algos for evaluation)

Each is a standalone `algo_strategy.py` (stdlib-only, config-driven stats) for the eval harness.
Deliberately simple so they isolate a single archetype.

1. **`spar_scout_rush.py` — Scout-Rush Spammer.** No adaptation. Build a minimal front (a few
   walls). Bank MP; every time MP ≥ 5 (`CFG.cost[PI]` scaled), dump the entire MP bank as scouts at
   one fixed corner. Tests our double-cheek + upgraded-shoulder + Q-DEF-interceptor rush defense
   (winner's admitted worst case). *Win target: we ≥95%.*

2. **`spar_turtle_demoline.py` — Turtle + Demolisher-Line Sieger.** Build a dense upgraded-turret
   wall front behind 200HP walls; never rush. Every ~4 turns fire a line of demolishers down one
   lane from range. Tests our 200HP-screen anti-siege + convert-mode counter-siege (fixes
   adversarial #3). *Win target: we ≥ even, edge via econ.*

3. **`spar_starter_balanced.py` — Starter-Kit-Like Balanced.** Reproduce the stock starter template:
   spread turrets/walls, occasionally send a small mixed scout/demolisher wave at the least-defended
   side. Tests our lane-reader + never-mis-trade discipline. *Win target: we ≥95% vs stock.*

All three read stats from `config`; only coordinates/counts are literal. They exist purely to
exercise our defense and to sanity-check the Oracle's veto (a partner that only ever loses attacks
should never move our HP).

---

## 9. Tunable Parameters (for later sweeps)

All are **behavioral knobs** (coordinates/counts/weights), never stats — stats come from `CFG`.

| Name | Default | Rationale |
|---|---|---|
| `BURST_FLOOR` | 3 | Min units to exceed a 2-turret lane's kill-capacity; below this every wave is eaten. |
| `BANK_TURNS` | 3 | Decay-optimal bank (~77% retention verified; 5 turns → ~61%). |
| `SAFETY_BUFFER_FRAMES` | 1 | Extra turret-fire frames modeled before launch; hedges Q1 + hidden DPS. Raise → more conservative. |
| `HYSTERESIS_TURNS` | 2 | Confirming turns before a mode/funnel flip; guards against our 2-turn remove cost. |
| `SEAM_THICKEN_HITS` | 2 | Enemy breaches on a tile before we reinforce it (avoid noise reactions). |
| `MAX_CANDIDATES` | 4 | Attack-sim candidate cap; bounds per-turn compute independent of board. |
| `INTERCEPTOR_MP_CAP` | 2 | Max MP/turn on interceptors unless a lethal-to-us wave is predicted. |
| `REPAIR_RESERVE` | cost(DF)+upg(DF) | SP kept to rebuild the most-valuable upgraded turret in one turn (from CFG). |
| `SUPPORT_MIN_PHASE` | 5 | Earliest turn to consider supports (defense-first). |
| `W_BREACH` | 2.0 | Oracle score weight on breaches (double-counts SP + HP-toward-kill). |
| `W_HP` | 1.0 | Weight on enemy HP dealt. |
| `W_SP` | 0.5 | Weight on our SP gained. |
| `W_MP` | 0.7 | Penalty per MP spent (opportunity cost under decay). |
| `WALLCLOCK_MS` | 8000 | Oracle abort budget; below the 15 s soft limit with wide margin. |
| `CONVERT_HP_MARGIN` | any lead | HP lead at which Convert mode assembles escalating lethal bursts (never idle on Q2 tiebreak). |
| `ATTACK_SIDE_DEFAULT` | left | Default attack axis before opponent read; mirror-flipped by layout_class. |

---

*Every stat referenced (damage/HP/cost/range/shield/decay/refund/remove-turns) comes from a
`CFG.*` config key. The only literals in code are grid coordinates and the integer count-thresholds
in §9. Q1 (frame order) is hedged by the safety buffer; Q2 (turn limit/tiebreak) is never relied on
— the win condition is a verified HP-to-0 kill.*
