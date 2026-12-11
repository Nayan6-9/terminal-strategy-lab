# amd64 / 1-CPU / 3.5 GB Submission-Readiness Audit — `algos/search_v8_l00_hard5`

**Target container (authoritative):** Docker, **1 CPU, 3.5 GB RAM, amd64 (x86-64)**.
Turn caps (`configs/competition.json` `timingAndReplay`): soft **15000 ms** (`waitTimeBotSoft`/`playWaitTimeBotSoft`, lines 176-177), hard **35000 ms** (`waitTimeBotMax`/`playWaitTimeBotMax`, lines 172-173). A turn past the hard cap = forfeit.
**Audit host:** Apple-Silicon **arm64** Mac. No native amd64 here — `docker --platform linux/amd64` is qemu emulation (unrepresentative for timing/glibc). Native-amd64 proof runs on the campus cluster (`scavenger`, `--cpus-per-task=1 --mem=3.5G`, `taskset -c 0`).

---

## 0. REMEDIATION APPLIED (this session — all P0/P1 fixed + verified)

| Action | Status | Verification |
|---|---|---|
| **P0-1 numpy import** | ✅ **FIXED** | Replaced `float(np.float32(v))` → `struct.unpack('f',struct.pack('f',float(v)))[0]` and dropped `import numpy` in **all 27 `simulator.py`** + `sim/state_adapter.py` (its only other numpy site, `:130`). Verified: struct-f32 == np.float32 over 14,019 values (0 mismatches incl. overflow→inf); forced-pure-Python scenarios all `max_hp_err=0.0`; 400-random-state rust-vs-pysim parity 0 mismatches; hard5 boots+plays a full local game. **Submission tree now has ZERO numpy imports** (hard5's simlib doesn't even ship `state_adapter`). Confirmed on amd64: hard5's shipped simlib loads `rust-bundled` in a **numpy-absent** container. |
| **P0-2 GLIBC_2.34 floor** | ✅ **FIXED** | **Confirmed the risk was real**: old `.so` (needs GLIBC_2.34) → on glibc 2.31 (python:3.11-slim-bullseye, amd64) it silently loaded `backend: python` (the TLE trap). **Rebuilt** `sim_rs.Linux-x86_64.abi3.so` via `maturin build --release --zig --target x86_64-unknown-linux-gnu --compatibility manylinux2014` (native zig cross-compile on the arm Mac, 9s, glibc-**2.17** floor). New `.so` loads `rust-bundled` on glibc **2.31 AND 2.36**; parity-exact (400 states, 0 diff). **Distributed byte-identical to all 25 `Linux-x86_64` `.so` copies**, chmod 0644. |
| **P1 0o700 perms** | ✅ **FIXED** | `chmod 0644` on all 25 Linux `.so` (was 0700). |
| **Native-amd64 1-core latency** | ✅ **PASS** | Cluster job **9475652** (scavenger `ccc0453`, `--cpus-per-task=1 --mem=3500M`, NEW glibc-2.17 `.so`; NB: no `taskset -c 0` — it fails under the Slurm cpu-cgroup). All 4 agents `backend=rust-bundled`, **0 turns over 15s soft / 35s hard**, peak RSS ≤40MB: hard5 p50 250 / **p99 602** / max 603 ms; cfr2 p99 253; sog2 p99 174; sog_moe2 p99 202 ms. Native 1-core is ~2.1× the multi-core-Mac p99 (hard5 286→602ms) — still ~25× under the soft cap. Log: `results/cluster_latency_9475652.out`. |

**Net — GO.** Both confirmed submission-killers (numpy boot-forfeit, glibc silent-fallback→TLE) are eliminated and **verified on native amd64**: the submission boots stdlib-only, loads `rust-bundled` from a glibc-2.17-floor `.so` on glibc 2.31/2.36/native, never exceeds the turn caps on one core, and stays ≤40MB. Every prior "needs-amd64" unknown is resolved. Remaining = optional P1/P2 hygiene below + pushing the `sim/` fixes to the TigerCodeHub PR. Rebuild reproducer: `sim/sim_rs` + the maturin/zig command above.

---

## 1. BOTTOM LINE

