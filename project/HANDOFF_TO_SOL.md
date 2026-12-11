# Transfer Document — Terminal Competition (for 5.6 sol / incoming owner)

Prepared 2026-07-14. This is a historical handoff, not a proof ledger. Its claims are time-bound and
must be checked against retained source artifacts before being used for a current decision; the cleanup
audit found that several headline result artifacts cited elsewhere in the repository are absent. Read the
referenced code, replay, command, and result manifest rather than treating this document as independent
verification.

---

## 0. TL;DR

- **Deadline: Fri Jul 17, 5pm ET (~67h).** The correct primary is a **procedural exact-search challenger that
  fixes cb's real bugs**, NOT the neural line (which cannot ship by Friday). Your 67-hour plan is the right call.
- **Live submission = `submission/cb`** (frozen copy in `archive/`). Scores 37/44 on the local zoo but only
  **~1700 Elo / 7th–8th of ~15 live** (rank 1 ≈ 2100). The zoo is NOT a promotion oracle — use live/high-tier.
- **cb's core bugs are verified in code (see §2).** They are specific and fixable.
- **Infra already built is reusable** (§4): a working self-play engine, replay→record data contract, and a
  **proven Rust inference path (105ms on 1 CPU, torch-parity 2e-5)**. The neural checkpoint itself is random
  (1 epoch / 20 games) — discard it, keep the pipeline.
- **A GPU training job (9501738) is still running** on the cluster (left on per instruction). It will produce
  a better checkpoint from 8,000 self-play games, but even that is a *shadow/data* track for after Friday.

---

## 1. Config & rules (authoritative)

`configs/special.json` == the official event config (`/Users/your-user/Dev/game-configs.json`), with
`replaySave`/`playReplaySave` forced to 1 for the local harness only. Special-competition overrides: Wall HP
40, Support shield 2 / range 2.5, Demolisher dmg 6 / cost 2, Interceptor dmg 15. **Turret** (base game, not a
special override): range **4.5**, dmg 5 → **upgrade** range **3.5**, dmg **16**, HP 75, cost 2 (+4 upgrade).
The turret upgrade is a **range-for-damage trade** — this matters (see §2). Runtime container = **1 CPU /
3.5GB / amd64**, per-turn soft 5s / hard 35s; our watchdog budgets ~3.75s. Stdlib-only at runtime (numpy →
forfeit at boot). The bundled Rust sim `.so` must be glibc≤2.17 (manylinux2014).

## 2. Verified diagnosis of cb (the fix targets)

Independently found by both consults; confirmed in code:

1. **cb cannot upgrade turrets.** `submission/cb/algo_strategy.py` → `_v3_policy_defense_ops`: comment says
   *"v3's action space deliberately never selected those range-trading upgrades; its legacy resolver skipped
   them before they could enter Prepared.ops."* So a 5→16-damage upgrade is **excluded from the action set**.
   Across 4 live losses cb upgraded **0 turrets** and lost to floods its base turrets couldn't out-DPS.
2. **Threat lanes computed vs the PRE-action board.** `submission/cb/oracle/opponent_model.py` (~L186) ranks
   enemy lanes "vs OUR board" (current), not vs each proposed defense → it defends the wrong lane, one wave late.
3. **Value function is miscalibrated.** In `oracle/params.json` (of the cfr2 lineage): `resource_weight=0.0`
   (idle SP/MP priced at zero — cb held 130 SP at 6 HP and died), `struct_weight=0.5` vs `hp_weight=100` /
   `breach_weight=49` (a turret upgrade barely moves value → it re-walls dead tiles instead). No
   **reachability** term (open corridor to our edge scores same as sealed — cb left a 2-SP-fixable leak open
   30 turns) and no **breach-feasibility** term on offense (attacked a 46-turret wall for 0 breaches, all game).
4. **Live crash:** an empty `player-error` file = process **killed** (timeout/OOM), not a caught exception — a
   Python watchdog cannot recover an outer kill. cb ran 4490ms in one game (26× the opponent). Latency is a
   real risk; keep any challenger well under budget.
5. **"CFR" is a misnomer:** cb is a depth-1 normal-form matrix over hand macros + a hand value fn + CFR+
   selector. Not a real solver. More CFR+ iterations/depth over the same macro set won't help.

## 3. The 67-hour plan (your sol's) — endorsed, with one open item

Execute your plan as written. Primary = procedural spatial candidate beam + candidate-aware exact threat
search off frozen cb (add the excluded turret-upgrade actions; evaluate threat lanes *per proposed defense*;
exact-sim worst-case current + projected waves across all lanes; keep 12–20 diverse survivors + legacy/hold/
reactive/max-attack; deterministic selector + deadline fallback; ≤1.5s p99). Draw/turtle mode as a separate
ablation. ML as shadow/data only.

**OPEN ITEM (resolve first, T+0):** your plan assumes the turn-100 tiebreak is **cumulative computation
time**. My analysis of our turtle-stalemate loss (`strat_zoo/loss_replays/6-2-2026-17-*.replay`) found it
decided on **stationary structure-points (168 vs 198)**, NOT compute time. This changes the draw-mode design.
Verify empirically with an engine fixture before building it — I did not resolve this.

## 4. What's already built (inventory — reuse, don't rebuild)

- **Frozen submission:** `submission/cb/` (+ `archive/` copy). Container-safe, opsec-scrubbed (debug tags `[a]`,
  algo.json name "cb"), Rust `.so` glibc-2.14. The rollback floor.
