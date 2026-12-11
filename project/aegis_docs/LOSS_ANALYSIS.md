# AEGIS vs balanced — Loss Analysis

_Last updated: 2026-07-15. Round 1 diagnosis._

## Verdict

With current code aegis **loses to balanced deterministically**: aegis dies at **-2 HP on
turn 36** while balanced holds **19 HP** (identical result whether aegis is p1 or p2 — the
engine is deterministic under this config). Fresh replays regenerated on the vast box:
`/root/w1` (balanced=p1, aegis=p2), `/root/w2` (aegis=p1, balanced=p2). The stale
`results.jsonl` on the box mixing 5W/5L reflects OLD code and is not trustworthy.

## Evidence (turn-by-turn, balanced=p1 / aegis=p2 replay)

DBG instrumentation captured from a live match (`/root/aegis_dbg.log`):

```
T0-3  mode=snowball   (banking, building skeleton)
T4    mode=siege      LAUNCH 3 scouts @[13,0]   -> 3 breaches (good)
T5-6  mode=siege      (bank)
T7    mode=siege      LAUNCH 4 scouts @[14,0]   -> 3 breaches (good)
T10   mode=siege      LAUNCH 3 scouts @[14,0]   -> 1 breach  (marginal)
T12   mode=reactive_d intcp_spent=4.0   <-- FLIPS TO reactive_d
T13-36 mode=reactive_d intcp_spent=2..8 EVERY TURN, NO scout launch ever again
```

Mobile-unit tally over the whole game:
- **aegis spawned 139 interceptors (SI) and only 10 scouts (PI)** — 21 aegis breaches total.
- balanced spawned 15 demolishers + 85 scouts — **42 breaches into aegis**.

HP curve: aegis 40 → 5 by T34 → dead T36. balanced 40 → 37 → 19 (barely scratched).
SP curve: **balanced snowballs SP to 139** by end; aegis stalls ~50-80. Balanced
out-economies aegis by a mile because it keeps breaching and aegis stops attacking.

## The four questions, answered

### (a) Is aegis attacking, or is the Oracle vetoing everything?
The Oracle is **fine early** — it correctly certifies and launches scout waves at T4/T7/T10
(3+3+1 breaches). The problem is **not** an over-strict Oracle veto. The problem is that at
**T12 aegis flips to `reactive_d` mode and never leaves it**, and `reactive_d` makes
`AttackPlanner.plan` `return` early (line 49-50) **before** it ever runs the Oracle again.
So aegis stops attacking entirely from T11 onward. **This is the primary loss cause.**

### (b) Where do balanced's waves break through, and why don't the turrets/Q-DEF stop them?
Balanced breaches at aegis's **shoulder seams** — tiles `(5,y)` and `(22,y)` (the mirror of
aegis's `[3,12]`/`[24,12]` shoulders / `[5,11]`/`[22,11]` second-ring). Balanced alternates
its deep-center spawn (`[13,0]`→TOP_RIGHT and `[14,0]`→TOP_LEFT), so its EI+PI waves sweep
diagonally to whichever shoulder aegis leaves thinnest. They aren't stopped because:
1. **Interceptors are the wrong tool and there are far too many of them.** gamelib presents the
   board to every algo as player 1 (bottom), so `_nearest_friendly_edge`'s BOTTOM edges are
   actually correct — interceptors spawn at aegis's own corners and march toward the enemy. But
   speed-0.25 interceptors that do **0 structure damage** are a terrible answer to a mixed EI+PI
   wave hitting a seam: they neither reliably intercept the fast scouts nor pressure balanced.
   Because reactive_d **uncapped** the spend, aegis fielded 139 of them (whole MP bank/turn), so
   the seam got a trickle of crawlers instead of turret DPS + a real counter-snowball.
2. Because aegis is stuck in reactive_d it never rebuilds/upgrades enough turret DPS on the
   breached seam to eat a 6-unit mixed wave, and never re-ignites its own scout snowball.