**Verdict: GO-WITH-FIXES.**
**Biggest risk (CONFIRMED PROBLEM, not safe): an unguarded top-level `import numpy` in the pure-Python sim fires on *every* boot, before any turn runs.** `simulator.py:15` `import numpy as np` is pulled in unconditionally by `compiled_core.py:26` `import simulator as _pysim`, which `algo_strategy.py` imports at startup. If the container's Python lacks numpy, the algo raises `ModuleNotFoundError` at import time and forfeits every turn — and this defeats the 3-tier "never-forfeit" design because even the working Tier-2 ELF `.so` path is never reached (repro: boot crashes rc=7 with the exact chain `algo_strategy.py:35 → oracle/search.py:27 → compiled_core.py:26 → simulator.py:15`). numpy is used at **exactly one site** (`simulator.py:32` `float(np.float32(v))`) and a struct-based replacement is **byte-identical over 205,017 values (0 mismatches)**. This is a 1-line surgical fix. Do not ship without it.

Second-biggest risk (**unverified, high**): the shipped `sim_rs.Linux-x86_64.abi3.so` requires **GLIBC_2.34** (built on the cluster, glibc 2.34). If the real container is ≤ Ubuntu 20.04 (glibc 2.31) — the C1 starter README says "Ubuntu 18" (glibc 2.27) — `dlopen` fails, is swallowed by `except Exception: continue`, and the agent **silently** drops to the 38-52× pure-Python fallback → near-certain TLE on one core. Our docs *assume* Ubuntu 22.04 (glibc 2.35 = OK) but list it `[UNVERIFIED]`. This is settled only on native amd64 / by probing the real container.

Everything else — arch selection, memory, deadline/anytime design — is **confirmed safe** on the evidence we have.

---

## 2. RISK MATRIX

| Dimension | Severity | Confirmed status | One-line finding | Remediation |
|---|---|---|---|---|
| **numpy import-time dependency** | **HIGH** | **confirmed-problem** | Top-level `import numpy` (`simulator.py:15`) fires on every boot via `compiled_core.py:26`; numpy-less container forfeits at import before any turn. | Replace the 1 numpy use (`simulator.py:32`) with `struct`-based f32 (byte-identical, verified); drop the import. **P0.** |
| **GLIBC_2.34 floor of the ELF .so** | **HIGH** | **inconclusive-needs-amd64** | Shipped `sim_rs.Linux-x86_64.abi3.so` needs GLIBC_2.34; container glibc `[UNVERIFIED]` (docs assume 2.35; starter README says Ubuntu 18/2.27 → would fail → silent Python fallback). | Verify container `ldd --version`, or rebuild `.so` on manylinux_2_28/2_17. Keep pure-Rust Delivery B staged. **P0.** |
| **0o700 perms on the Linux .so** | MEDIUM | inconclusive-needs-amd64 | `sim_rs.Linux-x86_64.abi3.so` is mode **0700** (owner-only); arm64 ones are 0755. If archive preserves it AND runner UID ≠ owner → `PermissionError` → swallowed → silent Python fallback. | `chmod 0644` all four Linux `.so` before zipping (verified safe, unconditional). **P1.** |
| **Silent-fallback invisibility** | MEDIUM | confirmed (design gap) | Backend logged only via `gamelib.debug_write` (stderr, not in replay); no signature-tile → a silent Python fallback is undetectable from a downloaded replay. | Implement the turn-0 signature-tile (`infra_optimization_plan.md:165`) encoding load outcome into a Scout position. **P1.** |
| **arch selection (which `.so` loads)** | (was the fear) | **confirmed-safe** | On amd64 `_TAG='Linux-x86_64'` (`compiled_core.py:31`); candidate order (`:48-51`) tries the ELF x86-64 `.so` FIRST; generic `sim_rs.abi3.so` is arm64 Mach-O → `ImportError` caught, cannot win. abi3 (`PyInit_sim_rs`, no cpython tag) loads on CPython ≥3.9. | None; logic correct across all 4 agents. |
| **turn latency / TLE (1 amd64 core)** | LOW | **confirmed-safe** (abs. latency needs amd64) | Anytime with **wall-clock monotonic** stop, not fixed iteration count → a slow core yields fewer rollouts, never longer wall time. Real engine matches: hard5 p99 286 ms / max 295 ms, 0 over-15000 ms, 0 over-35000 ms, 0 forfeits. Forced Tier-3 worst full-turn = 9.10s (5.9s under soft). | None required. Optional: raise `alarm_reserve_s` 2.0→4-5s for a wider hard-cap guard. |
| **peak memory vs 3.5 GB** | LOW | **confirmed-safe** | Idle RSS ~36 MB; real full games hard5 41.4 MB / sog_moe2 46.8 MB (~1.3% of cap); Rust core no-leak (20k rollouts +4.4 MB); tamper-proof adversarial memo ceiling ~1.5 GB (>2 GB headroom). | None. numpy fix also frees ~19.5 MB. |
| **parity drift (bundled vs canonical .so)** | LOW | inconclusive-needs-amd64 | Agents' Linux `.so` (BuildID 9084ca50…, 600480 B) ≠ current canonical (BuildID 13c59b37…, 786032 B) — built from an older sim. | Re-confirm rust↔pysim byte-parity for the bundled `.so` on the amd64 run. **P2.** |

