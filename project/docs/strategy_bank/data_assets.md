# Data & Assets

*Catalog of every data/asset surface for Terminal strategy work in `/Users/your-user/Dev/terminal`, how to use each, and how to grow it. Part of the [Strategy Bank](./README.md). Builds on [`../live_config.md`](../live_config.md), [`../../reference/oss_catalog.md`](../../reference/oss_catalog.md), [`../discovery_methods_plan.md`](../discovery_methods_plan.md), [`../tools_and_sims.md`](../tools_and_sims.md). `[UNVERIFIED]` where noted.*

---

## 1. Configs (the config-relative anchor — never hardcode stats)

Every C1 event ships a modified `game-configs.json`; strategies must read from it (`config_transfer.md`). Assets on disk:

| File | What | Use |
|---|---|---|
| `configs/competition.json` | **LIVE 2026 Citadel ruleset.** Extracted from a real ranked replay header (`final_v11_vs_1654_elo_win.replay`, 2026-04-23) by the top-5/1000 finisher, verified vs their `UNITS_REFERENCE.md`. Tight economy (8 SP / 4 SP-per-round / 1 MP start, MP ramp every 5 turns), **shielding Support**, 15 s/turn. `_source` field self-documents provenance. | **The real target.** Pass `--config configs/competition.json` to harness/arena/cluster. |
| `configs/starter.json` | Season-5 starter (40 SP, 5 MP, economy-only Support, 5 s/turn). | Legacy/OSS-era matches; NOT the target. |
| `C1GamesStarterKit/game-configs.json` | The `DEFAULT_CONFIG` in `engine/harness.py` (line 27). | Default when `--config` omitted. |
| Per-clone `game-configs.json` (e.g. `reference/clones/Terminal-Lostkids/game-configs.json`) | Each OSS clone bundles its own era's config; **Terminal-Lostkids matches season-5 exactly.** | Reference only — re-derive numbers from `competition.json`. |

**Config trap (`../../STRATEGY_LOG.md`):** with no `game-configs.json` in CWD the engine silently falls back to a *different* baked-in default (HP 30, shielding Support). `engine/harness.py:run_match` stages the intended config into every match dir — **never trust a config-less run.** Parser to inspect any config: `engine/gameconfig.py`.
**Day-0 rule (`../live_config.md`):** dump line-1 `config` of an actual downloaded `.replay` and diff vs `competition.json` before trusting any pre-event tuning (the two open contradictions live here — `config_transfer.md` §5).

---

## 2. The OSS bot zoo (`reference/clones/*` + `algos/sparring/*`)

Two tiers: **raw clones** (era-mismatched configs) and **config-normalized runnable ports** (`algos/sparring/*`, self-contained `gamelib/` + `run.sh`, benchmarked on our config). See [past_winners.md](./past_winners.md) for the competitive pedigree of each.

