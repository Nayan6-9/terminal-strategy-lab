# Past Winners & Meta Timeline

*Who actually won each Terminal era, with what technique — so we copy proven skeletons, not lore. Part of the [Strategy Bank](./README.md); see [technique_catalog.md](./technique_catalog.md) for how to build each archetype and [game_theory.md](./game_theory.md) for why they work. Builds on [`../meta.md`](../meta.md) §5.*

> **Config-era caveat** (`../meta.md` §0): community material spans **three balance eras**. Anything about "Encryptor shields your pings" is 2018-era; the repo's starter config is season-5 (economy Support); the **live 2026 Citadel** server runs yet another variant (shielder Support + tight economy, `../live_config.md`). **Techniques below are config-relative — port the idea, re-derive the numbers.** Forum content is retrievable only via cached search snippets (`forum.c1games.com` returns `ECONNREFUSED` in 2026); those items are `[UNVERIFIED-snippet]`.

---

## Master chronology (events · winners · technique)

| Date / season | Event | Winner (members / school) | Prize | Archetype + technique | Source |
|---|---|---|---|---|---|
| 2018 (S1–S2) | Online ladder + "CB Challenge" | **AdrianMargel — "sawtoothV2"** (originator of the 9-11-13 maze); 4 of top 8 were maze algos | — | **Static serpentine maze** (diagonal wall rows y=9/11/13), non-adaptive, ≤92 cores, mass-EMP from `[24,10]` every turn | [Regarding Maze Algos](https://forum.c1games.com/t/regarding-maze-algos/472) `[UNVERIFIED-snippet]` |
| 2018–19 forum | "Turn Simulation" / "Prediction Phase" threads | Top-ladder posters **Isaac, Aeldrexan, AlexM** (leaderboard names, not event winners) | — | Emergence of **custom action-phase simulators** + **opponent predictors**; row-3 EMP line noted strong | [Turn Simulation #31](https://forum.c1games.com/t/turn-simulation/566/31), [State of the Art: Prediction Phase](https://forum.c1games.com/t/state-of-the-art-prediction-phase/843) `[UNVERIFIED-snippet]` |
| Jan 26 2019 | **TERMINAL: LIVE @ Waterloo** (first live event; $25k pool) | **Team9_v26q3** (Bilkstad, Pradeep, Saraogi — Waterloo CS) — $10k | $10k | Not disclosed; runner-up **"Team7_PingCannon"** (Benner, Shah) → **scout/ping cannon** was the salient live archetype | [C1 blog: Waterloo $25k](https://www.correlation-one.com/blog/waterloo-students-take-home-25k-in-cash-prizes-at-terminal-live-ai-coding-competition) |
| 2019 (S3) | Config change | — | — | **Meta shift:** unit **speed AND damage doubled** → rushes/EMP far more lethal, tempo accelerates | [Welcome to Season 3](https://forum.c1games.com/t/welcome-to-season-3/1162) `[UNVERIFIED-snippet]` |
| Sept 2019 | **Terminal LIVE regionals** (university tour, ~$25k each: Waterloo, UMich, Harvard, UT-Austin, UIUC, CMU…) | UMich-live: **Ryan Draves 2nd → 3rd global**. Harvard #1: **The Travelling Salesmen**. UT-Austin 1st: Singh/Jain/Saravanan ($12k) `[UNVERIFIED]`. UIUC 2nd: **jmathur25** | up to $25k/event | Draves = **modular simulator + "army of predictors" + shallow min-max** (the canonical template). Travelling-Salesmen = **adaptive side-opening EMP funnel**. CMU **Team 6 (Griffin Keglevich)** = sim value fn `3.5·units_reaching + struct/core dmg`; CMU 13 & 17 = interceptor/scrambler defense + demolisher-escort | [Ryan Draves](https://medium.com/terminal-player-strategies/ryan-ds-terminal-strategy-eaa39f123a7e), [Team 6](https://medium.com/terminal-player-strategies/the-terminus-of-our-terminal-strategy-19c96da2acf5), [Travelling-Salesmen repo](https://github.com/The-Travelling-Salesmen/terminal-c1) |
| late 2019 | Online ladder consensus | (no single winner) | — | **"Disguised ping cannon" meta** — top algos all fundamentally ping cannons: "lock the middle, then play the sides; whoever does it first wins" | [Disguised Ping Cannon Meta?](https://forum.c1games.com/t/disguised-ping-cannon-meta/1446) `[UNVERIFIED-snippet]` |
| ~2019–20 (S5) | Config change | — | — | **Support becomes an ECONOMY building** (+1 MP/round, upgrade +2 SP); shields off. **This is the repo's starter config.** | [Season 5 Launch](https://forum.c1games.com/t/season-5-launch/1494) `[UNVERIFIED-snippet]` |
| S6 | Config change | — | — | Iterative tweak, no archetype upheaval | [Welcome to Season 6](https://forum.c1games.com/t/welcome-to-season-6/1634) `[UNVERIFIED-snippet]` |
| S7 | Config change + online season | Week-1 "Demorf"-style defensive algo | — | **Encryptor REMOVED → Factory** (30 HP, cost 4, +1 MP/turn). Meta arc: Interceptor-heavy → countered by Wall+Turret → won by **EMP corner-breach + upgraded factories out-economizing** | [S7 Config](https://forum.c1games.com/t/season-7-config-discussion/1772), [S7 Week 1 Meta](https://forum.c1games.com/t/terminal-online-s7-week-1-meta-discussion/1797) `[UNVERIFIED-snippet]` |
| S8 | Config frozen | — | — | Config **frozen / "runs indefinitely"**; Terminal Online **de-prioritized** — energy moves to sponsored live/global events | [Season 8 Details](https://forum.c1games.com/t/season-8-details-terminal-online-seasons-de-prioritized/1851) `[UNVERIFIED-snippet]` |
| Spring 2021 | **1st Terminal Global Championship** (5,000+ students, 17 unis) | **Team "Smite"** (Sardana, Patel, Vale — **Stanford**) — $30k. Final Four also: Cambridge&ETH, Princeton, Waterloo | $30k | **Not disclosed** (C1 asks top teams not to publish full algos) | [C1 blog: Stanford win](https://www.correlation-one.com/blog/stanford-university-win-first-terminal-global-championship) |
| Summer 2021 | Summer Invitational | 1st **Smite** (Stanford); 2nd **Try:except:** (UIUC/Cornell/OSU); 3rd **NEO** (UT Austin/A&M/USC); 4th **Tothemoon** (Waterloo) | — | Not disclosed | [C1 blog: Terminal 2021-2022](https://www.correlation-one.com/blog/terminal-2021-2022) |
| Fall 2021 regionals | East/Central/APAC/West/Europe | E: **Try:except:** (Cornell); C: **Ratmen** (CMU); APAC: **Silence Fortune Hunter** (SJTU/SWUFE); W: **Evo** (UC Berkeley); EU: **SGH** (Warsaw) | — | Not disclosed (names only) | [C1 blog](https://www.correlation-one.com/blog/terminal-2021-2022) |
| Spring 2022 regionals | East/West/Europe/Midwest | E: **Dolichocephalic Developers** (Georgia Tech); W: **Mighty Pandas** (Caltech); EU: **Sarma** (Zagreb); MW: **Apex** (Northwestern) | — | Not disclosed | [C1 blog](https://www.correlation-one.com/blog/terminal-2021-2022) |
| Mid-2022 | **2022 Global Championship** (4,500+ applicants) | 1st **QY** (Zhao, Guo — **Cambridge**) $30k; 2nd **The Economists** (Warsaw) $10k; 3rd **Eleemosynary Engineers** (Georgia Tech) $5k; 4th **MONKUMRET** (Harvey Mudd) $5k | $30k top | QY emphasis (`../meta.md`): **turret-exposure-maximizing walls + strong prediction** | [C1 blog](https://www.correlation-one.com/blog/terminal-2021-2022) |
| June 2022 | **High School Terminal** (~100 students, 35 teams) | 1st **Chalupas** (Villareal, Erdman — Lincoln HS Portland); 2nd **Raptors**; 3rd **UCC_CAA** (Gordon Liang et al.) | iPads | Not disclosed | [C1 blog: HS Terminal](https://www.correlation-one.com/blog/hs-terminal) |
| ~2022 | **Terminal APAC** (C1 × Citadel) | **Lostkids** (nknguyenhc) — **3rd overall** | — | **Funnel + killbox → "Python-2L-AET"**: V-shape 2-layer wall, side-mounted **upgraded turrets**, refund-and-replace, **predictive wall↔interceptor switching**, redirection. Abandoned demolisher-escort (corner turrets kill it) | [Lostkids repo](https://github.com/nknguyenhc/Terminal-Lostkids) |
| 2022 | **Terminal C1 Midwest** (24 teams) | **langsonzhang** UofT team — **#5/24** | — | **FUNNEL** algo (no minimax/ML) | [Midwest 2022 repo](https://github.com/langsonzhang/Terminal-C1-Midwest-2022) |
| ~2023 | Online ladder (55k competitors) | **Nick Pestov** — peak **2486, #22 world** (Aug 22), beat the world **#2** (2918-rated) | — | Tournament-grade heuristic bot (strategy in code only) | [Nick-Pestov repo](https://github.com/Nick-Pestov/Top-25-Global-Leaderboard-AI-Algorithm) |
| 2023 | Summer Invitational ($15k) + HS Terminal (**Gordon Liang** won) + Quant Challenge (new) + 10-event Spring Series | as noted | $15k pool | Not disclosed | [Year in Review 2023](https://www.correlation-one.com/blog/year-in-review-2023) |
| — | Citadel Securities Terminal (year unspecified) | **vishruthb** — **Top 24 in US** | — | Not disclosed (README thin) | [vishruthb repo](https://github.com/vishruthb/terminal) |
| **Spring 2026** | **2026 Citadel Terminal** (1,000+ entrants; ranked ELO ladder; replay dated 2026-04-23) | **Muhammad Taha (TahaKhanM)** — **Top 5 of 1,000+** (NOT #1 — see below) | — | **Pure search, zero hand-tuned rules**: ~2,500 candidate plans/turn → sample K opponent replies from a **427-replay prior** → roll through a **from-scratch Rust action-phase sim** (14.3k games/s single-core, replay-parity vs `engine.jar`) → commit max-EU. Plus a lightweight **opponent classifier** + **funnel detector** that only *gate/expand* the search | [CitadelTerminal repo](https://github.com/TahaKhanM/CitadelTerminal); `../citadel_reference_spec.md`, `../live_config.md` |

---

## Named strong bots / players — signature index

*(build-on to `../meta.md` §5)*

- **AdrianMargel — sawtoothV2** — the **9-11-13 diagonal maze**, deliberately *non-adaptive* (same build every game, ≤92 cores, EMP from `[24,10]`). Proof a hard-coded serpentine could win the classic ladder. → `technique_catalog.md` C3.
- **Ryan Draves (3rd global 2019 / 2nd UMich-live)** — **modular action-phase simulator + a class hierarchy of "predictors" + 1–2 ply min-max** vs a *materialized predicted enemy board*; early-game EV discipline (discount uncertain scores). His pure-ML fork `ML_Bootstrap` (supervised imitation for defensive placement) reached only **~40th** — the canonical evidence that **handcrafted-sim > ML** here. → `technique_catalog.md` A1/A3/A5, `game_theory.md` §4.
- **Griffin Keglevich / CMU Team 6** — sim **value function `3.5 × units_reaching_enemy_base + structure/core damage`**; build defense where the opponent is *threatening*, not in fixed order. Team 6's PPO net was abandoned ("action space too vast") → pivoted to heuristic sim+search.
- **The Travelling Salesmen (Harvard #1, 2019)** — **aggressive adaptive side-opening EMP funnel** — `is_right_opening` flips the vulnerable side and reconfigures wall+lane each turn; `spawn 1000 EMP` (engine caps to affordable MP); `save_cores` to bank. → `technique_catalog.md` B2/B7 (this is `snorkeldink`/`frumblesnatch` in our sparring set).
- **Lostkids / nknguyenhc (APAC 3rd)** — **Python-2L-AET** V-wall + upgraded side turrets + refund-and-replace + **predictive wall↔interceptor switching** + **redirection** ("we ranked high because few use redirection"). Its bundled `game-configs.json` matches our season-5 numbers exactly. → `technique_catalog.md` C2/C6/C8/C9.
- **Isaac / Aeldrexan / AlexM** — forum-era top-ladder names who drove the **simulator + prediction** consensus. `[UNVERIFIED-snippet]` — ladder reputation only, no event placement confirmed.
- **Nick Pestov** — heuristic tournament bot, **2486 peak / #22 world / beat world #2**. A runnable sparring partner (`algo_strategy.py`).
- **Muhammad Taha / TahaKhanM (Citadel 2026 top-5)** — **search-over-heuristics**, replay-parity Rust sim, loss-driven iteration (each of `smart_oracle_vd → _F → _F2` gated on keeping every prior win; final **12–0** local benchmark that included **Lostkids, the Midwest algo, and the Georgia Tech finalist algo** — a direct cross-era bridge from the 2022 finalists to the 2026 winner). → the primary architecture reference (`../citadel_reference_spec.md`).

---

## Meta evolution — the through-line

*(add-on to `../meta.md` §4)*

1. **2018 classic:** static defense wars — **maze/sawtooth** (attrition) vs **ping-cannon corner rush** (burst). First custom **simulators + predictors** appear at the top of the ladder.
2. **2019 (S3 speed+dmg doubled):** offense-tempo spike; ladder collapses toward the **"disguised ping cannon"** consensus; the **university LIVE tour** ($25k events) crowns sim+predict+min-max teams (Draves) and adaptive EMP funnels (Travelling-Salesmen). Two forks of aggression: **ping-cannon rush** vs **EMP funnel/escort**.
3. **S5→S7 config drift:** Support **shield → economy (S5) → removed for Factory (S7)**. Economy/tempo archetype rises; S7 online meta cycles **interceptor → wall+turret → EMP-breach+upgraded-factory**. S8 freezes the config and de-emphasizes the online season.
4. **2021–2022 Global Championship era (Citadel-sponsored):** competition consolidates into regional→global brackets. Winners (**Stanford Smite '21, Cambridge QY '22**) run **turret-exposure walls + heavy prediction** — the same skeleton, now behind closed algos.
5. **2026 Citadel (the current target):** the template's endpoint — **pure 15 s/turn search + a fast exact simulator + a replay-trained opponent prior**, with hand-rules relegated to *gating* the search. Config regresses to a **shielder Support + very tight economy** (SP 8 start / 4 per round, MP `1+floor(turn/5)`, 25% decay) — so **shielded scout cannons + upgraded-turret funnels** define combat, and **bank-vs-commit** is the core per-turn decision.

---

## Cross-era invariant (the one bet that always paid)

> Every era's top finishers = **a defensive skeleton that steers enemy paths into turrets + a fast custom action-phase simulator + opponent predictors + shallow min-max.** No public evidence any **pure RL/self-play** agent ever reached the top (Draves' ML fork ~40th; `wz-ml/termite`, `PForet/TC1`, academic RL repos report no leaderboard finish) — consistent with `../discovery_methods_plan.md`'s RL-vs-search verdict = **NO.** This is the architecture to lock in; only the numbers and which archetype is viable change per config (`config_transfer.md` §6).

---

## Gaps / to-verify

- **The 2026 Citadel #1 is not public.** Our reference is the **top-5 finisher** `TahaKhanM` — the strongest documented 2026 approach available. (The `../infra_optimization_plan.md` notes the actual leaderboard **#1 (ELO 2031) shipped a server-compiled pure-Rust algo**, also not public.) Do not represent `CitadelTerminal` as the champion.
- **No published algo for the marquee global winners** (Smite/Stanford, QY/Cambridge) — C1's "don't publish full algos" norm. Their techniques are *inferred* from blog + `../meta.md`, not primary code.
- **Forum threads are cached-snippet-only** (`forum.c1games.com` refuses connection in 2026). Exact S3/S5/S7 stat deltas, full sawtooth wall lists, and the Isaac/Aeldrexan/AlexM technique details are `[UNVERIFIED]` beyond the quoted snippets.
- **2019 regional roster incomplete:** UT-Austin 1st (Singh/Jain/Saravanan, $12k) is from a search summary, not a primary page — `[UNVERIFIED]`. Full CMU/UMich/UIUC/Harvard live placements were not fully enumerable.
- **2024–2025 events** returned no results (Citadel careers pages exist but no published winners) — likely private/recruiting-only cycles between the 2023 series and the 2026 Citadel ladder.

---

**Relevant local files:** `../meta.md`, `../../reference/oss_catalog.md`, `../citadel_reference_spec.md`, `../live_config.md`, `reference/clones/CitadelTerminal/README.md`, `reference/clones/Top-25-Global-Leaderboard-AI-Algorithm/README.md`. See [data_assets.md](./data_assets.md) §2 for the runnable, config-normalized versions of these bots (`algos/sparring/*`) and their live-config ladder win-rates.
