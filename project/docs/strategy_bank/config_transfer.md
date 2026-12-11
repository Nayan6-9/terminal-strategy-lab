# Config-Transfer Playbook

*Preliminary-but-usable methods to survive an unknown event `game-configs.json`, ranked by leverage. Part of the [Strategy Bank](./README.md). Builds on [`../meta.md`](../meta.md) (archetypes/RPS), [`../citadel_reference_spec.md`](../citadel_reference_spec.md) (search architecture), [`../discovery_methods_plan.md`](../discovery_methods_plan.md) (CMA-ES/MAP-Elites/fitness), [`../mechanics_addendum.md`](../mechanics_addendum.md) §D (the shield-vs-economy season-variance flag), [`../live_config.md`](../live_config.md), and `engine/gameconfig.py`. This is the transfer layer those docs did not fully cover.*

**BLUF.** Terminal's transfer problem has a clean decomposition: **the engine (geometry + pathing + targeting + frame loop) is config-invariant and transfers for free; the numbers (costs/HP/income/ranges/shield-toggle/timing) never transfer.** The single strongest transfer mechanism is already our chosen architecture — **a search agent whose action-phase simulator reads all stats from config** is *intrinsically* config-adaptive at the tactical layer (change the config and the sim silently re-values every candidate plan). The residual non-transferring surface is small and specific: **(1)** hardcoded value weights + commit/bank thresholds in the search config vector, and **(2)** archetype *viability toggles* (does Support shield? is econ-support positive-payback? is turret range < demolisher range?). The playbook makes those two config-relative (derived quantities + gate predicates), hardens the residual vector by **tuning across a distribution of plausible configs**, and nails a **warm-started day-0 re-tune.** Full gradient meta-learning (MAML) is *not* apt (same no-GPU/short-timeline/search-beats-RL logic that killed RL in `../discovery_methods_plan.md` §3); a cheap **config→params regression warm-start** captures 80% of its value.

---

## 0. The invariance map (read first — this is the whole game)

| Layer | Config-INVARIANT (transfers free) | Config-DEPENDENT (breaks every event) |
|---|---|---|
| **Geometry** | 28×28 diamond, `HALF_ARENA=14`, 4 edges, spawn only on bottom two edges, corners = shortest routes, target-edge = diagonally opposite spawn. **Coordinates transfer geometrically** — hardcoded tiles are fine. | — (board size has been 28×28 across all seasons) |
| **Pathing** | idealness-BFS → validation-BFS → zigzag, neighbor order `(R,L,D,U)`, persistent incremental field, self-destruct fallback (`../citadel_reference_spec.md` §4). | — (engine code, not in config) |
| **Targeting** | 6-level cascade: mobile > nearest > lowest HP+shield > closest-to-attacker-edge > farther-from-center > UID (`../citadel_reference_spec.md` §3.2). | — |
| **Frame loop** | 7 systems in fixed order (move→collision→shield-decay→shield-give→breach→self-destruct→attack), sequential-within-system, killed-unit-still-fires, overkill discarded. | — |
| **Turn structure** | restore → simultaneous hidden deploy → deterministic action phase. | — |
| **Mechanics: invariant FORM, config-valued PARAMS** | refund = `pct·cost·hp/maxhp`; MP decay-then-income; self-destruct needs ≥5 steps, enemy-only; each HP you lose → opp +1 SP; turrets/interceptors can't hit structures (`attackDamageTower=0`). | the constants: `refund_pct`, `bitDecayPerRound`, income ramp, self-destruct dmg, `metalForBreach`. |
| **Strategy** | **The 7 archetypes + the RPS graph** (`../meta.md` §1-2; `technique_catalog.md`). The archetypes are the invariant; only their tuning/viability changes. | which archetypes are *viable/affordable/dominant* this config. |
| **Numbers** | — | **all of**: SP/MP costs, HP, `startingHP`, starting/per-round income, ramp interval, decay, ranges, damage, `shieldPerUnit`/`shieldRange` (**shield on vs off**), `generatesResource` (**econ-support on vs off**), timing, turn cap. |