**Runnable past-winner opponents, config-normalized (`algos/sparring/`)** — verified runnable on `competition.json` (all in `results/ladder1/summary.json`; these are the regression gate from `../../STRATEGY_LOG.md` #2):

| Sparring dir | Origin / pedigree | Archetype | Ladder win% (live config, N=150) |
|---|---|---|---|
| `algos/sparring/snorkeldink/` | The-Travelling-Salesmen (Harvard #1), adaptive side-opening + EMP funnel | Funnel + killbox | **68** (strongest) |
| `algos/sparring/lostkids_2l/` | nknguyenhc Terminal-Lostkids, "Python-2L" 2-layer wall | V-shape 2-layer defense | 62 |
| `algos/sparring/frumblesnatch/` | The-Travelling-Salesmen `frumblesnatch-v1` | Aggressive EMP/demolisher funnel | 60 |
| `algos/sparring/lostkids/` | Terminal-Lostkids `python-algo` (v1) | Horizontal wall, dual entrance | 32 |
| `algos/baseline/` | our hardened baseline (corner turrets + reactive + MP-banked scouts) | balanced | 40 (floor) |
| `algos/starter/` | official starter-algo | static C1-logo | 38 |
| `algos/probe/` | our diagnostic algo | — | — |

**Target for the search agent: > 68%** (`../../STRATEGY_LOG.md` #2).

**Raw clones (`reference/clones/`)** — richer variant history, but bundle era-mismatched configs:
- `CitadelTerminal/` — **top-5/1000 2026 Citadel finisher** (same ruleset). Shipped agent `algos/smart_oracle_F2/`, search engine `algos/oracle_pure/`, Rust sim `algos/athena/sim_rs/`. The single best cross-validation reference; source of all replay tooling + datasets below. **Unlicensed — behavioral reference, clean-room reimplement** (`../citadel_reference_spec.md` §9).
- `terminal-c1/` (Travelling-Salesmen) — `algo-1`, `snorkeldink-{v1,v2,v3-1,v3-2,v3-3,AdapDef}`, `frumblesnatch-v1`. Iterated funnel/EMP family with `adaptive_opening.py`.
- `Terminal-Lostkids/` — `python-{v1,algo,2l,2l-md,2l-aet}` + `java-algo/` + `rust-algo/`. **`python-2l-aet` is the strongest final variant** (may be partially withheld per `../../reference/oss_catalog.md`).
- `Terminal-C1-Midwest-2022/funnel_INTER/` — UofT #5/24, FUNNEL archetype.
- `Top-25-Global-Leaderboard-AI-Algorithm/algo_strategy.py` — Nick Pestov, peak 2486, #22 world (single-file, runnable).
- `TC1/tc1/` (PForet) — native-Python engine (RL-oriented), **structural reference only, stale 2019 numbers.**
- `Terminal_UIUC/` — git-only checkout (2nd place UIUC 2019); needs `git checkout` to materialize files.

**To add opponents:** copy a clone variant into `algos/sparring/<name>/`, vendor a `gamelib/` + `run.sh` (mirror an existing sparring dir), then include in `arena.py`/jobspec. `algos/sparring/*` = the canonical, config-normalized field.

---

## 3. Generate a replay corpus at scale (self-play + zoo matches on the cluster)

**Local (light, ~5-8 s/match):**
- `engine/harness.py run <a> <b>` — single match; `rr <a> <b> --games N` — both-sides series (stages config, parses replay, returns winner/turns/HP/breaches).
- `engine/arena.py <algos...> --games N` — round-robin, Elo ladder, **win matrix**, `standings.json`.

**Cluster (scale — the intended path per `~/dev/compute.md`):**
- `engine/slurm.py` — orchestrator: `sync` (rsync project), `run --jobspec F --cpus N --time T --name RUN` (submits ONE consolidated scavenger job), `status`, `collect --name RUN`, `probe`. Remote: `your-user@your-cluster:/u/your-user/scratch/terminal`.
- `engine/cluster_run.py` — cluster-side driver: reads a **jobspec JSON**, expands `matches[].n` into tasks, runs across a `ProcessPoolExecutor(workers=$SLURM_CPUS_PER_TASK)`, writes `results.json` + `summary.json`.

**Jobspec format** (`engine/cluster_run.py` docstring):
```json
{ "config": "configs/competition.json",
  "matches": [ {"algo1": "algos/baseline", "algo2": "algos/sparring/snorkeldink", "n": 20} ] }
```
- **Self-play corpus** = same algo (or two config variants) on both sides.
- **Zoo corpus** = enumerate `algos/sparring/*` pairs both sides.
- **Throughput (measured, `../discovery_methods_plan.md` §6):** ~12.4 core-s/match ⇒ ~10 matches/s ≈ **~36k matches/hr on a 128-core scavenger node.** One CMA-ES generation (16×150) ≈ 4 min/node; full 15-agent round-robin (both sides, 50 games) ≈ 18 min/node. **Consolidate into one big sbatch, not a swarm** (compute policy + GRES caps).

**Corpus already on disk (`results/`):**
- `results/arena_bl_st/` — baseline vs starter, 80 matches (baseline 80-0).
- `results/ladder1/` — the 6-bot live-config ladder, 150 matches (the benchmark).
- `results/sim_parity_corpus/` — paired both-sides baseline-vs-zoo matches with staged `game-configs.json` per dir; feeds sim-vs-engine parity validation (`sim/validate_sim.py`).
- `results/baseline_vs_starter{,_live}/`, `run-*/`, `single-*/` — earlier runs. Each match dir holds the `.replay`, `engine_out/err.log`, staged config.

---

## 4. Pull our OWN ranked replays at event time (C1 REST API via browser cookies)

**No open API.** Replays come from the authenticated C1 REST site driven with your browser session cookie. Two tools (both in `reference/clones/CitadelTerminal/tools/`), plus `RyanDraves/terminal_svr` (external, `../tools_and_sims.md` §D):

**A. `scrape_ranked_replays.py`** — discovery-oriented, resilient to endpoint drift:
- Auth: `login --paste` (paste cookie header) or `login --browser chrome|firefox` (Selenium grabs cookies) → `~/.c1_session.json` (0600).
- **Verified endpoints (2026-04-23):** `GET /api/game/leaderboard` (public), `GET /api/game/algo/{id}/matches` (**public** — any algo's match history, no cookie), `GET /api/game/user` (auth whoami). `discover`/`harvest --browser chrome` log live XHRs when paths drift.
- Match-row schema (`_normalize_match_row`): `winning_algo`/`losing_algo` dicts, `subComp` (None ⇒ ranked), `turns`, `crashed`, `replay`, opponent `rating`.
- ⚠️ The **replay-download URL is `[UNVERIFIED]`** in this tool (tries `/api/game/match/{id}` + variants) — `harvest` and patch.

**B. `bulk_download_my_replays.py`** — the **verified download path** (endpoints verified 2026-04-25), pulls every ranked replay across all your algos:
- `GET /api/game/algo/mine/{comp_id}` — your algos (`CITADEL_COMP_ID = 1338` — **this changes per event**; Spring-2026 Europe here).
- `GET /api/game/algo/{algo_id}/matches` — match metadata.
- `GET /api/game/replayexpanded/{match_id}` — **the working replay download** (<1 KB / non-`{[` ⇒ error stub).
- Auth via cookies in `~/.c1_session.json` (extractable via `browser_cookie3`); sets `X-CSRFToken`. Writes `Ranked Replays/<algo>/<algo>_<win|loss>_<opp>_<elo>_<id>.replay`.

**Day-0 checklist (`../discovery_methods_plan.md` open Qs):** confirm the current `comp_id`, re-verify `/api/game/replayexpanded/{id}` (or re-`harvest`), refresh the cookie. The `_vs_<elo>_elo_<win|loss>` filename convention unlocks the ELO-aware mining below.

---

## 5. Replay-mining for loss analysis (breach heatmaps → attack signatures → opponent-model prior)

Full `.replay` format decoded in `engine/replay.py` (newline-JSON; **line 1 = live config**; frames carry `turnInfo=[state,turn,frame]`, `p1Stats/p2Stats=[HP,SP,MP,time_ms]`, `p{1,2}Units` indexed `[FF,EF,DF,PI,EI,SI,RM,UP]`, `events={spawn,move,attack,damage,death,breach,shield,selfDestruct,melee}`; last line `endStats{winner,turns,...}`). **Owner index: `breach[4]`/`spawn[3]` = 1=P1, 2=P2** (note the `player_index` flip vs starter-code convention — an easy bug).

**Loss-analysis / mining toolkit** (`reference/clones/CitadelTerminal/tools/`, ~50 replays/s parallel):
- `batch_replays.py` — cross-replay patterns: overall + per-side win%, **breach hot-spots against me**, tiles my mobiles scored, enemy spawn tiles, compute-time trend, outliers. With `--me`/`--my-elo`: **win% by ELO bracket, losses sorted strongest-first, upset wins, breach-in-losses + enemy-spawn-in-losses heatmaps** (the highest-signal study material).
- `extract_replay_features.py` — per-opponent behavioral vector: defensive layout snapshots at T15/T30/T50, offensive unit-type ratios, spawn-tile prefs, corner-spawn frac, MP hoarding, first-attack turn → `/tmp/opp_features.json`.
- `detailed_replay.py` (single-replay deep dive), `analyze_replay.py`, `replay_to_actions.py`, `replay_bridge.py`.
- `engine/replay.py` (ours) already emits per-turn `health_traj` + owner-tagged `breaches` — this is how `../../STRATEGY_LOG.md` #3 found the snorkeldink right-flank leak `(26,12)×18 / (25,11)×17`.

**Attack signature → opponent-model prior** (the one blessed learned component, `../discovery_methods_plan.md` §3/E7; components already written in `reference/clones/CitadelTerminal/gamelib_ext/`; used by `technique_catalog.md` A4):
- `classifier.py` — hand-crafted 5-archetype decision tree (`scout_rush / demo_line / turret_castle / support_caravan / balanced`) over enemy counts, front density, L/R bias, observed mobile types. Each archetype → a pre-tuned counter.
- `spawn_predictor.py` — **2nd-order Markov predictor** over spawn-edge categories (`LEFT/RIGHT/BOTH/NONE`), Laplace-smoothed, exposes `.predict()`, `.confidence`, `.entropy`. Feeds the funnel/side-switch gate.
- Histogram-count + threshold (no net, no GPU). Self-generate the prior from a cluster corpus now; refit on live ranked replays daily at event. **Gate on downstream engine win%, never predictive likelihood** (the weco trap).

---

## 6. Public datasets (essentially none — but harvested tables exist locally)

**No public bulk replay dataset exists** (`../tools_and_sims.md` §G). Replays are per-account only (§4) or generated (§3). Line 1 of every `.replay` is the authoritative live config for the targeted event. CitadelTerminal built its model from ~427 ranked replays (parity-checked vs 23) but **does not redistribute raw replays.**

**Harvested derived tables ARE on disk** (`reference/clones/CitadelTerminal/data/` + `research/opponent_analysis/`) — a genuine ladder-scale dataset:
- `data/citadel_matches.json` (2.7 MB) — **5,472 unique matches / 92 algos**, comp 1338, snapshot 2026-04-26, preserving rating-at-time-of-match (survives deleted algos).
- `data/citadel_leaderboard_{algo,team,team_peak,team_corrected}.json` + `CITADEL_LEADERBOARD.md` — reconstructed leaderboard (peak-rating methodology, 26 teams).
- `data/citadel_roster.json` (491 KB), `citadel_teams.json`, `harvest_{manifest,matches}.json`.
- `research/opponent_analysis/opp_features.json` (399 KB — **307 replays, 91 opponents**), `opp_clusters.json`, `OPPONENT_CLUSTERS.md`. **Key findings usable as priors:** a performance cliff at **1700 ELO**; K-means gave weak silhouettes (opponents lie on a continuum) but two qualitative groups — **Type A aggressive grinders** (~250 units/game, 39-59% Scouts / 18-35% Demolishers, front-wall density ~8-12, first attack T11-14) and **Type B defensive/passive** (~120 units/game, 65-95% pure Scouts, first attack T19-22).
- `data/oracle_full_pairwise_analysis.md`, `smart_oracle_vd_common_opp_analysis.md` — the finisher's own pairwise win analyses.

⚠️ These are the *prior event's* Europe field (comp 1338), **not our live event** — use as archetype/behavior priors, not as our opponents.

---

## 7. Growth plan & gaps (how to build MORE)

1. **Grow the zoo:** port more `reference/clones/*` variants (snorkeldink-v3 family, `funnel_INTER`, Top-25 single-file, PForet as a sim opponent) into `algos/sparring/` with vendored gamelib + `run.sh`.
2. **Grow the corpus:** parametrize jobspecs for (a) self-play of tuned config variants, (b) full zoo round-robins both sides, (c) MAP-Elites/CMA-ES generations — one consolidated sbatch each (`../discovery_methods_plan.md` §C).
3. **Grow priors:** run `extract_replay_features.py` + `classifier`/`spawn_predictor` over the self-play/zoo corpus now → seed the opponent prior; swap to live ranked replays at event.
4. **Standing gaps / day-0 actions:** (a) re-confirm the ranked-replay endpoint — **verified path is `/api/game/replayexpanded/{match_id}`** in `bulk_download_my_replays.py`, but `scrape_ranked_replays.py` still marks it `[UNVERIFIED]`; reconcile day-0; (b) refresh `comp_id` (1338 was Spring-2026 Europe) and cookie; (c) diff the day-0 live config vs `configs/competition.json` and re-validate `sim/` parity (`config_transfer.md` §5); (d) no local replay viewer ships — visual review requires uploading to `terminal.c1games.com/playground`.

---

**Related bank docs:** [past_winners.md](./past_winners.md) (bot pedigrees), [technique_catalog.md](./technique_catalog.md) (what the mined signatures map to — A4/A9), [config_transfer.md](./config_transfer.md) (the day-0 config-diff procedure these tools feed).
