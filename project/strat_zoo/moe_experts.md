# MoE expert catalog + gating logic (deep-research grounded)

Source: deep-research sweep of OSS Terminal winners (16 high-confidence findings, 4 refuted).
This is the **build contract for the SoG-MoE agent**: the experts become `ExpertSet`s behind
`strat_zoo/sog2/oracle/experts.py`, and one of the gates below selects an expert per turn.

> **Hard rule (carried from SPEC): never hardcode stats.** Every coordinate/threshold below is a
> *starting point* from a legacy config; read all unit stats from `cfg` at runtime and derive
> thresholds config-relative. See "Config drift" — several legacy assumptions are wrong for our config.

## Config drift — revalidate before trusting any legacy number

Legacy OSS bots predate the 2020 rename **and** use an older config. Name map:
`FILTER=Wall(FF)`, `ENCRYPTOR=Support(EF)`, `DESTRUCTOR=Turret(DF)`, `PING=Scout(PI)`,
`EMP=Demolisher(EI)`, `SCRAMBLER=Interceptor(SI)`.

Our live `configs/competition.json` (read at runtime — do not copy these numbers into code):

| unit | our config | legacy research assumed | consequence |
|---|---|---|---|
| Turret (DF) range | **2.5** | 3.5 | **Demolisher outrange gap is 2.0, not 1.0 → maze/demo-line experts are *stronger* here** |
| Demolisher (EI) range | 4.5 | 4.5 | siege geometry (park at ~4 tiles) still valid |
| Wall (FF) hp | **60** | 30 | walls tankier → lines/mazes survive longer; SP caps (e.g. "92") don't transfer |
| Turret (DF) cost | 2 SP | varies | recompute all "N cores" budgets from cfg |
| Scout (PI) | range 3.5, 1 MP, 2 dmg | — | scout-rush lane math holds; recompute wave size = affordable MP // 1 |
| Demolisher (EI) | 3 MP, 8 dmg struct, hp 5 | — | fragile; needs the wall line / shields to survive to range |
| **Factory** | **absent** | S7 only | the economic expert is INERT on our config — include but gate off unless cfg has it |

**Action:** the MoE build must call a `revalidate(cfg)` that recomputes every coordinate's legality
(on-board, diamond, spawnable edge) and every threshold (MP wave sizes, SP budgets) from `cfg`.

---

## Offensive experts

### O1 — Demolisher-line siege  `[high]`
Build a wall line across a back row (legacy y=11, x=27→6) so demolishers park at long range and hit
the enemy's front two rows; spawn all affordable demolishers from one deploy tile (legacy `[24,10]`).
Verified verbatim in the **official starter** (`demolisher_line_strategy`) and the Travelling-Salesmen
copy. **Even better on our config** (turret range 2.5). *ExpertSet:* `siege` — forward_modes = build-wall-line + mass-demolisher; domain = macro-actions that place the row + the single deploy stack.

### O2 — Scout-rush opener  `[high]`
Evaluate the two back-center spawns `[13,0]`/`[14,0]`, sum turret damage along each path, deploy the
full scout wave from the lower-damage lane; legacy fires **only on odd turns**. Verified in the official
starter (`least_damage_spawn_location` + `attempt_spawn(SCOUT,best,1000)`). *ExpertSet:* `scout_rush`.

