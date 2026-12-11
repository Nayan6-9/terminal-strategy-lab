# Game Theory of Terminal

*Foundations + how to USE each idea. Part of the [Strategy Bank](./README.md); the theory behind [technique_catalog.md](./technique_catalog.md) (esp. §A). Builds on [`../citadel_reference_spec.md`](../citadel_reference_spec.md) (esp. §7), [`../meta.md`](../meta.md), [`../discovery_methods_plan.md`](../discovery_methods_plan.md), [`../live_config.md`](../live_config.md), [`../mechanics_addendum.md`](../mechanics_addendum.md), [`../../STRATEGY_LOG.md`](../../STRATEGY_LOG.md). Does not re-derive mechanics — assumes them. Poker/CFR lineage used as analogy where apt. `[UNVERIFIED]` marks claims not grounded in a local doc or fetched source.*

---

## 0. What KIND of game Terminal is (the formal object — read first)

Terminal is a **two-player zero-sum stochastic (Markov) game** (Shapley) whose **per-turn stage game is a finite simultaneous-move matrix game with imperfect information at commit**, resolved by a **deterministic** transition (the action phase).

- **Per-turn stage game.** Each turn, from live state `s`, both players secretly and simultaneously choose a deploy plan `aᵢ ∈ Aᵢ(s)` (structures + upgrades + removals + mobile spawns, gated by tile legality + budget — the enumerator, spec §7.2). Plans are revealed simultaneously; the action phase `T(s, a₁, a₂)` resolves them **deterministically**. So the turn is exactly a matrix game `M[i,j] = value(sim(rowᵢ, colⱼ))`.
- **The cells have ZERO noise.** The sim is deterministic given `(our_plan, opp_plan)` (spec §6.4; the JVM-HashSet residual is game-irrelevant). **The single most important game-theoretic fact for us:** all "EV variance" is *sampling variance over which column (opponent plan) they play*, never physics noise (`../discovery_methods_plan.md` §4B). It changes how you estimate the matrix (§3).
- **Imperfect information = one simultaneous move per turn.** The *only* hidden variable each turn is the concurrent deploy. Everything else — board, both players' HP/SP/MP, exact MP income schedule — is fully observable/computable (spec §5.2; `../mechanics_addendum.md` C). So Terminal's asymmetry is a **shallow, one-move-deep hiding** (like repeated RPS/matching-pennies with a shared observable state), **not** a deep hidden-history game like poker. Consequence threaded through everything: **opponent modeling from history dominates equilibrium refinement / bluffing.**
- **Zero-sum, at two levels.** Win/loss zero-sum over ≤100 turns (spec §5.5); the reference's per-turn value fn is explicitly anti-symmetric `U(state, p1) = −U(state, p2)` (spec §7.3). And the economy is *also* zero-sum: every HP the opponent loses → you +1 SP next turn (spec §5.5, §3.4), so combat is simultaneously a resource transfer (§6).

**Why this framing matters:** the deterministic action phase means Terminal is "search-solvable *within* a turn" (materialize both plans, roll out exactly), but the *simultaneous blind commit* means the turn itself is an irreducible game-theory problem — you cannot argmax without a belief over the opponent's column. That tension is the subject of §1–§4.

---

## 1. Nash/GTO vs Exploitation (opponent modeling) — the core dial