The design mandate ("no hardcoded stats", `AGENT_PLAN.md` prime directive) is already correct for `engine/gameconfig.py` / `sim/config_sim.py`. **The leak is in the strategy layer:** `algos/baseline/algo_strategy.py` hardcodes `threshold = 8 + turn//10`, fixed launcher tiles, and a build order tuned for the 40-SP starter economy (it folds under the 8-SP live economy — `../../STRATEGY_LOG.md` #2/#3); the reference `enumerator.py` hardcodes value weights and templates. **Coordinates are OK to hardcode (geometry-invariant); the numeric decision thresholds are not.**

---

## 1. Methods, ranked by leverage

**M1 — Search-with-a-config-reading-sim is the transfer engine itself. [leverage: decisive / effort: already the plan]**
The reason to build the pure-search agent (`../citadel_reference_spec.md` §7) is not just strength — it's transfer. Enumerate plans → score each with the action-phase sim that reads every stat from config → argmax. When the event changes Demolisher damage 8→6, or turret range 3.5→3.0, or turns shields off, **the sim re-scores every candidate automatically and the argmax shifts** with zero code change. Bank-vs-commit "falls out of the search" (§7.1) because hold-all-MP is always a candidate — so **attack timing auto-adapts to any income/decay config** without a hand threshold. **Verdict: the plan is already the answer; the rest of this playbook hardens the two things the sim does NOT auto-fix — the value weights and the archetype-viability toggles.**

**M2 — Config-relative parameterization of every residual knob. [leverage: very high / effort: low-med]**
Replace every absolute threshold with a **derived quantity / dimensionless ratio** computed from config at load — the cheapest, highest-ROI hardening. Core principle: *a strategy expressed in "waves-worth of MP", "fraction of SP", "rows covered by range", "turret-equivalent cost" survives a config change; one expressed in "MP ≥ 8", "4 turrets", "every 2 turns" does not.* Full cookbook in §2.

**M3 — Archetype-viability GATE predicates (auto-toggle to structural changes). [leverage: very high / effort: low]**
The scariest tweaks are *structural toggles*, not number nudges — the class of the S5 economy-Support vs live-Citadel shielder-Support divergence (`../mechanics_addendum.md` §D) or S7 removing Support entirely (`../meta.md` §4). Encode each archetype's viability as a config-derived boolean/EV, not an assumption (§3). **This is the specific fix for the single biggest documented transfer risk in our own notes (the shield flag).**

**M4 — Config-space domain randomization when tuning the config vector. [leverage: high / effort: med]**
`../discovery_methods_plan.md` §C tunes the ~25-35-dim config vector with CMA-ES/MAP-Elites against `competition.json`. **Do not tune against one config — tune against a *distribution* of perturbed configs** so the vector generalizes to the unknown event draw (§4). Standard DR result: a policy trained over a diverse parameter distribution generalizes to unseen instances without per-instance retraining ([Robust DR, OpenReview](https://openreview.net/forum?id=H1xSOTVtvH); [ADR "train hard, transfer smart"](https://medium.com/@kdk199604/adr-train-hard-transfer-smart-bad19432c3b9)).

**M5 — Warm-started day-0 re-tune. [leverage: high / effort: low, but event-time-critical]**
The event ships the real config on day-0 (~2026-07-13). The DR-robust vector (M4) is the *warm start*; a short local CMA-ES re-tune under the true config converges in a few generations. Compute is trivial: ≈ 4 min/generation/node, so 10-20 gens ≈ ~1 node-hour — fits inside day-0 (§5).

**M6 — Config→params regression (lightweight meta-learning). [leverage: med / effort: med / `[UNVERIFIED]`]**
The apt slice of meta-learning: during M4's DR sweep, record the CMA-ES-optimal param vector for *each* sampled config, then regress `params* = f(config_features)`. Day-0, plug the real config's features in and read out a warm-start vector. Cheaper, more transparent, no-GPU vs MAML. Build only if M4's sweep data is already in hand (near-free byproduct); mark `[UNVERIFIED]` until measured.

**M7 — Full gradient meta-learning (MAML / meta-RL). [leverage: low here / verdict: NO]**
MAML/continuous-adaptation meta-RL ([Al-Shedivat 2018](https://arxiv.org/pdf/1710.03641), [Bayesian few-shot policy adaptation](https://arxiv.org/abs/2103.03697)) is the textbook answer to "adapt fast to new task parameters." **Not apt** for exactly the reasons RL is out (no GPU at inference, ~1-week timeline, and a config-reading *search* agent already gets tactical adaptation for free — M1). It buys fast adaptation of a *policy net* we're not building. **Skip; M6 captures the cheap 80%.**

---

## 2. Config-relative parameterization cookbook (the meat of M2)

Each rule replaces an absolute with a quantity derived from `GameConfig` at load — all computable from fields already parsed in `engine/gameconfig.py`.

- **Attack trigger — "waves-worth of MP", not `MP ≥ 8`.** `wave_cost = n_scouts_to_break_a_lane · scout.cost_mp`, where `n_scouts_to_break_a_lane = ceil(front_line_HP / effective_scout_throughput)`, throughput derived from `scout.health`, path length under fire, and `turret.dmg_mobile`. Commit when `MP ≥ K · wave_cost` (K≈1 tunable). (Baseline hardcodes `threshold = 8 + turn//10` — starter-specific, folds at live 8-SP/1-MP.)
- **Bank horizon — derived from decay, not `every 2 turns`.** With decay `d`, banking `t` turns keeps `(1-d)^t` of carried MP; marginal-bank-EV crosses zero at a horizon set by `d` and the income ramp. Compute from `bitDecayPerRound` + `mp_income()`. This is exactly the `sat()`-knee lever (`../citadel_reference_spec.md` §7.3) — anchor it to `d`.
- **SP allocation as FRACTIONS.** "Spend `f_turret`/`f_wall`/`f_econ`/`f_upg` of SP" — the fractions are tunable knobs; dollar amounts scale with the config's SP economy (8/4 vs 40/5). A fraction vector transfers; a fixed build list does not.
- **Turret coverage from range, not fixed tiles.** "Place turrets so `attackRange` covers the front N rows / both corner lanes" — solve placement from `turret.attack_range` (base and upgraded) at runtime. Shrunk range → solver adds turrets; grown range → fewer. Keep coordinate templates as candidates (geometry-invariant) but let a coverage check select/augment them.
- **Upgrade-vs-build as marginal EV/SP.** Upgrade when `ΔEV(upgrade)/upgrade_cost > EV(new_unit)/new_cost`, with `ΔEV` from config dmg/range/HP deltas (`gameconfig.UnitStats.upgraded()` exposes both variants). Auto-handles a config where the turret upgrade is a spike (live: 6→20 dmg, 2.5→3.5 range) vs marginal.
- **Value weights from cost ratios, not fixed scalars.** `../citadel_reference_spec.md` §7.3 hardcodes Wall 1.5/6, Turret 4/12, Support 0.5/10. Re-derive the *baseline* coefficient from `cost·defensive-contribution` so it tracks cost changes, then let DR/CMA-ES tune the residual multiplier. **Keep HP weight = 100 anchored to the turn-100 HP tiebreak** — that anchor is config-invariant *reasoning* and correctly stays fixed.
- **Time watchdog as a fraction of `waitTimeBotSoft`.** Already correct in `baseline` (`0.70 · soft_ms`) — replicate everywhere. Live bumped soft to 15,000 ms; the fraction auto-scales.
- **MP attack-timing curve from `project_mp()`.** `gameconfig.project_mp()` already mirrors the engine's decay+income+cap — forecast "the turn the opponent can afford wave X" straight from config (avoids the `1+turn//5` vs exact-bucket error, `../citadel_reference_spec.md` §5.2/§10.4).

---

## 3. Archetype-viability gate predicates (the M3 fix for structural toggles)

Compute once at `on_game_start` from config; gate the archetype portfolio on them. Each auto-adapts to the exact divergences our own docs flag. Cross-ref: `technique_catalog.md` [SHIELD-VARIANT]/[ECON-VARIANT] tags.

- **Shield-scout-cannon live?** `support.shield_per_unit > 0`. Live-Citadel: `3` (upgraded `1+0.7y`, range→7) → **on**; starter S5: absent → **off** (`../mechanics_addendum.md` §D). Gating shielded-rush EV (`technique_catalog.md` B6/C7) on this predicate auto-resolves the season-variance flag with no branch.
- **Economy-tempo live?** `support.generates_resource1 > 0 or generates_resource2 > 0`. Starter S5: `+1 MP / +2 SP` → **on**; live-Citadel shielder: `0` → **off**. Build a Support only if lifetime payback `generatesResource · E[turns_left] > cost_sp` — one derived rule that turns econ-support on for S5, off for Citadel, on again for the S7 Factory (`technique_catalog.md` D4).
- **Flank-harden vs demolisher-funnel?** `turret_upgraded.attack_range < demolisher.attack_range`. Live: `3.5 < 4.5` → **TRUE → the `(26,12)/(25,11)` right-flank leak in `../../STRATEGY_LOG.md` #3 is real → harden** (`technique_catalog.md` C4/A9). If an event buffs turret range ≥ demolisher range, the predicate flips and the flank-hardening (and its SP cost) auto-disables. Turns MAP-Elites' flank-hardened elite into a *conditionally-gated* template rather than an always-on cost.
- **Self-destruct-trap value.** Always mechanically live (invariant), but its payoff scales with `interceptor.self_destruct_mobile` (40) etc. — read from config, don't assume.
- **Interceptor screen vs upgraded-turret meta.** The universal counter (`technique_catalog.md` RPS) is a *relationship* (`turret_upg.dmg_mobile` vs `interceptor.health`); recompute the break-even screen size from config rather than assuming S5 numbers.

**Design rule:** the *archetype set* is a fixed portfolio (invariant); each entry carries a config-derived `viable?`/`EV` gate. The search picks among viable archetypes and the sim tunes their parameters.

---

## 4. Config-space domain randomization (M4 detail)

Tune the config vector so it is robust to the *unknown* event draw, not optimal for one known config.

- **Randomize the parameters the event historically tweaks** (below): economic (`startingCores/Bits`, `coresPerRound/bitsPerRound`, `bitDecayPerRound`, ramp interval), combat (unit HP, dmg, `attackRange`, costs), and **discrete toggles** (shield on/off, econ-support on/off, turn cap). Sample each per-generation individual against B configs drawn from this distribution.
- **Objective = worst-case / CVaR, not mean.** The event is ONE draw; optimize the lower tail — `min` (or CVaR_0.2) of win-rate across sampled configs — so the vector is robust to the worst plausible tweak ([robust-DR framing](https://openreview.net/forum?id=H1xSOTVtvH)).
- **ADR / adversarial curriculum.** Start narrow (perturb ±10-20% around `competition.json`), then **widen the range around configs where the current vector under-performs** ([ADR](https://medium.com/@kdk199604/adr-train-hard-transfer-smart-bad19432c3b9)). Cheap to bolt onto CMA-ES: bias the config sampler toward the individual's worst configs.
- **Why it works here specifically:** the sim already reads config, so evaluating a candidate under a perturbed config is *free* (swap the config the harness stages — `harness.py` already does per-match config staging). CMA-ES is the right optimizer for this noisy, invariant-rich landscape ([Sparrow Mahjong evolutionary tuning](https://arxiv.org/pdf/2508.07522); [coevolutionary CMA-ES for game eval](https://www.researchgate.net/publication/281111299)).
- **Anti-Goodhart carryover:** still gate accept on `engine.jar` under the *perturbed* configs, never on sim-EV — the weco rule (`../discovery_methods_plan.md` §1) applies per-config.

---

## 5. Day-0 rapid re-tune procedure (M5 — extends the `AGENT_PLAN.md` Day-0 checklist)

On event config drop:
1. **Diff** the real config vs `competition.json` (dump line-1 `unitInformation`/`resources` of a downloaded `.replay`; `../live_config.md` day-0 rule; `data_assets.md` §4-5). Enumerate every changed value + toggle. **This is where the two open contradictions get resolved:** the **shield-vs-economy Support** flag and the **Support upgrade cost (+2 vs +4 SP)** (`../mechanics_addendum.md` §D, `../citadel_reference_spec.md` §10.1; `technique_catalog.md` D5) — plus dump SP-deducted in one scripted `engine.jar` match to confirm the upgrade cost empirically.
2. **Re-validate the sim** to the 19-STRICT-column zero-error bar under the new config *first* (`../citadel_reference_spec.md` §8, `../discovery_methods_plan.md` E1) — nothing downstream is trustworthy until parity holds on the new economics.
3. **Recompute all derived quantities** (§2) and **re-evaluate all gate predicates** (§3) — auto-rescales attack thresholds, turret coverage, and flips archetype toggles with no manual edits.
4. **Warm-started CMA-ES re-tune** from the DR-robust vector (M4) — or the M6 regression readout — a short local sweep (10-20 gens ≈ ~1 node-hour), one consolidated multi-core sbatch (compute policy). Re-run the MP-timing and turret-coverage derivations.
5. **Submit the config-relative safe baseline immediately** (frugal opening derived from `startingCores`, not a fixed 40-SP build), then iterate the search agent up.

---

## 6. What past players did when configs changed — evidence

- **The architecture transferred across every era; specific layouts did not** (`../meta.md` §5, `past_winners.md`): every era's top algos combined "defensive skeleton + fast custom sim + opponent predictors + shallow search." That 4-part architecture is the **meta-invariant** — lock it in.
- **Ryan Draves (3rd global) — modular design as the transfer hedge.** A "hierarchy that enabled smooth replacements to isolated parts," letting them "simultaneously develop several strategies interchanged in a single line"; swapping in the NN needed only "the two `self.simulate_map()` lines" changed. The **min-max sim + "small army of predictors" stayed constant**; only structures swapped. Post-season he "adopted one of the popular structures between top-10 players" — **re-tuned the defense template, kept the engine** ([Ryan D's Terminal Strategy](https://medium.com/terminal-player-strategies/ryan-ds-terminal-strategy-eaa39f123a7e)).
- **Travelling-Salesmen — adaptivity itself is the hedge.** They abandoned a *static* build-order + fixed-location EMP-spam for an **adaptive side-opening** algo to fix "lack of opportunity capitalization" and rush-vulnerability. Static builds win a *specific* config (AdrianMargel's non-adaptive sawtooth won its era) but do not generalize; adaptivity does.
- **Season-history pattern — archetypes persist, parameters/viability flip** (`../meta.md` §4): **S3** doubled unit speed+damage → rushes/EMP got lethal, forcing attack-timing re-tune. **S5** Support flipped shield→economy → all "shield your scouts" strategies died. **S7** removed Support entirely, added the **Factory** → the *economy-tempo archetype* became central. Across all of it the **ping-cannon archetype survived**. What broke each season: the *numbers and which archetype was viable.* What held: *the archetypes + the search-and-predict architecture.*

**Transfer verdict table:**

| Transfers across configs | Does NOT transfer |
|---|---|
| Search+sim+predictor architecture | Hand-tuned value weights, EV/bank thresholds |
| Board geometry / coordinate templates | Which archetype is *viable* (shield? econ? flank-leak?) |
| The 7 archetypes + RPS graph (as a portfolio) | SP build lists tuned to one economy (40-SP vs 8-SP) |
| Pathing/targeting/frame-loop reasoning | Attack-timing cadence (income/decay-specific) |
| Config-derived rules & gate predicates | Absolute thresholds, unit counts, fixed cadences |
| Opponent-prediction machinery | The prior's per-config spend distributions (refit day-0) |

---

## 7. Concrete stack changes (where OUR repo must go config-relative)

1. **`algos/baseline/algo_strategy.py`** — replace `threshold = 8 + turn//10` with a `wave_cost`-derived trigger (§2); replace the fixed build list (`[[3,12],[24,12]...]` tuned for 40 SP) with a fraction-driven SP allocator + range-derived turret coverage. (It reads shorthands/costs from config already, but its *decisions* are starter-tuned — why it folds at 40% under live, `../../STRATEGY_LOG.md` #2.)
2. **Introduce `params.json` of DIMENSIONLESS knobs** (the `../discovery_methods_plan.md` §2 prerequisite), stamped per match like the config — but make the knobs *ratios/fractions* (K, `f_turret`, bank-K, coverage-N), so the same vector is meaningful across configs and is the DR/CMA-ES surface.
3. **Reference `enumerator.py`/`value.py`** (when reimplemented clean-room) — keep coordinate templates (invariant) but (a) re-derive base value coefficients from cost, (b) gate flank-hardened + shield-rush + econ-support templates on the §3 predicates, (c) leave HP-weight=100 anchored.
4. **Add a `derived.py` layer** on top of `gameconfig.py`: computes `wave_cost`, bank-horizon, turret-coverage placements, and the archetype-viability booleans from a `GameConfig`. One import point for both baseline and search agent; the day-0 procedure (§5 step 3) becomes "instantiate `derived.py` on the new config."

---

**Sources.** Local: `../meta.md` §1-5, `../citadel_reference_spec.md` §4-8, `../discovery_methods_plan.md` §1-3/§6/E4-E5, `../mechanics_addendum.md` §C-D, `../live_config.md`, `configs/competition.json`, `engine/gameconfig.py`, `sim/config_sim.py`, `algos/baseline/algo_strategy.py`, `../../STRATEGY_LOG.md` #2-3, `reference/clones/CitadelTerminal/algos/oracle_pure/oracle_core/{enumerator,value}.py`. Web: [Ryan D's Terminal Strategy](https://medium.com/terminal-player-strategies/ryan-ds-terminal-strategy-eaa39f123a7e), [Welcome to Season 3](https://forum.c1games.com/t/welcome-to-season-3/1162) `[UNVERIFIED-snippet]`, [Robust DR (OpenReview)](https://openreview.net/forum?id=H1xSOTVtvH), [ADR: Train Hard, Transfer Smart](https://medium.com/@kdk199604/adr-train-hard-transfer-smart-bad19432c3b9), [Continuous Adaptation via Meta-Learning](https://arxiv.org/pdf/1710.03641), [Bayesian Meta-Learning for Few-Shot Policy Adaptation](https://arxiv.org/abs/2103.03697), [Evolutionary Optimization for Sparrow Mahjong (CMA-ES)](https://arxiv.org/pdf/2508.07522), [Coevolutionary CMA-ES for game eval](https://www.researchgate.net/publication/281111299).

**`[UNVERIFIED]` flags:** M6 config→params regression (idea, unmeasured); exact CVaR quantile / DR ranges (set empirically once sim throughput is measured); forum links (server offline in 2026 — content from `../meta.md` cached snippets); the **shield-vs-economy Support toggle** and **Support-upgrade cost** remain the top day-0 items to confirm against a freshly downloaded event replay.
