# rescue_strat_adversarial v5.3

A deterministic procedural Terminal strategy copied from v5.2 and repaired
against both the exact rankedfix-v3/Flint failures and v5.2's broad-control
regression. It remains a route-aware controller with no RNG, third-party
runtime dependency, opponent-name fingerprint, or hidden telemetry.

V5.3 retains the v5.2 repairs and adds bounded online counterplay:

- completed public enemy waves are compressed into a 32-motif, 128-transition
  first/second-order model; all response evidence is decayed, capped, and
  prequential (prediction precedes observation);
- mature cadence/corridor predictions can select only six existing controller
  primitives, while thin or lane-switching evidence falls back to the static
  safety policy;
- an early scout-race regime requires two nearby 8+ scout waves plus real
  breach proof. A lone wave can only defer speculative bank rails for two
  turns, and harmless repeated waves cannot activate the regime;
- race mode restores banked scout commitments instead of v5.2's repeated
  affordability-sized dribbles. Outside that mode, a feasible forced attack
  still waits six turns, preserving the exact T39-hold/T41-send liveness gate;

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
  the legacy raw predictor window remains bounded at 32 waves.

All unit shorthands, resource costs, health, movement speed, attack range,
mobile damage, turret damage/range, shield range, and upgrade behavior are read
from the embedded match config. Coordinates and count/cadence thresholds are
deliberate policy choices.

Focused local verification:

```text
rtk python tools/experiments/rescue_strat/v51_failure_gates.py \
  --algo algos/rescue_strat_adversarial_v53
rtk python tools/experiments/rescue_strat/v52_failure_gates.py \
  --algo algos/rescue_strat_adversarial_v53
rtk python tools/experiments/rescue_strat/v53_counterplay_gates.py
```

These retain all 15 v5.1 gates, all eight exact v5.2 gates, and six focused
counterplay/race gates. Broader engine evaluation remains separate from the
deterministic policy probes.
