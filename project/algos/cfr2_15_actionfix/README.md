# AC-RHC/actionfix

This directory is the isolated immediate action-completeness rescue fork of `cfr2_15`.
It is an **Action-Complete Receding-Horizon Controller (AC-RHC)** experiment, explicitly
not CFR, Deep CFR, reinforcement learning, or an extensive-form solver. The inherited
one-turn CFR+ routine remains only as a numerical row selector.

Actionfix adds config-derived material-upgrade semantics, target-feasible Demolisher
actions, threat-gated Interceptors, a deterministic zero-control outcome ledger, and a
hold/safe-defense fallback. It does not change tuned scalar parameters.

Opponent stationary/mobile Cartesian completion is not enabled in this immediate fork.
The current eight-column bound already contains up to eight mobile-response families;
crossing those with even `{bank, predicted-build}` would require up to sixteen columns,
cut the existing 20-row matrix to at most ten rows under the 168-rollout bound, and alter
the controller well beyond an isolated repair. `bounded_cartesian_responses` is the
fail-closed, tested seam for a separately budgeted complete-response compiler; the
rollout path already accepts per-column stationary structures and SP.
