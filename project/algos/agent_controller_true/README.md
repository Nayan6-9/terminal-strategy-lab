# Learned agent/tool controller — research-only

The learned model is a router/critic over typed tool sequences, conditioned on
16 public-state and 8 bounded public-memory features. It uses no runtime LLM,
MCP, network call, or natural-language tool dispatch.

It directly consumes immutable code and the JSON contract from
`algos/heuristic_true/{agent_controller.py,offline_tools.py,tool_contract.json}`
through `ImmutableReferenceTools`. The bridge records file hashes in every
decision provenance and sends only typed calls to the reference
config-priced legality planner. It also validates (but never directly
executes) the public-only advisory output shape shared by
`algos/spatial_policy_true` and `tools/ml_true`; an accepted advisory result
may fill a missing typed lane parameter while the reference tools retain
legal-action ownership. `heuristic_ablation.py` is explicitly the
non-learned fallback/ablation; it is not the learned controller.

Exact targets must carry `source=exact_reanalysis`, exact oracle/state hashes,
one counterfactual value per complete sequence, a derived soft router target,
and an exact critic target. Replay behavior or a template score is rejected.
`JsonToolSequenceSupport` is the explicit import point for later independently
validated templates, which must be normalized to typed calls first.

The router input is a fixed 16-value config-normalized public-state summary
plus eight bounded public-memory values. Each action is a complete typed tool
sequence beginning with `observe` and ending with `execute`; the learned score
contains a state/memory × sequence-feature interaction, so it is not a fixed
if/else table. For exact counterfactual values `q_i`, the target is
`softmax(q_i / 0.25)`, and training minimizes router cross entropy plus
`0.5*(critic - exact_expected_value)^2`. The value of a sequence is supplied
only by the external exact reanalysis oracle.

Remote-only commands (do not run on this Mac):

```bash
python -m tools.agent_controller_true.pipeline targets \
  --oracle approved_terminal_tool_reanalysis:oracle \
  --cases approved_cases.jsonl --support approved_sequences.json \
  --out results/agent_controller_true/remote.targets.jsonl
python -m tools.agent_controller_true.pipeline train \
  --targets results/agent_controller_true/remote.targets.jsonl \
  --out results/agent_controller_true/router.checkpoint.json --epochs 8 --seed 20260715
```

The branch remains `research_only` until a trained exact-target artifact has
passed config/replay probes, fixed-seed latency, invalid-call/coverage audits,
and both-seat exact matches against `algos/cfr2_15` and the strong field.