### (c) Is aegis wasting SP / missing upgrades?
Not primarily SP — it's wasting **MP catastrophically**. In reactive_d the interceptor spend is
**uncapped** (`lethal = mode=="reactive_d" and capacity>0 and next_burst>=capacity` → True), so
aegis dumps its **entire MP bank into interceptors every single turn** (4,5,6,7,8 SI/turn = the
139 total). That MP should have been scout snowball. Interceptors do **0 damage to structures**
and crawl, so they neither defend aegis's seam nor pressure balanced. Pure MP incineration.

### (d) Does aegis's defense geometry match DESIGN §2/§3?
Yes, the skeleton builds correctly (confirmed from replay board dumps T0-8): shoulders `[3,12]`
`[24,12]`, spine `[13,11]`/`[14,11]`, central cap, skirts, second-ring `[5,11]`/`[22,11]`. The
geometry is on-plan. The loss is **behavioral (mode lock + interceptor misfire)**, not geometric.

## Root causes (ranked)

1. **[PRIMARY] `reactive_d` mode is a one-way trap.** `BoardReader.update_mode`:
   `overwhelmed = enemy_mobiles>=3 and capacity>0 and enemy_next_burst>=capacity`. `capacity`
   = *total* turret dmg / scout_hp ≈ 1.6-3.5 with a normal turret count; balanced's next burst
   (0.75·MP + income) is ≥ that from ~T12 on, so `overwhelmed` is True every turn forever. The
   hysteresis that would flip back to snowball never fires because the trigger never clears.
   In reactive_d, `AttackPlanner` returns before attacking → **aegis stops snowballing for good.**

2. **[PRIMARY] Interceptor spend uncapped in reactive_d.** `lethal = mode=="reactive_d" and
   capacity>0 and next_burst>=capacity` was True every reactive_d turn, which uncapped the
   interceptor loop so the whole MP bank was burned on speed-0.25, 0-structure-damage SI units
   (139 total). That MP should have been the scout snowball. (Note: the BOTTOM-edge placement is
   actually correct — gamelib presents every algo as bottom-half p1 — so the fix is the CAP, not
   the edge.)

3. **[SECONDARY] `siege` false-positive from T4.** `demolisher_line_detected` returns True when
   `front > 10` (structures at y∈{14,15}); balanced builds ~19 front walls, so aegis thinks it's
   besieged from T4. Less harmful (siege still allows attacks), but it wrongly diverts SP to 200HP
   screen walls and biases mode churn. The EI-count branch (`>=BURST_FLOOR`) is the intended siege
   signal; the raw front-wall-count branch mis-fires against any wall-heavy opponent.

## Fix plan (Round 1)

- **F1 (mode):** Make `reactive_d` a *bounded* response, not a permanent state. Require it only
  when a genuinely lethal wave is imminent AND cap consecutive reactive_d turns so aegis always
  returns to snowball to keep the SP/MP loop alive. Simplest robust fix: base `overwhelmed` on a
  real per-lane capacity vs the *observed* enemy wave, add a hard cap on consecutive reactive_d
  turns, and — critically — **do not fully skip the attack in reactive_d**: still allow a scout
  snowball when MP is high and the Oracle certifies breaches.
- **F2 (interceptors):** Cap interceptor MP hard (never uncap to "dump whole bank"), and fix
  `_nearest_friendly_edge` to use aegis's OWN edges (side-aware, works for p1 and p2) so they act
  as defenders, not crawling attackers. Interceptors should be a small reactive screen, never the
  primary MP sink.
- **F3 (siege):** Drop / tighten the front-wall-count branch of `demolisher_line_detected` so a
  wall-heavy-but-passive opponent doesn't read as a demolisher siege; key siege off observed
  demolisher volume.

Acceptance for round 1: aegis beats balanced (both sides), still 10/10 vs python-algo & turtle,
≥9/10 vs scout_rush, mirror completes. Re-diagnose from fresh replays if it fails.

---
## Round 2 (after fixes) — RESOLVED, 1 iteration

