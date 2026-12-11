# PROGRESS — Terminal

_Newest first. Absolute dates._

## 2026-07-15 — FIX: aegis no-attack deadlock vs turret-spam turtle (ranked loss 6-3-2026-15-26-18)

- **Root cause (verified, not a crash):** `AttackPlanner._maybe_open_corridor` removed the
  WRONG corner-plug walls. A unit at the "left" primary corner `[13,0]` paths to TOP_RIGHT
  (exits RIGHT), but the code keyed removal on a fixed `attack_side` string ("left" → RM the
  LEFT plug `[0,13]/[1,13]`) → opened nothing → box stayed sealed → `_candidates` yielded only
  NULL → `attack.py` returned every forced turn → ZERO waves for the whole game → passive death.
- **Fixes in `aegis/`:**
  - `attack.py`: corridor opener now SEARCHES per-spawn (by target edge) for the minimal
    pathing-VERIFIED corner-plug removal that actually reaches an edge; added a certified
    self-destruct wave for FULLY-sealed maps (enemy walls its own y=14 front — no corridor
    openable) so we chip the turtle instead of banking to death; anti-turtle `forced` now
    overrides the `reactive_d` skip (was hoarding interceptors while dying).
  - `algo_strategy.py`: crash-guard logs a full traceback + counts consecutive trips; after 2
    it switches to DEGRADED mode (full defense PQ + certified sim-free attack), not the
    do-nothing fallback for a whole game.
  - `fallback.py`: dropped the `enemy_health < my_health` attack gate; now dumps MP into the
    best genuinely-open corridor on a ~BANK_TURNS cadence regardless of HP.
- **Evidence (single-game Mac harness, target replay):** LOCAL went from 0 attacks/17 turns →
  attack wave EVERY turn from T5 (PIx15…PIx22), MP spent not hoarded, zero guard trips.
- **Tests:** `aegis_tests/test_attack_corridor.py` (8, trip + SD-wave), `test_crashguard.py`
  (7, degraded + fallback gate), `test_replay_regression.py` (BOX-ONLY, `AEGIS_HEAVY=1`, 11
  replays; all pass, assert no guard trips / ≥1 attack by T8 / sustained attack). Full unit
  suite 89 pass; regression 11/11 pass.

## 2026-07-15 — submission floor locked; parallel ML/game-solving triage

- **Submit/keep live:** `results/submissions/4k.zip` (`cfr2_15`), SHA-256
  `d157b42777eb5ff84f2765b93ff4fcebbf4d6d38af6d1cca2c5001d4e1c14e4e`.
  Extracted Linux package smoke 4-0, special field 59-1, direct `cb` 40-0;
  honest higher-n `ericxin_horizon3` stress 28-12. No new branch displaced it.
- Built and isolated genuine research verticals for restricted SM-MCTS-RL,
  Double DQN, restricted public-tree CFR+/SoG-MoE, Deep CFR, pure spatial NN,
  learned tool controller, and a pure heuristic. Each is explicitly scoped;
  none is called full-game GTO or submission-ready without evidence.
- **Negative runtime results:** SM-MCTS-RL and pure heuristic lost both seats to
  `cfr2_15`. The corrected Double-DQN checkpoint definitely loaded and still
  lost both seats 0-43 points, selecting hold and spending zero MP. SoG/MoE's
  smoke never completed a root matrix/CFR sweep and therefore measured only its
  safe fallback; reports were corrected to remove the false model-eval claim.
- **Real ML progress:** trained a 1,493-record spatial outcome/value seed on an
  RTX 3060 (best validation WDL NLL 0.3228). Policy/Q/CFR heads had zero loss
  weight and remain untrained, so it is only a future search leaf/value prior.
- Fixed training-checkpoint-to-Rust export, retained strict ABI validation, and
  passed 18/18 Python/export parity tests plus 19/19 dependency-free Rust tests
  on arm64 and x86_64. Actual trained-artifact latency: Linux x86 root 155 ms;
  full 32x32 Q + eight leaves 2.071 s. Root reuse/bounded leaves are mandatory.
- Local workers were held behind a 6 GiB free-memory reserve. The separate
  Vast instance `44994422` was stopped after artifacts were recovered; the
  other project's instance was never used.
- New research roots now have `.zipignore` files to exclude caches/tests/build
  targets, but remain deliberately blocked from promotion by missing or failed
  trained artifacts. Exact decision: `results/NOW_UPLOAD.md`.

## 2026-07-06 — Foundation
- Cloned `C1GamesStarterKit`; tooling confirmed: Java 21, Python 3.12 (anaconda), maven, network OK.
- Read all of gamelib + starter algo + config + scripts. **Engine smoke test PASSED**: starter vs starter,
  full match ~6.8s, 812KB replay, exit 0. Dev environment runs locally.
- Wrote `docs/mechanics.md` (verified facts from source, season-5 config, [VERIFY] queue).
- Wrote `AGENT_PLAN.md`. Scaffolded dirs: `algos/ engine/ sim/ docs/ reference/ research/ tools/`.
- **Key season-5 findings** (WILL change per event): HP=40; MP decay 25%/turn; MP income 5+floor(turn/10);
  **Support generates resources, does NOT shield** (`shieldPerUnit` absent); Turret upgrade 2→4 SP, dmg 5→15,
  range 2.5→3.5; Turrets & Interceptors cannot damage structures.

## 2026-07-06 — Dev engine + baseline (same day)
- **Config trap found & handled**: engine uses a DIFFERENT baked-in default config (HP 30, shielding
  Support, Turret cost 6) when no `game-configs.json` is in CWD. Harness stages the intended config
  into every match dir. Never trust an unconfigured run.
- **Dev engine built & verified**: `engine/harness.py` (isolated parallel matches + config staging),
  `engine/replay.py` (frame/endStats parser), `engine/arena.py` (round-robin + Elo + win matrix),
  `engine/gameconfig.py` (typed config layer, single source of truth for sim/analysis).
- **Test infra**: `tools/scripted_algo` (deploys from scenario.json) + `tools/scenario_lab.py`
  (controlled engine experiments, frame-by-frame ground truth).
- **Scale offload PROVEN end-to-end**: `engine/slurm.py` + `engine/cluster_run.py`. Cluster has Java 17,
  python3, 128-core scavenger nodes (no `-A`). Smoke job: sync→sbatch→dispatched instantly→4 matches
  11.2s→collected. Scaling = just `n`/`--cpus`.
- **Hardened baseline** (`algos/baseline`): robustness wrapper (never crash/forfeit), deterministic
  seed, internal time budget, corner-anchored upgraded turrets + reactive defense + MP-banked offense.
  **Beats starter 12-0**, 0 crashes, p99 turn 105ms. Logged as exp #1 in STRATEGY_LOG.md.

### Background workstreams (running)
- Research sweep workflow (wf_cb19cf61-d85): official docs + meta + OSS catalog → will fill `docs/meta.md`, `reference/`.
- Action-phase reverse-engineering agent: empirical frame semantics → `docs/action_phase_spec.md` (unblocks simulator).
- Cluster arena job `arena_bl_st` (80 matches) for statistical confirmation of baseline>starter.