---

## 3. THREE EXPLICIT LISTS

### ✅ Confirmed-safe (no action needed)
- **Arch selection**: `_TAG='Linux-x86_64'` on amd64 (`compiled_core.py:31`); ELF x86-64 tried first (`:48-51`); generic arm64 Mach-O `.so` `ImportError`-caught. All 4 agents identical, load-critical block character-for-character identical to canonical `sim/compiled_core.py`.
- **ABI / Python-version**: true abi3 (`PyInit_sim_rs`, no `cpython-3XX` tag, `abi3-py39`) → loads on any CPython ≥3.9 including the container's Python 3.10. Not a risk.
- **Turn latency / TLE**: wall-clock monotonic anytime stop (`algo_strategy.py:238-241`); real engine matches all 4 agents 0 turns over soft/hard, 0 forfeits (hard5 p99 286 ms; cfr2 p99 96 ms; sog2 p99 78 ms; sog_moe2 p99 99 ms). SIGALRM watchdog (`setitimer ITIMER_REAL`) works single-threaded. `_submit_safely(None)` emits legal `[]\n[]\n`.
- **Peak memory**: idle ~36 MB, real-game peak 41-47 MB, adversarial ceiling ~1.5 GB (< 3.5 GB). No torch/value-net/weights; single numpy site allocates no arrays.
- **Path/cwd robustness**: everything `__file__`-anchored (`compiled_core.py:21`, `algo_strategy.py:39`); `run.sh` uses absolute `$DIR` from `BASH_SOURCE`; proven booting from a foreign cwd. `.zipignore` ships the `.so` (excludes only `__pycache__`/`*.pyc`/`*.ps1`/`params.pretune*.json`).

### 🔴 Must-fix-before-submit
1. **numpy import guard (P0, confirmed problem).** `simulator.py:15` unconditional `import numpy` → forfeit at boot if container lacks numpy. Fix at `simulator.py:32`/`:15`. Apply to all 4 agents' `simlib/simulator.py`. Re-run parity gate.
2. **Resolve the GLIBC_2.34 question (P0).** Either verify the container's glibc ≥ 2.34, or rebuild the `.so` on an older baseline (manylinux_2_28 / 2_17). Do not ship a GLIBC_2.34 `.so` to an unverified container. Keep pure-Rust Delivery B staged.
3. **`chmod 0644` the Linux .so (P1, cheap unconditional).** Currently 0700 (owner-only) — a silent-fallback trigger if the runner is non-owner. Fix before zipping.

### 🟡 Needs-amd64-run-to-settle (cannot be settled on this arm64 Mac / qemu)
- **Does the container ship numpy?** The single fact that decides forfeit-vs-safe. `[UNVERIFIED]` in-repo (`infra_optimization_plan.md:40,219`; `DAY0_RUNBOOK.md:24-26`). Resolve by uploading `algos/probe` (its numpy check is inside try/except).
- **Container glibc vs the GLIBC_2.34 floor.** Docs assume 2.35 (OK); starter README says Ubuntu 18/2.27 (fails). Cluster run on real glibc is a strong proxy; the day-0 probe's timed `.so` import is the live confirmation.
- **Absolute single-core p99 turn latency under the 15s soft cap.** All current numbers (~110-295 ms) are multi-core-Mac; a single amd64 core with no SMT could be slower. Confirm on the cluster with `taskset -c 0`. sog_moe2 (larger MoE planner) is the highest TLE risk.
- **0o700 × UID × extractor.** Only bites if the archive preserves 0700 AND runner UID ≠ owner. `chmod 0644` makes it moot regardless.
- **`platform.machine()` spelling** on the real image (expected `x86_64`) and **byte-parity of the older bundled `.so`** — both settled by one cluster run.

