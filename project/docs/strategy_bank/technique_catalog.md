# Technique & Heuristic Catalog

*The actionable playbook. Every entry: **what · when · counter · how-to · source**. Grouped **A** algorithms · **B** offense · **C** defense · **D** economy, then the canonical **RPS table**. Part of the [Strategy Bank](./README.md); see [game_theory.md](./game_theory.md) for the theory behind these and [past_winners.md](./past_winners.md) for who won with them.*

> **Config-relativity mandate (read first).** Every numeric below is derived from `configs/competition.json` (LIVE 2026 Citadel: `startingCores 8`, `coresPerRound 4`, `startingBits 1`, `bitsPerRound 1`, MP income `1+floor(turn/5)`, `bitDecayPerRound 0.25`, 15 s/turn) and its unit block. **The target config has SHIELDING Support ON** (`shieldPerUnit 3`/range 3.5 base → `1+0.7·y`/range 7 upgraded) per `reference/clones/CitadelTerminal/CLAUDE.md` and `../live_config.md`; this diverges from the season-5 starter where Support is a pure **economy** building (`../meta.md` §0, `../mechanics_addendum.md` §D). Where a technique's viability flips on that flag it is tagged **[SHIELD-VARIANT]** / **[ECON-VARIANT]** — gate it on a config predicate (`config_transfer.md` §3), never a branch. Never hardcode: read `config["unitInformation"]` at load, re-derive Day-0 (`../live_config.md`). Coordinates are written **bottom-player-relative** (engine auto-mirrors P2) and transfer geometrically.

**Unit shorthand:** Wall=FF, Support=EF, Turret=DF, Scout=PI, Demolisher=EI, Interceptor=SI. Index order `[FF,EF,DF,PI,EI,SI,RM,UP]`.

---

## A. Algorithms (the engine of a competitive agent)