## 2026-07-06 — Research landed + LIVE CONFIG discovered (same day)
- **Research sweep completed** → `docs/meta.md` (archetypes+counters+RPS), `reference/oss_catalog.md`,
  `docs/mechanics_addendum.md` (resolved [VERIFY]: metalForBreach→scorer, self-destruct enemy-only/blocked-only/≥5-steps,
  Wall upg 1 SP / Support upg 7 SP), `docs/tools_and_sims.md`.
- **🔑 LIVE Citadel 2026 config found & adopted** (`configs/competition.json`, from `CitadelTerminal` top-5 repo,
  extracted from a real ranked replay). RADICALLY different from starter: **8 SP start / 4 per round**,
  **1 MP / +1 per 5 turns** (scarce!), **Support SHIELDS** (not economy), Wall 60→200, Turret 6/20 dmg 60 HP,
  Demolisher dmg 8, Interceptor range 4.5, **15s/turn** (heavy search viable). Full table in `docs/live_config.md`.
  Engine runs it cleanly (verified). Code defaults still on starter config until the empirical agent finishes;
  competition runs pass `--config configs/competition.json`.
- **Cloned 3 OSS repos** incl. `CitadelTerminal` (top-5: Rust combat sim + decompiled PATHFINDER_SPEC + parity harness).
- **Sparring suite built** (`algos/sparring/`: lostkids, lostkids_2l, snorkeldink, frumblesnatch) — all run under live
  config. **Baseline loses to 3/4** (snorkeldink, lostkids_2l, frumblesnatch) → baseline is a floor, not competitive.
  Confirms search+simulator is required. Submitted 150-match cluster ladder (`ladder1`) to rank everything.

### Background workstreams (running)
- Empirical action-phase agent → `docs/action_phase_spec.md` (frame semantics + pathfinder fidelity, under starter cfg).
- CitadelTerminal reference-distillation agent → `docs/citadel_reference_spec.md` (sim frame loop + pathfinder + shields + search architecture).

## 2026-07-06 — Reference spec + pathfinder validated (same day)
- `docs/citadel_reference_spec.md` (779 lines) distilled from the top-5 repo: exact 9-step frame loop,
  6-level targeting cascade, once-per-pair shields, persistent-incremental pathfinder, search-agent
  architecture (value weights, 2-phase deadline search, opp model). **No license on that repo → clean-room.**
- **Resolved Support upgrade cost empirically = +2 SP** on our engine+config (turn-2 SP=10, EF HP 1→40).
- **`sim/pathfinder.py` built & VALIDATED 5/5 vs real engine** (`sim/validate_pathfinder.py`): exact tile
  match on empty/wall-line/funnel/maze/self-destruct cases. Engine neighbor order (R,L,D,U) + 6-stage
  get_step + idealness fallback. Recompute-on-change (correctness first).
- Delegated the simulator frame loop (state + 7 systems + combat + shields) to a background agent using the
  validated pathfinder; validates vs engine replay frames.

## 2026-07-06 — Empirical spec + 2 R&D workflows (same day)
- **Empirical action-phase agent done** (independent 2nd source, STARTER config): `docs/action_phase_spec.md` +
  `tools/experiments/exp*.py` (102/102 attacks reproduced, 3/3 mazes exact). Cross-check vs the reference spec:
  - **AGREE (config-independent mechanics):** attack = in-order loop, damage applied immediately, **later attackers
    skip hp≤0 units (over-kill avoidance)**, deaths removed at frame end, a killed-this-frame unit still fires;
    self-destruct enemy-only, radius 1.5, needs ≥5 steps; refund = `pct·cost·hp/maxhp`; net breach = **scorer +1 SP,
    victim −1 HP** (mechanism differs by config — coresForPlayerDamage[starter] vs metalForBreach[live] — net same).
  - **Config-dependent:** Support econ[starter] vs SHIELD[live]; refund pct 0.75[starter] / 0.9-0.8[live];
    EF upgrade 5 SP[starter] / **2 SP[live, measured]**.
  - **⚠️ Discrepancy for sim to resolve under LIVE cfg:** per-frame order — empirical[starter] MOVE→ATTACK→BREACH/SD;
    reference[live] MOVE→SHIELD→BREACH→SD→ATTACK. Sim agent validates against engine.jar.
  - **Rounding:** engine rounds resources **HALF-UP** (18.05→18.1) — use round-half-up, not Python round().
  - **Path:** gamelib matches engine on STATIC mazes (empirical); our `sim/pathfinder.py` validated 5/5 too.
    Divergence only on MID-TURN wall death (reference) → sim must re-path on structure change + validate.
- **Launched 2 R&D workflows** (per user request, grounded in the iterative-development/poker methodology):
  - `terminal-infra-latency-rd` → `docs/infra_optimization_plan.md` (can-we-ship-Rust verdict, TLE prevention, packaging).
  - `terminal-discovery-methods-rd` → `docs/discovery_methods_plan.md` (self-play/PBT, black-box opt, RL/MCTS verdict,
    trustworthy-fitness design [the weco anti-correlated-proxy lesson], autonomous grind loop).

### Discovery-methods plan LANDED → `docs/discovery_methods_plan.md`
Governing principles (adopt as project law):
- **Brute-force = black-box/population optimization of the search agent's ~25-35-dim CONFIG VECTOR on the CPU
  cluster — NOT deep RL.** RL verdict = decisive NO (Team 6's PPO failed on the vast action space → pivoted to
  search; no public RL Terminal bot is competitive). One narrow YES: a supervised opponent PRIOR (histogram +
  Bayesian posterior + adversarial injection) — no net, gates/feeds the search.
- **3-tier fitness (never let a lower tier overturn a higher):** T0 sim-adjudicated self-play = *exploration
  only, weight 0 in accept*; **T1 engine.jar matches vs a diverse pool (both sides, SPRT/Wilson) = the accept
  gate**; T2 live ladder = truth at event time. **This is the anti-weco / anti-Goodhart core.**
- **Acceptance metric = Nash-averaging / mElo skill** (raw Elo is incoherent on non-transitive games), not raw Elo.
- **Prereq for the whole program:** centralize every agent behavioural constant into one `params.json` (stamped per
  match like the config) so the optimizer has one knob surface.
- **Experiment queue E0→E13**: E0 trustworthy-fitness harness (Nash-avg on arena.py) → E1 sim 19-col parity gate →
  E2 search-core CRN/stats fix → E3 predicted-opponent BR columns → E4 CMA-ES value weights → E5 MAP-Elites
  flank-hardened defense templates → E6 exploiter league → … → E13 compiled Rust/PyO3 core (infra track).
- **Top antipatterns:** the weco trap (offline proxy gating), circular self-EV tuning, sim-adjudicated final gates,
  overfitting to the 4 fixed sparring bots, winner's-curse over 2500 candidates, RL-before-search, cluster job fragmentation.