Applied F1/F2/F3 + eval-infra fixes (see source changes below). Re-ran the full 42-match
batch (`--jobs 12`). Result: **aegis 10/10 vs balanced (both sides), 10/10 vs python-algo,
scout_rush, and turtle_demo; mirror completes; 0 crashes across all 42 matches.** AvgMargin
+30.6 HP, AvgTurns 34.

Verification of the fix mechanism (fresh replay): aegis now spawns **65 scouts / 48 breaches**
(was 10 scouts / 21 breaches) and takes only **13 enemy breaches** (was 42). balanced dies at
-8 HP on T35 while aegis holds 27 HP — a clean reversal of the -2 vs 19 loss. Interceptors are
a bounded ~1.5/turn screen (was 139 dumped over the game).

### Source changes
- `aegis/board_reader.py` — `update_mode`: reactive_d now (a) requires the enemy burst to
  exceed lane capacity by >1.5x (real margin, not a tie), and (b) self-terminates after
  `MAX_REACTIVE_TURNS` consecutive turns via a `_reactive_streak` counter → aegis always
  returns to snowball. `demolisher_line_detected`: dropped the `front>10` structure-count
  branch that false-tripped siege on any wall-heavy passive opponent; siege now keys off
  observed demolisher volume only.
- `aegis/attack.py` — `_place_interceptors`: removed the `lethal` uncap; interceptor spend is
  now hard-capped at `INTERCEPTOR_MP_CAP` unconditionally. `_nearest_friendly_edge`: added a
  `can_spawn` gate (edges were already correct — gamelib presents every algo as bottom p1).
- `aegis/params.py` — added `MAX_REACTIVE_TURNS=2`; clarified `INTERCEPTOR_MP_CAP` is a hard cap.
- `aegis_tools/run_match.py` — spawn algos with `PYTHONDONTWRITEBYTECODE=1` (+ per-workdir
  `PYTHONPYCACHEPREFIX`) so concurrent matches sharing an algo dir can't corrupt `__pycache__`.
- `aegis_tools/run_batch.py` — bounded retry (`_INFRA_RETRIES=2`) on engine-launch/no-replay
  transients (unique per-attempt workdir); real in-game crashes (which produce a replay) are
  not retried. 3 matches used one retry each and recovered → 0 crashes.
- `aegis_spar/scout_rush/algo_strategy.py` — build GameState before the try so a parse failure
  can't leave `gs` unbound and turn `finally: gs.submit_turn()` into a NameError forfeit.

---
## Round 3 (LIVE config) — shield_rush / meta_rush / meta_fortress — RESOLVED, 1 iteration

Diagnosed from the four preserved replays (`/root/keep_1..4`). Two independent root causes,
both structural, both fixed surgically. After the fix, spot-checks (14 matches on the vast box):
**shield_rush 2/2 (both sides), meta_rush 4/4, meta_fortress 4/4 (was all draws), balanced /
scout_rush / turtle_demo / maze_demo all still win — 0 regressions, 0 crashes, 0 orphans.**

### RC1 — the left/right CORNER seam (cost shield_rush 0/6 + the meta_rush T1 hit)
Traced the actual scout path through aegis's board (pathing reconstruction from the replay):
shield_rush's shielded scouts spawn at the mirror of `[14,0]`, target aegis's **BOTTOM_LEFT
edge**, and descend the **x=5 corridor** `[5,13]→[5,12]→[5,11]→[5,10]→[4,10]→[4,9]`, breaching
`(4,9)`/`(3,10)` — aegis's back-left corner. The design's "everything funnels into the central
throat" claim is FALSE: a scout targeting the BOTTOM_LEFT edge has low idealness hugging the LEFT
wall, so it bypasses the throat entirely. The only turret covering that descent was the lone
`[3,12]` flank turret (base, dmg 5); it was focus-fired to h29 by T3 and dead by T9 against an
11-scout shielded wave. meta_rush took the same seam for a 2-HP breach on T1 that it never
conceded back (28-vs-30 → loss at T100).

