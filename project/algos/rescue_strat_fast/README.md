# rescue_strat_fast

A deterministic, procedural Terminal strategy targeting the live 30-HP,
40-SP, 5-MP ruleset recorded in the supplied replays.  It is a decision tree,
not CFR, search, reinforcement learning, or a learned policy.

The policy:

- opens with the replay-derived two-upgraded-wall/eighteen-turret spine and
  banks the opening MP;
- sends an eight-scout turn-one probe only against a light opening (at most
  three visible turrets and fewer than two observed interceptors); otherwise
  it banks every MP for a sized assault;
- chooses among `(13,0)`, `(14,0)`, `(11,2)`, and `(16,2)` using the actual
  engine path, upgraded turret damage, unique attackers, true edge
  reachability, and bounded recent evidence;
- sizes scout waves from live route risk and escalates a failed assault from
  16 to 20 to 24 instead of resending two-turn dribbles;
- retargets a failed route only when the alternative is a genuinely different
  corridor with comparable live risk; changing spawn cells that merge into
  the same corridor is not treated as adaptation;
- canonicalizes routes sharing an endpoint, so a side launch cannot beat an
  apex launch when it pays more exposure for the same destination;
- switches to banked demolishers against dense soft funnels or an over-cap
  fortress, and counts a zero-breach demolisher clear as successful when it
  destroys at least two structures;
- never launches demolishers without a meaningful soft clear and never spends
  the scout bank while waiting for the demolisher cooldown;
- reserves the chosen mobile path before turn-local construction, plugs an
  exact exit after four same-wave or eight cumulative breaches, and deploys
  five route-aligned interceptors only after a proved 12+ unit catastrophic
  leak repeats on a stable cadence.

Unit identifiers, costs, and turret damage are read from the match config.
Coordinates are intentional strategy choices.

## Final local evidence

All games used `configs/special.json`, which matches the supplied live replay
ruleset.

- `cfr2_15`: 4-0, two games per seat; deterministic 24 to 0 final health.
- `tiger_cfr`: 4-0, two games per seat; deterministic 24 to -15 final health.
- widened historical zoo: 8/15 opponents beaten in 30 both-seat games, zero
  engine errors/timeouts.

The focused replay gate checks true/open versus interior/self-destructing
paths, bounded retargeting, dense-opening banking, 16→20→24 escalation,
structural success for EMP waves, exact breach plugs, action-frame event
deduplication, and actual interceptor deployment. This remains an
offline-vetted counter-strategy, not a claimed Elo result.
