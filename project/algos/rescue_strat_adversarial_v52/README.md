# rescue_strat_adversarial v5.2

A deterministic procedural Terminal strategy copied from v5.1 and repaired
against the exact rankedfix-v3 and Flint replays. It remains a small
route-aware controller: no RNG, learning model, search cluster, or third-party
runtime dependency.

V5.2 keeps the v5.1 gates and adds bounded state-machine repairs:

- bank-triggered defense reinforces the weakest enemy corridor before the
  first wave, recomputes the full path family after every stationary placement,
  aggregates alternating exits by flank, and has no lifetime-only turret cap;
- scout commitments are sized by live cfg-derived route exposure and may exceed
  24 when the bank can fund the modeled route, so a cleared failure pointer
  cannot create a long high-MP idle state;
- demolisher progress is settled after the opponent receives a rebuild deploy;
  it requires material same-route geometry or frozen-target HP debt, blacklists
  a same-spawn loop after two non-improving settlements, and preserves the
  productive Flint T3/T6/T9 debt sequence before a shielded scout conversion;
- support upgrades must intersect the selected path, and turret upgrades are
  rejected when the config's upgraded range would reduce current path coverage;
- just-destroyed spine walls are not immediately rebuilt when that recreates a
  recent enemy demolisher target rail;
- route analysis and enemy path families use small board-signature LRU caches;
  repeated enemy waves are compressed into a deterministic 24-motif evidence
  map while the raw predictor window remains bounded at 32 waves.

All unit shorthands, resource costs, health, movement speed, attack range,
mobile damage, turret damage/range, shield range, and upgrade behavior are read
from the embedded match config. Coordinates and count/cadence thresholds are
deliberate policy choices.

Focused local verification:

```text
rtk python tools/experiments/rescue_strat/v51_failure_gates.py \
  --algo algos/rescue_strat_adversarial_v52
rtk python tools/experiments/rescue_strat/v52_failure_gates.py
```

The first command retains all 15 v5.1 gates. The second runs eight exact v5.2
replay/state gates, including the ranked T10 breach oracle and the Flint debt
continuation. Broader engine evaluation is intentionally separate from these
deterministic policy probes.