### RC2 — aegis's OWN fortress sealed its OWN attack corridor (cost meta_rush + all meta_fortress)
Traced aegis's outbound attack path: from `[13,0]`/`[14,0]` the scouts self-destruct on aegis's
own flank turret + corner-plug walls EVERY turn (`[13,0]`→dead-ends `[24,13]`, `[14,0]`→`[3,13]`).
Against a solid-front opponent (meta_rush's 26-turret y=14 wall) **ZERO of the 28 bottom-edge
spawn tiles reach the enemy edge — the box is fully sealed.** With ONLY the enemy wall blocking
(aegis's own fortress removed), `[13,0]` reaches the edge fine — so it is entirely aegis's own
geometry that traps it. aegis banked SP to 146 and launched NOTHING for 100 turns (2 interceptors
/turn was its only spend), losing the 28-vs-30 tiebreak. The old `_maybe_open_corridor` RM'd the
mouth walls `[12,12]/[14,12]`, which do NOT open an edge path (verified: no single removal, and
only the corner-plug PAIR `[0,13]+[1,13]` / `[26,13]+[27,13]` opens a true edge corridor).

### Secondary — interceptor MISFIRE (amplified both losses)
aegis fired its interceptor screen ONE TURN LATE — reacting to a wave it observed only after it
had already breached, so the screen met nothing and the field was empty when the NEXT wave
arrived. Against the periodic (every-3-turn) shield_rush cannon this burned MP for zero value; in
the meta_rush grind it fired 2 SI/turn for ~98 turns off a stale mix read.

### Fixes
- `defense.py` — added proactive **SHOULDER_TURRETS `[4,11]`/`[23,11]`** (built in the opening on
  BOTH sides) + extended FUNNEL_WALLS to `[5,13],[6,13]` (mirror `[21,13],[22,13]`) to cover/close
  the corner-descent lane so the seam has ≥2 live turrets; reactive step-4 turret moved DEEPER to
  `[5,10]`/`[22,10]` on the threatened side for depth. Opening now 34 SP (was 26), 6-SP reserve.
- `attack.py` — **`_maybe_open_corridor` now RMs the corner-plug PAIR** (`CORRIDOR_WALLS_LEFT/RIGHT`)
  that actually opens an edge corridor, and sets `board_reader.hold_open_tiles` so the DefensePlanner
  (which runs first) doesn't immediately rebuild the plug and re-seal the box before the launch;
  the hold is released once we launch (defense rebuilds next turn). Wall-cycle now completes.
- `attack.py` `_place_interceptors` — **cadence-PREDICTED screen**: place interceptors on the turn a
  big wave is predicted (from the enemy's observed launch period) at the PROVEN breach seam (heat),
  scaled to the wave size (~1 SI / 3 scouts) but hard-capped at `INTERCEPTOR_MP_CAP_MAX=5`; otherwise
  only a minimal `within=0`-fresh reactive screen. No more one-turn-late misfire.
- `board_reader.py` — track `_last_mix_turn` + `enemy_mix_is_fresh(within)`, wave-launch turns
  `_wave_turns` + `predict_wave_this_turn()`, and the `hold_open_tiles` corridor-coordination set.
- `params.py` — added `INTERCEPTOR_MP_CAP_MAX=5` (hard ceiling on a predicted-wave screen).
- `aegis_tests/test_defense.py` — `test_healthy_turret_can_be_upgraded` now pre-builds the (larger)
  turret skeleton so it isolates the upgrade LOGIC from the grown opening cost. 74/74 pass.

Note: the shield_rush win is thin (1 HP vs 0 HP, T12) — a genuine race won by the T8/T11 predicted
interceptor screens (T8 wave cut from 8→4 breaches) plus aegis's own scout snowball (9 breaches on
T7/T12). Worth revisiting with an aegis shield economy of its own if the margin proves fragile on
the full ladder.

---
## Round 4 (LIVE config) — aegis-MIRROR 100-turn stall — RESOLVED, 1 iteration

Diagnosed from a freshly regenerated mirror replay (`/root/keep_mirror`, aegis vs aegis, both
sides at 3 HP at T100). The two ladder "losses" are the p1 side of this mirror; the engine
awards exact-HP ties to p2 (a compute-time coin flip, DESIGN2 §4). A true self-play mirror is
**unwinnable by any deterministic symmetric change** (both identical sides improve equally, so it
always ends tied). But the mirror is a *diagnostic proxy*: the stall it exposes was ALSO costing
aegis real ranked matchups (meta_rush was a T100 28-vs-30 tiebreak). Fixing the stall converts
those would-be tiebreaks into decisive wins.

### The stall mechanism (turn-by-turn, from the replay)
- **T3-T15**: early breaches land while defenses are still forming; both sides bleed 30→16 HP.
- **T16-T85: DEAD ZONE, ~70 turns, ZERO breaches** — every scout wave (10-24 scouts) is fully
  absorbed by the now-complete mirror fortress. Both sides sit at 16 HP.
- **T87-99**: waves finally grow big enough (24-26 scouts) to punch 1-4 breaches → both to 3 HP.
- Totals per side: **531 scouts / 27 breaches (0.051 breach/scout), 223 interceptors, SP ballooned
  to 365** (nothing to spend it on). ~30% of ALL MP burned on interceptors that met nothing.

### RC1 — the anti-turtle mandate was DEFEATED by the Oracle's breach over-prediction
DBG trace (`AEGIS_DBG=1`, direct-engine run) proved the Oracle predicted **7-16 breaches** for
waves that landed **ZERO** in the real engine (T30 predicted 7, T42 predicted 10, T78 predicted
16 — actual breaches T16-85 = 0). Because the Oracle "certified" every wave as breaching, aegis
launched every cadence confident of success, and `note_launch` reset `dry_windows` to 0 on EVERY
launch — so the anti-turtle escalation ("never idle toward the tiebreak") **never fired** (`dry`
hit K=3 only once in 100 turns; demolisher escalation, which needs dry≥K+2=5, never fired at all).
aegis fed 531 scouts into a wall that ate them, believing it was winning. The single-lane Oracle
sim under-models the full fortress (interceptor screens, complete turret set) and is systematically
optimistic against a strong symmetric defense.

### RC2 — interceptor MP leak (223 SI/game, ~30% of MP, zero value)
The reactive screen fired on BOTH the predicted-wave turn (3-5 SI) AND the following "fresh mix"
turn (2 SI), every cadence, against a mirror whose waves the fortress killed regardless. The
round-3 fix only addressed the *predicted-wave* path; the fallback `enemy_mix_is_fresh(within=0)`
path still fired 2 SI/turn against a wave that had already resolved the previous turn.

### Fixes (surgical, ground-truth-driven; NOT symmetric no-ops)
- `board_reader.py` — **observed-breach anti-stall**: `note_launch(game_state)` now snapshots the
  enemy HP and defers judgment; `_score_last_wave` (called from `start_turn`) compares enemy HP at
  the next deploy phase and only resets `dry_windows` if the enemy ACTUALLY lost HP. A launch that
  dealt zero damage counts as a de-facto dry window → the existing escalation ladder (bigger waves
  → forced demolishers at dry≥K+2) fires. This is engine ground truth, immune to Oracle optimism.
- `attack.py` `_place_interceptors` — **threat gate**: fire the screen ONLY when the enemy breached
  us **recently** (`enemy_breached_recently(within=8)`) OR its predicted burst genuinely overwhelms
  our lane (`enemy_next_burst > cap*1.5`, reusing the capacity `update_mode` already computed — no
  2nd board scan). Absent a live threat the fortress holds anyway, so that MP goes to our snowball.
- `board_reader.py` — added `_last_enemy_breach_turn` (set in `note_frame_event`),
  `enemy_breached_recently(within)`, and `_cached_lane_capacity` (set in `update_mode`).

### Result (spot-checks on the vast box, LIVE config)
- **Mirror: T100 3-3 stall → T55 mutual full kill (30 pts each side, both at 0 HP).** Scouts
  531→209, breach efficiency 0.051→0.144, interceptors 223→~120. Winner alternates run-to-run
  (2/1/2) — confirmed pure compute-time coin flip (63ms jitter), exactly as DESIGN2 §4 documents.
  Compute is far leaner (T55 not T100). The mirror CANNOT be won deterministically; it is now a
  fast, lean, decisive mutual kill instead of a 100-turn passive grind.
- **meta_rush: T100 28-vs-30 tiebreak → clean T41 +37 HP win (3/3 deterministic).** This is the
  real ladder payoff — the same stall the mirror exposed was the meta_rush loss cause.
- **No regressions (10/10 spot-checks, both sides where relevant):** balanced +34 (both sides),
  scout_rush +31, shield_rush +1 (3/3, unchanged), meta_fortress +37, turtle_demo +12 (T100, safe),
  maze_demo +33. Unit suite 74/74. 0 crashes, 0 orphans.

Note: turtle_demo still runs to T100 (aegis breaches it to 17 HP early, then turtle's solid wall
seals aegis's launch corridor so its scouts self-destruct — a pre-existing sealed-corridor case,
not a regression). The +12 margin is decisive, not tiebreak-fragile. A residual minor interceptor
trickle (2 SI/4 turns via the `overwhelms` branch, turtle banks MP) is harmless there since aegis's
attack is corridor-blocked anyway; worth a future look if turtle-class opponents appear on the ladder.

---
## Round 4 (LIVE config) — turret_spam sealed-turtle stalemate — RESOLVED, 1 iteration

Fixer round 1/2. Failing pairs: 34/35 (turret_spam vs aegis, T100 30-30, winner=1 by engine
tiebreak) + PASSIVE flags 30-37 (aegis_hp_dmg=0). Reproduced locally 1:1 (single bounded game,
turret_spam p1 vs aegis p2 -> winner=1, T100, hp=(30,30)), diagnosed from the replay + a DBG
trace of every attack decision, fixed surgically, and re-verified deterministically.

### The opponent
`turret_spam` builds a SOLID DOUBLE-ROW of turrets on its front (our-perspective y=14/y=15),
**~54 turrets, ZERO walls**, self-healing every turn (its TURRET_PLAN re-places any dead tile),
and banks MP for periodic scout waves. It is a pure turret fortress with no wall to self-destruct.

### Root cause (single, precise; ground truth from the replay)
- From ~T4 on, turret_spam's solid y=14 turret line **seals BOTH of aegis's launch corridors**
  (`_self_destruct_corridor` True for [13,0] AND [14,0] — no edge path exists). `_candidates`
  yields only NULL, so aegis hits the forced-attack `best_nonnull is None` branch and fires a
  `certified_sd_wave` **EVERY turn**.
- But against a pure-TURRET wall the SD wave is doomed: aegis's scouts **die to turret fire
  before they ever reach self-destruct range** (replay: 0 selfDestruct events; scouts die at the
  enemy's back corner x∈{3..5} to a wall that covers every tile with 5-9 range-4.5 turrets). The
  chip damage they do land (28-78/turn) is **instantly healed** by turret_spam's self-heal.
- Result: aegis dealt **0 enemy HP all game** (enemyHP flat at 30) while **spawning 940 scouts =
  940 MP incinerated**, and — the actual loss cause — **burned 1518-1848ms of compute** (the
  Oracle 4-candidate sweep + SD wave every turn) vs turret_spam's ~700ms. The equal-HP tiebreak
  is **lower total compute time** (DESIGN2 §G), so aegis LOST a game it drew on HP. `dry_windows`
  climbed unbounded (16 by T18) because every launch scored zero HP.

This is the SAME sealed-turtle class flagged for turtle_demo in Round 3.5 ("worth a future look
if turtle-class opponents appear on the ladder") — turret_spam is the harder pure-turret variant.

### Fix (surgical — one gate + two params + a unit test)
- `attack.py` `plan()` — added a **sealed-turtle stalemate gate (step 2.5)**: once
  `dry_windows >= STALEMATE_DRY` AND both launch corridors self-destruct (a PROVEN unbreakable
  seal), aegis goes **DORMANT** — it spends no MP and runs no Oracle sweep — and only **RE-PROBES
  the seal every STALEMATE_PROBE_PERIOD turns** (one certified-SD attempt, which instantly resumes
  full attack if the enemy ever opens a gap). Two behaviors it buys: (1) compute-lean — aegis wins
  the tiebreak instead of losing it; (2) MP-banking — not dribbling MP every turn lets the periodic
  probe fire a wave large enough to actually overwhelm a wall section.
- `attack.py` — `AttackPlanner.__init__` gained `_last_probe_turn` (probe cadence).
- `params.py` — added `STALEMATE_DRY=8`, `STALEMATE_PROBE_PERIOD=12` (coordinate/turn thresholds
  only — no unit stats).
- `aegis_tests/test_attack_corridor.py` — added `TestSealedStalemateDormancy` (4 tests, using the
  existing `fully_sealed_t14_54turrets.json` fixture): dormant turn spawns nothing; probe turn
  fires; below-threshold still attacks; sealed+deep-dry precondition.

### Result (local single-game verification, LIVE config)
- **turret_spam: T100 30-30 tiebreak LOSS -> T82 KILL, turret_spam dead at -21 HP, aegis at 30
  HP (+51 margin).** Deterministic across 4 runs, BOTH orientations (identical T82/-21). The
  dormancy's MP-banking let the T58 re-probe breach for 20 HP (30->10), then convert-mode
  finished the kill. aegis compute 1518ms -> 874ms (−42%); even absent the breach the compute
  cut alone flips the tiebreak.
- **No regressions (single-game spot-checks, both orientations where run):** balanced +32,
  scout_rush +31, meta_rush +31 (T42), meta_fortress +38, shield_rush +1 (T12, unchanged),
  maze_demo +33, mirror T100 16-16 (unchanged vs a no-fix baseline — the mirror is unwinnable
  deterministically). **turtle_demo IMPROVED: T100 +12 grind -> T20 +31 KILL** (the same
  MP-banking effect cracks it faster). Unit suite **93 passed / 0 failed / 1 skipped** (was 89).
- 0 crashes, 0 orphans across all local games.

Note: full 38-match ladder verification still pending on the vast box (Mac runs single bounded
games only). The mirror remains T100 16-16 (passive-flagged, NOT a loss) — it cannot be won by any
symmetric change and is a diagnostic proxy only, per Round 3.5.

---
## Round 5 (LIVE config) — aegis-MIRROR 100-turn 16-16 stall REGRESSED — RESOLVED, 1 iteration

Fixer round 2/2. Flags: idx=36 aegis(p1)-vs-aegis(p2) T100 both-16-HP tiebreak LOSS (+ passive
turns>=95 on idx=36/37); idx=24/25 meta_fortress passive dmg=4<5 (both AEGIS_WINs). Reproduced
the mirror LOCALLY 1:1 as a single bounded game (`aegis vs aegis`, hard-timeout + process-group
kill): **T100, both 16 HP, winner=p2** — exactly the flagged case. This is the SAME dead-zone
stall Round 4 claimed fixed to a "T55 mutual kill": the current tree had REGRESSED to the T100
16-16 grind (Round 4's fix did not survive into the live tree — the every-turn override defeated
the MP-banking Round 4 relied on).

### Root cause (single, precise; ground truth from a fresh instrumented mirror replay)
Traced turn-by-turn (`AEGIS_DBG` on both algos) + a per-turn wave/breach tally from the replay:
- The observed-breach anti-stall works: `dry_windows` escalates correctly (8→28→58→77). So the
  anti-turtle `forced` override (dry>=K=3) is TRUE from ~T20 to T100.
- Both launch corridors are OPEN all game (`sd_L=sd_R=False`) — this is NOT the sealed-turtle
  case, so the Round-4 dormancy path never engages (it requires BOTH corridors sealed).
- **The `forced` override skips the BANK_TURNS cadence (line 98 `not forced`), so aegis fires a
  wave EVERY turn.** Firing every turn means MP never accumulates: every wave is only **7-9 units**
  (avg 7.9). A 7-9 scout wave CANNOT breach a complete mirror fortress (needs ~20-26).
- Ground-truth proof: **637 scouts / 14 breaches per side, and ALL 14 breaches landed in the
  EARLY BANKED phase** (T3 wave=10→4 breaches, T15 wave=13→9 breaches, taking HP 26→16). Once the
  every-turn override kicked in at ~T20, aegis dribbled 7-9-unit waves and **breached ZERO times
  for the next 80 turns** — HP frozen 16-16 T20→T100. The demolisher escalation also only dribbled
  (1 demo + 3 scouts, T25-39) then reverted to scout-only.
- **The override is a self-sustaining stall**: dribbles never breach → stays dry → stays forced →
  keeps dribbling. The anti-turtle mandate, meant to stop IDLING, here causes sub-critical DRIBBLING
  — strictly worse than banking to a decisive wave.

### Fix (surgical — one cadence gate + one param + a fixture + 4 unit tests)
- `attack.py` `plan()` — **deep-dry OPEN-corridor bank gate**: once `dry >= STALEMATE_DRY` AND the
  corridors are OPEN (the sealed case is still handled first by the existing dormancy/probe branch),
  aegis stops overriding the bank every turn and instead BANKS `STALEMATE_BANK_TURNS` turns between
  launches, then fires ONE decisive (now large) wave. This is the SAME MP-banking discipline the
  sealed-turtle dormancy uses, applied to the open-corridor stall. Strictly EV-superior to dribbling
  and compute-lean (one Oracle sweep per bank window, not per turn). The sealed-turtle dormancy path
  and the normal (non-forced) BANK_TURNS cadence are unchanged.
- `params.py` — added `STALEMATE_BANK_TURNS=5` (turn-threshold only, no unit stat).
- `aegis_tests/fixtures/open_deep_dry_t30_mirror.json` — real mirror T28 deploy frame (OPEN
  corridors, deep-dry) extracted from the stall replay.
- `aegis_tests/test_attack_corridor.py` — `TestDeepDryOpenCorridorBanking` (4 tests): open+deep-dry
  precondition; banks (spawns nothing) inside the window; fires after the window; below STALEMATE_DRY
  still uses the every-turn forced path.

### Result (local single-game verification, LIVE config, both orientations)
- **Mirror: T100 16-16 passive stall → T34 MUTUAL FULL KILL (both 0 HP), stable across 4 runs.**
  Scouts 637→105, interceptors 267→65, breach efficiency 0.022→decisive. The bank built a 21-scout
  wave at T34 that cracked the fortress. Compute 12.3s→7.7s. The mirror is UNWINNABLE deterministically
  (byte-identical symmetric sides always tie; the engine coin-flips the winner) — but it is now a fast
  decisive kill instead of a passive grind, and NO LONGER passive-flagged (T34 < 95). The real payoff
  is the SAME banking discipline converts strong-open-defense ladder near-tiebreaks into decisive wins.
- **idx=24/25 meta_fortress**: current tree KILLS meta_fortress at **T21 +38** (both orientations) —
  a decisive kill, not the passive dmg=4 the OLD run flagged. No aegis SP/MP-hoarding; no fix needed
  (the flags were an artifact of meta_fortress self-destructing early in a short win).
- **No regressions (single bounded games, both orientations where relevant):** balanced +32, meta_rush
  +37 (T42), meta_fortress +38 (T21), turret_spam +66 (T94, sealed dormancy UNCHANGED), turtle_demo +31
  (T20), scout_rush +31, shield_rush +1 (T12, unchanged), maze_demo +33, python-algo +36.
- Unit suite **97 passed / 0 failed / 1 skipped** (was 94; +3 net from 4 new tests). Heavy replay
  regression (AEGIS_HEAVY=1, 11 recorded games replayed through the bot): **1 passed, 0 crashes.**
- 0 crashes, 0 orphans across every local game (process-group killed after each).

Note: full 38-match ladder verification still pending on the vast box (Mac runs single bounded games
only). Residual interceptor trickle (65/game via the `overwhelms` branch when both sides bank MP high)
is bounded and harmless now that the game ends decisively at T34; left untouched (surgical — not the
loss cause, and it is the same defensive screen Rounds 3-4 tuned for shield_rush/meta_rush).
