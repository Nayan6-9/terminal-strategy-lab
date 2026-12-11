# rescue_strat_adversarial v5.1

A deterministic procedural Terminal strategy derived from
`rescue_strat_predictive` v4. It is a route-aware heuristic/controller, not
CFR, MCTS, reinforcement learning, or a neural policy.

V5.1 retains the v5 policy and adds three bounded replay-first repairs:

- silent-attrition interceptor responses spend exactly two units and rearm a
  matching signature only after four turns; proven ordinary cadence keeps the
  v5 five-unit cap;
- the own-half path proved by a successful demolisher clear is protected from
  optional support/edge/predictive growth only through its eight-turn scout
  follow-up horizon, without suppressing spine rebuilds or breach hardening;
- a rebuilt-contact demolisher retry remains a recorded failure, but receives
  one capped 12-scout validation from that exact spawn before the path expires;
- a newly breached exit stays open for the acute response, but once the same
  cell reaches eight cumulative breaches it may be occupied by the exact plug.

The inherited v5 repairs are unchanged:

- analyzes every currently legal bottom-edge launch but preserves a six-cell
  offense/interceptor portfolio while building defense;
- treats rebuilt structure damage and sized low-yield scout waves as failure,
  while keeping a 1/17 opening result from forcing an early EMP;
- stages a stale 24-scout commitment at 12 when the opponent visibly retains
  enough SP to rebuild, then uses the EMP clear after validation fails;
- records opponent self-removal cadence and vetoes only the single deploy
  predicted by three consistent screen-door pulses;
- does not spend interceptors on a two-sample long cadence or lane repetition
  that has never breached;
- responds to demolisher pressure plus silent own-structure loss;
- keeps predictive-turret capacity tied to live rail cells, so destroyed rails
  can be replaced.

All unit identifiers, costs, health, ranges, damage, and upgrade costs are read
from the match config. Coordinates are deliberate strategy choices. The policy
uses no RNG and has no third-party dependency.

## Honest local status

Under `configs/special.json`, paired-seat one-game controls on the final branch:

- wins 2-0 versus `baseline`, `cfr2_15`, `tiger_cfr`, `flood_adaptive`,
  `owenz_sakura_v4`, and `mymg70_pinkvenom`;
- loses 0-2 versus `dwei_zeta_v10`, `jpaulson_main`, and
  `jpaulson_edge5`;
- all 11 policy gates and all four manual-controller tests pass.

The largest positive transfer is `flood_adaptive`: v4 lost 0-2 and survived to
turn 76; v5 wins 2-0 on turn 46 at 25:-10. Three real-engine manual adversaries
also lose from both seats. The screen-door case improved from a donated
14-scout, zero-breach wave and turn-46 win to skipping the predicted close,
scoring 9/18 on turn 14, and winning on turn 26.

This is an experimental ranked challenger, not a proved replacement for v4.
Keep the v4 ZIP as rollback until ranked games resolve the opponent-distribution
tradeoff.
