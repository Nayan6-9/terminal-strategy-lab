# CFR2 response lab

This package is an isolated action vocabulary for an adaptive Terminal policy.  It does not edit
or import the promoted solver's candidate rows.  Macros use bottom-relative canonical coordinates;
`catalog(orientation="right")` mirrors them with `x -> 27-x`, and `resolve_macro` maps them to a
player's absolute half while reading costs and upgrade effects from `SimConfig`.

```python
from algos.cfr2_response_lab import MotifState, by_name, resolve_macro
from algos.cfr2_response_lab.harness import capture_resources

motif = MotifState(dense_turret_carpet=0.9, lane_blocked=0.8)
macro = by_name("demolisher_breach", motif)
resolved = resolve_macro(macro, captured_state, cfg, player=1)
```

`MotifState` is an upstream contract, not an inference implementation.  Its fields cover carpet
density, blocked/repeated lanes, adjacent splits, demolisher/interceptor pressure, banked MP, and
sacrificial targeting.  `route_labels` maps those observations to macro names deterministically.

The experiment entry point is `tools/experiments/response_toolkit/run_local.py`; it uses the
existing engine-faithful `algos/cfr2_15/simlib` as a read-only mechanics oracle.
