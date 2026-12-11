# `sim/` — fast parity-exact action-phase engine

A drop-in **Python + Rust re-implementation of Terminal's action phase**, byte-exact against the
bundled `engine.jar`, built for **fast backtesting, self-play, and in-search rollouts**. Where
shelling out to `engine.jar` costs a JVM process per game, this runs thousands of full action-phase
rollouts per second in-process — the difference between a training/search loop that's I/O-bound on
subprocess spawns and one that's compute-bound on the actual game.

It complements `engine.jar` (the authoritative match runner); it does **not** replace it. Every
result below is gated against `engine.jar` so you can trust the fast path.

## Parity (measured, byte-exact — max HP error 0.0)

Compiled Rust core `==` pure-Python `sim/simulator.py` `==` `engine.jar`, per-frame, on:

| suite | coverage | result |
|---|---|---|
| **Replay corpus** | 418 real turns / **19,580 action frames** | per-frame exact |
| **Fuzz** | 12,000+ randomized states (dense turret fields, shield-stacking, walled-off pockets, self-destruct traps, partial-HP targeting ties, removals) | final state + per-frame trace exact |
| **Controlled scenarios** | 6 engine scenarios (scout-vs-turret, shielded cannon, demolisher-vs-wall, interceptor screen, self-destruct AOE, mid-action wall-death re-path) | `pysim == engine` **and** `core == pysim` |

Frame order is engine-exact: move → shield → breach → self-destruct → attack → clear → remove, with
the 6-stage pathfinding cascade and float32 arithmetic reproduced. See `COMPILED_CORE.md` for details.

## Throughput (measured)

Heavy 60-structure / 14-mobile board, ~29 frames/rollout:

| host | pure-Python | compiled (Rust) | speedup (end-to-end / sim-only) |
|---|---|---|---|
| Linux x86_64 (py3.9) | 71 sims/s | **2,741 sims/s** | **38.8× / 52.8×** |
| macOS arm64 (py3.12) | 127 sims/s | **4,228 sims/s** | 33.2× / 45.6× |

`simulate_batch` (rayon) adds ~2× on top for bulk workloads.

## Usage

```python
import compiled_core                       # 3-tier loader (see below)

# one action-phase rollout; drop-in for simulate_action_phase, returns (post_state, summary, backend)
post, summary, backend = compiled_core.simulate_action_phase_rs(state, cfg, max_frames=200, safe=True)
# summary keys match the pure-Python sim: frames, p1_hp_delta, p2_hp_delta, breaches, ...
```

`state`/`cfg` are built from a board + `game-configs.json` via `state.py` / `config_sim.py` +
`gameconfig.py`. `safe=True` catches any per-call core error and transparently falls back to the
pure-Python sim (recommended in production); `safe=False` surfaces core errors for the parity gate.

### 3-tier loader (never forfeits)

`compiled_core.py` resolves the backend in order and never raises on load:
1. a dev-installed `sim_rs` crate on `sys.path` (`maturin develop`),
2. the bundled per-platform `.so` in `sim_rs/` (`sim_rs.<System>-<Machine>.abi3.so`) — no build step,
3. the pure-Python `simulator.py` fallback (behaviour identical, just slower).

Prebuilt `abi3` extensions are bundled for **Linux x86_64** and **macOS arm64**.

## Building the Rust core (only if your platform isn't bundled)

```bash
cd sim_rs
pip install maturin
maturin build --release          # or `maturin develop --release` to install into the active venv
# then copy target/wheels/*.so (or the develop-installed module) as sim_rs/sim_rs.<System>-<Machine>.abi3.so
```

The crate is `abi3-py39` (one wheel works on py3.9+). Pure-Python fallback needs no build at all.

## Files

| file | role |
|---|---|
| `simulator.py` | pure-Python parity-exact action-phase sim (the reference) |
| `state.py` | board/unit state |
| `pathfinder.py` | engine-exact pathfinding (neighbor order + 6-stage `get_step` + idealness) |
| `config_sim.py` / `gameconfig.py` | config layer (reads `game-configs.json`) |
| `compiled_core.py` | 3-tier loader + Python adapter over the Rust core |
| `sim_rs/` | Rust/PyO3 crate (`src/lib.rs`, manifests) + prebuilt `.so`s |
| `COMPILED_CORE.md` | design notes, parity methodology, full benchmark commands |
