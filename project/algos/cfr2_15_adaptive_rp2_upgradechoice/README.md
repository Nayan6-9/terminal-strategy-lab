# RP2 upgrade-choice

This fork is a deterministic one-step scenario selector. Each turn, it evaluates a
bounded set of legal macro-action rows against explicit mobile and stationary scenarios,
then commits one row deterministically. The policy path does not use a regret solver.

The upgrade-choice rescue keeps the Pantheon opening and existing RP2 repeated-wave,
veto, corner, width, tau, and value settings. It adds only these mechanics corrections:

- a config-derived material-upgrade predicate shared by live plan resolution and projected
  stationary responses;
- distinct base-fire and upgraded-fortress candidates, so a damage-for-range Destructor
  upgrade is represented as a choice rather than embedded in the safe row.

All numeric selector and value settings retain their inherited values. The `cfr` configuration
namespace is retained unchanged for compatibility with the inherited parameter files.
