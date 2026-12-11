# `heuristic_true`

`heuristic_true` is a standalone Terminal agent built from bounded procedural
rules. It has no saved parameters, evaluator, matrix routine, search loop, or
runtime service dependency. The direct submission entrypoint is
[`algo_strategy.py`](algo_strategy.py); it reads all unit costs, health,
damage, ranges, shields, resources, and timing from the live game config.

The direct policy uses only the current official game state plus a small,
per-game ledger of public action-frame events. It is deterministic: the same
config, snapshot, and event history produce the same ordered intent list.

## Current verdict: rejected for submission

The post-fix remote smoke against `cfr2_15` still lost in both seats, `0–2`:
both games died on turn 19 at `-3` versus `30`, scored zero breaches, and
spoiled about `66.6` MP after spending only `24` MP. There was no crash or
timeout. The structural fixes below are therefore regression protection, not
evidence that this policy is competitive or ready to submit.

## Policy behavior

- Selects a deterministic, state- and configuration-conditioned sparse
  foundation rather than one fixed coordinate script. It leaves central launch
  tiles free.
- Samples bounded legal launch points with the official game path utility,
  always including `(13,0)`, `(16,2)`, `(11,2)`, and both exact corners. A
  scout wave requires a reachable route near the current lowest live damage
  exposure and either a survivable initial route or a realized prior breach.
- Banks MP until it can afford a config-priced wave. Two completed zero-breach
  waves block repeating that unit/exact canonical launch; another launch can
  still qualify.
- Sends demolishers only when the supplied official route actually comes within
  their live range of an enemy structure. A repeated failed demolisher lane is
  also blocked.
- Sends interceptors only after the public ledger has finalized an observed
  large enemy mobile wave. The large-wave threshold is derived from live MP
  costs.
- Treats exact incoming breaches as a localized repair signal. It restores
  covering turret damage first, then only a few corner walls. A turret upgrade
  is attempted only when the live upgraded range still covers that corner and
  the live mobile damage improves.
- Builds a support only after both corners are stable and only when the live
  support shield fields are non-zero. Any unresolved exact-corner breach
  pressure (including an observed attacker type) blocks support accumulation.

## Loss-derived acceptance cases

The replay pair supplied with the task had repeated exact-corner failures:

- `15-13-20`: scout waves breached `(0,13)` for 6, 11, and 16 while the left
  corner remained thin.
- `15-13-22`: demolisher waves breached `(27,13)` for 6, 2, 14, and 12 while
  the right corner was not densified; prior scout spending mostly produced no
  breach and left a large MP bank.

The focused tests assert the corresponding repair behavior, exact launch
identity, required special-config probes/corners, scalar-only route tie-break,
large-wave-only interceptor use, non-repeated zero-breach attacks,
real-structure demolisher gate, range-trade upgrade guard, live-cost
affordability, and determinism.

## Offline tool facade

[`agent_controller.py`](agent_controller.py) is a separate, stateful controller
that invokes the same named tactic tools (`opening`, `lane_analysis`, `repair`,
`wave_response`, `attack`, `bank`) and retains a bounded public audit log.
[`offline_tools.py`](offline_tools.py) accepts one JSON request on stdin and
returns the decision, tool trace, and audit state on stdout. Its schema is in
[`tool_contract.json`](tool_contract.json). This is an offline/debug facade;
the submitted direct bot does not contact it or any external service.

Run focused checks only:

```bash
python3 -m unittest discover -s tests -v
python3 -m py_compile heuristic.py algo_strategy.py agent_controller.py offline_tools.py
```

## Remaining limitations

Route exposure is a conservative bounded sum of current official attacker
damage, not an action-phase combat forecast. In particular, the remote result
above shows that the current gating remains too conservative and leaves MP
spoiled; do not describe it as a viable replacement until new evidence shows
legal offensive conversion and both-seat wins. No forced burst was added here:
the available exposure summary cannot establish that a forced probe is safe.