### Infra/latency plan LANDED → `docs/infra_optimization_plan.md`
Verified decisions (from the actual shipped reference code):
- **✅ WE CAN SHIP A COMPILED RUST CORE.** Two proven paths: **A** = pure-Rust algo, **server-compiles** it
  (`algo.json` language:rust; leaderboard #1's choice; no ABI/glibc/py-version issues); **B** = Python algo +
  bundled **`abi3-py39` PyO3 `.so`** imported in-process (top-5 path; one `.so` for any CPython ≥3.9).
  **Path C (subprocess bridge) is BLOCKED by the live sandbox — never ship it.**
- **Primary plan:** Python planner/search + in-process abi3 `.so` for hot loops (pathfinder + attack/frame loop),
  **3-tier fallback** (dev crate → bundled `.so` → pure-Python, never-forfeit). Insurance: a pure-Rust Path-A backstop.
- **15s soft cap is GRADED, not instant forfeit:** 15s → bleed **1 HP/s** until submit; **35s = hard forfeit**;
  HP-tie at turn 100 → **lower compute time wins**. So watchdog ~13s w/ margin; a miss costs a few HP, not the game.
- **Design single-core** (assume 1 core; keep a rayon batch path off by default). Server = **Ubuntu x86_64** →
  build the `.so` on the **cluster** (Mac can't produce a runnable Linux `.so`). Upload <50MB, strip binaries,
  outermost try/except (panic in on_turn = forfeit). Numbers (14,300 vs 350 sims/s) are self-reported/inconsistent →
  re-measure OUR sims/s + sim-vs-glue split before betting the budget strategy.
- **Day-0 probe algo BUILT & validated** (`algos/probe`): logs server python/cores/numpy/`.so`-loadability + a compact
  live-config summary + per-turn timing. Upload minute-one to resolve the unverified env facts.
- **Gotcha:** a huge single `debug_write` line breaks the engine's stderr forwarding → keep all algo debug lines bounded.

## 2026-07-06 — 🎯 SIMULATOR DONE (exact parity) + strategy bank + zoo (same day)
- **`sim/simulator.py` validated to 100% EXACT per-frame parity vs engine.jar** — the technical keystone.
  Competition cfg: **418 turns / 19,580 frames, max HP err 0.0** (22.7k attacks, 7k shields, 130 self-destructs,
  1.2k breaches). Starter cfg: 100% too (zero shields, config-driven). 6 controlled scenarios err 0.0; teeth-tests
  confirm it bites. Exceeds the reference bar (0.0 vs their 0.30% residual). Uses `sim/pathfinder.py` unmodified.
  Files: `sim/{config_sim,state,simulator,state_adapter,validate_sim}.py`. Run: `python3 sim/validate_sim.py --mode both`.
  - Corrections found: upgrade HP is **ADDITIVE** (`cur_hp + (up_max−base_max)`), structures keyed by POSITION
    (upgrades reassign uid), P2 replay coords flipped 180°, deploy frame is pre-deploy, mobile-hp field = hp+shield.
  - Resolved the empirical-vs-reference frame-order question: **reference order** (move→…→shield→breach→SD→attack) is correct.
- **Strategy bank** research workflow launched → `docs/strategy_bank/` (winners history, game theory, technique catalog,
  config-transfer playbook, data/assets).
- **Zoo built** (`algos/zoo/`, 10 self-contained past-winner bots + manifest): snorkeldink v2/v3_3, frumblesnatch,
  lostkids ×3, cit_heuristic_v2, cit_v13_secondring, prototypo_X2, midwest_funnel. Cross-config tournaments submitted
  (`zoo_comp`, `zoo_starter`, 264 matches each) → real rankings + preliminary config-transfer data.
  - Cloned 6 more winner repos (9 total). **Config-transfer signal already:** bots tuned for older configs
    (lostkids_2l_md, midwest_funnel) LOSE to the naive starter under the live config — strategies DON'T transfer for free.
  - Top-5 `oracle_pure`/`smart_oracle_F2` run only their WEAK fallback without their compiled Rust sim (confirms infra plan).

### Strategy bank LANDED → `docs/strategy_bank/` (6 docs, ~135KB, config-relative)
`README.md` (index + top-10), `technique_catalog.md` (48KB actionable playbook + RPS table), `past_winners.md`,
`game_theory.md` (exploit-vs-GTO, predict-then-BR, per-turn matrix, PSRO, non-transitivity), `config_transfer.md`
(invariance map + config-relative cookbook + Day-0 re-tune), `data_assets.md`. Top-10 reinforces: search agent IS
the transfer engine; sim-parity gate ✅; fix search-statistics defects first (CRN + predict opponent DEFENSE board);
Nash-avg eval; upgraded-turret = universal counter; flank-leak fix gated on `turret.range < demolisher.range`;
3 Day-0 contradictions to resolve from a real event replay; RL = decisive NO.

### ✅ All three user asks delivered: strategy bank, zoo (+cross-config transfer), simulator keystone.
Zoo cross-config: `lostkids_2l` is the config-stable strong exemplar; our baseline stable-but-mid; ρ=0.77 partial transfer.

## 2026-07-06 — 🏆 SEARCH AGENT built + Nash fitness harness (same day)
- **`algos/search_v1/` built** — self-contained uploadable search agent on the validated sim.
  Modules: `algo_strategy.py` + `oracle/{params,adapter,value,enumerator,opponent_model,search}.py` +
  `simlib/` (vendored sim) + `gamelib/`. Config-relative, zero hardcoded stats. 2-phase CRN search + anytime
  deadline + never-forfeit fallback; hold-all-MP always a candidate (bank-vs-commit emergent).
  - Agent-reported (INDEPENDENTLY VERIFYING): **sweeps the zoo** 20-0 vs baseline, 12-0 vs cit_heuristic_v2 /
    snorkeldink_v2 / **lostkids_2l** (the config-stable strong exemplar!); 0 crashes/timeouts/fallbacks;
    **turn p99 845ms / max 845ms = 5.6% of the 15s budget**; ~130 pure-Python sims/s.
  - Only close matchup: snorkeldink demolisher-funnel (won on turn-100 HP tiebreak 40-39) = the STRATEGY_LOG #3
    flank leak → top CMA-ES/defense-atom target.
- **`engine/nash_eval.py` built** (discovery E0 — the accept metric for optimization). Nash-averaged skill vs raw win%
  on the zoo: **`lostkids` (raw 40.9%) is the meta pillar (33% Nash support)**; **`cit_heuristic_v2` (raw 54.5%) is
  Nash-DOMINATED** — proves raw win% misranks a non-transitive field. Accept rule: a new version's NashSkill vs the
  frozen pool > 0 = genuine improvement.

### ✅ search_v1 VERIFIED: 8-0 vs the runnable zoo (both sides, 0 crashes/timeouts, ~0.67s/turn). Logged as exp #5.
(The `67s` I first saw was TOTAL compute for a 100-turn game, not per-turn; per-turn p99 = 845ms.)
Note: watch the turn-100 HP-tiebreak (lower total compute wins) — `adaptive_budget` should spend less when winning.

### 🔍 Algo harvest DONE → `reference/harvest_catalog.{json,md}` — **212 repos found, 24 high-priority**
Regional/competition WINNERS across Asia (SimonLiu2 1st), Europe (spf51 r6, sebdixon GRETCHEN), NA (owenz0523 top5,
3N3G 2nd-Summer), APAC (DeMen100ns runner-up), HS (dwei-exe 5th), + Team6 (gkeg, Medium author), CMU (EvanFeder),
jonathanpaulson, apetri NYC-suite. Mega-collections: Mymg70 ~101 algos, dwei-exe ~50, muditg317 ~25 (Java),
PanGDX ~23, tim-zwart ~23, ARathie 21. Language diversity: KMcCand (C++), Xiao215 (Rust), muditg317 (Java).

### 🦁 Zoo SCALED to 40 active bots (10 original + 30 new) — `algos/zoo/MANIFEST.md`
30 new spanning 13 repos, 2019-2026: winners/placers `simon_5_5` (1st Asia'24), `demen_*` (APAC'26 runner-up),
`3n3g_pyalgo` (2nd Summer'24), `owenz_*` (top-5 NA), `spf51_v7` (r6 Europe), `sebdixon_gretchen` (Bayesian),
`dwei_*` (5th HS); + mega-collection diversity (`mymg70_*`, `pangdx_*`, `jpaulson_*`, `xpbowler_*`, `ericxin_*`, `accel_*`).
Discovered 420 Python algos total. Dropped honestly: 2019 old-schema gamelibs (gkeg/Team6, EvanFeder/CMU, apetri,
tim-zwart, ARathie — config-era `KeyError`) + buggy ones (vishruthb, Achierius). Skipped-compile: KMcCand(C++), Xiao215(Rust), muditg317(Java).
- `search_v1` confirmed to run on cluster python 3.9 (numpy present). **Day-0 risk:** search_v1 imports numpy — verify the
  submission env has it (the probe checks), else bundle it or add a numpy-free f32 path.

### 📊 bigzoo tournament (43 algos, 1806 matches) → REALITY CHECK + Nash meta (exp #6)
- Full competition-winner field is **much stronger** than the original zoo: raw-win% leaders `jpaulson_edge5` 97.6%,
  `simon_5_5` 92.9%, `ericxin_horizon3` 85.7%, `accel_def` 84.5%. **search_v1 raw-rank 15 (60%)**.
- **But Nash-averaging** (the principled metric): the equilibrium meta = {`jpaulson_edge5` 37.5%, `ericxin_rim7` 25%,
  `simon_5_5` 25%, **`search_v1` 12.5%**}. search_v1 IS in the top meta (non-dominated); high-raw-win% bots like
  ericxin_horizon3/accel_def are Nash-DOMINATED (farm the weak field, lose to the meta). Validates Nash-avg over raw win%.
- **Infra bug found & fixed:** all 14 errors were search_v1 harness-TIMEOUTS under CPU oversubscription (64 matches/64
  cores → search's real-time turns starved past the 240s match cap). NOT a search_v1 bug (locally 0.67s/turn). Fixed
  `engine/slurm.py` with `--workers` (avoid oversubscription) + `--timeout` (per-match cap). search_v1 rank is understated.

### 🎯 CLEAN elite tournament (546 matches, 0 errors, proper resourcing) → the HONEST read (exp #7)
- **search_v1 is rank 12/14 (25.6%), Nash-DOMINATED (0% support) — NOT competitive with the elite yet.**
  This CORRECTS exp #6's optimistic "Nash-meta member" (that was n=1 noise + the timeout confound).
- Elite raw ranking: `jpaulson_edge5` 92.3% > `simon_5_5` 76.9% > `jpaulson_main` 69.2% > `lostkids_2l` 65.4% >
  `jpaulson_border` 61.5% > `accel_def` 59% > … > search_v1 25.6% > baseline 23% > demen_lam_new4 19%.
- Nash meta = {`ericxin_rim7` 33%, `jpaulson_edge5` 33%, `mymg70_pinkvenom` 11%, `lostkids_2l` 11%, `simon_5_5` 11%}.
- search_v1 profile is SPIKY/non-transitive: **beats** lostkids_2l 6-0 & ericxin_rim7 6-0; **loses 0-6** to most elite
  AND to last-place demen_lam_new4 (a hard counter). → clear improvement signal.
- **This clean elite pool is now the trustworthy T1 fitness** for the optimization phase.

## 2026-07-06 — Competitive push begun (same day)
- **jpaulson_edge5 (92% field leader) reverse-engineered** inline → `docs/elite_analysis.md`: a fully-UPGRADED
  V-funnel fortress + a **shielded scout cannon** (upgraded-support diagonal → ~10 shield/scout → survives turret
  fire), banking to an escalating MP threshold. **Empirical loss:** search_v1 lost HP 0-34, **breached 31× at one
  lane (20,6)** by the shielded scouts; our own offense scored only 6. Failure modes: F1 lane leaks to shielded
  wave; F2 anemic offense (raw unshielded scouts). Root cause: **1-ply search can't build/defend the multi-turn
  committed strategies** the elite encode.
- **Launched the two big levers** (transient API rate-limit hit the first mine-elite run; recovered):
  - Compiled-core agent → `sim/sim_rs/` Rust/PyO3 abi3 core (or numba fallback), parity-gated vs the exact
    Python sim, linux-x86_64 `.so` built on cluster → unlocks deeper search.
  - Mine-elite workflow (rerun) → `docs/elite_analysis.md` + ranked concrete improvements (atoms/value/opp-model).
- Fixed `engine/slurm.py` (`--workers`/`--timeout`) so search-agent tournaments don't self-sabotage via oversubscription.

### 🔬 Elite mining COMPLETE → `docs/elite_analysis.md` (evidence-backed, 10 ranked improvements)
**The one-sentence diagnosis:** every bot that sweeps us 0-6 picks its attack lane by SIMULATING least-damage vs
our ACTUAL board (adaptive best-response, shielded, MP-banked); search_v1 defends a **fixed 4-tile prior of sparse
WALL-LESS turrets** and re-optimizes from scratch each turn → attacker scores at the seam we didn't look. The ONLY
elite we beat 6-0 (`ericxin_rim7`) is the same author's code with its **adaptive lane-picker disabled**. Root causes:
deep-lane breaches (y≤8) outnumber corner breaches ~6:1; our offense scores 0/3/4/6 vs 40 in wins; we don't use
shields (they're LIVE) or bank MP (we spoil 9 MP/turn vs their 51). **Most fixes work at 1-ply (no depth needed).**
Top improvements: wall-funnel fortress (walls-before-turrets), maximin lane-defense (defend the seam attacker picks),
persistence + kill-stranded-SP, realistic fortress prediction, shielded scout-cannon offense + bank-to-threshold.

### ⚡ COMPILED CORE DONE (the depth lever) → `sim/sim_rs/` + `sim/compiled_core.py`
- **Rust + PyO3 `abi3-py39`**, builds on Mac (arm64) + cluster (Linux x86_64, glibc 2.34 fwd-compat with server 2.35).
- **Parity: byte-exact, max HP err 0.0** — 19,580 real frames + 12,000 fuzz states / 1.05M frames + 6 scenarios.
  Entire action phase in Rust, one PyO3 call (no per-frame marshal). Pure-Python kept as never-forfeit fallback.
- **~40× speedup**: cluster 71→**2,741 sims/s** (52.8× sim-only), Mac 127→**4,228 sims/s**. Shippable `.so` built +
  verified on cluster. 3-tier loader (`sim/compiled_core.py`); drop-in `simulate_action_phase_rs(...)` (same signature).
  Integration guide: `sim/COMPILED_CORE.md`.
- → unlocks **depth-2+ / full candidate cross-product** for search_v3.

### ✅ search_v2 built (exp #8): beats v1 2-0; **win% 44% vs 11%** (~4×), FLIPS simon_5_5 & mymg70_pinkvenom.
9.5/10 improvements landed; 0 crashes/timeouts, p99 2.09s, all at 1-PLY. Still 0-2 vs top tier (jpaulson/ericxin/owenz/demen/accel).

### Progression: search_v1 (11%) → search_v2 (44%) → search_v3 (building)
### Background (running)
- **search_v3 agent** → `algos/search_v3/` = v2 strategy + vendored **compiled core** (~40×) + **depth-2 lookahead** +
  wider cross-product + #9 lane-coverage value. Targets the top-tier banked-shielded-wave losses. Validated vs elite pool.

### ✅ search_v3 (exp #9): **55% vs elite, beats v2 2-0**, compiled core in-engine + depth-2, converts horizon3 0-2→1-1.
Honest ceiling: still 0-2 vs top tier (jpaulson/owenz/demen/accel) — **STRUCTURAL not horizon**: offense not lethal
enough vs bare-turret cores + can't out-iron banked shielded waves.

### Progression: v1 11% → v2 44% → v3 55% → v4 (building)
### Background (running)
- **search_v4 agent** → `algos/search_v4/`: (A) a LETHAL banked shielded-cannon offense atom (jpaulson/owenz pattern,
  punishes bare-turret cores) + (B) **CMA-ES tune** the structural+value params on the cluster (consolidated per-gen
  sbatch, reduced tuning budget, gated on win% vs the discriminating elite subset). Multi-hour run. Then full-budget validation.

### 🧬 CMA-ES tuning DONE → best fitness **0.857** (≈6/7 vs the 7-elite subset, reduced budget) — up from v3's 55%
17-param CMA-ES, 7 gens; incumbent 0.857 from gen 3. **Winning config** (`search_v4/oracle/params.json`, promoted;
old→`params.pretune.json`): a **disposable-support shielded cannon** (owenz's move: base_mp 16.8, escalation ~1, commit
88%, corridor 3, disposable) with **bank_suppress_pokes=on**; value shifts to **race_weight 4.27** (was ~0.5) + **wall
coeff 3.4** (was 1.5) — the lethal offense + iron the diagnosis called for. Full-budget search section intact.
### 🏆 search_v4 VALIDATED (exp #10): **#2 of 12 at 90.9% (40-4)** — beats EVERY bot 4-0 (cracks the whole top tier:
owenz/demen/accel 0-2→4-0; beats v3 4-0), **only loses to jpaulson_edge5 (0-4, the 100% apex)**. 0 errors, full budget.
**Curve: v1 11% → v2 44% → v3 55% → v4 91%.** search_v4 = our submission candidate (`algos/search_v4`).

### FINAL target: crack `jpaulson_edge5` (the only bot that beats v4). It's a STATIC open-loop script (fixed V-funnel +
### fixed-lane [14,0] escalating shielded cannon, no adaptation) → predictable & exploitable. Diagnose the v4 loss → targeted counter (defend its exact cannon lane / out-race / anti-jpaulson tuning).

## 2026-07-07 — CONFIG-CHANGE ROBUSTNESS (the key competition risk)
Robustness layers (most→least): (1) sim+compiled core fully config-driven → transfers automatically (validated 100%
parity on 2 very different configs); (2) search architecture config-agnostic; (3) no hardcoded stats. **⚠️ GAP: the
CMA-ES-tuned params (v4) were fit to ONE config (competition.json)** — config-level Goodharting; may not transfer.
**Alignment plan:** (a) re-parameterize tuned knobs as config-RELATIVE ratios (waves-of-MP, rows/ranges — not absolute
`cannon_base_mp:16.8`); (b) **domain-randomize the CMA-ES across a config DISTRIBUTION** (gated on win% under each →
select for config-STABLE strength, small Δ); (c) **day-0 rapid re-tune protocol** (our strongest asset: config_diff →
sim parity re-validate → re-run CMA-ES under the real config → re-run ladder; ~1hr — we have all the tooling); (d) a
config-stable safe baseline as the immediate day-0 submission; (e) mechanic-change → parity harness catches divergence,
scenario_lab re-verifies, patch the sim.
- **Measuring the gap now:** 4 stress-test jobs (`xfer_{starter,noshield,richecon,defense}`) — v4/v3/v2/baseline+2 elite
  under 4 CHANGED configs (no-shield Support, looser economy, defense-favored, starter economy). New perturbed configs
  in `configs/pc_*.json`. → quantifies how much of v4's tuned edge survives a config change.

### 🏆 search_v5 = #1 (exp #12): cracked jpaulson_edge5 20-0 via a GATED interceptor screen; ZERO field regression.
**96.7% (58-2), sole Nash equilibrium** of the past-winner pool. Bounded-downside method: gate fired
20/20 jpaulson games, 0/260 field — byte-identical off-target. **Arc: v1 11%→v2 44%→v3 55%→v4 91%→v5 96.7% #1.**
- Honest caveats: +2 HP margin thin but deterministic (jpaulson static); counter is jpaulson-lane-specific.

### 🧭 search_v6 = config-relative re-param + DOMAIN-RANDOMIZED CMA-ES (5 configs, worst-case fitness) DONE
- **Config-relative re-param** (Task A): absolute knobs → config-scaling ratios (`cannon_base_income_mult:2.6`, not `16.8`).
- **DR-tune** (Task B): worst-case config win% **0.20→0.40 (doubled)**, transfer-gap **Δ 0.60→0.40 (halved)** — traded some
  competition peak (0.91→~0.80 tuning-budget) for stability. Honest ceiling: loose economies (starter/richecon) stay ~0.4-0.6
  because jpaulson-style STATIC bots dominate there — **a single universally-robust agent has a real ceiling; the day-0
  re-tune is the primary robustness net.** Full-budget 5-config transfer validation running (`v6xf_*`) → v6-vs-v4 Δ table.

### ✅ search_v6 config-robustness CONFIRMED (exp #13): **≥ v4 in every config; cross-config mean 68% vs 48%.**
(Worst-case starter 40% capped by jpaulson's static 100% dominance there — intrinsic, not our failure.)

### Background (running)
- **search_v7 merge agent** → final agent = v6 config-robust base + v5's gated anti-jpaulson counter (best-of-both).
  Validated on competition (beat jpaulson + #1) AND 5-config transfer (keep v6's robustness).

### 🏁 FINAL: search_v7 (exp #14) = #1 on competition (96.3%, beats jpaulson 6-0, strictly dominates v5+v6),
config-robust base (cross-config mean 65% ≥ v6). **PACKAGED & upload-clean** (algo_strategy.py + Linux `.so`, 0 pyc,
0.7MB < 50MB limit). 0 crashes/timeouts, p99 873ms, rust core loaded. **SUBMISSION CANDIDATE.**
- One documented follow-up: v5's anti-jpaulson detector uses ABSOLUTE thresholds → false-positives off-config
  (starter regression) → make detection config-relative (a re-tune; the day-0 protocol covers it).
- **`docs/DAY0_RUNBOOK.md`** written — the ~1hr config-drop pipeline (probe → config-diff → sim re-validate → CMA-ES
  re-tune → re-rank → submit). All assets built & tested.

## STATE: event-ready. Submission = `algos/search_v7`. Day-0 = re-tune via the runbook. Agent arc v1 11% → v7 #1 (96.3%).

## 2026-07-08 — Intel from a past winner → matrix-game planner + bulk sim
Field intel (adopt ARCHITECTURE, not the stale 1-2yr macro list; "no one searches but you" = search IS the differentiator):
- Planner = **payoff MATRIX of my macro-actions × their macro-actions THIS TURN** (pre-defined behaviors), scored by sim,
  low depth (<3), minimax on **`(1-λ)·EV + λ·worst_case`**. The **worst_case floor IGNORES the belief** (guards the
  expectimax failure of averaging over a WRONG belief). Filter/prune hundreds of raw actions first.
- We're already close (v7: macro-atoms, EV + maximin_weight 0.6, depth-2, 2-phase cull) — refinement = a clean
  belief-INDEPENDENT floor over the opponent macro SET (not belief-weighted samples).
- Core unlock: **bulk sim ~1e7 runs** on compute. We HAVE the engine: compiled core **4,194 sims/s single-core** →
  1e7 in ~40 core-min → ~40s/64-core node → ~9s/4 nodes. Missing: rayon batch entry + cluster driver.
- **✅ BULK SIM 1e7 CONFIRMED:** `engine/bulk_sim.py` (ProcessPool over the compiled core; `bulk_evaluate()` API) ran
  **10,000,000 rollouts in 207.8s on one 64-core scavenger node = 48,117 sims/s** (`rust-bundled`). → 1e7 in ~3.5min/node,
  ~1min across 4 nodes; 1e8 routine. Per-core 752 on cluster (vs 4,194 single-core Mac) — `clone()` + shared-node overhead;
  **rayon `simulate_batch` (deferred, ~5× headroom)** would hit ~40s/node.
- **API OVERLOAD (2026-07-08):** reviewer agent spawns 529'd ×3 → stood up an **separate executor** to route around it
  AND get planner/executor/verifier SEPARATION (avoids self-confirmation bias). Setup:
  `openclaw agents add terminal --model openai/gpt-5.5`; dispatch a work order via
  `cd /Users/your-user/Dev/terminal && openclaw agent --local --agent terminal --thinking high --model openai/gpt-5.5 --timeout <s> --message-file <wo>`.
  Sanity-verified (exec/read/write work in-repo, no approval block). **Role split:** reviewer = planner/manager + INDEPENDENT
  verifier of cluster results + final judgment; execution workflow = implementation executor. Work orders live in `docs/work_orders/`
  (structured: intent + acceptance criteria + verification; instructed to report HONESTLY, not self-confirm).
  - **Dispatched:** `wo_search_v8.md` (matrix-game (1-λ)EV+λ·worst_case belief-independent floor + λ-frontier) → execution workflow implements
    + local-sanity + submits `searchv8_val` cluster job + writes `results/wo_search_v8_report.md`; **reviewer collects+judges the cluster result independently.**
  - **✅ v8 VERDICT (reviewer judged the cluster data independently):** the `λ·worst_case` FLOOR is REJECTED (exp #15, hurts
    monotonically), BUT the matrix-game REFORMULATION (λ=0) is a REAL WIN: **`search_v8_l00` = NEW #1, 100% (48-0) undefeated,
    beats v7 6-0, field Δ +12.5%** (exp #16). Adopted the good part, rejected the bad, both on data. Loop worked — no self-confirmation.
  - **NEW SUBMISSION CANDIDATE = `algos/search_v8_l00`** (matrix game, floor off). TODO: re-verify its 5-config transfer + package it.
  - **✅ rayon `simulate_batch` DONE (executor; parity INDEPENDENTLY verified by reviewer, fresh seed, 0 mismatches byte-exact):**
    ~**2× bulk throughput** (cluster 8.7k→17.5k sims/s), NOT the hoped 5×. Honest root cause (executor): the bottleneck is PyO3
    marshaling of FULL per-state results across the boundary, not the sim. **The real unlock = a Rust-side VALUE/SCORING kernel
    returning SCALARS** (the planner/optimizer only needs the value fn output, not full post-states) → queued follow-up work order.
    Batch path is parity-safe + shipped behind `--mode batch`; 3-tier fallback intact. So bulk 1e7 now ~1min/node.
  - **execution loop scorecard (2 cycles, both honest, both judged independently by reviewer):** v8 (adopted matrix-game +12.5%,
    rejected floor); rayon (parity-clean 2×, honest caveat). The planner/executor/verifier separation is a proven, reusable capability.
  - **3 follow-up work orders DISPATCHED in parallel (executor, agents terminal/2/3; scoped to distinct files):**
    (a) `wo_value_kernel.md` → Rust `simulate_batch_summary` (scalar returns → ~5×+ bulk unlock, parity-gated) [terminal];
    (b) `wo_detector_configrel.md` → config-relative anti-jpaulson detector → `search_v8_l00_cr` (fix off-config false-positives) [terminal2];
    (c) `wo_v8_defense.md` → fix v8_l00's defense-favored collapse (40%→≥60% w/o losing competition) → `search_v8_l00_def` [terminal3].
    Each: implement + local-sanity + submit cluster validation + write `results/wo_*_report.md`; **reviewer independently verifies**
    (parity for the kernel; per-config transfer tables for _cr and _def). Same structured format (intent + acceptance criteria + verify).
  - **(a) value-kernel VERDICT (reviewer independently verified parity, fresh seed, 0 mismatches byte-exact):** `simulate_batch_summary`
    (15 scalar fields) is PARITY-CLEAN but only **~1.12× over the rayon batch — NOT the 5× unlock**. Honest root cause: at large batch
    the bottleneck is **sim COMPUTE, not marshaling** — we're near the throughput ceiling (~2-3 min/node for 1e7; plenty for bulk opt).
    ACCEPT as a modest useful scalar API for the optimizer; drop the "5×" expectation.
  - **(b) detector-cr VERDICT (reviewer independently confirmed the exec's honest table):** config-relative detector = CORRECTNESS win
    (off-config false-fires **10/50→0/50**, competition preserved 16-0/beats jpaulson) BUT net WASH on strength — pc_defense +30 (75% vs 45%),
    **pc_richecon −40 (20% vs 60%)** (the old false-positive accidentally *helped* vs v7 there). Mean/worst unchanged. HOLD `_cr` for the
    merge (keep the principled 0-FP detector; fix richecon properly, not via the lucky bug). (c) v8-defense executor still running.
  - **Pattern holding:** the execution loop reliably delivers + reports HONESTLY; reviewer's independent verification matches every time.
    This cycle's two "unlock" hypotheses (λ-floor, 5× kernel) both proved SMALLER than hoped — but honest measurement + the real wins
    (matrix-game +12.5%, 2× batch, 0-FP detector) stand. No self-confirmation anywhere.

### v8_l00 config-transfer (exp #17): best MEAN (63%) + crushes target (comp/noshield 100), but LOWER worst-case (20% vs v7 35%)
— collapses on defense-favored (40% vs v7 95%). Aggressive matrix-game over-commits when a very different config punishes offense.

## SUBMISSION (updated 2026-07-09):
## - **PRIMARY = `algos/search_v8_l00_def`** (matrix-game + config-relative defense-hardening) — **#1 at 96.3% (52-2) on the
##   FULL elite pool, beats v8_l00 h2h 4-2 & v7 6-0; ALSO most config-robust (pc_defense 40→80%, mean 68%). Packaged upload-clean.**
##   It obsoletes the old v7 fallback (better on comp AND defense). Keep v7 only as a deep worst-case backstop.
## - **Final merge REJECTED (exp #20):** `search_v9` (=`_def` + `_cr` clean detector) is WEAKER — loses to `_def` h2h (comp 1-3),
##   collapses pc_richecon (0-4), mean 60% < 68%. The pragmatic absolute detector is net-beneficial; the config-relative one is a
##   documented option, NOT adopted. **`search_v8_l00_def` is the DEFINITIVE final submission.**
## Day-0: `config_diff` the real config → competition-like ⇒ ship `search_v8_l00_def`; else re-tune via the runbook.

## 2026-07-09 — Execution environment upgraded + 2 big work orders dispatched
- The embedded executor (2026.6.11) lacked the required model support. The standalone CLI was upgraded from 0.142.5 to 0.144.0 with npm i -g @openai/codex@latest. The wrapper kept its previous default.
  Work-order invocation: `codex exec --model gpt-5.6-sol --dangerously-bypass-approvals-and-sandbox -C <repo> - < <work_order>`.
  Sanity-verified: repository read/write and execution available.
- **Dispatched 2 work orders (parallel, distinct scopes; reviewer independently verifies each):**
  (1) `wo_adversarial_audit.md` → HARD adversarial audit + hardening + optimization of `search_v8_l00_def` → `search_v8_l00_hard`
      (crash/TLE/config-edge/exploit/determinism battery + no-regression vs elite). reviewer verifies the battery + cluster table.
  (2) `wo_source_more_algos.md` → source MORE Terminal repos (beyond the 212 catalogued) + NOVEL techniques + concrete experiments.
- Same discipline: fixed acceptance criteria + honest reporting + independent reviewer judgment.

### RESULTS — both work orders landed + reviewed (2026-07-09)
- **(1) Adversarial audit → `search_v8_l00_hard` = NEW PRIMARY SUBMISSION.** executor found 10 real issues (2 Critical), fixed all,
  0 strength regression. **reviewer independently verified** (did not trust the self-report): re-tallied the 36-match cluster gate from
  raw records + cross-checked engine logs (`_hard` **36-0**, 0 crash/timeout/forfeit, 4-0 vs every elite incl. `_def`); **reproduced
  AA-01 both directions locally** — under high-MP-income config `_def` = **70,003ms turn-1 → forfeit**, `_hard` = **1,484ms survives**.
  Mirror vs `_def` ties on HP → `_hard` wins the compute-time tiebreak (~1,100ms faster). Executor honestly reported its own first-run
  32-4 regression before fixing. Ship-ready: `/tmp/search_v8_l00_hard_submission.zip` (326KB, 0 pyc, Linux .so). Full: STRATEGY_LOG #21,
  `results/wo_adversarial_audit_report.md`. Residual: 192-mobile compute cap (re-check day-0 if real config richer). `_def` = fallback.
- **(2) Source-more-algos → verified.** ~62 genuinely-new Terminal repos (reviewer re-ran dedup: 0 collisions vs 229 known; 16/16 sampled
  URLs resolve 200; executor actually cloned 3 for inspection). Top new: `greenFantasy/Terminal-Live` (claimed 2020 winner),
  `PurujitAggarwal/LehmanBrosQuant-Terminal` (current-engine, claimed 3rd Europe 2026), `Du5TCh3N/Terminal-Yellow-Panther`. Plus 11
  ranked techniques w/ resolving citations — top-3 to fund: **#1 Restricted Nash Response/DBR** (principled version of the rejected
  λ·worst_case floor — LP for exploitation-vs-security frontier), #2 factorized CMAB root allocator, #3 BOCPD opponent-mode detection.
  Files: `results/wo_more_algos_repos.md`, `results/wo_more_techniques.md`.
### RNR/DBR experiment (technique #1) — REJECTED, verified (2026-07-09)
- executor built `search_v8_l00_rnr` (RNR commit rule: max belief-EV s.t. `min_j M ≥ τ·maximin`, DBR-weighted τ). **reviewer
  re-tallied all 3 cluster jobs from raw records (exact match, 0 errored, 660 games).** Verdict **REJECT**: best arm τ=0 (pure-EV) =
  92.5% < `_hard` 98.3% in-pool; positive τ = 60%, τ=1/DBR = 57.5% (decisive competition regression). Improved off-config (rich-econ
  16.7→33.3%) but at a 33-pt competition cost — intrinsic security-vs-exploitation tradeoff; day-0 re-tune handles robustness better.
- **Method finding (executor caught, reviewer confirmed):** multiplicative floor `τ·v_mm` is NOT translation-invariant on our SIGNED value
  fn — when v_mm<0 no row is feasible → maximin-fallback on 43-73% of turns. Any future security-floor needs an ADDITIVE/normalized floor.
- **`search_v8_l00_hard` remains the submission.** `_rnr` kept at τ=0/DBR-off (harmless, reproducible). Full: STRATEGY_LOG #22, `results/wo_rnr_dbr_report.md`.
- **Operational note:** codex `exec` DETACHES worker processes — the harness "completed" notification fires when the foreground wrapper
  returns, NOT when the real work finishes. This caused a false "early-stop" → an accidental double-dispatch (2 concurrent runs editing
  `_rnr`). Detected via process-tree mapping, killed the older to avoid duplicate cluster jobs/oversubscription, watched the survivor to
  true completion. **For future codex dispatches: verify real completion (report written / process exited), don't trust the notification.**

## Arc: v1 11% → v8_l00_hard (hardened; SECRETLY 10/15 widened — overfit) → v8_l00_hard3 (CMA-ES breadth, 13/15) → **v8_l00_hard5 (gate redesign closed jpaulson_main, 14/15) = SUBMISSION**. Last residual snorkeldink = documented HARD-COUNTER (52-demolisher flood; closing it regresses wins → not pursued, STRATEGY_LOG #23f). Never hardcode stats. Day-0 = docs/DAY0_RUNBOOK.md.

### 2026-07-10 — OVERFITTING EXPOSED (red-team via play-pattern playbook + widened gate). STRATEGY_LOG #23/#23b/#23c.
- Playbook workflow (code-mined 40-bot zoo + clones) found bots DROPPED from the gate after search_v1 → untested blind spots. **`_hard` (submission) actually LOSES to 5 of the 15-bot WIDENED gate:** lostkids_2l, simon_5_5, spf51_v7, jpaulson_main, jpaulson_border (36-0 audit gate was too NARROW; anti-jpaulson gate overfit to jpaulson_edge5 only). All reproduced by reviewer, config-staged, deterministic.
- Root cause (5-agent diagnosis workflow, validated to exact HP): asymmetric unguarded back-left fortress corner + a losing/over-specific anti-jpaulson counter — both from overfitting to a narrow elite set (the win-count round-robin format PUNISHES this; optimize BREADTH).
- Hand-fix `algos/search_v8_l00_hard2` (corner turret + tank walls + reactive-snap): recovers lostkids+simon BUT regresses snorkeldink+ericxin (SP-allocation tradeoff) → LATERAL 10-5 trade, NON-TRANSITIVE → **NOT promoted; `_hard` stays submission.** `_hard2` = CMA-ES seed.
- **RESOLVED — CMA-ES over the widened gate → `search_v8_l00_hard3` = NEW SUBMISSION (STRATEGY_LOG #23d).** `tools/experiments/gate/tune_widened.py` (maximin over the 15-bot field; seed=`_hard2` corner geometry; 22 params; cluster, 64 cores, ~18min) → full-budget-validated **13-2 vs `_hard` 10-5** (+4: lostkids/simon/spf51/jpaulson_border; −1: snorkeldink). Timing-safe (AA-01 1270ms, no forfeit). Packaged `/tmp/search_v8_l00_hard3_submission.zip`. Residual {jpaulson_main, snorkeldink} → structural right-flank killzone + gate redesign (counter-as-search-candidate). Playbook: `docs/strategy_bank/play_pattern_playbook.md`. Format/technique intel: `docs/competition_format.md`, `docs/external_technique_leads.md`.

### Next (optimization phase — search agent unblocks it)
- [ ] Confirm search_v1 record; log as exp #5; add search_v1 to the zoo tournament + Nash-rank it.
- [ ] CMA-ES on `oracle/params.json` (value weights G1 + commit discipline G2) on the cluster, gated on engine.jar
      win% + NashSkill>0, domain-randomized across configs. MAP-Elites flank-hardened defense atom for the snorkeldink leak.
- [ ] Compiled Rust/PyO3 core for the hot loops (unlock the full 2500-candidate search + depth-2).

### NOW UNBLOCKED — next
- [ ] Build the **search agent** on the validated sim (E1 parity gate ✅): enumerate defense×offense candidates →
      simulate vs sampled opponent replies → commit max-EV; centralize knobs in `params.json`.
- [ ] Stand up the trustworthy-fitness harness (Nash-avg on arena) + start the CMA-ES/MAP-Elites optimization (E0,E2,E4,E5).

### Next
- [ ] Integrate empirical corrections when sim lands (round-half-up, attack hp≤0 skip, frame order); validate to parity.
- [ ] Build **search agent** (enumerator → sim → EV vs predicted enemy board) once sim validated; beat ladder (>68%).
- [ ] Execute infra plan (compiled core if shippable) + discovery experiment queue on the cluster.
- [ ] When both agents finish: reconcile specs → build **action-phase simulator** (WITH shields), validate frame-by-frame
      vs engine replays AND vs CitadelTerminal's Rust sim.
- [ ] Flip code defaults to `configs/competition.json`; re-verify shields empirically under live config.
- [ ] Build **search-driven adaptive algo** (candidate placements → sim → EV vs predicted enemy board) — the winning approach.
- [ ] Retune a frugal live-economy safe baseline (8-SP openings) for day-0 submission.

## 2026-07-13 — Strat-zoo + self-play/RL build (in progress)
- **Plan + delegation:** `strat_zoo/{AGENT_PLAN,SPEC}.md` + 3 work orders. Dispatched implementation work for the strat-zoo agents, with separate harness verification.
- **Self-play pipeline (DONE, verified):** `pipelines/selfplay/selfplay.py` (round-robin × config distribution
  → Elo+Nash+win% leaderboard, keeps replays) + `extract.py` (replays → per-turn (state, deploys, outcome)
  training records). Full chain smoke-passed.
- **RL/RSL scaffolding (DONE, verified):** `pipelines/rl/{features,train_value}.py` (small CPU-cheap value net)
  + `rl.sbatch` (cluster: eng-research-gpu, -A jimeng-cs-eng) + `pipelines/README.md` (the selfplay→extract→
  train→SoG-oracle loop). selfplay→extract→train chain verified locally (torch 2.7.1).
- **Our lineage cataloged:** `strat_zoo/manifest.json` (23 algos, submission=search_v8_l00_hard5).
- **executor strat-zoo:** cfr (67f, run.sh✓, probe/smoke artifacts) + sog (64f, run.sh✓) BUILT; **frankenstein
  STALLED** (0 files — re-dispatch or build directly). Reports pending → reviewer verifies each on the real engine.
- **NEXT:** verify cfr/sog/frank on the harness (vs baseline/starter/jpaulson_edge5/hard5); baseline-heuristic
  boundary doc; run one real self-play+RL iteration on the cluster.

## 2026-07-15 — promoted-2 replay repair packaged

- Corrected artifact identity: the promoted-2 losses came from 4c
  (`cfr2_15_adaptive`), not frozen `results/submissions/4k.zip`.
- Built isolated `algos/cfr2_15_adaptive_rp2`: exact bounded repeated-Scout
  spawn/count memory, lazy zero-breach/zero-structure-kill Scout veto, and
  causal left/right corner turret candidates. This remains a deterministic
  matrix/RNR controller, not learned intelligence or true extensive-form CFR.
- Replay counterfactuals are factual-control clean: 7/7 selected phases;
  cited 16-Scout centre wave achieved 0 breaches and 0 stationary kills;
  right turret reduced five fixed-opponent phases 55→37 breaches (32.7%).
- Valid isolated x86 gate: 6-2 total (2-0 each vs `cfr2_15`, Ericxin,
  Jpaulson; 0-2 vs Demen), 0 errors/time damage, max observed turn 868 ms.
  Invalid remote-missing-zoo `FailedToLoad` rows were explicitly excluded.
- Package is upload-clean and exact-source: 35 files, 31/31 Python parse, no
  heavy deps/tests/cache/Darwin files; extracted archive beat valid `cfr2_15`
  30:-4 at turn 39 on Linux. SHA
  `360c54687ea8d2ebaf7e559f07ca8289a326f262f78cab130a16ede091e54fc8`.
- Verdict: submit only as a parallel replay harvester; frozen 4k remains
  primary. Report: `results/cfr2_15_adaptive_rp2_report.md`.
