# Training pipeline (PyTorch, CUDA)

Train in PyTorch on NVIDIA GPUs; ship weights to the Rust bot as a flat
binary (batchnorm folded) executed by pure-Rust CPU inference on Terminal's
servers.

## Setup

```
pip install -r requirements.txt
# torch with CUDA, e.g.: pip install torch --index-url https://download.pytorch.org/whl/cu124

# Build the Rust bindings (engine + MCTS callable from Python):
cd ../py-bindings
maturin develop --release
# no virtualenv? build a wheel and install it instead:
#   python -m maturin build --release
#   pip install --force-reinstall --no-deps target/wheels/terminal_rs-*.whl
```

## Workflow

The whole curriculum in one command (after downloading replays):

```
python download_replays.py --out data/replays --pages 3 --min-rating 2800
python pipeline.py
cd ../rust-algo && cargo build --release   # embeds the exported weights
```

`pipeline.py` chains three stages, each resuming from the previous
checkpoint. Run stages individually with `--stage bc|scripted|selfplay`.

**Stage 1: supervised warm-start** (`train_supervised.py`, winner-only) —
behavior-clone strong players' deployments. Each replay turn becomes a
sequence of (state + partial plan → next atomic action) samples, plus a
value target from the game result.

Caveat learned the hard way (see replays/aftergputrain.replay): the current
top-ladder meta opens with interceptors and zero structures, so a pure BC
net copies the shape of that opening without the skill to execute it, and
banks resources into oblivion. BC alone loses to the starter algo. Hence:

**Stage 2: scripted-opponent curriculum** (`selfplay.py --opponent mixed`)
— expert iteration against opponents that punish from turn 0: the Rust port
of the starter algo, an all-in rusher, and netless heuristic MCTS
(`rust-algo/crates/search/src/scripted.rs`). Samples are only emitted for
the net's seat (never clone the sparring partner), and `--replay-mix 0.5`
keeps stirring BC samples in so the human prior isn't forgotten. The stage
ends early once the win rate vs the starter holds at `--gate` (default
0.75) for two iterations.

**Stage 3: mirror self-play** (`selfplay.py --opponent self`) — classic
expert iteration from the curriculum checkpoint, light replay mix.

**Evaluate** — `checkpoints/selfplay_log_<tag>.jsonl` records per-iteration
win rates; full matches vs the real starter via `../scripts/run_match.ps1`,
or the smoke check:

```
python -c "import terminal_rs, pathlib; print(terminal_rs.validate_replay(pathlib.Path('../scripts/test_replay.replay').read_text()))"
```

## Search: candidate moves, not atomic placements

The bot searches over a short list of **whole-turn candidate deployments**
(strategic templates from `rust-algo/crates/search/src/candidates.rs` plus
several policy-net samples), not the ~1500-way atomic placement tree. On CPU
each simulation runs a full action-phase turn sim, so only a few to a few
hundred sims are affordable per move; spent over atomic placements that
evaluates nothing, which is why the first BC net never learned to defend.
Candidate search makes every sim a real strategy comparison.

Consequence for training: **budget matters.** At 250 ms mid-game you get
~3-5 sims; ~1000-1500 ms gives enough to try each candidate several times
(the simulator's pathfinding cache also warms up within a search, so longer
budgets are super-linear). Defaults are now `--budget-ms 1200`; lower it
only if generation throughput is the bottleneck. The policy/value net and
the atomic action space are unchanged -- candidates are *scored by* the
policy net and self-play still decomposes the chosen deployment into atomic
BC samples, so behavior cloning keeps sharpening the prior.

Best-response training: during vs-scripted generation the search imagines
the *actual* sparring partner (OppModel::Starter/Rush) rather than a copy of
its own policy, so it learns to anticipate the real attack and defend from
turn 0. At deployment and in mirror self-play it imagines a net-sampled
opponent. `--no-best-response` disables this (use Mixed during generation
too), aligning train with deploy at the cost of a weaker expert.

**Eval is deployment-faithful.** `evaluate_vs` runs the net's search with
`imagine_opponent=False` (OppModel::Mixed), exactly as the shipped bot does
-- NOT best-responding to the scripted starter. An earlier version let
eval imagine the actual starter, which handed the search a crystal ball the
deployed bot doesn't have: the gate read 1.00 vs starter while the bot lost
to the real python starter in engine.jar. Always confirm a checkpoint in the
real engine, not just the sim eval.

Defensive templates (`candidates.rs` DEFENSE_PLAN) are mined from 232 winning
top-ladder replays -- corner turret clusters + a wall funnel at row 8 +
supports behind, priority-ordered and placed greedily so the formation
scales with available SP (which also gives the search a way to spend banked
cores instead of hoarding them).

Banking without deep search: a candidate that spawns no mobile units this
turn is scored with a cheap multi-turn rollout (`eval_bank_then_wave`:
hold/build for a few turns, then all-in the accumulated MP), so the payoff of
saving bits for a massed wave is visible without full-depth recursion. The
rollout length is configurable via `--bank-wave-turns` / `bank_wave_turns=`
(default 2 = bank one turn then wave; higher values value longer MP saves at
~1 extra sim per added turn).

## Candidate-value (Q) head

