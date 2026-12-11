# Terminal Submission — Infra, Latency & Optimization Plan

Synthesized from 6 researcher findings, cross-checked against the actual submission config (`configs/competition.json`), the official C1 Rust starter (`reference/clones/terminal-c1/rust-algo/`), and the top-5 finisher's shipped code (`reference/clones/CitadelTerminal/`). Every claim below is grounded in a verified file; contradictions are resolved in favor of the *shipped* code over docstrings/lore.

---

## 0. THE #1 DECISION — Can we ship a compiled Rust/PyO3 core?

**YES. Verified via two independent, proven mechanisms. Ship path is not in doubt.**

The C1/Citadel engine is language-agnostic (JSON-lines over stdin/stdout; `run.sh` is the entrypoint). There are exactly **two robust ways** to run compiled code on the live server, and **one demonstrated-broken way** to avoid:

- **Path A — Pure-Rust algo, server-compiled (max robustness, the #1's choice).** Ship *source + `Cargo.toml`* with `algo.json = {"language":"rust","rust-specific":{...}}`. Verified: `reference/clones/terminal-c1/rust-algo/algo.json` + README ("they will compile your code, and move the binary into `algo-target` … name `algo`") + `algo-target/run.sh` (`chmod u+x algo; ./algo`). The server runs `cargo build [--release] --package X`. **No glibc / Python-ABI / Python-version problem at all** — the binary is built on the target OS. This is what leaderboard #1 (ELO 2031) used.
- **Path B — Python algo + in-process PyO3 `abi3` `.so` (proven top-5 path, matches our current Python stack).** Bundle a prebuilt Linux-x64 `.so` in the algo folder and `import` it in-process (dlopen as a C-extension). Verified: `athena/sim_rs/Cargo.toml` (`crate-type=["cdylib","rlib"]`, `pyo3 = {version="0.22", features=["extension-module","abi3-py39"]}`) + `pyproject.toml` (maturin, `requires-python=">=3.9"`) + `smart_oracle_F2/oracle_core/sim_eval.py` (3-tier loader). `abi3-py39` = **one `.so` for any CPython ≥3.9**, no per-minor rebuild.
- **Path C — static-binary subprocess IPC bridge — DO NOT SHIP ON LIVE.** *This resolves the only real contradiction across the findings.* The submission-env finding lists it as a viable third path; `oracle_pure/sim_bridge.py`'s docstring even claims "WORKS ON THE LIVE SERVER." But the **later, shipped** variant explicitly disables it: `smart_oracle_F2/oracle_core/sim_eval.py:159-160` — the static bridge "is currently disabled because it triggers the live sandbox's docker interception." **Verdict: subprocess spawning is intercepted/blocked in the live sandbox.** The bridge is a local/cluster tool only; it must never be the live core. (Corollary: `tle-time-mgmt`'s reliance on the bridge's "kill the child on hang / SIGALRM-interruptible readline" safety property is **unavailable on live** — see §2 for why bounded-per-sim becomes non-negotiable instead.)

### Recommended core strategy (two tracks, proven-first)

1. **PRIMARY (ship first): Python planner/search + in-process `abi3-py39` PyO3 `.so`** for the two hot subsystems (pathfinder + attack/frame loop), with a **3-tier graceful fallback**: `import sim_rs` (dev) → bundled Linux-x64 `.so` (live) → pure-Python `pysim` (never-forfeit). This is exactly the top-5 shipped design and it fits our current stack (validated Python pathfinder + `simulator.py` already exist). Lower risk than a full Rust rewrite; keeps the planner/enumerator/opp-model iterable in Python.
2. **INSURANCE (build in parallel, ship as backstop): pure-Rust server-compiled algo (Path A).** Sidesteps every `.so` fragility (glibc, Python-version, abi3 dlopen surprise) because the server builds it. Cost: port the planner to Rust. Treat as a robustness backstop and a ceiling-raiser, **not** the day-1 ship.
3. **Ceiling-raiser (only if chasing #1, and only after profiling proves it): Rust-native monolith** (enumerate + apply + score + sim in one process, thin PyO3 entry for offline validation only). `parallelism-culling` argues this removes the per-candidate marshal (see §4). **But note: the top-5 team did NOT do this** — there is no `main.rs` search in the reference, only the disabled `sim_stdio.rs`. So the monolith is *unproven* under time pressure; do not commit to it before the profiling in §5 shows marshal/glue is actually the dominant cost on **our** engine.

### Numbers caveat (do not over-fit the plan to them)
The oft-quoted **14,300 sims/s (Rust) vs 350 (Python), ~40×** figures are the reference's *self-reported* numbers and are **internally inconsistent** in its own repo (`sim_rs/SIM_PARITY.md` lists Python at 60-86 sims/s and marks the crate "scaffold only"; other docs say 336-350). `parallelism-culling`'s headline claim — "the sim is only ~2% of the 15s budget, Python glue/marshal is ~85%" — is *derived from the 14,300 figure* and is therefore only directionally trustworthy. **Action: re-establish the real Python sims/s and the sim-vs-glue split on OUR engine (§5, step 2) before betting the budget-allocation strategy on it.**

---

## 1. Runtime environment — verified facts + [UNVERIFIED] day-0 items

**Verified (from `configs/competition.json` + reference decompiled-engine notes):**
- Server OS/arch: **Ubuntu ~22.04, x86_64** (a macOS-built `.so`/binary will NOT run — must cross-compile `x86_64-unknown-linux-gnu` or build on Linux/cluster/manylinux).
- Time budget: `waitTimeBotSoft=15000`, `waitTimeBotMax=35000`, `waitTimeStartGame=3000`, `waitTimeEndGame=3000`, `storeBotTimes=true` — **all confirmed present in our config.**
- Upload cap: **< 50 MB**, `strip -s` binaries.
- Filesystem: read access to the algo's own folder is confirmed (loads bundled `.so`/`data/*.json`).
- **Panic / uncaught exception in `on_turn` = crash = forfeit.** Outermost `try/except` (Python) / `Result`-everywhere, no `.unwrap()` in `on_turn` (Rust) is mandatory.

**[UNVERIFIED] — resolve via a day-0 probe upload (all six findings converge on this):**
- **Exact server Python version.** "3.6-ish" (`LOCAL_TESTING.md` lore, likely stale from classic C1) **conflicts** with `abi3-py39` (≥3.9) + a devlog "rebuilt for py3.13". Resolution: abi3-py39 *shipped and loaded* at Citadel → server was **≥3.9**. Bet on ≥3.9 but **avoid 3.10+ syntax** (walrus, structural pattern-matching, PEP-604 `X|Y` hints, f-string `=`) as insurance; verify with `debug_write(sys.version)` on turn 0.
- **CPU core count** (assume **1 core / no guaranteed parallelism** — design single-threaded; §4).
- **numpy availability** (LIKELY: the reference's *shipped* pure-Python fallback imports numpy → assume stdlib + numpy present, vendor everything else; no pip step at upload). numba/llvmlite: assume **absent** (needs pip install; JIT warmup eats the turn-0 budget) — do not use.
- **RAM cap** (none documented; keep resident memory modest, bound all accumulators).
- **Network:** none — only stdin/stdout. Assume no network access.
- **Soft-cap penalty semantics + tiebreak metric** for the 2026 config (re-confirm from the live replay's line-1 config).

**Day-0 probe algo** (build now, upload minute-one): logs `sys.version`, `os.cpu_count()`, `platform.*`, numpy import result, a timed `.so` import, and diffs the live replay-header config against `configs/competition.json`.

---

## 2. Time management / TLE prevention (never-forfeit)

**Load-bearing correction adopted by 4 of 6 findings:** the soft cap is **graded, not an instant forfeit.**
- **Soft 15s** → `time_damage` = **1 HP/s** until you submit (you keep playing, you bleed HP). **Not a forfeit.**
- **Hard 35s** → turn skipped → `timeout_death` → effective forfeit.
- **HP tie at turn 100 → LOWER total computation time wins.** (HP is weighted 100× in the value function, and every HP lost gives the opponent +1 SP — so the 15-35s bleed zone is HP-expensive; treat 15s as a near-hard line, but know a watchdog *miss* costs a few HP, not the game.)

**Consequence:** the true forfeit line is 35s; a 13s watchdog leaves a **22s** margin → forfeit is essentially impossible if the watchdog holds. Budget against 15s, never approach 35s, and **finish early when EV converges** (banks compute-time for the turn-100 tiebreak).

**Constants (reuse verbatim from the reference):**
- `TURN_WATCHDOG_S = 13` (SIGALRM), `SEARCH_BUDGET_S = 11.0`.

**Three independent defenses (all required; each alone prevents most timeouts):**
1. **Anytime, deadline-checked search** — check `monotonic() > deadline` **before every sim call**, return best-so-far. No "fixed work then score" path anywhere.
2. **SIGALRM watchdog at 13s** — hard interrupt into the main thread (POSIX/live-Linux only; the Windows/local `threading.Timer` can only set a flag — dev-only).
3. **Weak safe fallback** (4 corner turrets + scout rush, **zero sims/pathfinding**) on watchdog-fire OR any exception — intentionally weak so it never masks a broken search.

**Two hardenings over the reference (higher value for us because our sim is still slow):**
- **Seed best-so-far with a precomputed safe DEFAULT plan *before* the first sim** (full skeleton defense + hold-MP), so a deadline hit after 0 sims still returns a real plan, not "empty".
- **Order the candidate list so the strong-cheap default is index 0**, and order the rest by a cheap static prior → even a 1-candidate budget yields a good move (closes the reference's graceful-degradation gap).

**CRITICAL nuance — SIGALRM cannot preempt a running native call.** A Python signal handler does not run until control returns to the interpreter; a long in-process PyO3 call blocks signal delivery, and (since subprocess is blocked on live, §0) you **cannot** kill a hung child. The real guarantee is the **conjunction** of (a) deadline-check-*between*-sims + (b) **bounded per-sim cost** so every native call returns in ms:
- **Frame cap per rollout** (mirror the engine's action-phase frame cap — no unbounded stalemate).
- **Pathfinder: visited-set + step cap (≤ ~2×784) + node-expansion cap** so a walled-in `get_step` can never cycle → infinite loop → hang. (This is the #1 latent forfeit source in a pure-Python recompute pathfinder.)

**Guaranteed single submit:**
- Disarm the alarm in `finally` **before** `submit_turn()`.
- **Exactly one `submit_turn()` per `on_turn`**, reached on every branch (success / watchdog / exception / fallback-of-fallback); idempotency flag prevents double-submit.
- Fallback builds a **fresh `GameState` from `turn_state`** → the timed-out turn's partial queue is discarded (no partial/double submit).

**Cold start:** eager-load the `.so` + opp-model prior in `on_game_start` (3s budget) so import/allocator warmup is paid there, not on turn 0. Keep INIT light — **no full-arena path prewarm** (corrupts state, §3).

**Spend-less-when-winning (`adaptive_budget`, the highest-value net-new addition — cuts TLE risk AND wins tiebreaks simultaneously):**
- `turn < 5` or `hp_diff ≥ 10`: **3s**; `hp_diff ≥ 4`: **6s**; else **11s** (only when genuinely close).
- Convergence early-exit: if phase-1's top plan dominates 2nd by a wide stable EU margin, stop (skip phase-2/depth-2).
- Track cumulative compute via `p1Stats[3]`; if ahead on HP but behind on cumulative compute, bias toward the shortest winning search.

**Profiling gate:** build a `profile_turns` over replays (`p1Stats[3]` = per-turn time; `endStats.total_computation_time`). **Gate: p99 ≤ ~9-10s, max < 13s, never near 35s.** Profile on a **Linux-x64 cluster sample** (server-representative timing, not just the arm64 Mac), include **adversarial** turns (late-game big boards, wall-dense pathfinder stress, max-MP waves) since random games under-sample the tail. Apply a local→server derating factor. **Regression gate: reject any change that raises p99 regardless of win-rate** (a forfeit is catastrophic).

---

## 3. Sim & pathfinder performance (inside the compiled core)

Ranked by leverage. Our current `sim/pathfinder.py` is pure-Python **recompute-on-change** (fresh multi-source BFS per `compute_field`), validated 5/5 vs engine; `sim/simulator.py` (frame loop) now exists and needs parity-gating.

1. **Compiled core (the gate).** Port only the hot subsystems; leave enumerator, value fn, opp-model, search driver, I/O in Python. Clean-room reimplement to `docs/citadel_reference_spec.md` (the reference repo has **no license** — do not paste its code).
2. **Board-generation step cache keyed by `(x,y,last_move)` — the single biggest pathfinder win.** Within one action phase the board is static except on a structure death; nearly every `get_step` is a repeat query. Cache `step[784][3]` + parallel `gen[784][3]` (`u32`); entry valid iff `gen == current_gen`; any `put`/`remove` bumps `current_gen` → **O(1) invalidation** regardless of cache size. **Do the Python-array equivalent (dict/array + int generation counter) even before Rust** — highest-value single change to our current pathfinder.
3. **Prewarm via mobile-path walk — NOT a full-arena scan.** The naive "call `get_step` on every tile" prewarm **corrupted pathfinder state on 6/10,000 fuzz mazes** (a WALL tile gets treated as a BFS tiebreak candidate, overwrites `status→OPEN`, off-arena queries clamp to (0,0), and a scout steps off-board, e.g. `(13,0)→(13,-1)`). **Fix:** for each live mobile, walk `get_step` from `(xy, last_move)` until stuck (cap ~192 steps) — primes exactly the queried tiles, never touches wall/OOB. This is also a **correctness** requirement, not just speed.
4. **Prewarm-once-then-clone across shared prefixes.** Candidates sharing a defensive board share the 4 pathfinders + warmed cache. Warm once per distinct defensive signature, then each rollout inherits a cheap clone (~4ns/`get_step` vs ~900ns cold). Group candidates by defensive signature; dedup identical `(defense, offense)` pairs before simming.
5. **Flat memory layout + reused scratch buffers.** Structures in insertion-ordered `IndexMap<(x,y),Structure>` (O(1) lookup + deterministic targeting order), mobiles a flat `Vec`, pathfinders `[Option<Box<PathFinder>>;4]`, a `Scratch` struct of Vecs **cleared-not-freed** between frames (zero per-frame alloc). Keep the warmed pathfinder OUT of the per-rollout clone. Pin **all combat arithmetic to `f32`**, route resource math through one `round01` helper (this is where parity bugs hide).
6. **Combat scratch pre-extraction (`system_attack`).** At entry, pre-extract per-turret `TurretInfo` (dmg, `range_sq_eps`, bbox pre-filter, **precomputed sublist of in-range enemy tiles** ~5 vs ~54). Range tests use **squared f32** `dx²+dy² ≤ r²+1e-9` (provably == engine sqrt, no sqrt in loop). Rebuild only when `structures_dirty` flips. Preserve insertion order for the 6-level targeting tiebreak.
7. **Incremental `put`/`remove` — correctness-first, low speed priority.** The step cache makes the underlying field almost moot within a static phase. Port the engine's `remove` global-INVALID sweep **only** where a wall dies mid-phase and a survivor reroutes (a `max_hp_err=0` correctness requirement). Don't over-invest — keep recompute-on-change + step cache for speed.

**Parity gate before trusting the core for search:** **19 STRICT columns = 0 error** vs `engine.jar` replays, using our validated `sim/pathfinder.py` as the pathfinder oracle and a Rust↔pysim byte-for-byte cross-validator on fuzzed states. The only permitted divergence is the 4 CASCADE columns from JVM HashSet ordering — don't chase byte-parity there.

---

## 4. Budget allocation, culling & parallelism

**Reframing (`parallelism-culling`, directionally verified pending §5 re-profiling):** once the sim is compiled, per-turn cost is dominated by **Python orchestration glue** (state copy, apply, PyO3 dict marshal, `evaluate()`) — ~4ms/candidate — **not** sim count. The reference hand-rolled `_fast_copy_state` ("22× faster than deepcopy") precisely because the copy/marshal, not the sim, was the cost. **Levers:** (a) cut per-candidate glue (fast copy, cache target-edges per spawn tile, incremental value deltas vs full re-scan); (b) reinvest freed budget into **more opponent samples** (variance reduction) rather than raw candidate count.

**Culling (2-phase + static prune):**
- **Phase 0 (no sim): provable dominance only** (never sim-value guesses). Drop defense D₂ if some D₁ is a superset at ≤ SP cost; keep only the Pareto frontier of `(MP, wave)` for offense. **Force-keep anchors:** hold-all-MP (bank), empty-defense, and the single best offense + best defense atom past every cull (so bank-vs-commit falls out of search with no hand-tuned threshold, and a high-variance-important plan isn't lost to one unlucky sample).
- **Phase 1 (~2500→30, 1 sim each):** screen against the **most-threatening / worst-case** opp sample, not a random one. **Order candidates by a cheap static prior** so an early deadline leaves a strong best-so-far (closes the reference's enumeration-order gap).
- **Phase 2 (30→3, k≈6 diverse+adversarial samples):** include prior-weighted **plus** adversarial injections (no-offense, corner/center max-MP scout rush, demolisher push). **Rank by `mean − λ·std`** (risk-averse — a single bad breach is expensive).
- **Phase 3 (depth-2, top-3, 2 sims each):** use the **exact** MP-income formula, not the reference's known `1+turn//5` approximation.

**Parallelism verdict: SHIP SINGLE-CORE.**
- The top-5 finisher shipped **single-threaded** despite having a `rayon` 10-thread path ready (their bridge is `Lock`-serialized; the 75K-sims/s / 10-thread number was a local/cluster benchmark, never the submission mode).
- Env gives **≤ half a shared host** [UNVERIFIED core count]; assume 1 vCPU. Single-core compiled throughput already massively exceeds what the 2-phase search consumes.
- Python threads are GIL-bound (glue is the bottleneck, not the GIL-releasing sim); `multiprocessing` adds fork/serialize overhead + forfeit surface.
- **Clean parallel win IF ever justified:** `rayon par_iter` over the phase-1 candidate list **inside a single PyO3 call** (`simulate_batch(states)->scores`) — no GIL, no per-turn process setup. Behind a flag, **default OFF**, enable only after a day-0 `on_game_start` micro-benchmark shows ≥2 dedicated cores.

**Precompute offline on the cluster, ship in the zip:**
- **Opening book** for the first ~3-5 near-deterministic turns (economy too tight to branch): full offline search over realistic openings, lookup keyed by `(turn, our SP/MP, coarse opp board-hash)`. Guarantees a verified strong opening AND banks 10s+ compute/turn for the tiebreak.
- **Cached defense templates + tile-legality masks** per board-hash (online enumeration becomes "instantiate template + budget-greedy fill").
- **Opponent-model prior** (bucketed JSON from our own scraped ranked replays).
- **Static pathfinder empty-board distance fields** for all 4 target edges (seed at construction).
- **Caveat: re-derive all of these if the day-0 config differs.**

---

## 5. Build sequencing (correct-first, then compile the hot loops)

1. **Gate the existing pure-Python sim to parity** (`sim/simulator.py` + validated `sim/pathfinder.py`): zero-error frame parity vs `engine.jar` replays on the 19 STRICT columns. This is the correctness oracle AND the permanent never-forfeit fallback. **Ship a safe baseline algo immediately** that uses it with an anytime loop + hard candidate cap — even at hundreds of sims/s it plays legally and never times out.
2. **Profile on the cluster (Linux-x64, server-representative).** Confirm the pathfinder≈66% split AND **re-establish the real sim-vs-glue ratio on our engine** (resolves the "sim is 2%" inference and the 14,300 numbers caveat). Offload profiling match-batches to `engine/slurm.py` (one big scavenger job — sims are CPU-bound + embarrassingly parallel).
3. **Stand up the Rust crate as a scaffold** — PyO3 `abi3` boundary + `cargo test` parity harness + Rust↔pysim cross-validator — **before** porting logic. Wire the 3-tier loader (`import → bundled .so → pysim`).
4. **Port hot subsystems in priority order** (pysim as the diff oracle at each step): `pathfinder.compute_field`+`get_step` (with the step cache #2 + mobile-path prewarm #3) → `system_attack` targeting (#6) → `system_move` → the rest of the frame loop (`collision → shield_decay → shield_give → breach → self_destruct → attack → clear_destroyed → remove_own_unit`).
5. **Package & verify on live:** build the `abi3` `.so` on the cluster (Linux x86_64 / Ubuntu-22.04-compatible glibc, staged via `engine/slurm.py`); bundle it; keep pysim; add the **signature-tile** turn-0 behavior. Simultaneously prepare **Delivery B** (pure-Rust server-compiled algo) as insurance.
6. **Enforce §2 time management in-agent** and run the §6 gates before every submit.

---

## 6. Robustness & packaging (never crash / never silently degrade)

**The single highest-impact latent bug (verified real):** `smart_oracle_F2/sim_eval.py:33-52` — on the live server the algo is **extracted to the filesystem root** (`__file__ = "/offense/sim_eval.py"`, only 2 path parents exist). `Path(__file__).parents[2]` raised `IndexError` and **silently degraded EVERY ranked match to the weak heuristic fallback for the algo's entire history** until caught. **Mitigations:** guard all `parents[N]` with `try/except IndexError`; keep imports flat; and **test from a shallow/`/tmp` extract, not the repo tree.**

**Compiled-artifact packaging:**
- Build for **Ubuntu 22.04 x86_64** (cross-compile `x86_64-unknown-linux-gnu` or build on cluster/manylinux/Docker — a macOS `.so` won't run).
- `abi3-py39` → one `.so` for any Python ≥3.9.
- **In-process dlopen only — NO subprocess** (sandbox intercepts it, §0).
- **`panic="unwind"` + `std::panic::catch_unwind` at the PyO3 boundary** so a sim bug degrades to the pysim fallback instead of aborting the Python host (=forfeit). (The reference shipped `panic="abort"` but had to *prove* panic-freedom via two 1M-config fuzz runs — catch_unwind is the safer default for us.)
- `strip -s`, `< 50 MB`.
- **`.gitignore` / `.zipignore` gotcha (verified):** the reference `.gitignore` ignores `*.so`, so the archived repo has only the `__init__.py` shim, not the real `.so`. For us: `git add -f` the `.so`; ensure `.zipignore` does **NOT** exclude `*.so`; verify it lands in the zip (`unzip -l`).

**Structural never-forfeit (mirror the reference; our baseline already partly does):**
- Global `try/except` around all of `on_turn`; `on_action_frame` fully wrapped (`json.loads` failure → silent return; **no logging in the hot path**).
- Every sub-component independently guarded (classifier, funnel-detect, opp-model observe) so one failing module degrades a feature, not the turn.
- Bound all cross-turn accumulators (recent_breaches cap ~32, path cache, opp-model history) — no unbounded growth (RAM cap unknown).

**Determinism:** fixed RNG seed (reference `rng_seed=42`; ours `TERMINAL_SEED` default 1337); no `dict`/`set` iteration-order dependence in tie-breaks; same seed + same state ⇒ identical decision (regression fixture). Only engine non-determinism is JVM HashSet ordering (4 CASCADE columns).

**Logging within budget:** ≤ ~1 `debug_write` line per turn, **none in `on_action_frame`**, logger wrapped best-effort (stderr I/O isn't free under the tight budget).

**Verification gates (all must pass before ship):**
1. **Sandbox-load gate:** unzip to `/tmp`, run `test_algo_<os>` from there → clean load, `AlgoStrategy` starts, **no `parents[N]` IndexError**.
2. **Compiled-core-live signature tile (adopt verbatim):** encode the load outcome into a turn-0 Scout position — `(12,1)`=`.so` loaded, `(11,2)`=ImportError/ABI, `(10,3)`=file missing, `(9,4)`=platform mismatch. The *only* way to confirm from a downloaded replay that the core actually loaded on the real server (each tile is outside every fallback code path).
3. **Self-play + cross-play, both sides (P1 & P2), ≥6 games each, from a neutral cwd** → assert `endStats`: `crashed==0`, `timeout_death==0`, `time_damage_taken==0`, and **p99 turn < ~11s**.
4. **Regression gate:** ≥50 matches both sides vs prior + starter + archetypes; wins retained; **p99 not raised**.
5. **Determinism fixture:** same seed + same states ⇒ byte-identical decisions.

**Ship discipline:** submit a safe baseline the minute the event opens; one bounded-downside change at a time; heavy offline arena/sweeps → cluster (`engine/slurm.py`), local Mac for iteration + packaging + the sandbox/self-play gates only.

---

## 7. Day-0 checklist (event open)
1. Upload the **probe algo** (§1): `sys.version`, `os.cpu_count()`, `platform.*`, numpy import, timed `.so` import → resolves Python version / core count / library availability on the *real* server.
2. Diff the live replay-header config vs `configs/competition.json`; re-validate the sim; re-derive the opening book + MP-timing curves if economics changed.
3. Confirm `algo.json` schema, submission format/deadline, tiebreak rule, replay visibility, **AI-assistance policy**.
4. Confirm soft/hard timing (15s/35s) and the soft-cap penalty semantics from a replay.
5. **Ship the safe pure-Python baseline immediately**, then iterate the compiled core upward.


---

## Prioritized actions
- **[high/medium]** Ship a safe pure-Python baseline algo NOW: anytime deadline-checked search (11s budget) + 13s SIGALRM watchdog + weak fresh-GameState fallback + hard candidate cap + pathfinder step/node caps. Never times out even at hundreds of sims/s.
- **[high/small]** Build the day-0 probe algo (logs sys.version, os.cpu_count(), platform.*, numpy import, timed .so import; diffs live config vs competition.json) to resolve all [UNVERIFIED] runtime facts on the real server minute-one.
- **[high/medium]** Add the board-generation step cache to sim/pathfinder.py NOW (dict/array keyed (x,y,last_move) + int generation counter, O(1) invalidation on put/remove) — highest-value single speedup even before Rust.
- **[high/medium]** Gate the existing pure-Python sim (sim/simulator.py + pathfinder.py) to zero-error parity vs engine.jar replays on the 19 STRICT columns; establish it as the permanent never-forfeit fallback oracle.
- **[high/small]** Guard every Path(__file__).parents[N] with try/except IndexError and add the sandbox-load gate (unzip to /tmp, run test_algo from there). Prevents the verified silent-degradation-to-fallback bug that wrecked the reference's entire ranked history.
- **[high/medium]** Profile on the Illinois cluster (Linux x64, server-representative) to establish OUR real Python sims/s, the pathfinder% split, and the sim-vs-glue ratio — resolves the inconsistent 14,300 figure and the 'sim is 2% of budget' claim before betting the budget strategy on it. (depends: Gate the existing pure-Python sim to parity)
- **[high/small]** Implement adaptive_budget (3s when winning/early, 6s modest lead, 11s only when close) + convergence early-exit + cumulative-compute tracking (p1Stats[3]). Cuts TLE risk AND wins the turn-100 compute-time tiebreak simultaneously. (depends: Ship a safe pure-Python baseline algo)
- **[high/medium]** Stand up the Rust PyO3 crate (abi3-py39, crate-type=[cdylib,rlib], panic=unwind + catch_unwind at the boundary) as a scaffold: cargo test parity harness + Rust-vs-pysim byte cross-validator + 3-tier loader (import -> bundled .so -> pysim), BEFORE porting any logic. (depends: Profile on the Illinois cluster)
- **[high/large]** Port the pathfinder to Rust first (compute_field + get_step, ~66% of runtime) with the step cache and the mobile-path-walk prewarm (NOT full-arena scan — avoids the (13,0)->(13,-1) off-board corruption bug on 6/10000 mazes). (depends: Stand up the Rust PyO3 crate)
- **[high/large]** Port system_attack + frame loop to Rust with pre-extracted TurretInfo scratch, squared-f32 range tests, IndexMap structures, cleared-not-freed Scratch Vecs, f32-pinned arithmetic + round01 helper. (depends: Port the pathfinder to Rust first)
- **[high/medium]** Build the Linux-x64 abi3 .so on the cluster, bundle it (git add -f, verify .zipignore does NOT exclude *.so, confirm via unzip -l), and add the signature-tile turn-0 verification (12,1 / 11,2 / 10,3 / 9,4). (depends: Port system_attack + frame loop to Rust)
- **[medium/medium]** Implement the 2-phase cull with static provable-dominance pruning, force-kept bank/empty/best-atom anchors, worst-case phase-1 sample, mean-minus-lambda-std phase-2 ranking, and static-prior candidate ordering for graceful degradation. (depends: Ship a safe pure-Python baseline algo)
- **[medium/medium]** Precompute offline on the cluster and ship in the zip: opening book (turns 3-5), defense templates + legality masks, opponent-model prior JSON, static empty-board pathfinder distance fields. (depends: Profile on the Illinois cluster)
- **[medium/small]** Build the profile_turns replay analyzer (p1Stats[3] histogram, p99/max gate: p99<=~9-10s, max<13s) and wire it as a regression gate that rejects any change raising p99 regardless of win-rate. (depends: Ship a safe pure-Python baseline algo)
- **[medium/large]** Prepare Delivery B: a pure-Rust server-compiled algo (algo.json language:rust) as robustness insurance against an abi3/glibc dlopen surprise — sidesteps all .so ABI fragility since the server builds it. (depends: Port system_attack + frame loop to Rust)
- **[low/small]** Keep a rayon simulate_batch(states)->scores PyO3 entry behind a flag, default OFF, enabled only if the day-0 on_game_start micro-benchmark shows >=2 dedicated cores. Do not ship parallel by default. (depends: Port system_attack + frame loop to Rust)

## Key decisions
- **Can we ship a compiled Rust/PyO3 core?** → YES. Ship Python planner + in-process abi3-py39 PyO3 .so (proven top-5 path) as PRIMARY, with a pure-Rust server-compiled algo (Path A, the #1's choice) as parallel INSURANCE.
  - _Why:_ Two mechanisms verified in-repo: rust-algo algo.json+README+run.sh prove the server compiles Rust source to algo-target/algo; athena/sim_rs Cargo.toml (abi3-py39, cdylib+rlib) + smart_oracle_F2 3-tier loader prove a bundled in-process .so shipped and loaded. The Python+.so path fits our current Python stack and is lower-risk than a full Rust planner rewrite; the pure-Rust path sidesteps all glibc/ABI/version fragility as a backstop.
- **Static-binary subprocess IPC bridge (submission-env's Path C)?** → DO NOT ship on live. Local/cluster tool only.
  - _Why:_ Resolves the one real cross-finding contradiction: the LATER shipped variant smart_oracle_F2/sim_eval.py:159-160 explicitly disables the bridge because it 'triggers the live sandbox's docker interception', overriding oracle_pure/sim_bridge.py's optimistic 'WORKS ON THE LIVE SERVER' docstring. Subprocess spawning is blocked in the live sandbox. Corollary: the bridge's kill-hung-child / SIGALRM-interruptible-readline safety property is unavailable on live, so bounded-per-sim cost becomes mandatory.
- **How to run compiled code safely re: panics?** → Use panic=unwind + std::panic::catch_unwind at the PyO3 boundary (not the reference's panic=abort).
  - _Why:_ panic=abort in an in-process extension aborts the whole Python host = forfeit. The reference mitigated with two 1M-config fuzz proofs of panic-freedom; catch_unwind is the safer default for us, degrading a sim bug to the pysim fallback instead of killing the process.
- **Is the soft 15s cap an instant forfeit?** → No. Budget against 15s, watchdog at 13s, but the true forfeit line is the 35s hard cap.
  - _Why:_ Verified: waitTimeBotSoft=15000 triggers graded 1 HP/s time_damage (bleed, not forfeit); waitTimeBotMax=35000 triggers timeout_death (forfeit). HP-tie at turn 100 breaks on LOWER total compute time. So a fast core avoids HP bleed AND wins tiebreaks; a 13s watchdog leaves a 22s margin making forfeit near-impossible.
- **Parallelism / multi-core?** → Ship single-core. Keep a rayon batch path behind a default-off flag, enabled only after a day-0 core-count probe.
  - _Why:_ The top-5 finisher shipped single-threaded despite having a 10-thread rayon path ready (that 75K sims/s was a local benchmark). Env gives at most half a shared host (assume 1 vCPU); compiled single-core already exceeds the search's sim demand; Python threads are GIL-bound and multiprocessing adds forfeit surface.
- **What is the real per-turn binding constraint once compiled?** → Likely Python orchestration glue (state copy + PyO3 marshal + evaluate), NOT sim count — but RE-MEASURE on our engine before committing budget strategy.
  - _Why:_ parallelism-culling derives 'sim is ~2% of budget, glue ~85%' from the reference's 14,300 sims/s figure, which the reference's own SIM_PARITY.md contradicts (60-86 sims/s, 'scaffold only'). Treat as directional; if confirmed, minimize per-candidate glue (fast_copy_state) and consider the Rust-native monolith ceiling-raiser; if not, the compiled sim itself is still the lever.
- **Server Python version (3.6 vs 3.9+)?** → Assume >=3.9 (abi3-py39 shipped and loaded at Citadel), but avoid 3.10+ syntax and verify day-0 via debug_write(sys.version).
  - _Why:_ The '3.6-ish' warning is stale classic-C1 lore that conflicts with abi3-py39 (>=3.9) and a 'rebuilt for py3.13' devlog note. The shipped bet was >=3.9; belt-and-suspenders is avoiding walrus/pattern-matching/PEP-604 hints.

## Open questions (day-0 probe)
- Exact server Python version, CPU core count, RAM cap, and numpy availability on the 2026 Citadel instance — all [UNVERIFIED]; resolve via the day-0 probe upload (forum.c1games.com was unreachable this session for all researchers).
- The soft-cap penalty semantics and tiebreak metric (wall-clock wait vs CPU-seconds) for the exact 2026 config — confirm from a live replay's line-1 config; wall-clock is likely given storeBotTimes/p1Stats[time].
- The real sim-vs-glue cost ratio and true Python sims/s on OUR engine — the reference's 14,300/350/40x numbers are self-reported and internally inconsistent; must be re-profiled (cluster step 2) before the budget-allocation strategy is trusted.
- Whether the abi3 .so built on the Illinois cluster has a glibc baseline compatible with the server's Ubuntu 22.04 (manylinux vs cluster glibc) — verify via the signature-tile in an uploaded replay, and keep Delivery B (pure-Rust server-compiled) ready if dlopen fails.
- The exact required algo.json schema on the event platform (our starter uses {"language":"python"}; reference used a {"name":...} form) — confirm day-0.
- The event's AI-assistance policy (per AGENT_PLAN day-0 item 4) — could constrain how the core is developed/documented; read event rules end-to-end on open.
