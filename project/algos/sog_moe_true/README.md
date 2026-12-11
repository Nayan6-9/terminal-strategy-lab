# True Terminal SoG / learned MoE — research-only

This branch is an oracle-driven Student-of-Games vertical slice, not a renamed
hand-template selector.  `tools/sog_moe_true/core.py` grows a public tree of at
least three simultaneous hidden complete-action turns and performs regret and
counterfactual updates.  Its targets are two policy distributions, one P0
value with P1 defined as its negative, and counterfactual advantages.

At public node `h`, both sides receive only `h` and choose one complete typed
program from their support. For P0, the tree update is
`R0(h,a) += E_pi1[V(h,a,A1)] - V(h)`; P1 receives the corresponding negative
zero-sum regret. Average strategies are reach-weighted. The learned objective
is `-sum_a pi_search(a) log(sum_e gate_e*pi_e(a)) + 0.5*(v-search_value)^2`.
All feature normalizers and action features are supplied by the approved exact
adapter from its live config; this branch does not substitute corpus statistics
or fixed unit economics.

`LearnedMoE` has a learned shared trunk, distinct policy/value experts, and a
learned soft gate with usage/load diagnostics. `DenseSameCapacityAblation` has
no gate or experts and reports its capacity ratio. Templates may only provide
typed complete action support via `JsonActionSupport`; weights or votes from a
template are never treated as MoE output.

`runtime.py` consumes an optimized portable JSON checkpoint, ranks only
caller-provided legal complete actions, and uses the supplied legal fallback
on any invalid artifact or inference failure. It has no Torch, LLM, MCP, or
network runtime dependency.

Remote-only research command (do not run on this Mac):

```bash
python -m tools.sog_moe_true.pipeline \
  --oracle approved_terminal_exact:oracle \
  --support approved_terminal_support:support \
  --out results/sog_moe_true/remote_run_001 --games 256 --iterations 256 --outer-iterations 4 --epochs 8 --seed 20260715
```

It is `research_only` until an approved exact transition/reanalysis adapter,
trained checkpoint, deployment package, fixed-seed latency check, replay gates,
and both-seat matches against `algos/cfr2_15` plus the strong field are retained.
