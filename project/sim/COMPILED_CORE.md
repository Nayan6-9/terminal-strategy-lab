# Compiled action-phase core (`sim_rs`) — integration note

A drop-in compiled replacement for the pure-Python action-phase simulator, ~**40-50× faster**,
**byte-exact** to `sim/simulator.py` (which is itself 100% per-frame parity vs `engine.jar`).
Built to unlock deeper search (the pure-Python sim caps search at ~1-ply).

> Do **not** edit the validated `sim/*.py`. This core is additive: `sim/compiled_core.py` is a
> new loader; when the `.so` is absent every call transparently uses the pure-Python sim.

---

## What it is

- **`sim/sim_rs/`** — a Rust/PyO3 crate (`abi3-py39`, `crate-type = ["cdylib","rlib"]`). One entry
  point, `sim_rs.simulate(...)`, runs the **entire** action phase in Rust (pathfinder +
  move/shield/breach/self-destruct/attack/cleanup/removal), so a search agent pays **no per-frame
  marshal** — only one state marshal in + one summary out per rollout.
- **`sim/compiled_core.py`** — the 3-tier loader + Python adapter. Exposes
  `simulate_action_phase_rs(state, cfg, max_frames=200, trace=False, safe=False)`, a drop-in for
  `simulator.simulate_action_phase(...)` returning `(post_state, summary, meta)`.
- **Bundled artifacts** (`sim/sim_rs/`):
  - `sim_rs.Linux-x86_64.abi3.so` — the **shippable** artifact (built on the cluster, glibc 2.34).
  - `sim_rs.Darwin-arm64.abi3.so` — for local dev/validation on the Mac.
  - `sim_rs.abi3.so` — generic per-platform copy (overwritten by whichever platform built last).

The port mirrors pysim's numeric domains exactly: **player hp/sp/mp in f64**, **unit hp/shield in
f32**, resource mutations via a **banker's-rounding `round01`** (matches CPython `round()`), f32
casts wherever pysim calls `f32(...)`, squared-f32 range tests, and the engine neighbor order
`(R,L,D,U)` with the 6-stage `get_step` filter and idealness self-destruct fallback.

---

## How a search agent uses it

The core is engine-agnostic and needs only a `sim.state.State` + a `sim.config_sim.SimConfig`
(same objects the pure-Python sim already consumes). Minimal wiring:

```python
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent / "sim"))  # or your vendored simlib

from compiled_core import simulate_action_phase_rs, backend, core_available

# once, at on_game_start (eager-load so import/allocator warmup isn't paid on turn 0):
core_available()              # triggers the 3-tier load
debug_write(f"sim core: {backend()}")   # 'rust-bundled' | 'rust-import' | 'python'

# per rollout, inside search (drop-in for simulator.simulate_action_phase):
post, summary, meta = simulate_action_phase_rs(pre_action_state, simcfg, safe=True)
eu = value_fn(post, summary)  # score exactly as before
```

`summary` has the **same keys** as `simulate_action_phase`: `frames`, `p1_hp_delta`,
`p2_hp_delta`, `p1_breaches`, `p2_breaches`, `p1_sp_gained`, `p2_sp_gained`, `p1_survivors`,
`p2_survivors`, `p{1,2}_{hp,sp,mp}_end`. `post` is a rebuilt `State` (survivor mobiles carry
`xy/hp/shield/type_idx/player`; survivor structures carry `xy/hp/type_idx/upgraded/player`).
`meta` carries `{"backend", "trace"}`.

### The 3-tier fallback (never-forfeit)

`load_core()` returns the first that works, else `None`:
1. **`import sim_rs`** — a dev-installed / `maturin develop`'d crate on `sys.path` → `rust-import`.
2. **bundled `.so`** — `sim_rs.<System>-<Machine>.abi3.so` in `sim/sim_rs/`, dlopen'd in-process
   by explicit path → `rust-bundled`. *(This is the live-server path.)*
3. **pure-Python** — `simulator.simulate_action_phase` → `python`.

When the core is absent, `simulate_action_phase_rs` calls the pure-Python sim and returns its
`(post, summary, sim)` — behaviour is identical, just slower. With `safe=True`, any per-call error
from the core (a panic surfaced as a `PyErr`, or a marshal bug) also degrades to the pure-Python
sim **for that call** and tags `meta["backend"] = "python-fallback"`. Keep `safe=False` in the
parity gate so real core bugs surface; use `safe=True` in production. The crate is built
`panic = "unwind"`, so a Rust panic becomes a Python exception at the PyO3 boundary (never aborts
the host); the agent's `on_turn` try/except is still the outer guard.

---

## Building the artifact

**No pip/maturin required** — plain `cargo build --release` + rename of the cdylib:

```bash
# local (Mac, dev/validation):
bash tools/experiments/compiled/build_core.sh        # -> sim_rs.Darwin-arm64.abi3.so

# cluster (the shippable Linux artifact):
rsync ... sim/ engine/ tools/ configs/ -> <cluster>:/u/your-user/scratch/terminal/
ssh <cluster> 'bash /u/your-user/scratch/terminal/tools/experiments/compiled/cluster_build_test.sh'
#   installs rust via rustup if absent, builds sim_rs.Linux-x86_64.abi3.so, imports + parity + bench
rsync <cluster>:.../sim/sim_rs/sim_rs.Linux-x86_64.abi3.so sim/sim_rs/    # fetch it back to bundle
```

macOS needs `-undefined dynamic_lookup` for a Python-extension cdylib built with plain cargo; that
lives in `sim/sim_rs/.cargo/config.toml` scoped to Apple targets only (Linux uses default linking).

**Packaging for live** (per `docs/infra_optimization_plan.md` §6): bundle the `.so` in the algo
folder; `git add -f` / ensure `.zipignore` does **not** exclude `*.so`; `strip -s` (keeps the
exported `PyInit_sim_rs` dynamic symbol) to shrink it; verify with `unzip -l`. The loader uses only
`Path(__file__).resolve().parent` (no `parents[N]`), so it survives the live shallow/`/tmp` extract.

---

## Parity & performance (measured)

Parity gate — compiled core vs `sim/simulator.py`, **byte-exact (max HP error 0.0)** on:
- **Replay corpus**: 418 real turns / 19,580 action frames, **per-frame** exact.
- **Fuzz**: 10,000s of randomized states (dense turret fields, supports/shield-stacking, walled-off
  pockets, self-destruct traps, partial-HP targeting ties, removals) — final state + per-frame trace
  exact. `python3 tools/experiments/compiled/parity_bench.py parity --fuzz 12000`.
- **6 controlled engine scenarios** (`... parity_bench.py scenarios`): scout-vs-turret, shielded
  cannon, demolisher-vs-wall, interceptor screen, self-destruct AOE, mid-action wall-death re-path —
  each confirmed `pysim == engine` AND `core == pysim`.

Throughput (`... parity_bench.py bench`, heavy 60-structure / 14-mobile board, ~29 frames/rollout):

| host                       | pure-Python | compiled  | speedup (end-to-end / sim-only) |
|----------------------------|-------------|-----------|---------------------------------|
| cluster (Linux x86_64, py3.9) | 71 sims/s   | 2,741 sims/s | **38.8× / 52.8×**            |
| Mac (arm64, py3.12)        | 127 sims/s  | 4,228 sims/s | 33.2× / 45.6×                |

End-to-end includes per-rollout state marshal in + summary out (the real cost a search pays);
sim-only removes the shared state-construction cost from both sides.
