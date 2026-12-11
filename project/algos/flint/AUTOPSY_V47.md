# FLINT v4.7 Autopsy — 12 ranked games (~1620 opposition)

> **Version note:** The autopsy data below is **v4.7** behavior. The file on disk
> (`algo_strategy.py`) is already **v4.8** ("surgical patch on proven v4.7 shelf",
> header claims ranked 9-3). Several v4.7 loss modes were *targeted* by v4.8 edits;
> this document flags which patches address which loss and whether the fix is complete
> vs. cosmetic. All turn/tile citations are from the v4.7 replays.

---

## 1. RECORD

**v4.7 ranked: 9 W – 3 L** (12 games).

| # | Replay (…19-24-XX) | Result | Margin (flint/opp HP) | End turn | Opp archetype | Close |
|---|---|---|---|---|---|---|
| R18 | 18 | **W** | 21 / 10 | 79 | y15-16 turret-wall pure-scout-spam | ✅ close |
| R20 | 20 | **L** | 6 / 30 | 35 | full-front y14 turret-wall demo-grind | — |
| R22 | 22 | **L** | 8 / 30 | 16 | full-front y14 turret-wall scout-flood-blitz | — |
| R24 | 24 | W | 30 / 5 | 35 | full-front y14 turret-wall demo-spam | |
| R25 | 25 | W | 30 / 2 | 41 | full-front y14 turret-wall (no plugs) | |
| R27 | 27 | **W** | 13 / 5 | 33 | mixed wall-turret double-row + left scout-rush | ✅ close |
| R29 | 29 | W | 30 / 5 | 51 | diagonal funnel-wall scout-rush | |
| R31 | 31 | **L** | 21 / 25 | 100 | symmetric dual-funnel demo+IC, T1 pre-build rush | — |
| R33 | 33 | W | 30 / -2 | 29 | double-funnel + scout-demos bilateral | |
| R34 | 34 | W | 30 / 0 | 9 | diagonal funnel + support + IC-spam | |
| R36 | 36 | W | 30 / -4 | 16 | y14-15 turret-wall rebuild bot | |
| R37 | 37 | W | 30 / -8 | 16 | sparse wall + support-funnel + scout-rush | |

**Losses: R20, R22, R31. Close-call wins: R18, R27** (and R25/R24/R29 are comfortable
attrition; not close).

**Revise round (pre-v4.7, weaker opp): 3 W – 5 L** (8 games). Losses driven by
(a) right-side entry corridor open in the opening → scout rush at (25,11) [R49,R52],
(b) demo-only offense scoring 0 vs dense y=14 turret walls [R55,R57,R58], and
(c) wall-rebuild loops burning SP [R51], plus one compute-tiebreak loss on a 100-turn
stalemate [R58]. v4.7 fixed the right-corridor and pure-demo-lock issues (see §3);
what remains is the **left-center interior scout-flood** family below.

---

## 2. LOSS MODES (ranked by frequency × HP cost)

### LM-1 — Left-center / flank interior scout-flood (the killer). Freq 4/5 of decisive games, HP cost 18–24 per event.

**Mechanism.** Opponent banks MP behind a full-row turret wall, then dumps one big
scout wave (16–24 scouts) from a *corner* launch tile — `(7,21)`, `(2,16)`,
`(17,24)`, `(21,20)`, `(13,27)` — that routes along flint's flank and breaches the
interior band **x=6–8 / x=19–20 at y=5–7** where flint has thin or no depth coverage
*at the moment of the wave*.

- **R22 T11:** 21 scouts from (17,24) → all 21 breach **(7,6) ×18** in one turn,
  30→12 HP. Flint had turrets only at x=1–6 y=12; zero coverage in the x=7–13 y=6–11
  band. Game over T16 (second 16-scout wave, (6,7) ×10).
- **R20 T30–T35:** persistent demo-grind first chews flint's y=11 wall funnel to
  nothing on the left, then 14-scout finishers breach **(6,7) ×24**, 20→6 HP.
- **R27 T9:** 19 scouts from (2,16) → **(20,6) ×17**, 30→13 HP (survived only because
  reactive ICs blocked the T15 repeat).
- **R31 T1–T2:** 4sc+1ic from (21,20) breach **(7,6) ×8, (20,6) ×1** for 9 HP —
  *before any flint structure existed* — and that 9-HP head start decides a 25-21 loss.