---

## 4. EXACT VALIDATION COMMANDS (next)

Artifacts are under `/Users/your-user/Dev/terminal/tools/infra/` (all present: `Dockerfile.amd64`, `amd64_functional_test.py`, `run_amd64_functional.sh`, `cluster_latency_probe.py`, `cluster_latency.sbatch`, `submit_cluster_latency.sh`, `arch_loader_probe.py`, `audit_numpy_arch_probe.py`, `deadline_latency_probe.py`, `mem_probe.py`, `py_timed.sh`, `README.md`).

### A. LOCAL emulated-amd64 functional test (Mac; qemu — correctness + memory ONLY, not timing)
Requires Docker Desktop running (daemon currently down).
```bash
docker run --privileged --rm tonistiigi/binfmt --install amd64
docker buildx rm default desktop-linux 2>/dev/null || true
docker buildx create --name amd64builder --driver docker-container --use --bootstrap
bash /Users/your-user/Dev/terminal/tools/infra/run_amd64_functional.sh
# runs: docker buildx build --platform linux/amd64 -f tools/infra/Dockerfile.amd64 \
#         -t terminal-amd64-func:latest --load /Users/your-user/Dev/terminal
#       docker run --rm --platform linux/amd64 --cpus=1 --memory=3.5g --memory-swap=3.5g \
#         -v /Users/your-user/Dev/terminal:/work:ro terminal-amd64-func:latest
```
Exit 0 ⇒ all 4 agents load `rust-bundled` amd64 `.so` and pass byte-exact parity. Base is `python:3.11-slim-bookworm` (glibc 2.36, satisfies the GLIBC_2.34 floor). **This proves load + parity + memory; it CANNOT settle timing (qemu).**

### B. CLUSTER native-amd64 latency sbatch (authoritative timing)
```bash
bash /Users/your-user/Dev/terminal/tools/infra/submit_cluster_latency.sh
# rsyncs 4 agents + engine.jar + configs + tools/infra to the cluster stage,
# builds a numpy venv on the login node (internet; NFS-shared to compute),
# verifies login node is x86_64 and the ELF .so is present, then:
#   ssh your-user@your-cluster \
#     'cd <stage> && sbatch --parsable tools/infra/cluster_latency.sbatch'
#   (partition=scavenger, --cpus-per-task=1 --mem=3.5G, NO -A; per agent:
#    taskset -c 0 python3 tools/infra/cluster_latency_probe.py <agent> --repeats 3)
# pull results:
#   scp your-user@your-cluster:<stage>/term-latency-<jobid>.out results/
```
**Assert per agent:** `backend()=='rust-bundled'` (NOT `python`), per-turn **p100 < 15000 ms with 0 overshoot**, idle RSS < 100 MB, VmHWM < ~500 MB each turn with no turn-over-turn creep. Run for all 4 (sog_moe2 = highest TLE risk). Extract from a `/tmp` copy of the **zipped submission**, not the repo tree.

---

## 5. PRIORITIZED ACTION LIST

### P0 — must fix / must verify before locking the submission
1. **Kill the numpy import-time dependency** (surgical, byte-verified). In each of the 4 agents' `simlib/simulator.py`:
   - `simulator.py:32` — replace
     ```python
     def f32(v) -> float:
         return float(np.float32(v))
     ```
     with a stdlib f32 (struct round-trip is byte-identical to `np.float32` over 205,017 tested values, 0 mismatches):
     ```python
     import struct
     def f32(v) -> float:
         return struct.unpack('f', struct.pack('f', float(v)))[0]
     ```
   - `simulator.py:15` — delete `import numpy as np`.
   - Re-run the byte-exact parity gate after the swap. This makes the whole agent stack stdlib-only, removes the sole forfeit-at-boot path, and frees ~19.5 MB RSS.
2. **Settle GLIBC_2.34.** Confirm container `ldd --version` ≥ 2.34 (via the day-0 probe / real container), OR rebuild `sim_rs.Linux-x86_64.abi3.so` on manylinux_2_28 (glibc 2.28) or manylinux2014 (glibc 2.17). Keep pure-Rust **Delivery B** staged as insurance (`infra_optimization_plan.md:137,204`).
3. **Upload `algos/probe`** to the real container to read the numpy line and glibc/load outcome (its numpy check is inside try/except at `probe/algo_strategy.py:37-42`, so it never crashes).

