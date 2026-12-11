# Terminal Strategy Bank

*Curated, reusable strategy knowledge for the Citadel/C1 "Terminal" competition. Entry point + navigation for the whole `docs/` set.*

**Status:** synthesized 2026-07-06 from five researcher findings (past-winners, game-theory, technique-catalog, config-transfer, data-assets) and cross-checked against the repo. **Config-relative throughout** — every number is derived from a `game-configs.json`, never assumed. Event ruleset drops ~2026-07-13 (`AGENT_PLAN.md`).

> **Evidence status (2026-07-15):** This is a research-navigation document, not a certified leaderboard or
> implementation record. Algorithm names, ranks, performance figures, and historical winner descriptions
> need a retained source, config, command, and raw result manifest before being used as a promotion claim.
> Recompute config-derived values against the active ruleset.

---

## What this bank is

A single, navigable knowledge base an engineer/strategist can pull from while building the agent:

- **What has actually won** (every era's winners + their techniques) → so we copy proven skeletons, not lore.
- **Why those techniques work** (the game theory) → so we adapt them instead of cargo-culting.
- **How to build/counter each one** (the technique catalog) → the actionable playbook.
- **How to survive an unknown event config** (the transfer playbook) → the day-0 procedure.
- **What data/assets exist and how to grow them** (the corpus catalog) → so we don't reinvent the pipeline.

It does **not** re-derive mechanics (see `../mechanics.md`, `../action_phase_spec.md`, `../citadel_reference_spec.md`) or the ship/latency plan (see `../infra_optimization_plan.md`). It builds *on top* of those.

---

## The bank (read in this order)

| # | Doc | What it gives you | Read when |
|---|-----|-------------------|-----------|
| 1 | [past_winners.md](./past_winners.md) | Season-by-season winners, named bots, the cross-era invariant. | First — grounds every technique in "who won with it." |
| 2 | [technique_catalog.md](./technique_catalog.md) | The actionable catalog: **A** algorithms, **B** offense, **C** defense, **D** economy — each with what/when/counter/how/source + the canonical **RPS table**. | Building or countering anything. The daily-driver doc. |
| 3 | [game_theory.md](./game_theory.md) | Foundations (what *kind* of game Terminal is) + how to USE each idea: exploit-vs-GTO, predict-then-BR, per-turn matrix, PSRO, non-transitivity/evaluation, poker→Terminal map. | Designing the search/opponent-model/eval loop. |
| 4 | [config_transfer.md](./config_transfer.md) | Preliminary transfer playbook: the invariance map, config-relative parameterization cookbook, archetype-viability gates, domain randomization, the **Day-0 re-tune procedure**. | Before tuning; on event day. |
| 5 | [data_assets.md](./data_assets.md) | Catalog of every config/bot/replay/dataset/tool on disk + how to grow the corpus and pull ranked replays. | Setting up evaluation, mining losses, generating data. |

### Related existing docs (the bank links into these — it does not replace them)

- **Mechanics & spec (ground truth):** [`../mechanics.md`](../mechanics.md) · [`../action_phase_spec.md`](../action_phase_spec.md) · [`../mechanics_addendum.md`](../mechanics_addendum.md) · [`../citadel_reference_spec.md`](../citadel_reference_spec.md) (the top-5 finisher's search architecture, §2 sim, §3 combat, §4 pathfinder, §5 economy, §7 search/value/opp-model).
- **Meta & archetypes:** [`../meta.md`](../meta.md) (§0 config eras, §1 archetypes, §2 RPS, §3 winning template, §4 season evolution, §5 who won).
- **Method / research plan:** [`../discovery_methods_plan.md`](../discovery_methods_plan.md) (CMA-ES/MAP-Elites, search-statistics fixes, Nash-averaging eval, the RL-vs-search verdict = NO).
- **The live target config:** [`../live_config.md`](../live_config.md) + `configs/competition.json` (LIVE 2026 Citadel: 8 SP start / 4 per round, 1 MP start / `1+floor(turn/5)`, 25% MP decay, shielding Support, 15 s/turn).
- **Ship path / latency:** [`../infra_optimization_plan.md`](../infra_optimization_plan.md) (Rust/PyO3 `abi3` `.so` primary + server-compiled pure-Rust insurance; **key resolution: the static-binary subprocess IPC bridge is BLOCKED on the live sandbox — never ship it**).
- **Tools & OSS:** [`../tools_and_sims.md`](../tools_and_sims.md) · [`../../reference/oss_catalog.md`](../../reference/oss_catalog.md).
- **Project state:** [`../../AGENT_PLAN.md`](../../AGENT_PLAN.md) · [`../../PROGRESS.md`](../../PROGRESS.md) · [`../../STRATEGY_LOG.md`](../../STRATEGY_LOG.md) (the falsifiable-experiment ledger — #1 baseline 80-0, #2 the 6-bot benchmark ladder, #3 the diagnosed right-flank leak).

---

## Top 10 highest-leverage takeaways

1. **Ship a config-reading SEARCH agent — it *is* the transfer engine, not just the strong play.** Pure 15 s/turn search + a fast exact action-phase simulator + opponent predictors + shallow min-max topped **every** balance era (`past_winners.md` cross-era invariant). Because the sim reads all stats from config, it re-values every candidate plan automatically when the ruleset changes — tactical adaptation for free (`config_transfer.md` M1).

2. **Exploit by default; keep a GTO floor.** The field is mostly non-adaptive scripted bots, so predict-then-best-respond (argmax-EV) is the right default — but hedge with adversarial injection + a *gated* regret-matching mix so a wrong read is never punished (`game_theory.md` §1-3).

3. **The action-phase simulator is the #1 differentiator, and its parity is the gate for everything.** Validate to **19 STRICT columns = 0 error** vs `engine.jar` before trusting it (`technique_catalog.md` A1). Pure Python ≈ 350 sims/s → you need Rust/PyO3 (~14.3k/s) to afford real search (`../infra_optimization_plan.md`).

4. **Bank-vs-commit falls out of the search — never hardcode an EV/MP threshold.** hold-all-MP is always a candidate; 25%/turn MP decay is the tempo clock that makes waiting cost real resources (`technique_catalog.md` A3/D1, `game_theory.md` §6).

5. **Fix the two search-statistics defects first — they are pure re-rankings with bounded downside.** (a) Score all candidates on one CRN-shared, seed-fixed opponent column set + sequential-halving best-arm allocation; (b) predict the opponent's **defense** board (not just mobiles) and path your offense through `current ∪ predicted` — otherwise you over-value attacks and under-value banking (`technique_catalog.md` A5/A6, `game_theory.md` §2-3).

6. **Evaluate with Nash-averaging/mElo + SPRT + a falling exploitability proxy, both sides — never raw Elo, sim-EV, or self-play Elo.** Terminal is genuinely non-transitive (RPS cycles), so Elo is incoherent and sim-EV Goodharts (`game_theory.md` §7).

7. **The recurring universal counter is the upgraded frontline/corner turret** (6 SP: dmg 6→20, range 2.5→3.5, HP 60→100). It beats BOTH interceptor screens AND demolisher escorts — the single highest-priority defensive tech (`technique_catalog.md` RPS table / C1).

8. **The one diagnosed live leak: our right flank folds to a demolisher-funnel because turret range < demolisher range** (3.5 < 4.5). Fix with depth-staggered turrets behind sponge walls / a MAP-Elites flank-hardened elite — but **gate it on the config predicate** `turret_upg.range < demolisher.range` so it auto-disables if an event buffs turret range (`technique_catalog.md` C4/A9, `config_transfer.md` §3, `../../STRATEGY_LOG.md` #3).

9. **Three contradictions MUST be resolved Day-0 from line-1 of a real event replay:** (a) **shield-vs-economy Support** (`support.shield_per_unit > 0`?); (b) **Support upgrade cost +2 vs +4 SP** (config says +2; reference loader implies +4 — dump SP deducted in a scripted match); (c) refresh the ranked-replay `comp_id` + cookie and re-validate sim parity under the new economics (`config_transfer.md` §5, `data_assets.md` §4, `technique_catalog.md` D5).

10. **The strongest public reference is a TOP-5 finisher (TahaKhanM / `CitadelTerminal`), not the champion; the marquee global winners don't publish algos.** Treat it as a behavioral reference and clean-room reimplement. Deep RL/self-play is a **decisive NO** — no public RL agent ever reached the top (Draves' ML fork ~40th) (`past_winners.md`, `game_theory.md` §4, `../discovery_methods_plan.md` §3).

---

## The cross-era invariant (the one bet that always paid)

> **Every era's top finishers = a defensive skeleton that steers enemy paths into turrets + a fast custom action-phase simulator + opponent predictors + shallow min-max.** Only the *numbers and which archetype is viable* changed per config; the architecture never did. Lock this in; tune the rest. (`past_winners.md`, `config_transfer.md` §6, `../meta.md` §5.)

## The golden rule: CONFIG-RELATIVE, always

Community material spans **three balance eras** (`../meta.md` §0): 2018 shield-Encryptor · season-5 economy-Support (the repo starter) · **LIVE 2026 Citadel** shielder-Support + tight economy (`../live_config.md`). **Port the idea, re-derive the numbers.** Coordinates transfer (28×28 geometry is invariant); costs/HP/income/ranges/toggles/timing do not. Read `config["unitInformation"]` at load; put every decision threshold behind a derived quantity or a gate predicate (`config_transfer.md` §2-3). The prime directive from `AGENT_PLAN.md`: *never hardcode a stat/cost/timing.*

## Provenance & verification conventions

- **`[UNVERIFIED-snippet]`** — sourced from a cached search snippet; `forum.c1games.com` returns `ECONNREFUSED` in 2026, so all forum threads (maze wall lists, ping-cannon meta, S3/S5/S7 stat deltas) are cached-only.
- **`[UNVERIFIED]`** — an idea/claim not yet grounded in a local doc, fetched source, or measured run.
- **Clone code is licensed-unclear** — `reference/clones/CitadelTerminal` (top-5) and the Lostkids/Travelling-Salesmen families are **behavioral references**; clean-room reimplement per `../citadel_reference_spec.md` §9. Coordinates/atoms quoted from them are read directly from the shipped code.
- **Marquee global winners (Smite/Stanford '21, QY/Cambridge '22) never published algos** (C1 norm) — their techniques are *inferred* from blogs + `../meta.md`, not primary code.
