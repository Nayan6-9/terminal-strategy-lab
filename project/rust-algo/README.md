# rust-algo — MCTS + neural-net Terminal bot

AlphaZero-style bot: PUCT Monte-Carlo tree search over sequential unit
placements, guided by a small residual CNN (policy + value) trained in
PyTorch and executed with zero-dependency pure-Rust CPU inference.

## Architecture

```
crates/
├── engine/   game rules: state, config-driven unit stats, exact port of the
│             gamelib pathfinding, and a full action-phase simulator
│             (movement, shields, targeting, self-destructs, breaches).
│             This is the forward model MCTS searches with, and (via
│             ../py-bindings) the self-play simulator for training.
├── nn/       policy/value network inference. Architecture mirrors
│             ../training/model.py; weights.bin is produced by
│             ../training/export_weights.py and embedded at compile time.
├── search/   the MCTS: feature encoding, atomic action space (place/spawn/
│             upgrade/remove/end-turn), PUCT with progressive widening,
│             opponent model (policy-net sampling, or a heuristic attacker
│             when no weights are embedded), static eval fallback.
└── bot/      the `algo` binary: stdin/stdout protocol loop (port of
              gamelib/algocore.py) with a ~4.2s per-turn search budget.
```

Key design decisions:

* **One turn = a sequence of atomic actions.** Terminal's per-turn action
  space is any affordable subset of placements — combinatorially huge. The
  search instead decides one placement at a time (canonically ordered by
  policy index to collapse permutations), ending with END_TURN. This makes
  the policy head tractable: `8 planes x 28x28 + 1` logits.
* **Simultaneous moves.** Terminal resolves both players' deployments at
  once. Each END_TURN visit samples a fresh opponent deployment from the
  policy net (heuristic attacker without weights) and simulates the action
  phase, so edge values average over the opponent model.
* **Everything is config-driven.** Season configs change unit mechanics
  (e.g. shielding vs. resource-generating supports); the engine reads all
  mechanics from the config JSON the game sends at startup.
* **Zero crates.io dependencies** in this workspace (hand-rolled JSON, RNG,
  inference) so the Terminal build servers can compile it with no network
  access. PyO3 lives in `../py-bindings`, outside this workspace, on purpose.

## Build & test

```
cargo build --release      # produces target/release/algo
cargo test                 # includes replay-parity validation of the sim
```

Run a local match from the repo root (requires Java 10+):

```
.\scripts\run_match.ps1 .\rust-algo .\python-algo
```

## Weights

`crates/nn/weights.bin` is either the 4-byte untrained placeholder (`TNW0`,
bot uses heuristic-eval MCTS) or a trained network (`TNW1`) exported by
`../training/export_weights.py`. After exporting new weights, rebuild —
they're embedded into the binary via `include_bytes!`.

## Known simulator ambiguities

The action-phase sim currently reproduces ~86% of turns of the reference
replay with exact health parity. Remaining divergences to tighten against
replays (see `crates/engine/tests/replay_validation.rs`):

* attack iteration order within a frame (currently: structures in board
  order, then mobiles in spawn order),
* shield grant timing at the spawn frame,
* movement cadence phase for slow units (first move on frame N vs frame 1),
* whether breach SP compensation (`coresForPlayerDamage`) goes to the
  damaged player (current assumption) or the scoring player.
