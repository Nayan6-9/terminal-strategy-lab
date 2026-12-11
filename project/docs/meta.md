# Terminal (C1 / Citadel) — Strategy Meta & Archetypes

> Terminology map (old guides -> our season-5 config): **Filter = Wall (FF)**, **Encryptor = Support (EF)**, **Destructor = Turret (DF)**, **Ping = Scout (PI)**, **EMP = Demolisher (EI)**, **Scrambler = Interceptor (SI)**. "Stability" = HP; "Cores" = SP (Structure Points); "Bits" = MP (Mobile Points).

## 0. Config-era calibration (read first — bears on every archetype)

Community material spans three balance eras. Ours sits in the middle.

- **Old era (2018, seasons 1–3, pre-upgrade):** the 2018 forum threads + [pythonprogramming.net](https://pythonprogramming.net/correlation-one-terminal/) describe this. Encryptor is a **shield/booster** for your info units; no upgrades. Any "Encryptor shields your pings" advice is from this era.
- **Our era (season-5 / `seasonCompatibilityMode 5`):** verified from the team's own `game-configs.json` and the engine's replay output. **Support is a pure ECONOMY building** — `shieldRange 0`, `generatesResource1:1` (1 MP/round), upgrade `generatesResource2:2` (2 SP/round), no `shieldPerUnit`. Upgrades exist. `startingHP 40`, `maxBits 150`, `bitDecay 0.25`. The [Terminal-Lostkids `game-configs.json`](https://github.com/nknguyenhc/Terminal-Lostkids) matches these numbers exactly.
- **Late era (S7+):** Encryptor was **removed** entirely and replaced by the **Factory** (30 HP, cost 4, +1 MP/turn, +1 SP/turn upgraded) — confirming the Encryptor -> economy-building trajectory our S5 config is mid-way through. Source: [Season 7 Config Discussion](https://forum.c1games.com/t/season-7-config-discussion/1772).

**Two stale-guide divergences to correct for:**
1. **"Support/Encryptor shields your rush" is STALE for our config.** Shields are off (`shieldRange 0`); Support is economy-only. Recalibrate any "shield the scouts" advice. (⚠️ but the live 2026 Citadel *competition* server may run a shielder Support — see `mechanicsAddendum` for the season-variance flag and how to confirm.)
2. **"Demolishers eat the front wall" is CORRECT** and consistent with our config (Demolisher `dmg_s = 6`). It's Turrets and Interceptors that cannot damage structures (`attackDamageTower` absent -> `damage_f = 0`).

---

## 1. Archetypes

Each entry: what it is / how it's built (concrete coords where sourced) / when it spikes / counters.

### Archetype 1 — Ping Cannon / Scout Cannon (corner rush)
- **What:** a walled *channel* funnels a huge single-turn burst of Scouts into one corner of the enemy edge; wall geometry protects your own scouts while mass overwhelms one point. "A rush of pings that target a corner." Sources: [Tips on countering ping cannons](https://forum.c1games.com/t/tips-on-countering-ping-cannons/732), [CMU Team 17](https://medium.com/terminal-player-strategies/cmu-team-17-terminal-strategy-e0adc7f387f9).
- **How built (S5-era, working code):** [Terminal-Live-Citadel](https://github.com/JonathanQuang/Terminal-Live-Citadel/blob/master/algo_strategy.py) spawns Scouts from `[13,0]`/`[14,0]` (requests 1000, engine caps to affordable MP), a Support block at `[[13,2],[14,2],[13,3],[14,3]]`, Turrets at `[[9,9],[18,9],[13,8]]`, and fires on a modular cadence (~every 3rd turn) so MP banks between shots. Spawn side chosen by `least_damage_spawn_location()`.
- **When it spikes:** the banked turn — fire when MP affords ~15+ scouts (income `5+floor(turn/10)`, 25% decay). Cadence commonly every 2–3 turns.
- **"Disguised ping cannon" meta:** by late 2019 the leaderboard consensus was that most top algos were fundamentally ping cannons: "lock down the middle, then play the sides; whoever achieves this first wins." [Disguised Ping Cannon Meta?](https://forum.c1games.com/t/disguised-ping-cannon-meta/1446).
- **Counters:** (a) **reactive corner defense** — detect the channel early and stack Turrets/Walls on the targeted corner before the channel grows too big to break; (b) **Interceptors** as a body-wall to soak the wave (`dmg_i 20`, 40 HP); (c) wall geometry that **redirects** the scout lane back through your turret killzone (Archetype 5).

### Archetype 2 — EMP / Demolisher Line (attrition breach)
- **What:** use the Demolisher's long range + high damage (`dmg_i 6`, `dmg_s 6`, range 4.5) to sit outside turret range and chew the enemy front wall line, opening a breach without taking return fire. Source: [Griffin Keglevich / Team 6](https://medium.com/terminal-player-strategies/the-terminus-of-our-terminal-strategy-19c96da2acf5).
- **How built:** [LyndonFan algo](https://github.com/LyndonFan/C1TerminalGame/blob/master/algo_strategy.py) triggers a Demolisher attack only when it detects `>10` enemy stationary units in the front rows (`y=14,15`); otherwise sends scouts. The canonical maze-era version spawns EMPs from a single corner tile every turn.
- **When it spikes:** Demolishers cost 3 MP; bank 2–4 turns for a 4–8 unit volley. EMP-spam "cut through defenses on the side where they spawn" and hard-counters static mazes.
- **Counters:** (a) **keep valuable Turrets/Supports out of the front rows** so the line can't outrange them — it eats only cheap front Walls while your deeper turrets still fire; (b) **Interceptors** to body-block the slow Demolishers (timing is hard to predict); (c) reactive turret rebuild at the breach column. Sources: [Countering enemy's EMP](https://forum.c1games.com/t/countering-enemys-emp/431), [CMU Team 17](https://medium.com/terminal-player-strategies/cmu-team-17-terminal-strategy-e0adc7f387f9).

### Archetype 3 — Maze / Serpentine defense (the "9-11-13" sawtooth)
- **What:** the dominant defensive archetype of the classic era. Walls laid in a diagonal serpentine force enemy mobile units onto a long winding path maximally exposed to your turrets, while your own EMPs hit the enemy front line without taking damage. Source: [CMU Team 17](https://medium.com/terminal-player-strategies/cmu-team-17-terminal-strategy-e0adc7f387f9).
- **Canonical build:** AdrianMargel's **sawtoothV2** — "originator of the 9-11-13 maze" (diagonal wall rows at y=9/11/13) — won the CB challenge with a **non-adaptive** approach: builds the same structures in the same order every game, never spends >92 cores, and spawns as many EMPs on `[24,10]` as it can each turn. 4 of the top 8 in that challenge were maze algos. Source: [Regarding Maze Algos](https://forum.c1games.com/t/regarding-maze-algos/472). *(Exact numbers from cached forum snippet — treat as approximate.)*
- **When it spikes:** slow scaling — wins by out-attriting, not a burst turn.
- **Counters:** (a) **corner rush before the maze completes** — hit corners the static build can't reprioritize; (b) one-sided EMP spam; (c) multi-batch scout spam that outpaces rebuild. Sources: [Tips on beating maze algos](https://forum.c1games.com/t/tips-on-beating-maze-algos/532), [Regarding Maze Algos](https://forum.c1games.com/t/regarding-maze-algos/472).

### Archetype 4 — Interceptor / Scrambler stall (defensive economy)
- **What:** deploy Interceptors as disposable bodies to destroy incoming mobile waves (`dmg_i 20`, 40 HP, **cannot hit structures**), buying time and preserving edge HP while you out-economy. CMU Team 13 built "Scrambler-emphasis defensive strategies." Source: [CMU Team 13](https://medium.com/terminal-player-strategies/cmu-team-13-our-experience-at-terminal-live-33d909647621).
- **How built:** [Terminal-Live-Citadel](https://github.com/JonathanQuang/Terminal-Live-Citadel/blob/master/algo_strategy.py) caps Interceptors at **2 per turn**, spawned at random edge tiles when `MP >= cost`. [Lostkids](https://github.com/nknguyenhc/Terminal-Lostkids) uses Interceptors specifically vs *multi-batch* scout spam, choosing the side with fewer enemy interceptors.
- **When it spikes:** reactive — spent the moment an incoming wave is predicted; no banking (you want bodies on the field the turn the enemy attacks).
- **Counters:** (a) **upgraded frontline Turrets** — "our interceptor defense is weak against upgraded frontline turrets; the interceptors are destroyed before intercepting"; (b) **EMP/Demolisher line** (interceptors can't stop a wall-eating Demolisher); (c) over-committing loses on tempo (you never score). Source: [Lostkids README](https://github.com/nknguyenhc/Terminal-Lostkids).

### Archetype 5 — Funnel + Killbox (horizontal wall, two-entrance)
- **What:** the 3rd-place APAC (Citadel) core. A horizontal wall with **2 entrances**; when an enemy tries to reach the edge, geometry maximizes turret exposure. Entrances open when attacking, close when defending ("when the entrances are closed, one batch of scouts is not enough to get through"). Source: [Lostkids README](https://github.com/nknguyenhc/Terminal-Lostkids).
- **How built:** pre-defined build order; middle heavily turreted so center attacks get redirected into the killzone. Their refined "Python-2L-AET" = **V-shape 2-layer wall**, wall-to-wall, with **3 upgraded Turrets at the front near each edge** to clear demolishers/scouts aimed at corners, plus refund-and-replace of weakened walls/turrets each turn.
- **When it spikes:** defensive/scaling; offense fires only when MP is banked.
- **Counters:** (a) **same-side attack while their entrance is open** (their side is vulnerable when attacking); (b) **redirection with strong side reinforcement** — force scouts on a long path and wall off the edge so they never score ("we ranked high because few people use redirection"). Source: [Lostkids README](https://github.com/nknguyenhc/Terminal-Lostkids).

### Archetype 6 — Escort (Demolisher + Interceptor push)
- **What:** Demolishers break the wall while Interceptors screen/tank. "Escort strategy of EMPs and Scramblers from the optimal position." Sources: [CMU Team 17](https://medium.com/terminal-player-strategies/cmu-team-17-terminal-strategy-e0adc7f387f9), [CMU Team 13](https://medium.com/terminal-player-strategies/cmu-team-13-our-experience-at-terminal-live-33d909647621).
- **When it spikes:** banked multi-unit push (Demolishers 3 MP + Interceptors 1 MP).
- **Known failure mode / counter:** **upgraded corner turrets kill the escort before the wall opens** — Lostkids explicitly abandoned demolisher-escort because "demolishers are still destroyed by upgraded turrets at the sides before they can open the walls." Source: [Lostkids README](https://github.com/nknguyenhc/Terminal-Lostkids).

### Archetype 7 — Economy / Support tempo (the Encryptor -> Factory line)
- **What:** invest SP into economy buildings (our Support: +1 MP/round, upgrade +2 SP/round) to out-scale, then convert the surplus into a bigger late burst. This is the archetype our S5 economy-Support enables; it became *the* centerpiece in S7 as the Factory. Source: [Season 7 Config Discussion](https://forum.c1games.com/t/season-7-config-discussion/1772).
- **S7 meta example:** week-1 winner "Ring road bets" ran heavy Wall+Turret to blunt an Interceptor-heavy meta, and lost only to "Demorf's similar defensive strategy, which outpaced them using EMPs to breach a weak corner and **upgraded factories to generate more cores**." Source: [S7 Week 1 Meta](https://forum.c1games.com/t/terminal-online-s7-week-1-meta-discussion/1797).
- **Counter:** rush/aggression before the economy compounds — any burst archetype that ends the game early denies the scaling payoff.

---

## 2. Rock-paper-scissors summary (encode into strategy selection)

| Strategy | Beats | Beaten by |
|---|---|---|
| Single-batch scout spam | thin/single-layer walls | wall-funnels (A5), Interceptors (A4) |
| Multi-batch scout / ping cannon | single-layer walls, thin mazes | Interceptor walls, reactive corner turrets |
| Interceptor / Scrambler stall | scout spam | **upgraded frontline turrets**, EMP/Demolisher lines |
| EMP/Demolisher line & escort | wall-heavy / maze fronts | **upgraded corner turrets outside its lane**, keeping valuable towers out of front rows |
| Static maze (sawtooth) | the field, by attrition | specific-corner rushes, one-sided EMP spam it can't reprioritize |
| Redirection (wall off the edge) | scout spam / ping cannons | rarely used historically -> under-countered |

Sources: [Lostkids README](https://github.com/nknguyenhc/Terminal-Lostkids), [Tips on countering ping cannons](https://forum.c1games.com/t/tips-on-countering-ping-cannons/732), [Countering enemy's EMP](https://forum.c1games.com/t/countering-enemys-emp/431), [Regarding Maze Algos](https://forum.c1games.com/t/regarding-maze-algos/472), [Griffin Keglevich](https://medium.com/terminal-player-strategies/the-terminus-of-our-terminal-strategy-19c96da2acf5).

**Recurring universal counter:** upgraded frontline/corner Turrets (4 SP: dmg 5->15, range 2.5->3.5) beat BOTH interceptor screens and demolisher escorts. Prioritize as defensive tech; if we run escort/interceptors, plan around the enemy's corner turrets.

---

## 3. How to build a competitive algo (synthesized from the winning template)

The winning meta in every era = **solid defensive skeleton + fast custom simulator + opponent predictors + shallow min-max**. ML/RL reached mid-ladder at best (see meta evolution).

1. **Defensive skeleton first.** A stable wall+turret frame (funnel/killbox, A5) that steers *enemy* paths into your turrets. Add **reactive defense**: when scored on at `(x,y)`, stack a Turret at `(x,y+1)`/`(x,y+2)` next turn (used by [Terminal-Live-Citadel](https://github.com/JonathanQuang/Terminal-Live-Citadel/blob/master/algo_strategy.py) and [LyndonFan](https://github.com/LyndonFan/C1TerminalGame/blob/master/algo_strategy.py)). Build extra defense where the opponent is *threatening*, not in a fixed order (Team 6).
2. **Action-phase simulator.** Frame-by-frame `simulate(unit-set, spawn-locations)` returning expected damage dealt/taken. Team 6's value function: `3.5 * units_reaching_enemy_base + structure/core_damage`; spawn the argmax candidate. Ryan Draves made it *modular* so each sim component is swappable. Sources: [Team 6](https://medium.com/terminal-player-strategies/the-terminus-of-our-terminal-strategy-19c96da2acf5), [Ryan Draves](https://medium.com/terminal-player-strategies/ryan-ds-terminal-strategy-eaa39f123a7e).
3. **Opponent predictors.** Track enemy MP exactly (income `5+floor(turn/10)`, 25% decay, cap 150) and spend history. A predictor that sees the enemy *banking* forecasts the turn their MP crosses an attack threshold, and pre-builds defense. More advanced: materialize a *predicted enemy board* (spend their forecasted resources) and evaluate your attack against the board you EXPECT, not the current one (Ryan Draves' "army of predictors," a class hierarchy so adding one is cheap). Thread: [State of the Art: Prediction Phase](https://forum.c1games.com/t/state-of-the-art-prediction-phase/843).
4. **Shallow min-max.** Simulate outcomes over combinations of X defensive and Y offensive placements; score to maximize self / minimize opponent against the predicted board (Ryan Draves). 1–2 ply max-min, not full expectiminimax.
5. **Early-game EV discipline.** Use different eval metrics early: discount scoring outcomes for unknown enemy defenses that could cheaply block next turn, and penalize attacks that route into enemy-structure range early. Effectively raises the bar for committing MP vs banking when predictor confidence is low (Ryan Draves).
6. **Performance is the bottleneck.** Stock `navigation.py` is too slow to search more than a few dozen arrangements; a dev reported a ~6-7x speedup optimizing it. Vectorize, cache paths by board-hash, re-path only the affected region on wall death. Thread: [Faster pathing algorithm](https://forum.c1games.com/t/faster-pathing-algorithm/408).

---

## 4. Meta evolution, season to season

- **Season 3:** unit **speed and damage doubled** — a major tempo shift making rushes/EMP far more lethal. [Welcome to Season 3](https://forum.c1games.com/t/welcome-to-season-3/1162). *(cached snippet)*
- **Classic era (2018, CB challenge):** maze/sawtooth dominance (9-11-13, sawtoothV2) + ping-cannon corner rushes; prediction/turn-simulation "predictor" engines emerge at the top. Sources: [Regarding Maze Algos](https://forum.c1games.com/t/regarding-maze-algos/472), [State of the Art: Prediction Phase](https://forum.c1games.com/t/state-of-the-art-prediction-phase/843).
- **2019:** "everything is a disguised ping cannon" — lock-down-middle-then-play-sides consensus at the top. [Disguised Ping Cannon Meta?](https://forum.c1games.com/t/disguised-ping-cannon-meta/1446).
- **Season 5 (our config):** Support becomes an **economy** building (`generatesResource`, not shield); upgrades exist. [Season 5 Launch](https://forum.c1games.com/t/season-5-launch/1494). Citadel-era meta this maps to: **scout-spam vs wall-funnel vs interceptor** ([Lostkids](https://github.com/nknguyenhc/Terminal-Lostkids)).
- **Season 6:** iterative config tweak. [Welcome to Season 6](https://forum.c1games.com/t/welcome-to-season-6/1634).
- **Season 7:** Encryptor **removed**, **Factory** introduced (30 HP, cost 4, +1 MP/turn, +1 SP upgraded); early meta Interceptor-heavy, countered by Wall+Turret, with EMP corner-breach + upgraded-factory economy winning. [S7 Config](https://forum.c1games.com/t/season-7-config-discussion/1772), [S7 Week 1](https://forum.c1games.com/t/terminal-online-s7-week-1-meta-discussion/1797).
- **Season 8:** config **frozen / "runs indefinitely"**, Terminal Online de-prioritized. [Season 8 Details](https://forum.c1games.com/t/season-8-details-terminal-online-seasons-de-prioritized/1851).

## 5. Who actually won (proof the template works)

- **2022 Global Championship:** Team **"QY" (Cambridge)** — $30k. Emphasis: turret-exposure-maximizing walls + strong **prediction**. [C1 blog](https://www.correlation-one.com/blog/terminal-2021-2022).
- **Summer Invitational 2021:** Team **"Smite" (Stanford)**. [C1 blog](https://www.correlation-one.com/blog/terminal-2021-2022).
- **TERMINAL: LIVE:** Waterloo students took **$25k**. [Waterloo blog](https://www.correlation-one.com/blog/waterloo-students-take-home-25k-in-cash-prizes-at-terminal-live-ai-coding-competition).
- **CB challenge (classic):** AdrianMargel's **sawtoothV2** (9-11-13 maze, non-adaptive); 4 of top 8 were mazes. [Regarding Maze Algos](https://forum.c1games.com/t/regarding-maze-algos/472).
- **3rd global / 2nd UMich-live:** **Ryan Draves** — the canonical predictors + simulation + min-max architecture. [Ryan Draves](https://medium.com/terminal-player-strategies/ryan-ds-terminal-strategy-eaa39f123a7e).
- **2026 Citadel:** **Muhammad Taha (TahaKhanM)** — top-5 of 1000+, replay-parity Python+Rust simulator ([CitadelTerminal](https://github.com/TahaKhanM/CitadelTerminal)).
- **Cross-cutting trait:** top algos of every era combined a defensive skeleton with **prediction + turn-simulation**.

## 6. Starter-layout reference coords (for calibration)

- **Basic starter defense** ([pythonprogramming.net](https://pythonprogramming.net/correlation-one-terminal/)): side Walls `[[0,13],[27,13],[1,12],[26,12]]`; Turret line on row 11 at x = `[2,25,6,21,11,16]`; fill remaining row-11 gaps with Walls; central gap for your own mobile units.
- **Reactive defense:** when scored on at `(x,y)`, place a Turret at `(x, y+1)` / `(x, y+2)` next turn.

## 7. Gaps / uncertainties

- All `forum.c1games.com` content is from **cached search snippets** (server offline in 2026); exact coordinates beyond those quoted (full sawtooth wall list, exact S7 cost deltas) are **unverified beyond snippet**.
- **No dedicated Reddit** community and **no in-depth YouTube** strategy writeups surfaced (only a basic tutorial: [youtube.com/watch?v=5LdrEla49Nw](https://www.youtube.com/watch?v=5LdrEla49Nw)). Strategy discourse lived on the offline forum, the Medium ["Terminal Player Strategies"](https://medium.com/terminal-player-strategies) publication, and GitHub.
- Top competitors were **asked by Correlation One not to publish complete algos** ([luckystarufo README](https://github.com/luckystarufo/_Terminal_CorrelationOne)), so the most refined winning layouts are deliberately absent from public sources — concrete coords above come mostly from mid-tier public algos and the 3rd-place Lostkids write-up.