To stop the mid-game search from being simulation-starved (at 2 s it still
only affords a dozen-ish turn sims for ~13 candidates), the net has an
optional **Q-head**: given a state with a candidate deployment in the
pending planes, it predicts that candidate's value in one forward pass. The
search uses it as the candidate prior (blended 50/50 with a uniform floor,
and with the policy geomean) so the few sims land on the candidates worth
simulating. Q training targets are the search's own per-candidate backed-up
values, emitted by `selfplay_game` (`q_features`/`q_values`) and trained with
MSE on a separate stream (never conflated with the outcome-based value head).

The Q-head is **optional end-to-end**: the Rust reader accepts both `TNW1`
(no Q -> geomean prior, the baseline) and `TNW2` (Q present). `export_weights`
now writes `TNW2`. A from-scratch retrain is the clean way to train it; a
pre-Q checkpoint still loads (`strict=False`) with a fresh, untrained Q-head
that fills in during the scripted/self-play stages.

**A/B toggle:** `--no-q` (selfplay.py and pipeline.py) runs the no-Q arm on
the *same* retrained net -- the search skips the Q prior (geomean + uniform
only) and skips emitting/training Q data. So one BC checkpoint feeds both
arms; only the scripted/self-play stages differ.

**Cost caveat (measured):** the Q prior computes one full forward pass *per
candidate* (~13) before the bandit even starts, whereas the no-Q prior is a
single forward. On CPU that's real: at equal wall-clock the Q arm gets
noticeably FEWER simulations than the no-Q arm (it spends the budget ranking
instead of simulating). That is the whole point of the A/B -- is a better
prior worth the sims it costs? -- but it means (a) use a generous budget
(>=2 s) or Q can starve the search to a handful of sims, and (b) the arms
aren't "same sims, better prior," they're "trade sims for prior." If Q
starves the search, the levers are fewer candidates or scoring Q only on the
top-K by geomean.

## Search depth (is multi-turn lookahead worth it?)

The candidate search is depth-parameterized. `max_depth=1` (the default) is
the flat one-ply PUCT bandit — generate whole-turn candidates, simulate each
one turn, score the result. `max_depth>1` recursively searches our best
response that many turns ahead, sampling the opponent from the policy at each
turn (Terminal is simultaneous-move, so deeper nodes are noisier). Each
nested turn runs `inner_visits` bandit iterations, so a root visit costs
~`inner_visits^(depth-1)` turn sims -- depth 2 is ~10x fewer root
simulations for the same time budget, depth 3 far fewer.

It is NOT true tree search below the root -- it's recursive best-response
with the exact engine as the model. To A/B whether depth helps at all:

```python
# same frame, compare the chosen move / root value at each depth
terminal_rs.mcts_move(cfg, frame, weights, budget_ms=2000, max_depth=1)
terminal_rs.mcts_move(cfg, frame, weights, budget_ms=2000, max_depth=2, inner_visits=8)
```

Or train/eval at depth: `selfplay.py --max-depth 2`. Keep depth 1 unless a
win-rate comparison shows deeper is worth the sim cost -- on CPU it usually
starves the root too much to pay off.

## Streaming trainer

`selfplay.py` overlaps generation and training: worker processes keep
playing games while the trainer digests completed ones in chunks (weights
held fixed per iteration -- workers run slightly off-policy, which is fine),
instead of idling behind an all-games-then-train barrier. Pass `--sync` for
the old barrier behavior (debugging). Default `--budget-ms` is 2000.

## Invariants (do not break)

* `model.py` architecture == `rust-algo/crates/nn/src/model.rs` reader,
* `game-configs.json` must match the config embedded in current ladder
  replays/live rules (supports shield and stack; they are not economy units),
* feature planes: Rust `search/src/features.rs` is the single source of
  truth (Python never encodes features — samples come from the bindings),
* the 25th plane is the acting player's decaying breach-heat map, rebuilt
  from replay action frames and recorded in self-play; it requires a
  fresh 25-channel checkpoint (24-channel weights cannot be reused),
* candidate templates in `search/src/candidates.rs` must stay legal via
  `Builder` (never emit off-side or unaffordable actions),
* model.py forward returns (policy, value, q); the Q-head tensors are
  exported after the value head and read only for TNW2 weights,
* action indexing: `plane * 784 + y*28 + x`, END_TURN = `8*784`, both sides
  perspective-flipped for player 1,
* canonical action order within a turn: ascending policy index.

If you change any of these, change both sides and bump the `TNW1` magic.

## Scaling notes

* `selfplay.py` uses one process per game (Rust holds the GIL during a
  game); size `--procs` to physical cores.
* Self-play inference runs on CPU inside Rust. That's the deliberate v1
  trade-off — it parallelizes trivially and needs no GPU batching plumbing.
  If self-play throughput becomes the bottleneck, the next step is a
  batched-eval server (Python/GPU) that the Rust MCTS queries, but profile
  first: with a 48x4 net, CPU inference is roughly 5-15ms/eval and a 250ms
  move budget still yields useful games.
* Network size is bounded by the live 5s turn budget: measure
  `turn: ... sims` in bot stderr after embedding new weights. If sims/turn
  drops below a few hundred, shrink the net (channels/blocks) rather than
  starving the search.