- **Exact-search primitives to fork from:** `strat_zoo/cfr2_edge/` (cb's dev source) — `oracle/enumerator.py`
  (`defense_atoms`, `fortress_plan`, `_reactive`), `oracle/adapter.py` (correctly models the damage-only
  upgrade — the fix is to stop `_v3_policy_defense_ops` from excluding it), `oracle/opponent_model.py`
  (`predict_defense` — fix to per-candidate lanes), the Rust sim in `simlib/`.
- **Captured-state oracle** (already useful for gating defenses on real losses):
  `tools/captured_breach_oracle.py` — rehydrates a real-loss board + injects a wave + counts breaches per
  candidate suffix. `strat_zoo/loss_replays/` = the staged real-loss anchors.
- **Gate harness (run ON THE CLUSTER only — local games leak 100%-CPU orphans):** `tools/run_gate.py`
  (`--full`, `--only a,b`, `--zoo`), `tools/experiments/gate/{validate_antiflood.sh,cluster_gate.sh,h2h.sh}`.
- **ML pipeline (for the post-Friday shadow track):** `tools/ml/` — `schema.py` (28×28 multi-plane state +
  hierarchical legality-masked actions), `extract_replays.py` (`--input`, `--compact`), `selfplay_gen.py`
  (PSRO league; subcommands plan/dry-run/run), `leanstore.py` (`featurize_compact_record` — the compact→feature
  bridge; 53× smaller storage), `train/` (model+train; loader now featurizes compact via leanstore; `--max-rows`),
  `rustnet/` (**proven Rust forward pass, torch-parity 2e-5, 105ms/turn on 1 CPU**). `tools/mlctrl/` = an
  earlier mid/late data-gen experiment (superseded).
- **Real data:** `data/replays_all/` = 77 real games (majority high-elo). On the cluster: 8,000 self-play games
  → `results/ml_selfplay/run_*/records.jsonl` (628,600 `mlterm.compact.v1` records) → combined at
  `results/ml_selfplay/combined_corpus.jsonl` (3.1GB).
- **Docs/history:** `STRATEGY_LOG.md` #24–#29 (loss taxonomies, the pivot decision), `strat_zoo/results/`
  (`sol_pivot.md` = the ML architecture plan; `sol_architecture.md`, `sol_strategy.md`; the loss/misplay
  reports). Memory: `~/.claude/projects/.../memory/` (terminal-ml-pivot, codex-model-roles,
  compute-efficiency-directive, terminal-competition-container, terminal-eval-on-cluster-only).

## 5. Running on the cluster (LEFT ON)

- `9501738 mltrain_gpu` — **did NOT produce a usable checkpoint.** It reported `torch 2.13.0+cpu cuda False
  NO-GPU`: a CPU torch wheel (installed by an earlier CPU job via `--index-url .../whl/cpu` to `--user`)
  shadowed the CUDA install, so `--device cuda` had no GPU. FIX before retrying the shadow track: clear the
  user site (`pip uninstall -y torch` or a fresh venv/conda env) then `pip install torch` (default CUDA wheel)
  on the GPU node, confirm `torch.cuda.is_available()` before launching. Corpus + pipeline are fine; only the
  env is wrong. Do NOT block Friday on this — it's the post-deadline shadow track.
- Self-play corpus is complete and reusable: `results/ml_selfplay/combined_corpus.jsonl` (628,600
  `mlterm.compact.v1` records; the train loader featurizes these via `leanstore.featurize_compact_record`).
- (`9495950 redclaw-serve` in the queue is NOT this project.)

## 6. Cluster access & how-to

- SSH: `your-user@your-cluster`. Stage (pre-synced tree): `/u/your-user/scratch/terminal-tune`.
- Partitions: **secondary** (`-A campusclusterusers`, huge idle CPU + GPUs V100/A40/A100/H100/A30/RTXA6000, 4h),
  **scavenger** (no `-A`, preemptible, 24h), **IllinoisComputes / -GPU** (`-A jimeng-ic`, 3-day),
  **eng-research-gpu** (`-A jimeng-cs-eng` + `--gres=gpu:A10:1`).
- Torch: not in base python. `module load anaconda3/2024.10` then `pip install --user torch` (default wheel =
  CUDA build; CPU wheel via `--index-url https://download.pytorch.org/whl/cpu`). CUDA modules `cuda/12.4-12.8`.
- Self-play (fast): shard across N nodes — `tools/ml/selfplay_gen.py plan --sampling psro --psro-pairs N --seed
  S --plan P.json` then `run --plan P.json --out DIR --workers 60 --compact`. 8 shards × 500 pairs = ~8000
  games in ~10 min. Aggregate `cat run_*/records.jsonl`.
- **Guidance from the owner:** use GPU + many nodes at scale for training; runtime is TIME-capped by the
  watchdog, don't micro-measure 1-CPU latency on unknown hardware. Fewer, larger jobs.

## 7. Workflow roles

Pattern: planner/verifier separate from executor; executor does not self-grade; **eval on the cluster, never
on the Mac.**

## 8. Honest assessment

- **Delivered & solid:** the verified bug diagnosis; a proven 1-CPU Rust inference path; a fast self-play +
  data pipeline; `cb` as a packaged, container-safe rollback. These are real and reusable.
- **The miss:** I over-invested in a 10–14 day ML pivot without pinning the Friday deadline, so the primary
  deliverable for *this event* (a fixed exact-search challenger) was not built. Your 67-hour plan corrects
  that. The neural checkpoint is not usable for Friday.
- **Highest-leverage next actions:** (1) verify the tiebreak mechanism; (2) fork `strat_zoo/cfr2_edge`, remove
  the `_v3_policy_defense_ops` upgrade exclusion + add per-candidate threat lanes + exact worst-wave scoring,
  gate on live/high-tier via the cluster harness; (3) keep `cb` as rollback. Use `tools/captured_breach_oracle.py`
  + `strat_zoo/loss_replays/` to check any defense against the real losses off-zoo.
