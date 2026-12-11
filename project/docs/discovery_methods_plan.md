# Strategy-Discovery & Experimentation Plan — Terminal

_Synthesis of six R&D findings (self-play/leagues, black-box opt, RL/MCTS verdict, search improvements, trustworthy fitness, autonomous grind) into one prioritized, brute-force-at-scale-but-fitness-gated plan. Grounded in `docs/citadel_reference_spec.md §7`, `STRATEGY_LOG.md #1-3`, `engine/{arena,slurm,cluster_run,harness,replay}.py`, `sim/`, and the reference `oracle_core/`._

## 0. BLUF — the one-paragraph thesis

The winning Terminal agent is a **pure 15 s search** whose behaviour is fixed by a **~25-35-dimensional config vector** (value weights, EV/commit discipline, enumeration caps, opponent-model priors, adaptive-gate thresholds — spec §7.3-7.5). "Brute-force at scale" therefore means **population/black-box optimization of that vector on the CPU cluster**, not deep-RL policy training. Every accept decision is **gated on `engine.jar` match-outcome fitness** against a diverse, partly-held-out, adversarially-stressed opponent field, both sides, with SPRT/Wilson confidence — **never** on the agent's own simulated EV, self-play Elo, or model likelihood. That last clause is the whole game: it is the transposition of the execution workflow **weco** death (a loop that optimized move-agreement, a proxy *anti-correlated* with ladder Elo). Terminal is structurally safer than Pokémon on exactly one axis — the true-physics oracle (`engine.jar`) is ours, deterministic, and unlimited — so **there is no excuse to gate on a divergent proxy pre-event**. The verdict on RL is a decisive **no** (one narrow yes: a supervised, non-neural opponent prior). Everything below is machinery for optimizing a **noisy, expensive, match-win-rate objective** cheaply without fooling ourselves.

## 1. The governing constraint — trustworthy fitness (read first)

Two kinds of "fitness" that must **never** be conflated:

- **Fidelity fitness** ("does the sim reproduce the engine?") — verifiable against ground truth, deterministic, **safe to hard-gate** (the 19-STRICT-column zero-error bar, spec §8.1). It is a *correctness gate, not a strategic proxy*.
- **Strategic fitness** ("is agent A stronger than agent B?") — knowable **only** from real-`engine.jar` matches vs a diverse field. Never the sim's EV, never self-play adjudicated by our own sim, never the value-function score.

**Three-tier hierarchy; a lower tier may never overturn a higher one:**

- **T0 — sim-adjudicated self-play** (cheapest, most gameable): *exploration only*. Rank thousands of candidates to shortlist directions. Weight in accept/reject = **0**.
- **T1 — engine-adjudicated matches vs the diverse pool** (primary pre-event gate): `arena.py` round-robin, `configs/competition.json`, both sides, N sized for CIs. **This decides keep/discard.** Dominant weight.
- **T2 — live event ladder** (true objective, event-time): judged on durable trend across reads. Overriding when available; recalibrate T1 against it the instant they disagree.

**Pre-event rule:** T0 explores → **T1 decides**. If T0 says "better" and T1 says "worse", trust T1. **This is the non-negotiable anti-Goodhart core.**

## 2. What we optimize — the search-config vector (not a neural policy)

Pulled straight from spec §7.3-7.5 and the `oracle_core/` reference, grouped because each group wants a different optimizer:

| Group | Params | Type / dim | Optimizer |
|---|---|---|---|
| **G1 Value weights** | struct coeffs (Wall 1.5/6, Turret 4/12, Support 0.5/10), breach 25, support-synergy 2.0, resource 0.5, `sat()` knee. **HP=100 anchored** by the turn-100 HP tiebreak. | continuous ~8-12 | **CMA-ES** |
| **G2 Commit/EV discipline** | `sat()` shape (hoard-vs-strike lever), depth-2 blend 0.6/0.4, bank threshold | continuous ~3-5 | CMA-ES / BO polish |
| **G3 Enumeration budget** | `max_plans=2500`, `phase2_top_n=30`, `k_opp`, batch/wall-k sets | mixed int, 15 s tradeoff | coarse grid / LHS |
| **G4 Opponent model** | prior temperature, posterior-dominance count, funnel trigger (6/12), classifier cutoffs (0.6/0.4), injection set | mixed, overfit-prone | grid + **hard gate, tune LAST** |
| **G5 Defense structures** | build-order = ordered `(unit,x,y,upgrade)` list; maze bitmask; template portfolio | combinatorial, huge | **GA + MAP-Elites (QD)** |

**Prerequisite (build first):** centralize *every* behavioural constant into a single `params.json` the agent reads at load, stamped into each match dir exactly like `harness.py` stages `game-configs.json`. The optimizer needs one file-driven knob surface.

## 3. RL-vs-search verdict — decisive NO (one narrow YES)

**NO to full RL as the primary agent** (AlphaZero self-play, Deep-CFR, deep value/policy nets). This is not first-principles hand-waving — it is direct competition-grade precedent:

- **Team 6 (2nd at a live event) built a PPO policy net, found the action space "way too vast to train in reasonable time", compressed it toward heuristics, concluded "our model is only good insofar as our heuristics are", and pivoted to a pure heuristic sim+search.** Our own `docs/meta.md §3`: "ML/RL reached mid-ladder at best." Every winning era shipped defensive skeleton + fast custom sim + opponent predictors + shallow search. Multiple public RL-for-Terminal repos exist; **none produced a documented competitive agent.** The empirical prior on "RL beats search in Terminal" is strongly negative.
- **Structural mismatch:** simultaneous-move, imperfect-info at commit; the 28×28×type×upgrade action space is exactly what killed Team 6's net. AZ wants perfect info; Deep-CFR converges only to the Nash of an *abstracted* game whose chance node (opponent type) is the very thing we're modeling.
- **Resource reality:** CPU cluster (great for sims/sweeps, mediocre for deep-net training), **no GPU at inference** (any net must be tiny/numpy to co-exist with thousands of 15 s-budget sims), ~1 week to event, config re-tweaks day-0 forcing re-validation. Every hour on RL is an hour off the thing that demonstrably wins.

**YES, narrowly, to exactly ONE cheap learned component** (and it is *not* "RL"): a **supervised opponent prior** — a frequency histogram over spawn signatures bucketed by `(turn_band, opp_mp_band, our_mp_band, breach_band)` + live Bayesian posterior + **adversarial injection** — paired with a **deterministic exact MP-timing predictor** (bookkeeping, not ML). Self-generate the prior now on the cluster; refit on our own ranked replays daily at the event. This is histogram counting + a threshold: no net, no GPU, robust. **It gates/feeds the search; the search still decides** (spec §7.5: "the model only gates and the search decides" is why adaptation added wins with zero regression).

**One CFR idea worth stealing cheaply (no training):** at the commit step, instead of pure argmax-EU, optionally solve the small top-K×K payoff matrix (defenses × sampled replies, already sim-scored) for a maximin/regret-matching mix — microseconds, tabular. **Gated** (§4-D5), default argmax.

**DEFERRED / optional (build only if measured):** a tiny linear/GBT **learned value as the phase-1 *culler* only** (labels from sim rollouts, gated on ladder win%, byte-identical fallback to sim-culling) — and *only* if single-machine phase-1 sim-culling is proven the binding inference bottleneck.

## 4. The method menu — each with leverage / effort / verdict

### A. Trustworthy-fitness measurement layer — **DO FIRST (highest leverage, lowest effort, zero downside)**

Pure measurement upgrade on the existing `arena.py` win-matrix; unblocks every honest accept decision and can run before the sim even lands.

- **Nash-averaging / mElo skill** replaces raw Elo as the acceptance metric. Elo is *incoherent on non-transitive games* — it ranks rock above the scissors that beats it and inflates when you beat redundant weak bots. Nash-averaging scores an agent by its payoff under the unique max-entropy Nash of the antisymmetric log-odds matrix — **invariant to redundant/weak agents and to cyclic structure**. `mElo` captures the cyclic component Elo misses. (~150-250 LOC, reuses the matrix already computed.)
- **SPRT / GSPRT accept-or-reject gate** (the Stockfish fishtest mechanism): `H0: cand ≤ champ`, `H1: cand ≥ champ + δ`, `α=β=0.05`; running log-likelihood-ratio, **stop as soon as it crosses** — few games kill bad configs, more confirm good ones.
- **CRN / paired comparison:** fixed shared seed sets + both sides (`arena.py build_pairs`) so candidate A and B face identical opponents/seeds — removes most side-bias and matchmaking noise before spending an extra game.
- **Held-out validation split + adversarial archetype suite:** partition opponents into TRAIN (mine losses, iterate) and VALIDATION (touched only at the final gate). Thicken both with config-perturbed OSS variants, fresh OSS clones, and **our own accepted prior versions as a self-generated diversity ladder**. Build a scripted stress suite spanning the `meta.md §2` RPS corners (scout-cannon, demolisher-line, interceptor-stall, funnel+killbox, redirection-wall, economy-tempo) + the reference's injected extremes. **Require no single archetype hard-counters us.**
- **Exploitability proxy** = win-rate of the best exploiter we can evolve vs the champion (want it *falling*).
- **Sim drift monitor:** for every engine sparring match, replay the per-turn `(board,deploys)` through the sim and diff the action-phase outcome; rolling drift metric; **if drift rises, freeze evolution and re-validate.**

**Verdict: build now, in parallel with the sim.** It is the gate everything else passes through.

### B. Search-core correctness fixes — **DO SECOND (very high leverage, low-med effort, bounded downside)**

The sim is **deterministic** given `(our_plan, opp_plan)` (spec §6.4), so each turn is *exactly a matrix game* `M[i,j]=value(sim(row_i,col_j))` with zero per-cell noise. All "EV variance" is *sampling* variance over opponent columns. The shipped search gets two things subtly wrong; both are pure re-rankings (byte-identical off-target) that improve **every turn**:

1. **CRN + sequential-halving best-arm allocation** (replaces the phase-1/phase-2 scheme). Two real defects in `search.py`: (a) **anti-CRN sample handoff** — phase-1 and phase-2 draw *separate* opponent columns (L239-247), injecting selection noise at the cull boundary; since cells are deterministic, all candidates must be scored on an *identical* column set so differences are paired and shared randomness cancels; (b) **max-of-noisy-means "winner's curse"** — argmax over ~2500 means each from k=3-6 columns crowns the luckiest estimate, not the best true EV. Fix: one CRN-fixed ordered column set; start all candidates at 1 column, keep top half, double survivors' column budget, repeat to deadline; cache `M[i,j]` cells so nothing is re-sim'd. Parameter-free, near-optimal fixed-budget best-arm ID. **~60 lines, touches only the scoring loop.**
2. **Predicted opponent *defense* board + 2-3-iteration double-oracle BR columns.** `opponent_model.py` only ever materializes *mobile* ops — so we path our attacks against the opponent's *current* walls, not the defense they add *this same simultaneous turn*. This **over-values attacks and under-values banking** (Ryan Draves' "evaluate against the board you EXPECT"). Fix: emit a conservative predicted *structure* plan from the archetype classifier + forecast SP; evaluate offense against `current ∪ predicted` structures. Then a **double-oracle inner loop**: find our best row, find the opponent's best reply with their enumerator (value negated, already anti-symmetric), append it as a column, re-score, iterate 2-3×. Grows a tiny *relevant* restricted game instead of trusting a static prior.

**Verdict: these are correctness fixes, not tuning. Do them before optimizing knobs — they move the optimum, so any config tuned against the old algorithm would be re-tuned anyway.** Keep double-oracle to 2-3 iters; **skip full PSRO/RL here.**

### C. Black-box config optimization at scale — **THE FLAGSHIP BRUTE-FORCE (highest ROI on the board)**

Once the sim is parity-validated and the search core is fixed, optimize the config vector on the cluster:

- **CMA-ES over G1 value weights + G2 commit discipline** — derivative-free, self-adapts a full covariance (learns Turret-coeff × breach-weight interactions), robust on non-convex 5-40-dim noisy landscapes; the proven tool for evolving game-eval weights (Dragonchess 25-scalar vectors, Sparrow Mahjong). Population λ≈4+⌊3ln n⌋ (~10-14) is **embarrassingly parallel per generation** (one individual = one ladder eval = one cluster batch). Use re-evaluation / larger match-N per individual (or UH-CMA-ES) for noise, IPOP/BIPOP restarts to escape local optima. **This is the workhorse.**
- **MAP-Elites / Quality-Diversity over G5 defense structures, flank-hardened** — directly attacks the diagnosed leak (`STRATEGY_LOG #3`: snorkeldink grinds our right flank `(26,12)×18/(25,11)×17` because turret range 2.5/3.5 < demolisher 4.5). Behaviour dims: **(SP-fraction-on-flanks, #upgraded-turrets, entrance-count, center-vs-side bias)**; QD *illuminates an archive* and explicitly breeds/retains a **flank-hardened elite cell**. Output = a **portfolio** of templates the search/opp-model picks among — robust, not overfit to one bot. CMA-ME illuminates faster.
- **Successive-halving / Hyperband allocation** across a GA/random population: every config gets a small budget (~20 matches), cull the bottom, multiply survivors' budget, repeat; **SPRT confirms the 2-3 finalists.** This is how a fixed cluster budget is spent optimally across many candidates.
- **SPSA** as a cheap backup for G1 (the Stockfish tuner: gradient from a single pair of games, gated directly on outcomes) if CMA-ES's per-generation cost feels high.
- **BO/TuRBO** for the *final polish* of G1/G2 only (few dims, big match budget per eval).
- **G3** via coarse grid/LHS (win-rate-per-second frontier under the 15 s wall). **G4 tuned LAST, behind the held-out ladder** (most overfit-prone to the 4-bot field).
- **Random-sweep control:** run a random sample alongside CMA-ES; if random finds a config the optimizer's "best" can't beat head-to-head, **your fitness is leaking** — the weco tripwire.

**Priority within C (by leverage given the #3 diagnosis + scarce live economy): G5 (flank-hardened templates) → G1 (value structure) → G2 (bank-vs-commit) → G3 (budget) → G4 (opp-model, last).**

**Verdict: this is the best ROI on the board.** The value weights + EV threshold are the dominant, currently *hand-set* knobs; the search architecture is already strong, so tuning likely closes much of the 40%→68%+ gap for a few node-hours.

### D. Self-play league + double-oracle exploiter — **DO after base tuning wins (anti-plateau, anti-overfit)**

The AlphaStar/PSRO machinery, instantiated as **population-based tuning of the config, not neural training**:

- **Seed a diverse pool by construction:** hardened baseline + 4 OSS anchors (snorkeldink 68 / lostkids_2l 62 / frumblesnatch 60 / lostkids 32) + one scripted bot per RPS corner. Diversity at seed prevents early collapse into a self-only meta (the PSRO_rN gamescape-coverage argument).
- **Double-oracle / PSRO exploiter loop:** every few generations, freeze the champion, run a *separate* short CMA-ES (or scripted-archetype sweep) whose fitness is win-rate vs the frozen champion only. If it clears ≥55% vs champion, **add it to the pool permanently AND fold its attack signature into the opponent-model adversarial-injection set.** The exploiter *is* the mined loss; hardening opp-sampling against it is the byte-identical-off-target patch. Recompute meta-Nash; next generation best-responds to the harder mixture. Keep multiple exploiters (PSRO_rN niching) for diversity.
- **PFSP opponent sampling + frozen-checkpoint league:** weight opponents by `f(x)=(1−x)^p` (main agent spends games on whoever currently beats it) / `f(x)=x(1−x)` (exploiter gets a learnable gradient). Retain all frozen past champions — a new champion must beat *all* priors, not just the last (anti-forgetting, anti-cycling).
- **Overfit-to-self defenses (all cheap):** fixed OSS+archetype anchors never pruned and appear in every eval; PFSP hard-weighting; permanent adversarial injection; frozen past champions in the pool.

**Best-respond to the Nash mixture, not the latest opponent — that is what stops the rock-paper-scissors chase.**

### E. The one learned component — **DO alongside D (medium leverage, medium effort)**

Supervised opponent prior (self-generate on the cluster now → refit on live replays daily) + exact MP-timing predictor + adversarial injection. Covered in §3. Gate adoption on downstream real-engine win%, **never** on predictive likelihood/cross-entropy (the weco trap wearing a Bayesian hat).

### F. Autonomous grind loop — **the refinement engine (runs continuously)**

The execution workflow skeleton retargeted: **harvest losses → mine loss replays → encode ONE bounded-downside archetype-gated change → verify → ship one → log**, scheduled (launchd, not cron — cron silently fails without Full-Disk-Access) so each run reads the prior settled result before patching.

- **The bounded-downside change = feature-flagged, archetype-gated patch, byte-identical off-target.** Maps exactly onto the reference's "adaptation as a gate, not a decider" (spec §7.5): the gate reshapes search *inputs* (opp-sample filter + candidate templates) only when `classifier==single_archetype && funnel_zone==<mined zone>`; the max-EV search still owns the commit. **A wrong archetype read only forgoes a specialization — it never picks a losing plan.**
- **Off-target-identical proof** (`tools/offtarget_diff.py`): over a large fixed turn-state battery, where the gate is OFF, candidate and champion must emit **identical** deploys (agent is deterministic given `(state,seed)`). **Require 0 off-gate divergences** — any divergence is a gating bug → discard. This is exactly how execution workflow caught its silent −72 regression.
- **The regression gate (all must pass, on `engine.jar`):** 0 crashes / 0 timeouts / p99 turn ≤ 13 s; self-play sanity (deterministic, no HP blow-up); **0 off-target divergences**; fix-confirm counterfactual (replay the exact loss vs the new agent, target breach-zone rate drops); **no ladder regression vs *any* individual opponent** both sides (Wilson-CI-lower ≥ baseline − ε), target-archetype win% strictly up, held-out suite not down.
- **Loss-mined enumeration atoms (highest-ROI grind fuel):** each loss → replay → extract exact breach tiles + attack vector → add **one** named defense atom (plug that tile) + **one** offense atom, gated to its matchup. This is how the reference went vd→F→F2.
- **Two regimes:** PRE-EVENT gate = cluster sparring ladder (objective-adjacent, but only 4 strong bots — **resist execution workflow's 623-commit churn; hundreds of micro-patches against 4 fixed bots IS the weco trap**; pre-event grind buys a handful of gated meta-archetype patches + self-play diversity). EVENT gate = our own ranked-ladder replays (`tools/pull_ranked.py`, day-0: nail the [UNVERIFIED] replay URL + cookie auth); the real high-volume grind pays off here.

**Verdict: build the scaffolding now, but it is a refinement layer on top of the base search — not a substitute. Running the grind before the base search wins is polishing a floor.**

### G. Enablers — compiled sim core (parallel infra track, high effort)

Every improvement above is **throughput-bound**: pure-Python sim ~350 sims/s supports only a few hundred rollouts in 15 s; a Rust/PyO3 (or numba) frame-loop multiplies effective width×depth ~40×. **Gate it hard on the 19-column parity bar before trusting it** — an untrustworthy fast sim is the weco-death failure mode. `sim/pathfinder.py` is already 5/5 vs engine; the frame loop is the remaining piece. Covered by the separate infra plan; tracked here as the throughput enabler that makes B/C/D affordable at inference and at scale.

## 5. Ordered experiment queue

See the structured `experimentQueue`. Dependency spine: **E0 (fitness harness, now) ∥ E1 (sim parity gate)** → **E2, E3 (search-core fixes)** → **E4, E5 (CMA-ES + MAP-Elites flagship)** → **E6, E7 (exploiter league + learned prior)** → **E8-E10 (gated mixing, budget, opp-model last)** → **E11 (grind loop)**; **E12/E13 deferred/enabler**. The single hard prerequisite is E1: nothing downstream is trustworthy until the sim clears the 19-column zero-error bar.

## 6. Compute budget (poker-style framing)

Measured: 80 engine matches / 31 s / 32 cores ≈ 12.4 core-s/match ⇒ ~10 matches/s ≈ ~36k matches/hr on a 128-core scavenger node.
- One CMA-ES generation (16 × 150 matches) ≈ **~4 min/node**.
- 40 generations of main-agent tuning (~96k matches) ≈ **~2.5-3 h, one node** — one consolidated job.
- Full 15-agent round-robin payoff matrix (both sides, 50 games) ≈ **~18 min/node**.
- A complete seed→tune→exploiter→retune cycle = **single-digit node-hours** — the same order as Pluribus's famously cheap ~$144 / 8-day / 64-core blueprint. **Cheap enough to run many times; squarely in "brute-force at scale on a trustworthy fitness."** No GPU, no long-running Mac jobs. **Consolidate: one big multi-core sbatch per generation/bracket, not a swarm of tiny jobs** (per compute policy).

## 7. Antipatterns (the weco lesson is #1)

See the structured `antipatterns` list. Summary: any offline number that *can* diverge from real-engine win% *will*, once a search + a cluster is put behind maximizing it — keep the three side-doors shut (sim-EV, sim-adjudicated matches without engine confirmation, opponent-model likelihood).

## 8. Open questions

See the structured `openQuestions` list — chiefly the event-config delta, the sim's on-policy parity on the weird states our search drives toward, the exact ranked-replay API, and whether matrix-game mixing actually beats argmax on *our* field (an experiment, not a given).


---

## Experiment queue (prioritized)
1. **[high/medium]** E0 — Trustworthy-fitness harness: extend arena.py with Nash-averaging/mElo skill + exploitability proxy; add SPRT/Wilson accept gate; CRN paired seeds + both-sides; TRAIN/VALIDATION opponent split; scripted adversarial-archetype stress suite (meta.md RPS corners + reference injections); rolling sim-vs-engine drift monitor. Run BEFORE the sim lands.
   - _Hypothesis:_ Nash/mElo + SPRT + held-out split replaces raw Elo as a non-gameable acceptance metric and catches redundant-bot inflation and cyclic ranking that Elo hides; zero downside, unblocks every honest accept decision.
2. **[high/medium]** E1 — Sim parity gate: validate sim/simulator.py to 19-STRICT-column zero-error vs engine.jar on the reference corpus, then re-validate on states sampled from our OWN agent's engine games (on-policy, not just historical). Hard prerequisite for all downstream trust.
   - _Hypothesis:_ The sim reproduces engine physics to bit-exact on the 19 STRICT columns on both the reference corpus AND the weird states our search drives toward; only then is any T0/sim-EV signal trustworthy.
3. **[high/small]** E2 — Search-core statistics fix: replace search.py phase-1/phase-2 with CRN (one shared, seed-fixed, weight-ordered opponent column set for all candidates) + sequential-halving best-arm allocation, caching M[i,j] cells. Diagnostic metric: fraction of turns where the new scheme picks a different, higher-true-EV plan when both are re-scored against the full column set.
   - _Hypothesis:_ Paired CRN scoring + adaptive best-arm budget eliminates the anti-CRN sample-handoff noise and the max-of-noisy-means winner's curse, raising sparring-ladder win% with byte-identical off-target behaviour (pure re-ranking, bounded downside).
4. **[high/medium]** E3 — Predicted opponent DEFENSE board + 2-3-iteration double-oracle BR columns: extend opponent_model.py to emit a conservative predicted structure plan (from archetype classifier + forecast SP) and evaluate our offense against current∪predicted structures; add a best-response oracle loop using the opponent's enumerator (value negated).
   - _Hypothesis:_ Pathing attacks against the defense the opponent adds THIS turn (not just their current walls) corrects a directional over-valuation of attacks / under-valuation of banking, raising MP-commit discipline and win% vs adaptive opponents.
5. **[high/medium]** E4 — CMA-ES over G1 value weights + G2 commit discipline vs the seeded OSS+archetype pool, SPRT-gated, successive-halving allocation, CRN, both sides; HP=100 anchored; random-sweep control run alongside to detect fitness leakage. Consolidated one-node cluster job per generation.
   - _Hypothesis:_ The dominant, currently hand-set value weights + EV/bank threshold are sub-optimal; CMA-ES tuning against engine-adjudicated win% closes much of the baseline 40%→>68% gap for a few node-hours, with no OSS-anchor regression and rising Nash skill.
6. **[high/large]** E5 — MAP-Elites/GA over G5 defense templates, flank-hardened (behaviour dims: flank-SP-fraction, #upgraded-turrets, entrance-count, center-vs-side bias); output a portfolio the search/opp-model picks among; gate on engine win% + fix-confirm on the snorkeldink right-flank loss.
   - _Hypothesis:_ QD illumination breeds a flank-hardened elite that fixes the diagnosed (26,12)/(25,11) demolisher-funnel leak (turret range 2.5/3.5 < demolisher 4.5) as a robust portfolio, not a single overfit maze — strictly raising win% vs snorkeldink/lostkids_2l with no held-out regression.
7. **[high/medium]** E6 — Double-oracle exploiter league: freeze the champion, run a short CMA-ES/scripted sweep whose fitness is win% vs the frozen champion only; if ≥55%, add it to the pool permanently AND fold its attack signature into the opp-model adversarial-injection set; recompute meta-Nash; PFSP-sample the next generation; retain frozen past champions.
   - _Hypothesis:_ An automated best-response exploiter mines the champion's blind spots each generation; folding them into adversarial injection prevents plateau and catastrophic forgetting, and drives the exploitability proxy down over generations (the automated loss-driven-fix loop).
8. **[medium/medium]** E7 — Supervised opponent prior (frequency histogram over spawn signatures, self-generated on the cluster now, refit on live replays at event) + exact deterministic MP-timing predictor + adversarial injection, feeding sampled/adversarial replies into the search. No neural net.
   - _Hypothesis:_ A histogram opponent prior + exact MP-timing forecast (pre-build interceptors on the turn the opponent can afford a wave) raises win% vs scout-rush and banked-wave archetypes, gated on downstream engine win% (never on predictive likelihood).
9. **[medium/medium]** E8 — Gated matrix-game regret-matching mix at the commit step: solve the small restricted top-K×K payoff matrix; sample our row from the equilibrium ONLY when max_i min_j M − value(argmax_row) exceeds a threshold in HP units; else argmax. Measure mixing-vs-argmax win% on our field and vs mirror/adaptive opponents separately.
   - _Hypothesis:_ [UNVERIFIED on our field] Exploitability-gap-gated mixing buys anti-exploitation insurance vs adaptive/mirror/repeated-pairing opponents without paying a hedge tax vs the mostly-non-adaptive OSS field; literature warns pure argmax often beats mixing on predictable opponents, so this must be measured, not assumed.
10. **[medium/small]** E9 — G3 enumeration-budget frontier under the 15 s wall via coarse grid/LHS: sweep max_plans / phase2_top_n / k_opp for the win-rate-per-second Pareto frontier; pair with E2's adaptive allocation so added candidates don't just dilute.
   - _Hypothesis:_ There is a compute-allocation frontier where spending the 15 s budget on more/fewer candidates vs deeper opponent-column scoring maximizes win-rate-per-second; the current fixed caps are off-frontier.
11. **[low/small]** E10 — G4 opponent-model + funnel/classifier threshold tuning, LAST, behind the held-out validation ladder only (grid + hard gate): prior temperature, posterior-dominance count, funnel trigger, classifier concentration cutoffs.
   - _Hypothesis:_ Opp-model thresholds add marginal win% but are the most overfit-prone to the 4-bot field, so tuning them only after G5/G1/G2/G3 are locked and only against held-out opponents avoids Goodharting the thin target.
12. **[medium/medium]** E11 — Autonomous grind loop dry-run: harvest.py (cluster ladder losses by archetype+zone) → mine_losses.py (breach heatmap + archetype census + failed-attack detector) → one feature-flagged archetype-gated patch → offtarget_diff.py (0 off-gate divergences) → gate.py (full regression gate) → ship one → log. Full --dry-run first, read the log before enabling real ships.
   - _Hypothesis:_ The execution workflow harvest→mine→one-gated-fix→verify→ship loop, with off-target-identical proof and the zero-regression gate, produces bounded-downside wins with structurally-impossible off-target regressions — the refinement engine on top of the tuned base search.
13. **[low/medium]** E12 — DEFERRED: tiny linear/GBT learned VALUE as the phase-1 culler only (labels from sim rollouts, numpy-evaluable in microseconds), gated on ladder win% with byte-identical fallback to sim-culling. Build ONLY after E1-E5 and only if phase-1 sim-culling is measured as the binding inference bottleneck.
   - _Hypothesis:_ A learned culler concentrates the rollout budget on better candidates and lifts win% ONLY IF single-machine phase-1 sim throughput is the measured constraint; otherwise it is dominated by the exact sim already in hand.
14. **[high/large]** E13 — ENABLER (parallel infra track): compiled Rust/PyO3 (or numba) sim frame-loop, gated hard on the 19-column parity bar before use in search; multiplies effective search width×depth ~40× and cluster throughput.
   - _Hypothesis:_ A parity-validated compiled sim core lifts pure-Python ~350 sims/s to Rust ~14,300 sims/s, making E2's halving, E3's BR oracle, and any short-horizon deepening affordable inside the 15 s live turn.

## Key decisions
- **RL vs search as the primary agent** → Pure 15 s search. Decisive NO to RL as primary (AlphaZero self-play, Deep-CFR, deep value/policy nets).
  - _Why:_ Team 6 (2nd at a live event) built a PPO net, found the action space untrainably vast, and pivoted to heuristic sim+search; meta.md records 'ML/RL mid-ladder at best'; no public RL agent ever topped Terminal; 15 s/turn + no-GPU-at-inference + ~1-week timeline + day-0 config re-validation all favor search. Every hour on RL is an hour off the thing that demonstrably wins.
- **What object do we optimize (the 'policy')?** → The ~25-35-dim search-config vector (value weights, EV/commit discipline, enumeration caps, opp-model priors, gate thresholds) via CMA-ES for continuous groups + MAP-Elites/GA for the combinatorial defense-structure group — population-based evolutionary tuning, not gradient RL.
  - _Why:_ The reference top-5 agent is a pure-search agent whose behaviour is fully determined by this fixed-length config; CMA-ES is the proven derivative-free tool for noisy game-eval-weight tuning, QD gives a robust defense-template portfolio, and both are embarrassingly parallel on the CPU cluster.
- **Fitness backend for accept/reject** → engine.jar for ALL strategic scoring and every accept gate (both sides, SPRT/Wilson CIs, held-out + adversarial field). The sim is for the agent's internal rollouts and a T0 exploration pre-filter ONLY — weight 0 in accept decisions.
  - _Why:_ engine.jar is our exact, deterministic, unlimited true-physics oracle — Terminal's structural advantage over Pokémon. Gating on sim-EV or sim-adjudicated matches re-imports the weco failure (a search+cluster behind a divergent proxy). If T0 says better and T1 says worse, trust T1.
- **Acceptance metric** → Replace raw Elo with Nash-averaged/mElo skill vs the full pool + win% vs the fixed OSS anchors + a falling exploitability proxy, accepted via SPRT, both sides, with a no-individual-matchup-regression floor.
  - _Why:_ Elo is incoherent on non-transitive games and inflates on redundant weak bots; Nash-averaging is invariant to redundant/weak agents and cyclic structure, giving a measurement layer that will not report improvement just because we beat the starter bot 10 more times.
- **The one learned component to build** → A supervised opponent prior (frequency histogram over spawn signatures) + exact deterministic MP-timing predictor + adversarial injection, self-generated now and refit on live replays daily. No neural net, no GPU. It gates/feeds the search; the search decides.
  - _Why:_ This captures the robustness payoff of opponent modeling at ~0% of RL's training cost, matches the reference's own architecture, and is the only learned piece with positive expected ROI on this timeline. Gate its adoption on downstream engine win%, never on predictive likelihood.
- **Sequencing — fix the algorithm before or after tuning the knobs?** → Land sim parity (E1) → apply search-core correctness fixes: CRN + sequential-halving + predicted-opponent-defense board (E2-E3) → THEN black-box-optimize the config vector (E4-E5). Re-tune after any algorithm change.
  - _Why:_ The CRN/halving/predicted-board fixes are correctness improvements that shift where the optimal knobs sit; any config tuned against the buggy algorithm would have to be re-tuned, so the algorithm fixes are strictly upstream of optimization.
- **Pre-event grind cadence** → Resist execution workflow's high-volume churn pre-event. Pre-event grind buys only a handful of gated meta-archetype patches + self-play diversity to harden the search; the real high-volume harvest→fix→ship grind runs DURING the event against the real ranked ladder.
  - _Why:_ execution workflow's 623-commit volume was justified by a real ladder fitness with hard slots; pre-event we have only 4 strong bots, so hundreds of micro-patches against them IS the weco overfitting trap in a new costume.
- **Commit-step decision rule** → Argmax-EV by default; enable a tabular maximin/regret-matching mix over the small restricted payoff matrix ONLY when a measured exploitability gap exceeds a threshold (the same zero-regression gating pattern as the F2 adapter).
  - _Why:_ The empirical literature is blunt that pure/exploitative search often beats regret-matching mixing against predictable opponents (most of the OSS field); mixing's payoff concentrates in adaptive/mirror/repeated-pairing opponents (the live event), so build the machinery but gate it and measure the win before defaulting to it.

## Antipatterns to avoid
- #1 THE WECO TRAP: gating tuning/selection on any offline proxy that can diverge from real-engine win%. The Qwen weco loop DIED optimizing move-agreement, a proxy anti-correlated with ladder Elo. Any offline number that can diverge WILL, once a search + a cluster is put behind maximizing it (Gao et al. reward-overoptimization). This governs everything below.
- Tuning the agent's params by maximizing the agent's OWN per-turn simulator EV — circular Goodharting: optimizing the value function to agree with its own myopic 1-turn rollout, which diverges from winning 100-turn games. The weco failure in a new costume.
- Gating on sim-ADJUDICATED full matches without engine confirmation — any sim residual error becomes a shared exploit surface the agent climbs by gaming its own sim's quirks (pathfinding edge cases, shield stacks). Sim self-play is a T0 pre-filter only; every accepted champion re-confirmed on engine.jar.
- Gating the opponent model on predictive likelihood / cross-entropy on self-generated replays — the agreement trap wearing a Bayesian hat. A better predictor of your own replay distribution is not a higher win rate. Gate opp-model only on downstream engine win%.
- Ranking agent versions by the value-function / simulated-EV score (HP-diff weight 100). It is a heuristic INSIDE the search, fine there; as a selection metric it is a misspecified proxy — higher average predicted value is not more wins.
- Using self-play Elo / champion-vs-champion as the FINAL gate. Self-play ladders are intransitive (A>B>C>A) and share DNA, so high self-play Elo measures relative exploitation of shared assumptions, not strength vs the real field. Good for exploration/ranking; never the final gate. Best-respond to the Nash mixture, not the latest opponent, to stop the RPS chase.
- Overfitting to the 4 fixed OSS sparring bots as the sole signal. Watch the tell-tale: TRAIN Elo climbing while held-out/newly-added-opponent win% stalls or drops. Defend with a held-out VALIDATION split (never used to pick a change), a rotating/growing pool (prior champions + fresh OSS clones), and an adversarial archetype suite requiring no single archetype hard-counters us.
- Anti-CRN sample handoff (the real search.py bug): scoring phase-1 and phase-2 candidates against SEPARATE opponent column sets injects selection noise at the cull boundary. Since the sim is deterministic, all candidates must be compared against an identical, seed-fixed opponent column set so differences are paired and shared randomness cancels.
- Max-of-noisy-means winner's curse: argmax over ~2500 candidate means each from k=3-6 columns crowns the luckiest estimate, not the best true EV. Use sequential-halving best-arm allocation, not a fixed top-30 cull.
- Building deep RL / neural value nets / policy nets before the base search wins — polishing a floor, and competing for compute with the approach that actually tops every era's ladder. Any inference-time net must be tiny/numpy to co-exist with thousands of 15 s-budget sims (no GPU at inference).
- Anchoring/restoring a version to defend Elo, or trusting a single ladder read. Discard regressions and build forward; a scary early ranked read (early-loss Elo-lock, ±noise) → harvest it first, don't blind-patch. Judge on durable trend.
- Fragmenting the cluster into a swarm of tiny single-purpose jobs. Consolidate: one big multi-core scavenger sbatch per CMA-ES generation / Hyperband bracket, not P tiny jobs — per-user GRES caps make a swarm self-throttle.
- Trusting a 'validated' sim on the weird states our search actually drives toward (deep self-destruct traps, 40-shield scout cannons, mid-turn wall-death re-routes). Parity on the historical corpus does not guarantee parity on the deployment distribution — re-validate on-policy and run a continuous drift monitor; freeze evolution if drift rises.
- Off-gate leakage in gated grind patches: a nonzero off-target deploy divergence when the archetype gate is OFF is a gating bug (exactly how execution workflow caught its silent -72 regression) — require 0 off-gate divergences and discard on any leak, never ship.

## Open questions
- Event-config delta (day-0, ~2026-07-13): the ruleset ships modified game-configs.json. How large is the diff vs configs/competition.json, and does it invalidate any tuned config vector or the sim's parity? Day-0 must diff the config, re-validate the sim, and re-run the sweeps under the new economics before trusting any pre-event optimization.
- Sim on-policy parity: does sim/simulator.py hold 19-column zero-error not just on the reference corpus but on the states our own tuned search drives toward? This is the load-bearing distribution-shift risk (navigation.py's known divergence on mid-turn wall-death re-routes) — unresolved until E1's on-policy re-validation runs.
- Exact ranked-replay API (event-time): the match-list endpoint (api/game/algo/{id}/matches) is referenced but the replay-file URL/param and the auth mechanism (cookie vs token) are [UNVERIFIED] — must be nailed down day-0 by inspecting one real match in the browser network tab before the event grind loop can be trusted.
- Does matrix-game mixing actually beat argmax on OUR field? Literature says pure/exploitative search often beats regret-matching mixing vs predictable opponents; the win from mixing is concentrated in adaptive/mirror/repeated-pairing opponents. Treat E8 as an experiment, not a given — measure mixing-vs-argmax win% separately on the OSS field and on adaptive/mirror opponents.
- Is single-machine phase-1 sim throughput the binding inference bottleneck? The deferred learned-value culler (E12) only pays off if it is; must measure phase-1 culling cost at inference before building it. Likewise, does the base search already reach >68% before any learned culler, given the reference reached top-5 with a single cheap phase-1 sim-sample?
- Compiled-core sequencing: is E13 (Rust/PyO3 sim frame-loop) a hard prerequisite for E2/E3/E5 to be affordable inside 15 s, or can pure-Python + aggressive beam/pruning carry the pre-event build while the compiled core lands in parallel? This depends on measured pure-Python sims/s under the real competition config.
- Opponent-representativeness gap: how well does the 4-strong-OSS-bot sparring field predict the live ranked ladder? The plan mandates folding our own downloaded live-opponent replays into the T1 pool the instant T1 and T2 diverge — but the size of the gap (and thus how much pre-event tuning transfers) is unknown until the event opens.