### O3 — Coupled fixed-lane demolisher siege (snorkeldink v3)  `[high]`
Demolisher spawns from the corner **opposite** the opened defensive gap (legacy `[4,9]` if right-open
else `[23,9]`), so units run across toward the funnel exit; offense only after turn 3. Pairs with D4.
*ExpertSet:* `siege_flanked` (couples to the gate's chosen open flank).

### O4 — Greedy per-turn attack search (eeveeking)  `[high]`
Enumerate every friendly-edge spawn, score EMP *and* PING at each via a reward = path-damage +
target-destruction, **×2 when the hit target is a turret**; deploy the single best; MP-gated (skip if
bits≤6), wave = bits // cost. This is *internal expert logic*, not a distinct posture — reusable as the
`siege`/`scout_rush` experts' spawn-selection. (Known upstream bug: it scores PING twice; fix on port.)

---

## Defensive experts

### D1 — Maze / serpentine attrition  `[high]`
Full-length walls + one small gap force a long internal path; because Demolisher range (4.5) > Turret
range (**2.5 here**), the maze converts pathing control into free chip. Top archetype (4/8 top in the
CodeBullet Challenge). *ExpertSet:* `maze` — forward_modes = wall-maze build + max-demolisher.
> **Geometry caveat:** the exact "9-11-13" tile layout of the $2000-winning **sawtoothV2** is NOT in
> the source — only its policy (fixed build order, ≤92 SP *legacy*, max demolishers from one tile). We
> must synthesize the actual maze walls ourselves and validate pathing with the fast sim.

### D2 — Corner-anchored funnel / V-defense (eeveeking)  `[high]`
Static symmetric perimeter: wall arms from both top corners toward center + an inner support curve +
corner turrets, then conditional turret reinforcement. Concrete coords in the finding (revalidate).
*ExpertSet:* `funnel_v` — the fortress-heavy posture (maps closely to our existing `fortress` domain).

### D3 — Reactive defense-in-depth (frumblesnatch)  `[high]`
`Counter.most_common` on scored-on locations → trace attacker path via `find_path_to_edge` → reinforce
turrets along that path (highest y first) up to a budget. *ExpertSet:* `reactive` (already a sog2 domain;
this is the concrete algorithm to fill it).

### D4 — Adaptive-gap / weak-flank funnel (snorkeldink AdapDef, #1-at-Harvard)  `[high]`
Score enemy left vs right defense (weights wall=1, turret=6), open the funnel toward the enemy's
**weaker** flank, reassess every 4 turns after turn 3; ties random. This is **the bot hard5 loses to
(snorkeldink)** — building it as an expert both strengthens our portfolio and gives a sparring target.
*ExpertSet:* `adaptive_gap` (couples to O3).

### E1 — Factory-boom economy  `[high, but config-gated]`
S7-only: factories (4 SP, +1 MP/turn, upgraded +1 SP/turn) compound. **Inert on our config (no
Factory).** Keep the `economy` ExpertSet as a stub that self-disables when `cfg` lacks Factory.

---

## Gating logic (the MoE selector) — from OSS winners

### G1 — Hard-gate threshold machine (official starter)  `[high]`  ← default gate
Per turn: `if turn<5: stall interceptors` → else classify: **if enemy front-row (y=14/15) stationary
density >10 → O1 (demolisher-line)** else **O2 (scout-rush, odd turns)**. Defenses run unconditionally
*before* the gate. Cleanest reusable hard-gate; start here.

### G2 — Flank-weakness + randomized-MP-band switch (yuanxinwang)  `[high]`
(1) Count enemy turret density left (x1–4) vs right (x23–26) at y14–15 → route to weaker side.
(2) MP band `r=randint(10,20)`: `bits>r` → all-in scout rush down the weak lane; `bits>2r/3` →
small demolisher poke + one interceptor. A stochastic bank-then-burst gate (adds unpredictability).

### G3 — Simulate-and-score gate (Team 6 / Terminus)  `[high]`  ← the principled one
Each turn: rush-check+mitigate → reactive-defense → build templates if SP → **simulate candidate
offensive experts frame-by-frame and pick argmax of `score = 3.5×units_reaching_enemy_base +
cores_damage_dealt`**. This scoring rule (G3-score) is directly portable and is exactly what SoG2's
value oracle + fast sim already compute — **use SoG2's rollout to score each ExpertSet and pick the
max.** This is the recommended MoE gate: experts propose, the fast sim + value net decide.

### Architecture reference — Hierarchical Portfolio Search (HPS, Prismata, AIIDE'15)  `[high]`
Bottom layer = portfolio of partial-player scripts (our ExpertSets) generating a small candidate set
per tactical phase; top layer = game-tree search over the cross-product. Our SoG2 already *is* the
top-layer search; the ExpertSets are the portfolio. HPS does an exhaustive cross-product (not a learned
gate) — use it as the **search-based selection reference**, and let RL later learn a lighter gate.

---

## Refuted — DO NOT build these (research verification killed them)

- ✗ **"starter uses a >10 front-density gate to switch to EMP-line"** as a *distinct* mechanic — this
  conflated; the real starter gate is G1 (correct form above). Use G1's exact form, not the refuted paraphrase.
- ✗ **maze counter = hardcoded "corner gun" of shielded pings** — unsupported; synthesize counters from sim.
- ✗ **"The Stick" 35-ping turn-6 rush (28-1)** — unverified/legacy-config anecdote; not deployable as stated.
- ✗ **"factory-spam + interceptor death-ball" as the dominant counter** — S7 anecdote, unverified, config-absent.

---

## Build mapping → SoG2 expert hook

Each expert = one `ExpertSet(name, matcher, forward_modes)` registered via `register_expert_set`
(`strat_zoo/sog2/oracle/experts.py`). sog2 already ships `all/fortress/aggressive/reactive/economy`;
extend to: `siege (O1)`, `scout_rush (O2)`, `siege_flanked (O3)`, `maze (D1)`, `funnel_v (D2)`,
`reactive (D3, fill with frumblesnatch algo)`, `adaptive_gap (D4)`, `economy (E1, self-disabling)`.

**Gate:** implement **G3 (simulate-and-score)** as the default selector — for the shortlist of experts
admissible in the current public state, run SoG2's bounded rollout, score with G3-score (+ the value
oracle), pick argmax; fall back to **G1** as a cheap prior when under deadline pressure. G2's MP-band
randomization is an optional exploration layer. Domain-restrict the search to the chosen expert
(`experts.restricted=true`) so branching stays bounded and the plan stays coherent — that restriction
is exactly the per-strat substrate sog2 built.

**RL later:** the gate's expert-selection is the natural place for a learned policy (preference
optimization over experts) once the value net from `pipelines/rl/` is trained — replace G3's argmax
with a learned gate under domain restriction + bounding.