### P1 — do before zipping
4. **`chmod 0644` the four `sim_rs.Linux-x86_64.abi3.so`** (currently 0700; arm64 ones are already 0755). Re-zip, then `unzip -l` + confirm archived external mode ≥ 0644. Note: `tools/experiments/zoo/integrate.py:39` chmods only `run.sh`, never the `.so`.
5. **Implement the turn-0 signature-tile** (`infra_optimization_plan.md:165`): encode load outcome into a Scout position — `(12,1)` rust-bundled loaded, `(11,2)` ImportError/ABI, `(10,3)` file missing, `(9,4)` platform/perm mismatch — so the backend is visible in a downloaded replay (currently only `gamelib.debug_write` stderr, `algo_strategy.py:124`, not in the replay). Not present today (`grep` for these coords finds nothing in `algo_strategy.py`).
6. **Run the cluster sbatch** (Section 4B) and assert p100 < 15000 ms / backend `rust-bundled` for all 4 agents.

### P2 — hygiene / defense-in-depth
7. **Re-confirm bundled-`.so` byte-parity** on the amd64 run (BuildID 9084ca50, 600480 B differs from canonical 13c59b37, 786032 B — older build).
8. Optional: raise `safety.alarm_reserve_s` 2.0 → 4-5s in hard5/cfr2 `oracle/params.json` (emergency alarm currently fires 2.0s under the 35s hard cap). sog2/sog_moe2 already ~28s under hard — no change.
9. Optional packaging hygiene: add the arm64 `sim_rs.Darwin-arm64.abi3.so` and generic `sim_rs.abi3.so` to `.zipignore` (~1 MB dead weight on amd64; harmless if left — never loaded, ImportError caught). Delete 0-byte `errorFile*.txt` in the parent `algos/` dir (not in the submission).

---

## Key evidence (verified against the repo this audit)
- `configs/competition.json:172-173,176-177,180` — hard 35000 / soft 15000 / `storeBotTimes:true`.
- `algos/search_v8_l00_hard5/simlib/simulator.py:15` `import numpy as np`; `:31-32` `f32(v) = float(np.float32(v))` (only numpy use).
- `algos/search_v8_l00_hard5/simlib/compiled_core.py:26` `import simulator as _pysim` (unconditional, not in any tier/try); `:30` `_BUNDLE_DIRS=[_HERE/'sim_rs', _HERE]`; `:31` `_TAG=f"{platform.system()}-{platform.machine()}"`; `:48-52` candidate order (`sim_rs.{_TAG}.abi3.so` then `sim_rs.abi3.so` per dir); `:63` `except Exception: continue`.
- `.so` perms (`ls -la simlib/sim_rs/`): `sim_rs.Linux-x86_64.abi3.so` **0700**, 586.4K; `sim_rs.Darwin-arm64.abi3.so` 0755; `sim_rs.abi3.so` 0755 (arm64 Mach-O).
- Numpy-block boot repro: rc=7, chain `algo_strategy.py:35 → oracle/search.py:27 → compiled_core.py:26 → simulator.py:15 → ModuleNotFoundError`.
- struct-f32 vs `np.float32`: 0 mismatches over 205,017 values, worst_abs_diff 0.0.
- Real engine matches (competition config): hard5 p50 238 / p99 286 / max 295 ms; cfr2 96 / sog2 78 / sog_moe2 99 ms p99; 0 deadline_hit, 0 over-15000/35000 ms, 0 forfeits.
- Memory: idle ~36 MB; real games hard5 41.4 MB / sog_moe2 46.8 MB; Rust no-leak 20k rollouts +4.4 MB; adversarial memo ceiling ~1.5 GB.
- `strings sim_rs.Linux-x86_64.abi3.so | grep GLIBC_ | sort -V | tail` → GLIBC_2.34 (max); `sim/COMPILED_CORE.md:22` "glibc 2.34".
- `docs/infra_optimization_plan.md:40,219` numpy `[UNVERIFIED]`; `:222` glibc `[UNVERIFIED]` + Delivery B; `DAY0_RUNBOOK.md:24-26` numpy warning; `reference/clones/*/community/README.md:32` "Ubuntu 18".