**Foundation (poker lineage).** Two poles in a zero-sum imperfect-info game:
- **GTO / Nash / "unexploitable":** play a fixed equilibrium mixture; guarantees ≥ the game value against *any* opponent, exploits *none*. Rigid ([casino.org GTO overview](https://www.casino.org/blog/gto-poker-strategy/), [Survey on GTO Poker, arXiv:2401.06168](https://arxiv.org/abs/2401.06168)).
- **Exploitation / maximally-exploitative best-response:** model the opponent, best-respond to harvest their mistakes. Higher EV vs real (mistaken) opponents, but *itself* exploitable if the model is wrong. Ancestor: **Loki** ("observes opponents, constructs opponent models, dynamically adapts to best-exploit"; [Cornell INFO2040](https://blogs.cornell.edu/info2040/2017/09/05/game-theory-optimal-vs-exploitative-play-in-poker/)).

**What the top-5 actually did → EXPLOITATION with a GTO safety floor.** The reference agent is a **predict-then-best-respond** loop, not an equilibrium solver (spec §7.1): build an opponent model (427-replay prior + live Bayesian posterior, spec §7.4), sample K expected opponent plans, commit the **argmax-expected-utility** plan. Textbook Loki exploitation. But they bolt on a **hedge toward GTO** — **adversarial injection** always adds a no-offense sample + max-MP scout rushes + demolisher pushes, so the best-response is robust to attacks the empirical prior never saw. This is poker's modern consensus: "pure GTO or pure exploitative are less relevant; dynamic, opponent-profiling strategies with a robust floor win" ([casino.org](https://www.casino.org/blog/gto-poker-strategy/), [pokercoaching.com](https://pokercoaching.com/blog/exploitative-or-gto-which-is-the-better-poker-strategy/)).

**Why exploitation is the right default for Terminal (not GTO).** The field is mostly **non-adaptive scripted algos** (`../../reference/oss_catalog.md`; `../meta.md` §5: "sawtoothV2 builds the same structures in the same order every game"). Against predictable opponents the EV of exploitation is large and the exploitability risk small — the same reason poker pros exploit humans who deviate.

**How to USE it.**
- **Default = exploit:** predict-then-BR (§2) with argmax-EV commit (§3) → `technique_catalog.md` A3/A4.
- **Keep a GTO floor** so a wrong read is never punished: (a) adversarial injection into the column set (spec §7.4, `technique_catalog.md` A4); (b) a *gated* maximin/regret-matching mix when the exploitability gap is large (§3, `technique_catalog.md` A7); (c) the F2 "gate, don't decide" pattern — a wrong read only forgoes a specialization, never picks a losing plan (spec §7.5).
- **Tune exploitation LAST and behind held-out opponents** (`../discovery_methods_plan.md` G4, E10) — the opponent-model knobs are the most overfit-prone to a thin bot field.

---

## 2. Predict-then-best-response (materialize the expected board)

**Foundation.** The dominant winning pattern across every era: an **"army of predictors"** that forecast enemy spend, **materialize a predicted enemy board**, and best-respond against *the board you EXPECT, not the current one* (Ryan Draves, `../meta.md` §3.3; `technique_catalog.md` A5). This is **depth-limited subgame-solving** made concrete — don't solve the whole 100-turn tree, materialize the relevant near-future and best-respond. Pluribus's breakthrough was exactly this "limited-lookahead imperfect-information search" ([Brown & Sandholm, Science 2019](https://noambrown.com/papers/19-Science-Superhuman.pdf)).

**Two predictors, two jobs:**
1. **Mobile-attack predictor** → produces the **columns** of the matrix (spec §7.4). Replay-trained prior bucketed by `(turn_band, opp_mp_band, our_mp_band, breach_band)` + live posterior + adversarial injection.
2. **Defense-board predictor** → changes the **map our attacks path through**. A *known defect and high-value fix* (`../discovery_methods_plan.md` §4B-2 / E3, `technique_catalog.md` A5): the shipped `opponent_model.py` only materializes *mobile* ops, so our attacks are pathed against the opponent's *current* walls, not the defense they add *this same simultaneous turn* → **over-values attacks, under-values banking.** Fix: emit a conservative predicted *structure* plan and evaluate offense against `current ∪ predicted`.

**Exact MP-timing predictor (deterministic, NOT ML).** Because opponent MP is fully computable (income `1+floor(turn/5)`, 25% decay, spec §5.2), forecast the exact turn their banked MP crosses an attack threshold and **pre-build defense that turn** (`../meta.md` §3.3, `../discovery_methods_plan.md` E7; `../../STRATEGY_LOG.md` backlog). Pure bookkeeping — a best-response to their *economy*.

**How to USE it.** Materialize `current ∪ predicted-defense` as the board; sample + inject mobile columns; forecast MP to gate pre-defense. Continual re-search from the live state each turn = poker's **nested/continual re-solving**.

---

## 3. Per-turn restricted matrix game: argmax-EV vs maximin/regret-matching

**Foundation.** The stage game is literally `M[i,j]`. Two commit rules:
- **Argmax-EV** (what F2 ships, spec §7.1 step 7): best-respond to a *fixed belief* — the expectation over sampled opponent columns. Exploitation (§1) on the sampled matrix.
- **Maximin / regret-matching mix:** treat the top-K×K restricted matrix as a zero-sum game and solve for a mixed strategy — a **per-turn mini-equilibrium**. This is **CFR/regret-matching at tabular scale** (microseconds, no training): Hart & Mas-Colell (2000) + Zinkevich et al. (2007), the lineage powering Pluribus's blueprint. `../discovery_methods_plan.md` §3 flags this "one CFR idea worth stealing cheaply."

**When each wins.** Argmax = maximally exploit the belief (best vs predictable/non-adaptive — most of the OSS field). Maximin/mixing = hedge against belief error and adaptive/mirror/repeated-pairing opponents (the live ladder). The literature is blunt that **pure/exploitative search often beats mixing vs predictable opponents** ([pokercoaching.com](https://pokercoaching.com/blog/exploitative-or-gto-which-is-the-better-poker-strategy/)); the mixing win concentrates in adaptive opponents. `[UNVERIFIED on our field]` whether mixing beats argmax on our bot pool — it is an experiment (`../discovery_methods_plan.md` E8).

**The gating rule (adopt).** Argmax-EV by default; enable a tabular maximin/regret-matching mix **only when a measured exploitability gap** `max_i minⱼ M[i,j] − value(argmax_row)` exceeds a threshold in HP units (`../discovery_methods_plan.md` D5/E8). Same zero-regression "gate, don't decide" pattern as the F2 adapter → `technique_catalog.md` A7.

**How to ESTIMATE the matrix (the deterministic-cell payoff, §0).** Two statistical defects, both pure re-rankings to fix (`../discovery_methods_plan.md` §4B-1 / E2; `technique_catalog.md` A6):
1. **Anti-CRN sample handoff:** phase-1/phase-2 draw *separate* opponent columns → selection noise at the cull boundary. Since cells are deterministic, **all candidates must be scored on one identical, seed-fixed (CRN) opponent column set** so differences are paired and shared randomness cancels.
2. **Max-of-noisy-means winner's curse:** argmax over ~2500 candidate means (each from k=3–6 columns) crowns the *luckiest*. Replace the fixed top-30 cull with **CRN + sequential-halving best-arm allocation**, caching `M[i,j]` cells.

**How to USE it.** Build `M` on top-K rows × (sampled + adversarial + best-response) columns, all sharing one CRN column set; default argmax-EV; flip to regret-matching mix only above the exploitability-gap threshold; measure argmax-vs-mix win% *separately* on the non-adaptive field and on mirror/adaptive opponents.

---

## 4. Double-oracle / PSRO — building a robust strategy SET

**Foundation.** **Double Oracle** (McMahan et al. 2003) and its RL generalization **PSRO** (Lanctot et al., NeurIPS 2017) grow a *restricted game* by iteratively adding **best responses** to the current meta-Nash mixture, re-solving the meta-game each round; converges toward Nash while only ever computing best responses ([PSRO nips17](https://mlanctot.info/files/papers/nips17-psro.pdf); [EGTA survey, arXiv:2403.04018](https://arxiv.org/pdf/2403.04018)). PSRO generalizes fictitious play, self-play, and double oracle — the AlphaStar-league machinery.

**Two uses in our stack:**
- **(a) Inference-time inner loop (2–3 iterations).** Find our best row → find the opponent's best reply with *their* enumerator (value negated — the sim is anti-symmetric) → append it as a new column → re-score → iterate 2–3× (`../discovery_methods_plan.md` §4B-2 / E3; `technique_catalog.md` A5). Grows a **small, RELEVANT restricted game** each turn instead of trusting a static prior — a cheap, bounded double-oracle. **Keep it to 2–3 iters; skip full PSRO/RL at inference** (throughput-bound, spec §6.5).
- **(b) Offline strategy-set construction (PSRO-as-population-tuning, NOT neural).** Freeze the champion → evolve an **exploiter** (short CMA-ES or scripted-archetype sweep) whose fitness is *win% vs the frozen champion only* → if ≥55%, **add it to the pool permanently AND fold its attack signature into the adversarial-injection set** → recompute meta-Nash → PFSP-sample the next generation → retain all frozen past champions (anti-forgetting/anti-cycling; `../discovery_methods_plan.md` §4D / E6). **Best-respond to the Nash MIXTURE, not the latest opponent — that is what stops the RPS chase** (§7).

**How to USE it.** 2–3-iter double-oracle at inference for BR robustness (once the compiled sim makes it affordable); PSRO population loop offline to harden the strategy set and *seed the adversarial-injection set* that gives §1's exploitation its GTO floor. RL-based oracles are **out** — the deep-RL verdict is a decisive NO (`../discovery_methods_plan.md` §3; Team 6's PPO net "action space too vast," pivoted to heuristic sim+search).

---

## 5. Information asymmetry & deception (bluffing walls, hidden attack timing)

**Foundation.** The blind simultaneous commit (§0) is the *entire* game-theory content of a turn. But because the hiding is only **one move deep** and everything else is observable/computable, Terminal's deception surface is **thin** vs poker's deep hidden-history bluffing. This is *why* opponent modeling (§1) dominates equilibrium bluffing here.

**Deception vectors that do exist:**
- **Hidden attack TIMING.** MP banking is concealed *only by the decay arithmetic* — but a competent opponent computes your exact MP (§2), so timing is a **predictable clock unless you randomize.** Bluff analog: threaten an attack turn you don't take (build a launcher channel, then bank), forcing them to over-commit SP to defense — a semi-bluff that wins tempo. `[UNVERIFIED]` whether the top-5 agent bluffs deliberately — it is pure EV-max, so any deception is *emergent*, never scripted.
- **Bluffing WALLS / feint openings.** Adaptive side-opening (Travelling-Salesmen, `technique_catalog.md` B7): open one side, attack the other; the wall geometry is a falsifiable signal. Funnel entrances that "open when attacking, close when defending" (Lostkids, `technique_catalog.md` C2) *telegraph* intent — a deceptive variant keeps them ambiguous.
- **Hidden self-destruct threats.** A trapped Interceptor deep in enemy lines is a concealed 40-damage bomb; intentional dead-end trap pathing (`technique_catalog.md` B4).

**The belief-exploitation corollary (use it defensively).** Because *your* MP/board/economy are fully readable, **a good opponent predicts your attack turn and pre-defends your expected wave.** So you must value your own attacks against a board that *pre-defends them* — predict-then-BR (§2) applied to yourself. This is the deepest practical consequence: symmetric predictability means the naive "attack the current board" over-values offense (the exact E3 bug).

**How to USE it.** (1) Score offense against the defense the opponent *will add* (§2 defense-board predictor). (2) The **only** genuine unpredictability available is a **mixed strategy** (§3) — timing/lane randomization as anti-exploitation vs mirror/adaptive opponents, gated and measured, not defaulted. (3) Treat wall-opening feints as an offense atom in the enumerator, evaluated on EV — let the search decide if a feint pays.

---

## 6. Economics as a resource game (MP decay = tempo clock; breach = SP swing)

**Foundation.** Two coupled resources: **SP** (defensive capital, income 4/turn, start 8) and **MP** (offensive tempo, income `1+floor(turn/5)`, start 1) under the **TIGHT LIVE economy** (`../live_config.md`). Two forces make this a genuine tempo/resource game:

- **MP decay = a tempo CLOCK.** 25% of banked MP is lost each turn before income (spec §5.1). Banking bleeds, so waiting has a real cost — the **bank-vs-commit** decision is a real-options/tempo problem, the analog of poker blinds/antes forcing action. Under the tight LIVE start, attacks are "rare, deliberate, banked."
- **Breach = SP swing = economy is zero-sum in resources too.** Every breaching mobile: enemy HP −1, **owner SP +1 immediately** (spec §3.4, §5.5; `metalForBreach`). Each point of HP damage is *also* a +1 SP transfer and a denial to the defender. **"Letting scouts through is a bigger economic loss than it looks."** This double-counts into the value fn: HP-diff weight **100** (turn-100 tiebreak) + per-breach swing **25** (spec §7.3). ⚠️ Credit SP **once per breacher, never a separate per-HP bonus** — `coresForPlayerDamage` is legacy (`technique_catalog.md` D3).

**The equilibrium threshold.** The "correct" bank-vs-commit *frequency* is an equilibrium threshold the reference lets **fall out of the search**: hold-all-MP is always a candidate, so an attack commits only when its simulated EU beats banking — **no hardcoded EV constant** (spec §7.1; `sat()` discourages hoarding past ~1 turn income). Ryan Draves' "early-game EV discipline" raises the bar for speculative attacks when predictor confidence is low.

**How to USE it.** (1) Track opponent SP *and* MP exactly. (2) Score the payoff matrix on the **post-action** state, crediting breach SP once per breacher. (3) Let the search own bank-vs-commit (hold-all-MP always a candidate). (4) **Retune the `sat()` knee + breach weight + commit threshold per config** (`../discovery_methods_plan.md` G1/G2; `config_transfer.md` §2) — the LIVE economy is far tighter than starter, so any starter-tuned threshold leaks MP (`../../STRATEGY_LOG.md` #3 "inert offense under scarce MP").

---

## 7. Non-transitivity (RPS cycles) and evaluation

**Foundation.** Terminal has **genuine strategy cycles** — the canonical **RPS table lives in [technique_catalog.md](./technique_catalog.md#the-rock-paper-scissors-table-encode-into-strategy-selection)** (`../meta.md` §2): single-batch scout-spam > thin walls > interceptor-stall > scout-spam; static maze > the field by attrition > specific-corner rush > maze; redirection walls > scout-spam but historically under-countered. **No single dominant pure strategy** — which is *why* you need a strategy SET (§4) and mixed play (§3), and why "find the one best algo" is a category error.

**Evaluation consequence — Elo is INCOHERENT here.** On non-transitive games Elo "ranks rock above the scissors that beats it and inflates when you beat redundant/weak agents" (`../discovery_methods_plan.md` §4A). Use **Nash-averaging** (Balduzzi et al., NeurIPS 2018, [arXiv:1806.02643](https://arxiv.org/abs/1806.02643)): score an agent by its payoff under the unique max-entropy Nash of the antisymmetric log-odds matrix — **invariant to redundant/weak agents and to cyclic structure.** **mElo** (Schur decomposition) captures the cyclic component Elo misses.

**Selection consequences (adopt).**
- **Never gate on self-play Elo** — intransitive (A>B>C>A), shares DNA, measures relative exploitation of shared assumptions, not strength vs the real field.
- **Require "no single archetype hard-counters us"** across the RPS corners (`../discovery_methods_plan.md` §4A adversarial suite). Direct antidote to `../../STRATEGY_LOG.md` #3 — snorkeldink's demolisher-funnel hard-counters our right flank `(26,12)×18` because turret range 2.5/3.5 < demolisher 4.5 (fix: `technique_catalog.md` C4/A9).
- **Best-respond to the Nash mixture, not the latest opponent** (§4) — the loop that stops the RPS chase.
- **Exploitability proxy** = win% of the best exploiter you can evolve vs the champion; want it *falling* (`../discovery_methods_plan.md` §4A / E6).

**How to USE it.** Acceptance metric = **Nash-averaged / mElo skill vs the pool + win% vs the fixed OSS anchors + a falling exploitability proxy**, accepted via SPRT, both sides, with a no-individual-matchup-regression floor. **Never raw Elo, never sim-EV, never self-play Elo as the *final* gate.**

---

## 8. Poker/CFR lineage → Terminal map

| Poker (imperfect-info) construct | Terminal analog in our stack | Source |
|---|---|---|
| **Blueprint strategy** (offline near-Nash base, MCCFR) | Tuned base search (CMA-ES value weights) + PSRO-hardened strategy pool | [Science 2019](https://noambrown.com/papers/19-Science-Superhuman.pdf); `discovery` G1/E6 |
| **Depth-limited subgame solving** | Predict-then-BR: materialize expected board + 1–2-ply search, not the full 100-turn tree | [Science 2019](https://noambrown.com/papers/19-Science-Superhuman.pdf); spec §7.1, `../meta.md` §3.4 |
| **Opponent modeling** (Loki) | Replay prior + live Bayesian posterior + adversarial injection → argmax-EU | [Cornell GTO/exploit](https://blogs.cornell.edu/info2040/2017/09/05/game-theory-optimal-vs-exploitative-play-in-poker/); spec §7.4 |
| **Regret matching / CFR** (Hart & Mas-Colell 2000; Zinkevich 2007) | Per-turn restricted-matrix regret-matching mix, tabular, gated | `discovery` §3/E8 |
| **PSRO / double oracle** (Lanctot 2017; McMahan 2003) | Inference 2–3-iter BR loop + offline exploiter-league population tuning | [PSRO nips17](https://mlanctot.info/files/papers/nips17-psro.pdf); `discovery` §4B/§4D |
| **Nested / continual re-solving** | Re-search from live state every turn | spec §7.1 |
| **Nash-averaging / mElo** (Balduzzi 2018) | Non-transitive-robust acceptance metric | [arXiv:1806.02643](https://arxiv.org/abs/1806.02643); `discovery` §4A |

**Load-bearing caveat.** Terminal is **one simultaneous move per turn with a fully-observable shared state** (§0, §5) — shallow info-hiding, not deep hidden-history. Therefore **opponent modeling ≫ equilibrium refinement**, and CFR/PSRO are *tools/analogies we borrow selectively*, **not** the architecture. The architecture verdict is a **decisive NO to deep RL / Deep-CFR / policy-value nets** (`../discovery_methods_plan.md` §3): pure 15 s search + exploitative opponent modeling + a GTO floor is what topped every era's ladder.

---

## 9. Synthesis — the recommended game-theoretic stack (one paragraph)

**Default EXPLOIT** via predict-then-best-response (§1–§2): materialize the opponent's expected *mobile* and *defense* board, score the deterministic per-turn matrix `M[i,j]` on one CRN-shared, adversarially-injected column set (§3), and **argmax-EV commit**, letting bank-vs-commit fall out of the search under the tight-economy tempo clock (§6). **Keep a GTO floor** so a wrong read is never punished: adversarial injection (§1) + a *gated* per-turn regret-matching mix when the exploitability gap is large (§3) + the "gate, don't decide" adapter pattern. **Grow a robust strategy set offline** with a PSRO/double-oracle exploiter league that best-responds to the Nash mixture and feeds discoveries back into the adversarial-injection set (§4), directly plugging the non-transitive holes (§7) like the diagnosed right-flank leak. **Evaluate with Nash-averaging/mElo + SPRT + a falling exploitability proxy, both sides, no-individual-matchup regression** (§7) — never Elo, sim-EV, or self-play Elo. **Everything is config-relative** (`config_transfer.md`) — the LIVE economy, shielding-Support flag, and unit stats can change per event, so retune the value knee, breach weight, and commit threshold against whatever `game-configs.json` ships.

---

**Sources (web):** [Brown & Sandholm, Science 2019 (PDF)](https://noambrown.com/papers/19-Science-Superhuman.pdf) · [science.org/aay2400](https://www.science.org/doi/10.1126/science.aay2400) · [Lanctot et al., PSRO, NeurIPS 2017](https://mlanctot.info/files/papers/nips17-psro.pdf) · [EGTA Survey, arXiv:2403.04018](https://arxiv.org/pdf/2403.04018) · [Balduzzi et al., Nash averaging/mElo, NeurIPS 2018](https://arxiv.org/abs/1806.02643) · [Survey on GTO Poker, arXiv:2401.06168](https://arxiv.org/abs/2401.06168) · [Cornell INFO2040: GTO vs Exploitative](https://blogs.cornell.edu/info2040/2017/09/05/game-theory-optimal-vs-exploitative-play-in-poker/) · [pokercoaching.com](https://pokercoaching.com/blog/exploitative-or-gto-which-is-the-better-poker-strategy/) · [casino.org](https://www.casino.org/blog/gto-poker-strategy/). Classical: Hart & Mas-Colell 2000 (regret matching); Zinkevich et al. 2007 (CFR); McMahan et al. 2003 (double oracle). **Local:** `../citadel_reference_spec.md` §5–§7, `../meta.md` §2–§3, `../discovery_methods_plan.md` §3–§4/E2–E8, `../live_config.md`, `../mechanics_addendum.md` A/C/D, `../../reference/oss_catalog.md`, `../../STRATEGY_LOG.md` #1–#3.
