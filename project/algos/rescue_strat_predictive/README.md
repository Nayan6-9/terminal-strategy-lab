# rescue_strat_predictive

A deterministic, procedural Terminal strategy targeting the live 30-HP,
40-SP, 5-MP ruleset recorded in the supplied replays. It is a compact adaptive
decision tree, not CFR, search, reinforcement learning, or a learned policy.

The v3 parent remains untouched. This variant adds four replay-derived pieces:

- **Predictive defense:** it records unique enemy scout spawns by exact launch
  coordinate, count, turn, and resulting breach count. Two damaging waves in
  the same lane establish a bounded cadence prediction. A large visible enemy
  MP bank supplies a weaker pre-wave warning.
- **Path-clear counter placement:** before a predicted/banked scout wave it
  recomputes the enemy's lowest-exposure route and places at most three turrets
  beside that route. Every current own launch path, the support tree, opening
  spine, and committed attack path are excluded. This avoids creating a new
  funnel or blocking the next attack.
- **Conservative mobile counter:** five route-aligned interceptors are sent
  only on the exact predicted turn, after two comparable waves caused at least
  twelve cumulative breaches and the opponent still shows an eight-MP bank.
- **Shielded breakthrough:** support upgrades are not applied to ordinary
  large waves. At most two existing supports are upgraded for one controlled
  post-siege follow-up or one full-bank escape after two failed demolisher
  clears. A zero-soft wall and the recorded four-soft high-exposure lane cannot
  enter this branch. A successful clear is bound to its exact launch-path
  prefix and expires after eight turns, so rebuilt/rerouted lanes cannot reuse
  stale evidence.

Offense still measures live engine paths, config-derived turret damage,
unique attackers, true edge reachability, and soft structure contacts. It
rejects hard interior zero-soft scout dumps, raises the demolisher soft-contact
floor to six, uses a 12-scout structural follow-up after a successful clear,
and requires either real geometric improvement or the one shielded exception
before repeating a failed 20+ scout route.

Unit identifiers, costs, ranges, health, upgrade costs, and damage are read
from the match config. Coordinates are intentional strategy choices.

## Final local evidence

All match gates used `configs/special.json`, matching the supplied ranked
replays.

- Focused replay-policy suite: 27/27 checks passed; starter-kit tests: 8/8.
- `cfr2_15`: 4-0, two games per seat, exact final health 8:0.
- `tiger_cfr`: 4-0, two games per seat, exact final health 24:-3.
- Widened historical field: 11/15 families, three above the v3 parent, with zero
  crashes/timeouts.
- Funnel/flood falsifier: 10-0 across `midwest_funnel`,
  `pangdx_funnel_midwest`, `spf51_v7`, `flood_boss`, and `scout_flood` from
  both seats. `flood_adaptive` remains 0-2; the v3 parent is also 0-2, so this
  is an explicit unresolved family rather than a claimed fix.
- Captured turn-7 funnel counterfactual: the path-clear three-turret rail cuts
  predicted breaches from 14 to 9 while occupying none of the four current
  attack paths.
- Direct replay execution: 744 deploy turns from 22 supplied replays, twice,
  exact command-transcript match, zero exceptions; first-pass mean 31.5 ms,
  p99 143.6 ms, maximum 154.8 ms.

This is an offline-vetted ranked challenger. Historical-bot wins and
single-phase counterfactuals are not claimed as leaderboard Elo evidence.