### A1. Action-phase frame simulator — `simulate(units, spawns) → (dmg dealt, dmg taken)`
- **What:** Frame-by-frame reimplementation of the engine's deterministic action phase: per frame run **7 systems in fixed order** — move → collision(no-op) → shield-decay(no-op) → shield-give → breach → self-destruct → attack — then `clear_destroyed` + `remove_own_unit`; terminate on `p.hp≤0` OR no mobiles left. **The #1 differentiator** — every winning era shipped one; it lets the agent evaluate thousands of real futures instead of trusting heuristics.
- **When:** Always — it is the evaluation kernel every other search technique (A3-A7) calls. Budget it for thousands of rollouts in 15 s.
- **Counter (to relying on it):** **Sim drift.** If the sim diverges from `engine.jar` on the weird states search drives toward (deep SD traps, 40-shield cannons, mid-turn wall-death re-routes), the agent climbs its own sim's quirks (the "weco trap", `../discovery_methods_plan.md` §7). Counter with a continuous drift monitor + on-policy re-validation.
- **How-to:** Preserve **insertion order** for structures (IndexMap) and spawn order for mobiles — targeting depends on it. Combat arithmetic in **f32**; `round01(x)=round(x*10)/10`. Attacker order: **all turrets then all mobiles, each fires once**; a unit killed earlier in the frame still fires (only `breached` mobiles are excluded). **Gate parity at 19 STRICT columns = 0 error vs engine before trusting it** (`../citadel_reference_spec.md` §8.1). Pure Python ≈ 350 sims/s → need Rust/PyO3 (~14,300 sims/s, `../infra_optimization_plan.md`) or aggressive culling.
- **Source:** `../citadel_reference_spec.md` §2-3,6; `reference/clones/CitadelTerminal/algos/athena/sim_rs/src/{sim,systems}.rs`; `../../reference/oss_catalog.md` (techniques 1); [Team 6 value fn](https://medium.com/terminal-player-strategies/the-terminus-of-our-terminal-strategy-19c96da2acf5).

### A2. Engine pathfinder model (persistent incremental idealness-BFS)
- **What:** The engine keeps **4 persistent `PathFinder` instances** (one per target edge), each with a per-cell `pathlength[]` field updated **incrementally** on wall `put`/`remove` with lazy re-validation in `get_step`. NOT a stateless BFS. `get_step` is a 6-stage pipeline: candidates (self + neighbors in RIGHT,LEFT,DOWN,UP order) → min-pathlength filter → strict-equality → zigzag filter (drop same-axis as prev move) → toward-target filter → first survivor (else stay put → finish/self-destruct).
- **When:** Every movement resolution — a load-bearing correctness component and the top perf cost (~66% of Python runtime).
- **Counter (to using stock `navigation.py`):** Stock gamelib uses neighbor order (UP,DOWN,RIGHT,LEFT) and a **from-scratch BFS each call** → different tie-breaks AND wrong re-route when a wall dies mid-turn → different damage distribution. **Do not reuse it as the sim oracle.**
- **How-to:** `remove(x,y)` on a non-edge tile sets it INVALID and, if `board_invalid` was false, **wipes every non-edge OPEN cell to INVALID** (global sweep) — the behavior stock BFS misses. Spawn→target: bottom-left→TOP_RIGHT, bottom-right→TOP_LEFT (`../citadel_reference_spec.md` §4.6). Self-destruct tile falls out of the same idealness machinery. Cache steps by `(x,y,last_move)` with a generation counter invalidated on any put/remove; **prime the cache by walking each live mobile's path — do NOT prewarm by scanning every tile** (corrupts state on some mazes).
- **Source:** `../citadel_reference_spec.md` §4; `reference/clones/CitadelTerminal/algos/athena/sim_rs/src/pathfinder.rs` + `research/engine_decompiled/PATHFINDER_SPEC.md`; `../mechanics_addendum.md` §B2.

### A3. Per-turn candidate enumeration + shallow best-first / minimax search
- **What:** Enumerate ~500–2,500 candidate plans = **defense atoms × offense atoms**, sample K opponent replies, roll every pair through the sim (A1), commit max-EU. **Bank-vs-commit falls out of the search** because "hold-all-MP" and "do-nothing defense" are always candidate atoms — an attack is committed only when its simulated EU beats banking; **there is no hardcoded EV threshold.** Replaces hand-rules ("search owns every decision").
- **When:** The core turn loop. Ryan Draves' canonical form: 1–2 ply max-min over (X defensive, Y offensive) placements vs a *predicted* board — NOT full expectiminimax.
- **Counter:** Throughput (Python ~350 sims/s → cull) and winner's-curse (fix with A6).
- **How-to:** Two-phase deadline-driven (`smart_oracle_F2`): (1) cull all candidates vs 1 opp sample; (2) re-score top ~30 vs ~6 opp samples; (3) optional depth-2 +1-turn projection on top 3, blend `0.6·s1 + 0.4·s2`. Check the deadline **before every sim call**, return best-so-far (`SEARCH_BUDGET_S≈11`). Enumerate defense atoms as **priority-ordered lists placed greedily while SP allows** — atom order matters. Early-game EV discipline: discount scoring vs unknown enemy defenses that could cheaply block next turn.
- **Source:** `../citadel_reference_spec.md` §7.1-7.2; `reference/clones/CitadelTerminal/algos/oracle_pure/oracle_core/{enumerator,search}.py`; `../meta.md` §3.4; [Ryan Draves](https://medium.com/terminal-player-strategies/ryan-ds-terminal-strategy-eaa39f123a7e).

### A4. Opponent modeling (replay prior + MP forecast + adversarial injection)
- **What:** Predict the opponent's reply this turn. Three parts: (a) **replay-trained frequency prior** over spawn signatures bucketed by `(turn_band, opp_mp_band, our_mp_band, breach_band)`; (b) **exact deterministic MP-timing predictor** (track enemy MP via income `1+floor(turn/5)`, 25% decay, +1 SP-per-breach) that forecasts the turn their MP crosses an attack threshold and pre-builds defense; (c) live Bayesian **posterior** that dominates once ≥3 observations exist in a bucket.
- **When:** Feeds every search turn — the single most robustness-adding component and the one *learned* piece worth building (histogram counting; no NN, no GPU).
- **Counter:** A purely empirical prior is exploitable by adaptive opponents (who attack your detected-weak side, unseen in the prior). Also: gating the model on predictive likelihood instead of downstream win% is the weco trap in a Bayesian hat.
- **How-to (critical):** **Always inject diverse adversarial samples** the prior never saw — a "no-offense" sample, max-MP scout rushes from center + all four corners/mids, and demolisher pushes when opp MP≥3 (so the search values walls against demo-funnels). The model only **gates/feeds**; the search decides. Refit the prior on your own ranked replays daily at the event (`data_assets.md` §4-5).
- **Source:** `../citadel_reference_spec.md` §7.4; `reference/clones/CitadelTerminal/algos/oracle_pure/oracle_core/opponent_model.py:300-360`; `../discovery_methods_plan.md` §3,E7; [State of the Art: Prediction Phase](https://forum.c1games.com/t/state-of-the-art-prediction-phase/843) `[UNVERIFIED-snippet]`.

### A5. Predicted-defense board + double-oracle best-response columns
- **What:** A correctness fix. Baseline opponent models only materialize the opponent's *mobiles*, so you path your attacks against their *current* walls — not the defense they add **this same simultaneous turn**. This **over-values attacks / under-values banking.** Fix: emit a conservative predicted *structure* plan (from A4's archetype classifier + forecast SP) and evaluate offense against `current ∪ predicted` structures. Then a 2–3-iteration **double-oracle** loop: find your best row, find opponent's best reply (their enumerator, value negated), append as a column, re-score.
- **When:** *Before* tuning any knobs — it moves the optimum, so a config tuned against the old algorithm would be re-tuned anyway.
- **Counter:** Full PSRO/RL here is overkill; keep it to 2–3 iters (a tiny relevant restricted game — see `game_theory.md` §4).
- **How-to:** Classifier→forecast SP→greedy-place predicted structures→union with current board→path attacks through it. Gate iterations on the deadline.
- **Source:** `../discovery_methods_plan.md` §4-B2, E3; Ryan Draves "evaluate against the board you EXPECT" ([link](https://medium.com/terminal-player-strategies/ryan-ds-terminal-strategy-eaa39f123a7e)).

### A6. CRN + sequential-halving best-arm allocation (search statistics)
- **What:** A correctness fix to the scoring loop. The sim is **deterministic given `(our_plan, opp_plan)`**, so each turn is exactly a matrix game `M[i,j]=value(sim(row_i,col_j))` with **zero per-cell noise** — all "EV variance" is *sampling over opponent columns.* Two real defects: (a) **anti-CRN handoff** (phase-1/phase-2 draw *separate* columns → selection noise at the cull boundary); (b) **max-of-noisy-means winner's curse** (argmax over ~2500 means from k=3–6 columns crowns the *luckiest*). Fix: one CRN-fixed ordered column set for all candidates; start all at 1 column, keep top half, double survivors' budget, repeat to deadline; cache `M[i,j]` cells.
- **When:** Replaces the fixed phase-1/phase-2 cull. Pure re-ranking → byte-identical off-target → bounded downside; improves every turn.
- **Counter:** n/a (correctness).
- **How-to:** ~60 lines, touches only the scoring loop. Parameter-free near-optimal fixed-budget best-arm ID.
- **Source:** `../discovery_methods_plan.md` §4-B1, E2, antipatterns; theory in `game_theory.md` §3.

### A7. Regret-matching / maximin mixing at commit (gated)
- **What:** Instead of pure argmax-EU, optionally solve the small top-K×K payoff matrix (defenses × sampled replies, already sim-scored) for a **maximin / regret-matching mixed strategy** — microseconds, tabular, no training. Anti-exploitation insurance vs adaptive/mirror/repeated-pairing opponents.
- **When:** **Gated** — enable only when the measured exploitability gap `max_i min_j M − value(argmax_row)` exceeds a threshold in HP units; else argmax. Payoff concentrates in adaptive/mirror opponents (the live event), not the mostly-non-adaptive OSS field.
- **Counter:** Literature is blunt that pure/exploitative search often **beats** mixing vs *predictable* opponents — mixing pays a hedge tax there. Must be measured on your field `[UNVERIFIED on our field]`.
- **How-to:** Reuse the already-computed `M[i,j]` cells; solve the tiny matrix game; sample the row from the equilibrium only when the gap gate fires. Same zero-regression gating pattern as the F2 adapter.
- **Source:** `../discovery_methods_plan.md` §3, E8; theory in `game_theory.md` §3.

### A8. CMA-ES config-vector tuning (the flagship black-box optimizer)
- **What:** The agent's behavior is fixed by a **~25–35-dim config vector** (value weights, EV/commit discipline, enumeration caps, opp-model priors, gate thresholds). "Brute-force at scale" = **population/black-box optimization of that vector on the CPU cluster**, NOT deep RL. CMA-ES self-adapts a full covariance (learns e.g. Turret-coeff × breach-weight interactions).
- **When:** After sim parity + search-core fixes (A5,A6) land. Optimize **G1 value weights** + **G2 commit discipline** first.
- **Counter:** **Fitness leakage (the weco trap).** Gate every accept on **`engine.jar` match win% both sides with SPRT/Wilson**, never on sim-EV or self-play Elo. Run a **random-sweep control**: if random finds a config the optimizer's "best" can't beat head-to-head, your fitness is leaking.
- **How-to:** Population λ≈4+⌊3ln n⌋ (~10–14), embarrassingly parallel per generation (one individual = one cluster batch). Re-evaluate / larger match-N per individual for noise; IPOP/BIPOP restarts. **HP weight anchored at 100** (turn-100 HP tiebreak). ~40 generations ≈ 2.5–3 h on one node. Tune across a **distribution** of configs, not one (`config_transfer.md` §4).
- **Source:** `../discovery_methods_plan.md` §2, 4-C, E4, §6.

### A9. MAP-Elites / Quality-Diversity defense-template portfolio
- **What:** GA/QD over the **combinatorial defense-structure group (G5)** = ordered `(unit,x,y,upgrade)` build lists / maze bitmasks. Illuminates an *archive* across behavior dims — **(SP-fraction-on-flanks, #upgraded-turrets, entrance-count, center-vs-side bias)** — and outputs a **portfolio** of templates the search/opp-model picks among (robust, not overfit).
- **When:** Highest-leverage combinatorial optimization; directly attacks the diagnosed leak (`../../STRATEGY_LOG.md` #3: snorkeldink grinds our right flank `(26,12)×18, (25,11)×17` because turret range 2.5/3.5 < demolisher 4.5).
- **Counter:** Overfitting to the 4 fixed OSS sparring bots; defend with held-out split + adversarial archetype suite. CMA-ME illuminates faster than vanilla MAP-Elites.
- **How-to:** Explicitly breed/retain a **flank-hardened elite cell**. Gate on engine win% + a fix-confirm counterfactual (replay the exact loss vs the new elite; breach-zone rate drops). Make the flank-hardened template **conditionally-gated** on the config predicate (`config_transfer.md` §3), not an always-on cost.
- **Source:** `../discovery_methods_plan.md` §2, 4-C, E5; `../../STRATEGY_LOG.md` #3.

### A10. Time management / watchdog (15 s budget)
- **What:** `TURN_WATCHDOG_S≈13` (SIGALRM, 2 s margin under `waitTimeBotSoft:15000`), `SEARCH_BUDGET_S≈11`. On watchdog fire / any exception → an **intentionally weak** safe fallback (4 corner turrets + scout rush) so it never substitutes for the search.
- **When:** Always active. The win tiebreak at equal HP after round 100 is **lower total compute time** — do not waste time when even.
- **How-to:** Deadline-checked search (A3), never "fixed work then score." Local engine uses WORK-MODE (`waitTimeBotMax:35000` = turn skipped → timeout_death). Express the watchdog as a **fraction of `waitTimeBotSoft`** so it auto-scales across configs (`config_transfer.md` §2). Note: the subprocess-IPC safety property (kill child on hang) is **unavailable on live** — the sandbox blocks subprocess spawning, so bounded-per-sim in-process is non-negotiable (`../infra_optimization_plan.md`).
- **Source:** `../citadel_reference_spec.md` §7.6, §5.5; `configs/competition.json timingAndReplay`; `../mechanics_addendum.md` §C.

### A11. Value function design (the scoring head)
- **What:** Scores a post-action state from our perspective. Reference weights: `U = 100·(my_hp−opp_hp) + 1.0·(my_struct−opp_struct) + 0.5·(sat(my_sp)−sat(opp_sp)) + 0.5·(sat(my_mp)−sat(opp_mp)) + 25·Δbreaches + 2.0·(#upg_supports)·min(#my_mobiles,8)`.
- **When:** Inside the search only (a heuristic there). **Never** as a selection metric between agent versions (misspecified proxy — higher predicted value ≠ more wins; `game_theory.md` §7).
- **Counter:** Circular Goodharting if you tune the agent by maximizing its own sim-EV.
- **How-to:** **HP weight 100** (turn-100 tiebreak). **Structure value = defensive contribution, NOT refund** (refund biases toward liquidation): per-(type,upgraded) coefficient scaled by HP-fraction, halved if marked-for-removal — Wall **1.5/6.0**, Turret **4.0/12.0**, Support **0.5/10.0**. Walls raised 3× because a 1-turn sim understates their multi-turn tanking. `sat(x)` = linear to 10 then `10+10·ln(1+(x−10)/10)` — discourages hoarding past ~1 turn income. **Re-derive base coefficients from `cost·contribution` so they track config changes; keep HP=100 anchored** (`config_transfer.md` §2).
- **Source:** `../citadel_reference_spec.md` §7.3; `reference/clones/CitadelTerminal/algos/oracle_pure/oracle_core/value.py`.

---

## B. Offensive heuristics

### B1. Scout / ping cannon (corner rush)
- **What:** A walled *channel* funnels a huge single-turn burst of Scouts (1 MP, 15 HP, speed 1.0) into one corner; wall geometry protects your scouts while mass overwhelms one point. Overkill is wasted (a 20-dmg upgraded Turret kills exactly one 15-HP Scout/frame), so **stacking is the whole point** — you trade cheap bodies for the turret's single-target-per-frame bottleneck.
- **When:** The banked turn — fire when MP affords the scouts needed to survive the danger zone. Math: vs one upgraded Turret on a 7-tile danger path you lose ~7 scouts, so a 10-scout rush lands ~3. Best when the enemy has **sparse turret coverage on your chosen side.** Late-2019 consensus: most top algos were disguised ping cannons ("lock the middle, play the sides").
- **Counter:** (a) reactive corner defense before the channel grows unbreakable; (b) **Interceptors as a body-wall** (40 HP soaks the wave, C9); (c) **redirection** walls (C2) that bend the lane back through your killzone.
- **How-to:** `Terminal-Live-Citadel` spawns from `[13,0]`/`[14,0]` (requests 1000; engine caps to affordable MP), Support block behind, ~every-3rd-turn cadence so MP banks between shots; spawn side by `least_damage_spawn_location()` (B10).
- **Source:** `../meta.md` A1; [Tips on countering ping cannons](https://forum.c1games.com/t/tips-on-countering-ping-cannons/732) `[UNVERIFIED-snippet]`; [Disguised Ping Cannon Meta?](https://forum.c1games.com/t/disguised-ping-cannon-meta/1446) `[UNVERIFIED-snippet]`.

### B2. Demolisher / EMP line (attrition breach)
- **What:** Use the Demolisher's long range (4.5) + high structure damage (8) to sit **outside turret range** (2.5/3.5) and chew the enemy front wall line, opening a breach without return fire. Walls are a **pathing barrier** (not LoS) so the Demolisher stops short in your own territory and fires from beyond the enemy's reach.
- **When:** Bank 2–4 turns for a 4–8 unit volley (3 MP each). Best vs a stationary front line. `LyndonFan` triggers a Demolisher attack only when it detects `>10` enemy stationary units in front rows (y=14,15); else scouts.
- **Counter:** (a) **keep valuable Turrets/Supports out of the front rows** so the line can't outrange them — the depth-stagger (C4); (b) Interceptors to body-block the slow (0.5) Demolishers; (c) reactive turret rebuild at the breach column. Math: each in-range frame deals 8; a 60-HP base Turret dies in 8 frames, 100-HP upgraded in 13.
- **How-to (snorkeldink funnel, verified in code):** wall/support line on row 13 with a preset gap; a boolean `is_right_opening` picks the weaker enemy side (scored by `filter=1, destructor=6` badness pts) and reconfigures wall+lane each turn; then `attempt_spawn(EMP, [4,9] or [23,9], 1000)` funnels the volley through the open side. `save_cores` skips defense to bank for the push.
- **Source:** `../meta.md` A2; `reference/clones/terminal-c1/snorkeldink-v3-3/{algo_strategy,adaptive_opening,defence}.py`; [Griffin Keglevich/Team 6](https://medium.com/terminal-player-strategies/the-terminus-of-our-terminal-strategy-19c96da2acf5); [Countering enemy's EMP](https://forum.c1games.com/t/countering-enemys-emp/431) `[UNVERIFIED-snippet]`.

### B3. Interceptor screen (offensive escort tank)
- **What:** Interceptors (40 HP, dmg 20 vs mobile, **0 vs structures**, range 4.5, speed 0.25) tank turret fire ahead of a scoring wave, or clear the enemy's mobile screen. In the enumerator, launched from **off-axis / outer** launchers to screen flank rushes.
- **When:** As part of an escort (B9) or to trade into enemy interceptors before a scout push. Cheap (1 MP).
- **Counter:** **Upgraded frontline Turrets** — interceptors die before they intercept (Lostkids: "our interceptor defense is weak against upgraded frontline turrets"). They cannot open walls (0 structure dmg), so a pure interceptor push accomplishes nothing offensively vs structures.
- **How-to:** Enumerator atom `int{n}@{launcher}` for n∈{1,2,3,max} from `LAUNCHERS_OFFAXIS/OUTER/FAR`. Slow speed = many turret volleys absorbed per tile (a feature when tanking).
- **Source:** `reference/clones/CitadelTerminal/.../enumerator.py:554-573`; `../meta.md` A4,A6; [Lostkids README](https://github.com/nknguyenhc/Terminal-Lostkids).

### B4. Self-destruct breaching (deep trap bomb)
- **What:** A mobile that finishes navigating **without reaching its target edge** and has taken **≥5 steps** deals its `selfDestructDamage` (Scout 15, Demolisher 5, **Interceptor 40**) to every enemy unit within range 1.5 (enemy-only, no friendly fire). A trapped Interceptor deep in enemy lines is a **40-damage AOE bomb** — brutal vs dense turret/support clusters.
- **When:** Intentional dead-end pathing. Classic setup: wall off a path, opponent builds around it, you **remove the wall mid-deploy** so pathing changes and the unit enters a dead-end past 5 tiles.
- **Counter:** Don't cluster low-HP structures (esp. base Supports, HP 1) in a reachable dead-end; keep pathing from terminating deep in your base.
- **How-to:** A stuck unit self-destructs in system-step 6 **and still fires its normal attack in step 7** the same frame (hp set to 0 but not `breached`). The SD tile falls out of the idealness search automatically (A2). Requires `steps_taken≥5` or the unit is wasted (0 AOE).
- **Source:** `../citadel_reference_spec.md` §3.5, §4.5; `../mechanics_addendum.md` §A4; [self-destruct-question/1101](https://forum.c1games.com/t/self-destruct-question/1101) `[UNVERIFIED-snippet]`.

### B5. Wave-splitting / multi-batch (two-prong)
- **What:** Split MP across two launchers/batches in one turn — both center tiles, or corner+corner — so the defender can't concentrate all turret fire on one lane, and so a small first batch "clears the path" (soaks self-destructs / triggers reactive builds) for a following larger batch.
- **When:** vs defenses that hard-commit to one side; vs reactive bots. Lostkids uses **dual batches** vs non-redirecting defenses, **single batch** vs wall-redirect defenses.
- **Counter:** Interceptor walls / redirection (C2) that funnel both prongs into the same killbox; a defender that reads the split and blocks the weaker prong.
- **How-to:** Enumerator atoms `twoprong{n}each` (`[13,0]`+`[14,0]`) and `wide{n}each` (`[3,10]`+`[24,10]`). Lostkids v1 layers `[16,2]×6, [15,1]×4, [14,0]×rest` as a staggered same-side column when its scoring hole is closed.
- **Source:** `reference/clones/CitadelTerminal/.../enumerator.py:595-627`; `reference/clones/Terminal-Lostkids/python-v1/algo_strategy.py:140-154`; `../../reference/oss_catalog.md` §3.

### B6. Shielded scout caravan (support corridor) [SHIELD-VARIANT]
- **What:** Stack 3–4 **upgraded** Supports on the back row so a scout column in their range-7 aura gains `1+0.7·y` shield **per support** (once per support-mobile pair, unbounded across different supports). At y=13 that's **~10.1 shield/support** → 4 supports ≈ **+40 shield per Scout**, turning 15-HP Scouts into ~55-HP tanks. The best SP-to-damage conversion in the game once amortized.
- **When:** Mid-game after ~32 SP (4×(4+4)) for the block; it then subsidizes every wave. High-value archetype in the live shield config.
- **Counter:** **Kill the Supports early** — base Support HP is **1** (one-shot), upgraded 40 HP; an early Demolisher strike un-shields all follow-up waves. Also wall your supports or they die to any stray scout.
- **How-to:** Back-row block e.g. `[[12,13],[13,13],[14,13],[15,13]]` upgraded, wall row in front. Value function rewards it via `support_shield_synergy` (A11). **[ECON-VARIANT]:** under season-5 economy-Support this archetype is **dead** (shields off) — Support = +1 MP/round, +2 SP/round upgraded (D4). Gate on `support.shield_per_unit > 0` (`config_transfer.md` §3).
- **Source:** `../live_config.md`; `reference/clones/CitadelTerminal/CLAUDE.md` note 4; `../citadel_reference_spec.md` §3.3.

### B7. Corner/edge rushing + adaptive side-opening
- **What:** Attack the corner the static defense can't reprioritize; each turn pick the **weaker enemy side** and open your own wall toward it so your rush exits on the soft side.
- **When:** vs static mazes / fixed-order builders; the canonical maze counter.
- **Counter:** Reactive corner defense that detects the channel; redirection walls that make the "open" side a longer killbox.
- **How-to (verified):** snorkeldink recomputes `should_right_be_open` every 4th turn by summing weighted enemy structures per side; Lostkids v1 reads turret counts in `on_action_frame` (`left_count>=4 or right_count>=4` → attack the emptier side, `should_attack_left = right_count-left_count>1`). Mirror all coords `[x,y]→[27-x,y]` on side flip.
- **Source:** `reference/clones/terminal-c1/snorkeldink-v3-3/adaptive_opening.py`; `reference/clones/Terminal-Lostkids/python-v1/algo_strategy.py:222-258`; `../../reference/oss_catalog.md` §techniques 4.

### B8. Attack-timing off MP curves (banking cadence)
- **What:** Because MP income is tiny (`1+floor(turn/5)`) and decays 25%/turn, a meaningful wave requires **banking across multiple turns** — but every held turn loses 25%. The central per-turn decision is **bank vs commit**: fire the turn banked MP crosses the threshold to survive the *predicted* defense, not before.
- **When:** Buckets: turns 0–4 →1 MP/turn, 5–9 →2, 10–14 →3… Most algos plan a first real attack around turn 5–7; cadence commonly every 2–3 turns.
- **Counter:** An opponent MP-timing predictor (A4) that forecasts your crossing turn and pre-builds. Over-banking self-counters via decay.
- **How-to:** Track exact MP with the engine formula (bucket boundaries are one turn **earlier** than `1+turn//5` — use `1+((turn+1−5)//5+1)`). Lostkids AET fires only at `my_MP≥17`; v1 attacks at `MP≥14`, pre-opens walls at `MP≥9`. **In a search agent this is emergent** (hold-all-MP is a candidate; A3). Express thresholds as "waves-worth of MP", not absolute (`config_transfer.md` §2).
- **Source:** `../live_config.md`; `../citadel_reference_spec.md` §5.2; `reference/clones/Terminal-Lostkids/python-2l-aet/algo_strategy.py:380-392`.

### B9. Escort (Demolisher + Interceptor push)
- **What:** Demolishers break the wall while Interceptors screen/tank turret fire — a banked multi-unit push (Demolishers 3 MP + Interceptors 1 MP).
- **When:** vs wall-heavy fronts where you need both wall-breaking and body-tanking.
- **Counter (known failure mode):** **Upgraded corner Turrets kill the escort before the wall opens.** Lostkids explicitly *abandoned* demolisher-escort: "demolishers are still destroyed by upgraded turrets at the sides before they can open the walls." Plan around enemy corner turrets or don't run it.
- **How-to:** Enumerator `mix{demo}d+{scout}s@launcher` (1–2 demo + 4–8 scouts) as the search-discoverable version.
- **Source:** `../meta.md` A6; `reference/clones/CitadelTerminal/.../enumerator.py:575-593`; [CMU Team 17](https://medium.com/terminal-player-strategies/cmu-team-17-terminal-strategy-e0adc7f387f9); [Lostkids README](https://github.com/nknguyenhc/Terminal-Lostkids).

### B10. Misdirection-clear & least-damage spawn selection
- **What:** (a) When the enemy places a single misdirecting wall at their edge corner (`[0,14]`/`[27,14]`) to bend your path, fire **one throwaway batch** to clear it before the real wave. (b) Always choose the spawn tile that **minimizes simulated damage taken** along the resulting path.
- **When:** (a) when `is_enemy_edge_misdirecting`; (b) every attack.
- **Counter:** Multi-layer misdirection the throwaway can't clear in one batch.
- **How-to:** Lostkids AET: `if is_enemy_left_edge_misdirecting: ping_one_batch([23,9])` before the main rush. `least_damage_spawn_location()` simulates each candidate edge tile.
- **Source:** `reference/clones/Terminal-Lostkids/python-2l-aet/algo_strategy.py:146-150, 324-342`; `../meta.md` A1.

---

## C. Defensive heuristics

### C1. Corner anchoring
- **What:** Strong (upgraded) Turrets at back corners `[0,13]`/`[27,13]` (or inner `[1,13]`/`[26,13]`) covering the literal breach tiles where scouts hit your edge, walls angled to funnel attackers through their coverage. The proven default skeleton.
- **When:** Turn-0 foundation of nearly every defense. `INNER_CORNER_TURRETS` "MUST appear early in templates that claim to be real defense" — they intercept the corner-breach path scouts walk around interior defense.
- **Counter:** Demolisher-walls at range 4.5 chew the corner from outside turret range → pair with depth-stagger (C4). Corner rush that overwhelms one corner before you reinforce.
- **How-to:** Enumerator atoms `OUTER_CORNER_TURRETS [(0,13),(27,13)]`, `INNER_CORNER_TURRETS [(1,13),(26,13)]`, `ANCHOR_TURRETS [(11,11),(13,11),(14,11),(16,11)]`. **Upgraded Turret (20 dmg, range 3.5, 100 HP, 6 SP) is the universal counter** to escorts/interceptors — prioritize. Solve placement from `turret.attack_range`, not fixed tiles (`config_transfer.md` §2).
- **Source:** `reference/clones/CitadelTerminal/.../enumerator.py:59-76`; `../meta.md` §2.

### C2. Funnel / kill-box geometry (horizontal wall, two-entrance)
- **What:** A horizontal wall with **2 entrances**; geometry maximizes turret exposure for anyone reaching the edge. Entrances **open when attacking, close when defending** ("when the entrances are closed, one batch of scouts is not enough to get through"). Center heavily turreted so center attacks redirect into the killzone. The 3rd-place APAC (Citadel) core.
- **When:** The default scaling defense; strongest vs single-batch scout spam and ping cannons.
- **Counter:** (a) **same-side attack while their entrance is open**; (b) demolisher range attacks that never enter the corridor; (c) mass-scout on a **different** corridor forcing them to re-open.
- **How-to (Lostkids v1, verified):** `cover_up()` places blocking walls at both base entries (`[bottom_x−2,12]` scanning from x=4 and x=23), tracked in `self.blockages`; `remove_blockages()` opens the attack-side entrance the turn before attacking (`is_attacking_next_turn` at MP≥9). Refined "Python-2L-AET" = V-shape 2-layer wall with 3 upgraded Turrets near each edge.
- **Source:** `reference/clones/Terminal-Lostkids/python-v1/algo_strategy.py:125-199`; `../meta.md` A5.

### C3. Serpentine maze (the 9-11-13 sawtooth)
- **What:** Walls laid in a diagonal serpentine (rows y=9/11/13) force enemy mobiles onto a long winding path maximally exposed to your turrets, while your EMPs hit the enemy front line without taking damage. The dominant classic-era defense.
- **When:** Slow-scaling attrition win. AdrianMargel's **sawtoothV2** won the CB challenge **non-adaptively** (same build every game, ≤92 cores); 4 of top 8 there were mazes.
- **Counter:** (a) **corner rush before the maze completes** (B7); (b) one-sided EMP spam it can't reprioritize; (c) multi-batch scout spam that outpaces rebuild.
- **How-to:** Diagonal wall rows; spawn as many EMPs on a single corner tile (e.g. `[24,10]`) as MP affords each turn. *(Exact wall list is a cached forum snippet — `[UNVERIFIED-snippet]`.)*
- **Source:** `../meta.md` A3; [Regarding Maze Algos](https://forum.c1games.com/t/regarding-maze-algos/472) `[UNVERIFIED-snippet]`; [CMU Team 17](https://medium.com/terminal-player-strategies/cmu-team-17-terminal-strategy-e0adc7f387f9).

### C4. Depth-staggered turrets vs demolisher range (the anti-EMP geometry)
- **What:** Because Demolishers outrange turrets (4.5 vs 2.5/3.5), any high-value Turret/Support in the **front rows (y=12–14)** gets chewed from outside its own reach. Stagger valuable defenders **deeper** (behind a wall row) so the demolisher line eats only cheap disposable front Walls while deeper turrets still fire once mobiles path in.
- **When:** Whenever the opponent runs a demolisher line (B2) — **the diagnosed leak that cost us games** (`../../STRATEGY_LOG.md` #3). **Gate on the config predicate** `turret_upg.range < demolisher.range`; if an event buffs turret range past demolisher range the stagger (and its SP cost) auto-disables (`config_transfer.md` §3).
- **Counter (to over-staggering):** Pull turrets too deep and scouts breach the front before turrets engage — balance via funnel path length.
- **How-to:** Front row = upgraded Walls (200 HP, cheap sponge); Turrets at y≤11 behind them, upgraded for range 3.5 to reach the funnel. The exact target of the MAP-Elites flank-hardening (A9). Demolisher needs 8 frames to kill a 60-HP wall, 13 for a 100-HP upgraded turret — front walls buy time.
- **Source:** `../../STRATEGY_LOG.md` #3; `../discovery_methods_plan.md` §4-C, E5; `../meta.md` A2 counter.

### C5. Reactive rebuild (breach-point turrets)
- **What:** Record where the enemy scored (via `on_action_frame` breach events) and plant a Turret **behind that tile** next turn (`(x,y+1)`/`(x,y+2)`, side-aware).
- **When:** Baseline adaptive layer on any skeleton. Used by Terminal-Live-Citadel, LyndonFan, Team 6.
- **Counter:** Slow to adapt (you've already lost the HP). Beaten by **alternating attack sides** (defender builds where you *were*) or **back-to-back same-side** (you hammer faster than rebuild).
- **How-to (verified):** enumerator `defense:patch{k}` — for each recent breach `(bx,by)`, side-aware candidate `(bx±1, min(by+1,13))` / `(bx, min(by+2,13))`. Keep `on_action_frame` FAST (runs 100s×/turn) — record only, analyze in `on_turn`.
- **Source:** `reference/clones/CitadelTerminal/.../enumerator.py:435-454`; `../meta.md` §3.1.

### C6. Refund-and-reposition
- **What:** Mark a damaged/mis-placed structure for removal to refund SP (`0.9 × cost × currentHP/maxHP` base, 0.8 upgraded), then rebuild where the pressure is. Rotate turrets toward the attacked lane.
- **When:** When a turret is <~40% HP (refund becomes pitiful below that) or the opponent has clearly committed to one lane. Break-even: remove if HP > ~20% of max.
- **Counter:** Refund is **deferred** (base **2 turns** to remove, upgraded 3) — you cannot pivot in a single turn via remove-and-replace; a fast attacker punishes the gap. Upgrade-then-remove is lossy (0.8 vs 0.9).
- **How-to (verified):** Lostkids AET `refund_low_health_structures`: remove Turret at HP<0.3·max, Wall at HP<0.5·max. Enumerator `defense:refund{k}` removes the k most-damaged turrets (<0.4 HP). Don't over-liquidate — the value function deliberately uses defensive-contribution, not refund value (A11).
- **Source:** `../citadel_reference_spec.md` §5.3; `reference/clones/Terminal-Lostkids/python-2l-aet/algo_strategy.py:270-279`.

### C7. Support / shield placement (back row) [SHIELD-VARIANT]
- **What:** Place Supports (upgraded) on protected back rows (y=10–11 behind the wall row) to shield your outgoing waves. Defensive-adjacent: hardens offense; the upgraded 40-HP body persists.
- **When:** Once you can afford them and have a wall row to protect them (base HP 1). Best paired with the scout caravan (B6).
- **Counter:** Early Demolisher strike on the fragile support block; don't build Supports without walls.
- **How-to:** Enumerator `SUPPORTS_BACK [(12,11),(15,11),(13,10),(14,10)]` (protected by wall row at y=12). Upgraded shield range 7 reaches the scout column's exit lane. **[ECON-VARIANT]:** in season-5, place economy Supports for +1 MP / +2 SP-upgraded per round instead (D4). Gate on `support.shield_per_unit > 0`.
- **Source:** `reference/clones/CitadelTerminal/.../enumerator.py:86-87`; `../citadel_reference_spec.md` §3.3.

### C8. Edge-blocking walls (open/close entrances)
- **What:** Two-wall plugs at your spawn-edge corners (`[[0,13],[1,13]]` / `[[27,13],[26,13]]`) that close when defending a scout rush and open (marked-for-removal) when you want to attack that side. Optionally upgrade the plug when the enemy has high MP.
- **When:** Close when `enemy_MP ≥ block_threshold` and both edges open; when both open + enemy likely to ping, **randomly close one** (don't split interceptors across both).
- **Counter:** Demolisher clears the plug from range; a persistent rush forces you to keep SP tied up re-walling.
- **How-to (verified):** Lostkids AET `block_left/right_edge`: spawn WALL at the 2 tiles, `attempt_upgrade` if `enemy_MP > UPGRADE_EDGE_WALL_THRESHOLD(15)`, and immediately `attempt_remove` (ready to re-open). ⚠️ **never wall your own spawn diagonal** if you plan to spawn there next turn.
- **Source:** `reference/clones/Terminal-Lostkids/python-2l-aet/algo_strategy.py:62-73, 215-254`.

### C9. Interceptor stall defense
- **What:** Deploy disposable Interceptors (40 HP, 20 dmg, cannot hit structures) as bodies to destroy an incoming mobile wave, buying time and preserving edge HP while you out-economy. Reactive — spent the turn the enemy attacks (no banking).
- **When:** vs scout spam, especially pre-turn-5 when interceptor-stall is often optimal. Number scaled to enemy MP: `max(enemy_MP/4, 3)` (Lostkids), capped ~2/turn (Terminal-Live-Citadel).
- **Counter:** **Upgraded frontline Turrets** destroy interceptors before they intercept; EMP/Demolisher line (interceptors can't stop a wall-eater); over-committing loses on tempo (you never score).
- **How-to (verified):** Lostkids AET spawns at `DEFENSE_INTERCEPTOR_LOCATION_LEFT/RIGHT [4,9]/[23,9]` when the enemy edge is open and it chooses interceptor-over-wall. Choose the side with fewer enemy interceptors.
- **Source:** `../meta.md` A4; `reference/clones/Terminal-Lostkids/python-2l-aet/algo_strategy.py:310-323, 361-368`; [Lostkids README](https://github.com/nknguyenhc/Terminal-Lostkids).

### C10. Asymmetric crumple zone / adaptive side reinforcement
- **What:** Build strong on one side, minimal on the other, watch where the opponent commits, then reactively build against their path. Very SP-efficient if you read well.
- **When:** vs readable opponents; when SP is scarce (live economy) and you can't afford symmetric coverage.
- **Counter:** Gives away games if you misread; a two-prong/wide split (B5) punishes the empty side before you reinforce.
- **How-to:** Left/right-heavy enumerator atoms (`defense:left_heavy` = `[(7,9),(8,11),(4,11),(1,13),(11,11),(13,11),walls]`, mirror for right); classify the opponent's attack-side concentration over a rolling window and reinforce the pressured lane.
- **Source:** `reference/clones/CitadelTerminal/.../enumerator.py:327-341`; `../citadel_reference_spec.md` §7.5 (classifier + funnel_detector).

### C11. Wall-as-pathing-barrier + damage sponge (double-layer keep)
- **What:** Walls give no LoS shielding; their value is (a) **pathing barrier** (force attackers onto long killzone paths / stop demolishers short) and (b) **damage sponge** (a 60-HP wall absorbs ~30 scout hits ≈ 2 turret-turns saved; a 200-HP upgraded wall ≈ 10 turret-turns). Double-layer "keep" = two wall rows (y=12 and y=10) with upgraded Turrets sandwiched inside.
- **When:** Mid-game once you have 8+ SP/turn; the reason the value function raised wall coefficients 3× (A11).
- **Counter:** Expensive (20–30 SP); demolishers chew it from range (pair with C4); scouts can slip a single-entrance keep if turrets are overwhelmed.
- **How-to:** `WALL_ROW_Y12 = walls x∈[2,26]\{12,15}` with **launch gaps** at x=12,15 so your mobiles exit; `EDGE_WALLS [(2,13),(25,13),(4,13),(23,13)]`. Upgrade the wall row only after the turrets behind it exist.
- **Source:** `reference/clones/CitadelTerminal/.../{enumerator.py:78-83, value.py:56-81}`.

---

## D. Economy

### D1. MP banking vs decay tempo (the central per-turn lever)
- **What:** MP is **use-it-or-lose-it**: 25% of unspent MP decays each turn *before* income. Banking 8 MP → 6 → 4.5 → 3.4 over 3 turns. The tempo clock forces spend-or-pay-compounding-tax; the bank-vs-commit decision dominates the live-economy meta.
- **When:** Every turn. Bank only until the wave crosses the threshold to survive the *predicted* defense (A4), never "for a big play later" open-endedly.
- **Counter:** An opponent that predicts your bank-crossing turn and pre-builds. Over-banking self-counters via decay.
- **How-to:** In a search agent, `hold-all-MP` is always a candidate so the optimum bank horizon is emergent (A3). Value function saturates resource value past ~1 turn of income to discourage hoarding. Restore-phase order: **decay first (`mp*0.75` round01), then income.** Derive the bank horizon from `bitDecayPerRound`, not a fixed cadence (`config_transfer.md` §2).
- **Source:** `../live_config.md` §1; `../citadel_reference_spec.md` §5.1-5.2.

### D2. SP allocation across build / upgrade / expand
- **What:** With `startingCores 8`, `+4/round`, the SP economy is **tight** — a frugal build order is mandatory. Concrete priority: if opponent visibly weak + MP≥10 → attack; elif SP≥6 and a critical turret can upgrade → **upgrade the turret**; elif SP≥4 → plug a reactive hole; else save.
- **When:** Every turn. Early: banking / minimal anchor. Upgrades are unusually strong this config (turret 3.3× dmg + 2× range area; support shield synergy).
- **Counter:** Over-investing one axis (all-turrets → demolishers outrange; all-supports → they die HP-1; sprawl → economy too tight to sustain).
- **How-to:** Build order = a priority-ordered `(unit,x,y,upgrade)` list placed greedily while SP allows (`min_sp_to_save` reserve). This ordered list is exactly the G5 vector CMA-ES/MAP-Elites tunes (A8,A9). **Express as FRACTIONS of SP** (`f_turret`, `f_wall`, `f_econ`, `f_upg`), not dollar amounts, so it transfers (`config_transfer.md` §2).
- **Source:** `../live_config.md`; `reference/clones/Terminal-Lostkids/python-2l-aet/algo_strategy.py:282-307`; `../discovery_methods_plan.md` §2 G5.

### D3. Breach economy (+1 SP per breach / the MP→SP flywheel)
- **What:** Every mobile that breaches the enemy edge = **1 HP damage + 1 SP to the scorer** (immediate, `metalForBreach:1`), credited at breach time. This makes even an unopposed 1-HP scout push **free structure income**, and makes leaking HP a **compounding** economic loss (it funds the opponent's next turret). "Letting scouts through is a bigger economic loss than it looks."
- **When:** Always factor into attack EV — the SP payoff can justify a small push scoring even 1 HP. And into defense — ceding 1 HP sometimes beats over-committing, but leaks compound.
- **Counter:** ⚠️ `coresForPlayerDamage` (legacy key, value 1.0 in config) is **deprecated / NOT applied** by the post-season-5 engine — do **not** double-count a separate per-HP bonus. **Credit SP once per breacher only** (`../citadel_reference_spec.md` §5.4 GOTCHA #1).
- **How-to:** Sim credits owner SP in the breach system (step 5) immediately, then round01; not next-turn.
- **Source:** `../citadel_reference_spec.md` §3.4, §5.4-5.5; `../mechanics_addendum.md` §A2.

### D4. Support economy tempo (the Encryptor→Factory line) [ECON-VARIANT]
- **What:** Under the season-5 economy-Support config, invest SP into Supports (+1 MP/round base, +2 SP/round upgraded) to out-scale, then convert surplus into a bigger late burst. Became *the* centerpiece in S7 as the Factory (30 HP, cost 4, +1 MP, +1 SP upgraded).
- **When:** **Only under the economy-Support ruleset** (`shieldRange 0`). Confirm Day-0 (`json.loads(replay.readline())['unitInformation']`). Under the **live shield config this is inactive** — Support shields instead (B6/C7).
- **Counter:** Rush/aggression before the economy compounds denies the scaling payoff.
- **How-to:** S7 example: "Demorf" beat a defensive rival by EMP-breaching a weak corner + **upgraded factories for more cores**. Build a Support only if lifetime payback `generatesResource · E[turns_left] > cost_sp` — one derived rule that flips it on for S5/S7 and off for Citadel (`config_transfer.md` §3).
- **Source:** `../meta.md` A7, §4; `../mechanics_addendum.md` §A1, §D; [S7 Config Discussion](https://forum.c1games.com/t/season-7-config-discussion/1772) `[UNVERIFIED-snippet]`.

### D5. Upgrade marginal-value & refund break-even (SP micro-economics)
- **What:** The **Wall upgrade is the best HP/SP in the game** at the margin: base 60 HP/SP → the +2 SP upgrade adds 140 HP = **70 HP/SP marginal** (given you were building the wall anyway). Turret upgrade ≈ 3.3× damage + 2× range area for +4 SP. Refund = `0.9(base)/0.8(upg) × cost × currentHP/maxHP`.
- **When:** Prefer upgrading a wall you already own over a second turret when you need durability; upgrade key corner turrets first for the range/damage jump that counters escorts.
- **Counter:** ⚠️ **Support upgrade cost is contested — a Day-0 item.** `competition.json` says **+2 SP**; the reference's copy-then-patch loader claims the live engine omits the key → inherits base **+4 SP**. **Resolve empirically Day-0** (upgrade a Support in a scripted match, read SP deducted). Wall (+2) and Turret (+4) are unambiguous.
- **How-to:** Route resource mutations through one `round01` helper (f32). Refund break-even: HP > ~20% of max. Compute upgrade-vs-build as marginal `ΔEV/SP` from config deltas so it auto-handles a config where the turret upgrade is a spike vs marginal (`config_transfer.md` §2).
- **Source:** `../citadel_reference_spec.md` §5.3, §10.1; `configs/competition.json`; `../mechanics_addendum.md` §A5 (notes the two sources disagree — verify).

---

## The Rock-Paper-Scissors table (encode into strategy selection)

*Canonical home for the RPS graph — referenced from `game_theory.md` §7 (non-transitivity/evaluation) and `../meta.md` §2. This is why "find the one best algo" is a category error and why you need a strategy SET + gated mixing.*

| Strategy | Beats | Beaten by |
|---|---|---|
| Single-batch scout spam | thin/single-layer walls | wall-funnels (C2), Interceptors (C9) |
| Multi-batch scout / ping cannon (B1,B5) | single-layer walls, thin mazes | Interceptor walls, reactive corner turrets (C1,C5) |
| Interceptor stall (C9) | scout spam | **upgraded frontline turrets**, EMP/Demolisher lines (B2) |
| EMP/Demolisher line & escort (B2,B9) | wall-heavy / maze fronts | **upgraded corner turrets outside its lane**, depth-stagger (C4) |
| Static maze / sawtooth (C3) | the field, by attrition | specific-corner rushes (B7), one-sided EMP spam it can't reprioritize |
| Redirection (wall off the edge) (C2) | scout spam / ping cannons | rarely used historically → under-countered |

**Recurring universal counter:** upgraded frontline/corner Turrets (6 SP: dmg 6→20, range 2.5→3.5, HP 60→100) beat BOTH interceptor screens AND demolisher escorts — **the single highest-priority defensive tech.**

Sources: `../meta.md` §2; [Lostkids README](https://github.com/nknguyenhc/Terminal-Lostkids); [Regarding Maze Algos](https://forum.c1games.com/t/regarding-maze-algos/472) `[UNVERIFIED-snippet]`.

---

## Provenance & verification

- **Unit/config numerics** are from `configs/competition.json` (verified).
- **Search architecture, value weights, opponent-model injection, enumerator atoms** are read directly from `reference/clones/CitadelTerminal/algos/oracle_pure/oracle_core/{enumerator,value,opponent_model}.py` (top-5/1000 finisher, **unlicensed — behavioral reference, clean-room reimplement** per `../citadel_reference_spec.md` §9).
- **Offensive/defensive coordinates** for funnel/EMP/edge-block/interceptor are read directly from `reference/clones/Terminal-Lostkids/python-{v1,2l-aet}/algo_strategy.py` and `reference/clones/terminal-c1/snorkeldink-v3-3/*.py`.
- **Forum claims** (maze wall lists, ping-cannon meta, S7 deltas) are **cached snippets** (`forum.c1games.com` offline in 2026) — tagged `[UNVERIFIED-snippet]`.
- **Two live contradictions to resolve Day-0** (see `config_transfer.md` §5): the **shield-vs-economy Support** flag (B6/C7 vs D4) and the **Support upgrade cost** (+2 vs +4 SP, D5) — dump line-1 of a real event `.replay` and run one scripted `engine.jar` match.
