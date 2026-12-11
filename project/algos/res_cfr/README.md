# RES-CFR runtime

This package deploys a bounded **restricted extensive-form simultaneous CFR+**
solve. It is not a full-game GTO solver and it is not Deep CFR.

For each online decision, `runtime/res_cfr_agent.py` builds an H2 public tree:

- both players independently receive the same actor-canonical width-3 support:
  hold/bank, one affordable incremental defense packet, and an unprefixed
  pure-mobile attack when resources and a route permit it;
- a public turn is traversed as P1 then P2, while the P2 information-set key
  does not include P1's pending action;
- every accepted joint cell uses `core.game.resolve_joint`, including the
  action phase and between-turn public-state update; and
- CFR+ reports its average root strategy, from which deployment samples with a
  fixed seed derived from the public state.

Root and child width are both 3. A fully expanded deterministic H2 tree therefore
uses at most `3² + 3²·3² = 90` genuine action-phase simulator calls. The initial
CFR+ solve runs 16 iterations; expensive joint transitions are cached after the
first complete traversal.
Any incomplete support, transition,
identity/config seam, call-budget breach, or deadline returns the compiler's
safe complete action instead of a partial policy.

The H2 leaf values remaining SP and cfg-priced surviving stationary material in
one shared capital term (material is prorated by cfg health). A full-health build
therefore conserves value when SP becomes installed defense. This remains a
restricted online CFR+ solve—not Deep CFR and not a full-game GTO claim.