- **Revise R52 T18/T22:** 19/17 scouts from (20,21) → **(7,6) ×14**.

**Why v4.7 logic fails.** The opening `DEF_TURRETS` fills y=12 corners/throat and a
mid-flank depth cluster around (19–21, 6–9) and (6–8, 6–8), but those depth turrets are
**last in the build order** (lines 36–38) and are only placed once SP allows across
T0–T2. Against a bank-then-flood opponent the flank depth is still sparse when the first
big wave lands (T9–T11), and the reactive logic (`_reactive`, line 208) only fires
*after* a breach is recorded — one turn too late for a single decisive wave. Interceptor
triage (`_reactive` MP branch, line 247) also fires post-breach.

**Responsible code path.** Opening order in `DEF_TURRETS` + `_reactive` being reactive-only.

**v4.8 status — PARTIALLY addressed, likely still leaky.** v4.8 promotes the flank
plugs `FLANK_WALLS = [[20,6],[21,6],[19,6],[7,6],[8,6]]` (line 24) and pulls the ranked
depth turrets `[20,6],[19,6],[7,6],[6,7]` into `DEF_TURRETS` (line 38). This directly
armors the (20,6)/(7,6) breach tiles — good. **But** flank walls are placed *after*
supports (line 124, by design, so offense isn't starved), and the depth turrets are
still near the end of the build order, so the T9–T11 first-wave window (LM-1's worst
case, R22) may still land before the plug exists. The R31 T1 pre-build breach (opp
attacks the empty board) is **structurally unpatchable** by build order — that HP is
lost before any deploy.

---

### LM-2 — Pure-demo offense scores 0 vs an intact y=14 turret wall. Freq: both losses R20/R22 + revise R55/R57/R58. HP cost: game (0 points scored).

**Mechanism.** Flint's demo train from `[24,10]` cannot crack a full-row y=14 turret
wall before the wall out-replaces damage. In R20 flint sent 27 demos, R22 sent 27
demos, revise-R55 sent ~50 demo waves — **0 breaches in every case.** Flint had no
scout alternative deployed, so it lost the point race while its offense idled.

- **R20:** demos every 3 turns from (24,10), 0 breaches all game.
- **R22:** 27 demos, 0 breaches; opp y=14 wall never fell below replacement.
- Contrast the **wins** (R24, R25): the *same* demo train eventually breaks a
  full-row wall — but only when the opp wall has a structural gap (R24 missing (3,14)
  and x=26–27) or is just thinner. When the wall is complete, demos never break it.

**Why v4.7 logic fails.** `_attack` routes to demo-only whenever
`siege and (enemy_turrets >= 6 or sealed)` (line 261). It never re-evaluates whether the
demo route is *productive*; it keeps feeding the same losing vector. There is no
"demos scored 0 for N turns → try a massed scout probe" escape.

**Responsible code path.** `_attack` siege branch (lines 261–273) has no
efficacy check on demo output.

**v4.8 status — PARTIALLY addressed.** v4.8 adds `_siege_mode` and, in the non-siege
scout branch, a fallback: if `_best_scout_spawn` returns `None` (edge path sealed),
build the shelf and switch to demos (lines 280–288); and the scout branch will *co-launch*
demos when `path_dmg >= 25 or stalling or enemy_turrets >= 4` (line 293). This helps the
"sealed → siege" case. **But** the core R20/R22 failure — flint is in siege/wall_mode
against a full y=14 line, sending demos that score 0, with no trigger to mass scouts
instead — is *not* directly fixed. Once `_wall_mode` latches at `enemy_turrets >= 10`
(line 97) the code commits to demos-only for the rest of the game regardless of breach
output. See IC-2 below.

---

### LM-3 — Reactive interceptors arrive one turn late / eat demo MP. Freq: R20, R27, revise R31/R52. HP cost: the decisive wave (10–17 HP).

**Mechanism.** Flint deploys ICs only *after* a breach is recorded
(`gs.turn_number - self.last_breach_turn <= INTERCEPTOR_WINDOW`, line 247). The first
big wave therefore always lands unopposed; ICs only stop the *repeat*. In R27 this
worked (T15 repeat blocked) but cost 17 HP first; in R20 the ICs at T31–T35 arrived
after the wall funnel was already gone.

**v4.8 status — ADDRESSED for the MP-starve half.** v4.8 keeps a demo bank while
sieging: `reserve = MIN_DEMOS * demo_cost if siege` (line 249), so ICs no longer eat the
demo train. The *timing* (reactive-only, can't stop the first wave) is unchanged and is
really the LM-1 problem — the fix is pre-emptive depth, not faster ICs.

---

### LM-4 — MP over-banking against dense funnels (soft loss driver). Freq: R31 primarily; texture in R33. HP cost: prolongs games, spoils 130+ MP.

**Mechanism.** In R31 flint banked 20–23 MP on T63–T89 but kept launching same-size
7–9 demo/14-scout waves into a dense symmetric funnel; 134.8 MP spoiled, only 5 breaches
in ~80 attack turns. `_attack` caps demo co-launch at `min(3, …)` (line 295) and the
siege branch launches with `attempt_spawn(..., 1000)` (all-in, line 271) but only *after*
the `BANK_DEMO`/`FORCE_MP` gate — so in a long stalled game it never masses a
wall-breaking wave. This is a real but *low-severity* driver: R31 was lost on the T1
pre-build 9-HP swing (LM-1), not on spoilage.

**v4.8 status — not meaningfully changed.** `FORCE_MP=14` still caps how large a bank
accumulates before a forced dump, but there is no "on long stall, mass one big wave"
logic. Low priority.

---

## 3. WHAT V4.7 ALREADY FIXED (do-not-regress list)

These revise-round failure modes are **absent** from the v4.7 games. Each maps to a
code/constant that must not regress.

| Revise loss mode | Evidence it's gone in v4.7 | Fixed by (code / constant) |
|---|---|---|
| **Right-side entry corridor open** → scout rush at (25,11) [revise R49 T1, R52 T3: 8+11 HP free] | No (25,11)/(26,12) breach in any v4.7 game; R24/R25 hold at 30 HP vs full-row opp | `DEF_TURRETS` now leads with **right corner** `[26,12]…[21,12]` before left (lines 27–28) + `CORNER_WALLS` includes `[25,13],[26,13],[27,13]` (line 23) |
| **Pure-demo lock vs dense wall, never adapts** [revise R55/R57/R58: 0 breaches, 50+ demo waves] | v4.7 R24/R25 break full-row walls; R18 grinds a scout-heavy opp with mixed cadence; scout dumps present (R18 T34,T40,T52…) | `_attack` scout branch + `_best_scout_spawn` (lines 279, 307) + adaptive `enemy_turrets` threshold switch (line 261) |
| **Wall-rebuild SP loop** (rebuilt (25-27,13) 60× in 22 turns) [revise R51] | No pathological rebuild in v4.7; SP banks 5–10 healthily | Corner walls are *upgraded* not endlessly rebuilt (line 111–113); `_clear_shelf_blockers` only removes non-wall shelf junk (line 187) |
| **100-turn stalemate + SP hoard to 221** [revise R58] | v4.7 R31 went 100 turns but flint kept HP lead pressure and spoiled MP not SP; SP banks stayed 6–9 | `SUPPORTS`/shelf consume SP in siege (lines 117–119); still see COMPUTE TIEBREAK §6 |
| **Left-side chronic under-investment killed by demo re-route** [revise R54 T42, R57 T40: 12–17 breaches at (0,13)] | No (0,13) breach in v4.7 games | Left corner turrets `[1,12]…[6,12],[2,11]…[5,11]` early in build (lines 29–31) + `FLANK_WALLS` left plug `[7,6],[8,6]` |

**Constants that encode the working bot — do not touch casually:**
`CORNER_WALLS`, `DEF_TURRETS` order (right-corner-first), `DEMO_SPAWNS=[[24,10],[23,10]]`,
`SAFE_LAUNCHES`, `BANK_DEMO=3`, `BANK_SCOUT=2`, `FORCE_MP=14`, `TURRET_WALL_THRESH=10`,
`INTERCEPTOR_CAP=3`.

---

## 4. IMPROVEMENT CANDIDATES (ranked, surgical only)

Ranked by (expected rating gain) × (confidence) / (regression risk). All are small edits
to `algo_strategy.py`; none touch the demo cadence that wins.

### IC-1 — Front-load the flank depth turrets so the T9–T11 first-flood is armored. **(highest leverage)**

- **Exact change.** In `DEF_TURRETS`, move the four ranked breach-tile turrets
  `[20,6],[19,6],[7,6],[6,7]` and their shoulders `[20,7],[7,7],[20,8],[7,8]` **up** to
  right after the corner rows (before the y=12 throat fill). Equivalently, add a small
  `PRIORITY_DEPTH = [[20,6],[19,6],[7,6],[6,7]]` list and `attempt_spawn` it
  immediately after `CORNER_WALLS` on every turn (before the throat loop, line 128).
  Net cost: 4 turrets pulled ~10 slots earlier in the order — no new SP, just ordering.
- **Evidence (≥2 games).** R22 T11 (21sc → (7,6) ×18) and R27 T9 (19sc → (20,6) ×17):
  in both, a turret already sitting on/adjacent to the breach tile at T9 would have
  killed a large fraction of the wave (scout HP 15, upgraded turret 16/shot) and turned
  an 18/17-HP swing into a survivable 4–8. R20's T30 finisher routes (6,7) — same plug.
- **Regression risk.** Low. It only *reorders* existing turrets; the same set is built
  by T2 in comfortable games. Could delay one throat turret by one turn vs a T2 center
  rush — but no v4.7 win was decided by a T2 center breach (center is covered by y=12
  throat already). R24/R25/R29 wins are attrition, unaffected by build order.
- **Verification.** Needs a **new** gate opponent (see §5, "flank-flood") — current
  gate can't see this because all 6 spar bots dump center. Re-check R22, R27, R20, R31
  replays: confirm the plug exists on-board by T8.
- **Note:** v4.8 already added these to `DEF_TURRETS` and added `FLANK_WALLS`; IC-1 is
  the *ordering* refinement that makes the v4.8 plug land in time. This is the single
  change most likely to flip R22 and safen R27.

### IC-2 — Add a "demos scored 0 for N turns → mass one scout wave" escape from siege lock.

- **Exact change.** In `_attack`, siege branch (line 261), before committing to demos,
  add: if `gs.turn_number - self.last_score_turn > 8` (or `last_score_turn < 0` past
  T15) **and** an edge path exists (`_any_edge_path(gs)`), fall through to the scout
  branch and dump `attempt_spawn(SCOUT, spawn, 1000)` once. Keep the demo train otherwise.
- **Evidence (≥2 games).** R20 and R22: flint sent 27 demos each for 0 breaches while
  full MP banks sat idle; a single 20-scout probe (proven to breach in R18/R29/R33
  against turret-heavy opps) tests for the gap the demos can't find. Revise R55/R57/R58
  are the same disease (0 breaches, pure demo). This is the *concept* v4.7 already half-has
  (scout branch exists) but `_wall_mode` latches at 10 turrets (line 97) and never lets go.
- **Regression risk.** Medium-low. Risk: throwing scouts that die in a complete y=14 wall
  wastes MP (R20/R22 opp walls are dense). Mitigate by gating on `_any_edge_path` so scouts
  only launch when a ground path to the enemy edge actually exists — if the wall is truly
  sealed, stay on demos (which at least chip it). Does not touch R24/R25 wins (those already
  breach with demos, so `last_score_turn` stays fresh and the escape never fires).
- **Verification.** Gate: `turret_line`, `corner_farm` (both full-row). Re-check R20, R22:
  does a scout probe find the flank the demos miss? Confirm R24/R25 still win (escape must
  not fire when demos are scoring).

### IC-3 — Pre-emptive interceptor screen on the first big enemy MP bank (before the breach).

- **Exact change.** In `_reactive`, add a pre-breach branch: if enemy MP is high enough
  to field ~15+ scouts (track via `gs.get_resource(gs.MP, 1)`) **and** flint has not been
  breached recently, drop 1–2 ICs at the nearest bottom edge to the historically-hit flank
  (`(7,6)`/`(20,6)` band). Cap at `INTERCEPTOR_CAP`, keep the `reserve` MP guard (line 249)
  intact so demos aren't starved.
- **Evidence (≥2 games).** R22 T11 and R27 T9: the first wave lands unopposed because ICs
  are reactive-only. Enemy MP was visibly banked (R22 opp spoiled 45 MP late; R27 opp
  banked before T9). A pre-emptive IC screen thins the first wave the way it thinned the
  R27 *repeat*.
- **Regression risk.** Medium. ICs cost MP that would otherwise be demos; over-firing
  hurts the point race in attrition wins. Must be tightly gated (only when enemy MP ≥ ~15
  **and** flint's flank plug is incomplete). Lower confidence than IC-1/IC-2 because
  reading enemy MP intent is noisy. Prefer IC-1 first; add IC-3 only if flank-flood spar
  still beats flint after IC-1.
- **Verification.** New "flank-flood" spar (§5). Confirm attrition wins (R24/R25/R29)
  don't regress from IC MP drain.

### IC-4 — Long-stall wave-massing: on ≥8 turns without a score past T40, skip one bank cycle and dump the full MP bank at once.

- **Exact change.** In `_attack`, when `stalling` is already computed true (line 292) and
  `mp` is large, raise the demo/scout count instead of the standard cadence — i.e., ignore
  `BANK_DEMO` and launch immediately with everything.
- **Evidence.** R31: 134.8 MP spoiled, banked 20–23 MP on T63–T89 but launched same 7–9
  demo waves; the funnel needed one *large* wave to crack. R33 T20 similar (17.4 MP before
  a failing demo wave).
- **Regression risk.** Low but **low reward** — R31 was actually lost on the T1 pre-build
  swing, not spoilage; this only helps grindy stalemates and marginally improves R31's
  point total. Lowest priority of the four.
- **Verification.** `fortress`, `support_funnel` gate opponents (long games); confirm no
  regression in short attrition wins.

### IC-5 (defensive floor, optional) — Extend the left/right depth symmetry so no single flank is thinner.

- Not a top-5 pick by itself, folded into IC-1: ensure `[19,5]`-adjacent coverage exists
  (R18's only leak was (19,5) ×9 at T57/T62). One turret at `[20,5]` or `[19,5]` closes
  R18's sole mistake. Very cheap; fold into IC-1's priority list. Evidence: R18 T57/T62.

**Recommended order:** IC-1 (flip R22, safen R27/R20) → IC-2 (unlock the point race in
R20/R22) → then re-gate. IC-3/IC-4 only if a new flank-flood spar still beats flint.

---

## 5. NEW SPAR PARTNERS NEEDED

The current gate (turret_line, corner_farm, support_funnel, fortress, idle_turtle,
support_heavy + starter) is **12/12 green but blind to LM-1**: every spar bot dumps
scouts/demos from **center** tiles (`[14,0]`, `[3,10]`, `[24,10]`, `[13,0]`). None
reproduces the *corner-launch flank-flood* that beat v4.7. Add these two:

### SPAR-A — "flank-flood" (clones R22 / R27 — the primary killer). **Highest priority.**

- **Opening (T0, spend all 40 SP):** full-row y=14 turret wall,
  `attempt_spawn(TURRET, [x,14]) for x in range(0,28)` filling as SP allows, plus corner
  caps `[0,14],[27,14]`. No mid walls, no supports. (Matches R22 opening: 22 turrets
  y=14 by T2.)
- **Attack cadence:** *bank* MP for ~10 turns (no attacks T0–T9). At the first turn with
  MP ≥ 20, dump **all scouts from a corner tile**: alternate `[7,21]` and `[20,21]` (and
  occasionally `[13,27]`). After the first flood, repeat every 4–5 turns with the current
  MP, always from the corner tile, escalating wave size as MP grows (18 → 24). This is the
  exact bank-then-corner-flood that hit (7,6)/(20,6) in R22/R27/R31/revise-R52.
- **Why it's needed:** it targets flint's flank interior (x=6–8 / x=19–20, y=5–7), the
  band all six current spar bots ignore. Without it the gate cannot certify IC-1/IC-3.

### SPAR-B — "T1 pre-build corner rush" (clones R31's decisive swing).

- **Opening:** symmetric dual-funnel walls (as R31: pairs at (0,14)/(27,14),
  (2,16)/(25,16), (7,16)/(20,16), (11,18)/(16,18), (5,15)/(22,15)) with paired turrets
  behind, **and** immediately send `4 scouts + 1 interceptor` from `[21,20]` on **T1**
  and again on **T2**, before the opponent's first structures are up.
- **Attack cadence:** after the T1–T2 rush, sustained demo waves every 2–3 turns from
  `[14,0]` growing 5→15, with IC escorts from `[24,17]` every other turn (R31 pattern).
- **Why it's needed:** it stress-tests the *unpatchable* T1 pre-build window (LM-1's worst
  case) — useful to confirm flint at least minimizes the loss (e.g., opening turret order
  puts *some* depth on-board fastest) and to prove IC-1 doesn't over-invest reacting to it.

> Both should be run in **both seats** (flint p1 and p2) like the existing gate pairs.
> Expected pre-fix result: SPAR-A **beats** v4.7-equivalent flint; SPAR-B beats or
> ties on the 9-HP head start. Post-IC-1: SPAR-A should flip to a flint win; SPAR-B
> should narrow to a survivable margin.

---

## 6. COMPUTE TIEBREAK

Flint's per-turn compute is **consistently low and safe**: across all 12 v4.7 games,
**avg 13–28 ms/turn, max 57 ms** (R31 max 57 ms; most games max 21–52 ms). Opponents
range 5 ms (simple turret bots) to 288 ms avg / 564 ms max (R31 heavy funnel bot).

**Per-turn, flint is never at TLE risk** (limit is seconds; flint is tens of ms).

**HP-tie risk = the *cumulative* tiebreak, and it is real but currently benign:**
- Revise **R58** is the cautionary case: a 100-turn 30-30 stalemate went to the opponent
  on **total** compute (flint 1391 ms vs opp 574 ms, 2.4× slower). Flint's `find_path_to_edge`
  calls in `_best_scout_spawn` (4 launch tiles × pathfind, line 307) and `_path_damage`
  (line 320) add up over 100 turns.
- In v4.7, the only near-analog is **R31** (100 turns, but flint *lost on HP* 21-25, not on
  a tie — so compute was moot there). No v4.7 game reached a true HP tie.

**Assessment:** flint wins the tiebreak in every *short/decisive* game (it's 2–20× faster
than most opponents). The **only** exposure is a rare long stalemate vs a *simpler/faster*
passive bot (the R58 shape: idle_turtle / fortress that spends ~5–6 ms/turn). Against those,
flint's 14–28 ms/turn over 100 turns can lose a 30-30 tie.

**Cheap safeguards (do only if a stalemate loss reappears):**
- Cache `_enemy_edges` (already done, line 332) and memoize `find_path_to_edge` per turn —
  `_best_scout_spawn`, `_any_edge_path`, and the main `_attack` all call it; dedupe to one
  call per launch tile per turn.
- In a detected stalemate (both HP unchanged for ~15 turns, no path), *stop* re-pathfinding
  every turn — flint already has `_siege_mode`; add a "frozen" flag that skips the scout
  pathfind loop. This directly cuts the R58-shape cumulative time.
- These are **not** urgent: no v4.7 game was lost to compute. Prioritize IC-1/IC-2 first.

---

### One-line bottom line

v4.7's 3 losses are one disease — **the left-center/flank interior scout-flood (LM-1)**,
compounded by **pure-demo offense that can't crack a full y=14 wall (LM-2)**. v4.8 already
armors the breach tiles and unlocks a sealed-path siege escape, but the *timing* (plug must
exist by T8–T11) and the *siege point-race* (mass scouts when demos score 0) are the two
surgical wins left — IC-1 and IC-2 — and neither is testable until the gate gets a
**corner-launch flank-flood** spar (SPAR-A).

---

## POSTSCRIPT — v4.9c verification (2026-07-15 night, box 45033759)

IC-1/IC-2 were implemented, gate-tested, and **corrected twice by the gate itself**:

- **v4.9 (as proposed) FAILED 0-32** vs the new flank_flood spar. Two landmines:
  (1) walling (19,5) deflected floods 2 tiles deeper to (18,4), out of upgraded
  turret range (4.5 -> 3.5 shrink); (2) the unguarded siege scout-escape dumped
  every MP bank into the enemy turret row (path "exists" != path survivable),
  which also starved the demolisher screens. flint scored 0.
- **v4.9c (final)**: no (19,5) wall; flank plugs + un-buried [20,7]/[7,7] cover
  turrets right after corner walls; scout escape gated on path damage < 25.
- Baseline finding: **v4.8 already beat flank_flood 30-6** — its plugs land at
  T0 because turn 0 is always pre-siege; the autopsy's "plugs too late" timing
  claim only applies to mid-siege rebuilds.
- **Gate v4.9c: 18/18** (9 archetypes, both seats). flank_flood 34-5 (was 30-6),
  prebuild_rush 31-2, turret_line 31-13 (one T21 wave through a demo-carved gap
  at (19,5); reactive sealed it; chaotic, not systematic). Packaged zip: 6/6.
- flank_flood + prebuild_rush are now in DEFAULT_OPPONENTS (gate is 9 opponents,
  18 matches).
