# `res_mccfr_true`

This is a genuine restricted extensive-form solver over successive public
deploy states. It is not a one-turn payoff matrix and not a selector over
pre-scored macro rows.

## What it solves

`RestrictedPublicGame` lazily advances a joint P1/P2 deployment through the
validated `res_cfr.core.game.resolve_joint` mechanics. The default horizon is
three complete deploy → action → restore transitions (H3). A child public state
therefore changes resources, HP, persistent structures, removals, and bounded
public action/breach history before either player acts again.

The candidate compiler and exact mechanics deliberately have different action
record types. `candidate_action_to_mechanics` is the only tree boundary between
them: it copies each stationary/mobile stream in order, maps candidate `unit`
to mechanics `unit_type` for builds and mobiles, and omits `unit_type` for
upgrade/remove operations. Unknown records, units, or non-positive mobile
counts fail closed before the resolver is called. After resolution, the tree
also requires zero rejected commands and an exact accepted-operation match for
both actors, including kind, unit, coordinate, count, and stream order. This
check applies to terminal edges too. Abstraction schema v6 invalidates
artifacts learned before these boundaries and realized-family tagging were
introduced.

At every public node, both players receive independently generated complete
actions. P2's information-set key is made before either hidden deployment is
resolved and has no pending-P1-action field. `ExternalSamplingMCCFR` samples the
non-traverser's action once, expands every traverser action against that same
hidden sample, alternates traversers, accumulates counterfactual regrets, and
publishes the realization-weighted average strategy. It queries individual
tree edges lazily and never constructs a normal-form payoff matrix.

The abstraction covers:

- bank/reserve and 1/2/4/8/16-command incremental corner/layout construction;
- left, right, and exact observed-breach repair/reinforcement prefixes;
- 1/2/4/8 upgrades and 1/2/4 removals;
- reachable PI (Scout), EI (Demolisher), and SI (Interceptor) packets on up to
  three ranked lanes at 25/50/75/100% MP budgets;
- pair/triple mobile mixes, two-lane splits, and stationary/mobile
  cross-products.

All intents use the existing actor-symmetric cfg/resource/occupancy mechanics.
The abstraction does not confuse a statically sealed route with an illegal
build or spawn: combat/removals may open the route, and exact mechanics
evaluates the resulting path or self-destruct. The uncapped generator retains
the complete configured abstraction. Offline solves normally use a
coverage-first cap; the cap fails closed if it cannot retain every reachable
stationary/mobile family. Exact hold and a two-command no-mobile safe reserve
are retained before family coverage is selected, so a cap cannot turn a policy
miss into an attack. When no reserve build is affordable, exact hold remains
mandatory without inventing an illegal build. Upgrade/remove family credit is
given only to actions that realize an upgrade/remove command.

## Offline solve and live deployment

The expensive solve is deliberately offline. The exact cluster command for
the two inspected losses is:

```bash
cd /Users/your-user/Dev/terminal
PYTHONPATH=. python -m tools.res_mccfr_true.offline_solve \
  --replay /Users/your-user/Downloads/6-3-2026-15-13-22.replay \
  --replay /Users/your-user/Downloads/6-3-2026-15-13-20.replay \
  --seed-mode loss-frontier \
  --horizon 3 \
  --support-cap 12 \
  --iterations 4000 \
  --seed 20260715 \
  --output algos/res_mccfr_true/policy.json
```

Use `--dry-run` first to extract exact states and report family coverage without
simulation. The embedded replay config is authoritative: its complete payload
is normalized only for shorthand order/economy provenance and then
fingerprinted. Artifacts from another config (including `competition.json`) are
rejected at runtime.

The artifact stores compact behavioral probabilities by stable action ID and
state-portable semantic token. Live turns only validate the artifact, generate
the current legal support, require an exact canonical public-state lookup,
intersect exact action IDs, and sample deterministically from `seed + canonical
public state + config hash`. Nearest-state/token promotion is disabled until
live and replay history plus creation IDs are reconciled. An unreadable/expired
deadline, incomplete engine identity, config mismatch, partial support, or
disjoint policy fails closed.
The checked-in `policy.json` is an explicitly empty placeholder, not a solved
policy.

## Mathematical and boundary tests

The tests cover actor/action permutation, all reachable action families,
hidden-action P2 keys, action-dependent generated build/mobile mechanics and
hashes through real H3 branches, live-replay/mechanics operation equivalence,
finite antisymmetric leaf value, sampled reach correction, unbiased sampled
regret on a chance toy game, average strategy, seeded determinism, atomic
deadline interruption, config and identity rejection, and artifact
lookup/round-trip.

```bash
python -m pytest -q algos/res_mccfr_true/tests
```

On the current local Anaconda installation, importing its broken `readline`
extension segfaults pytest before collection. This environment-only invocation
stubs that extension and runs the same tests:

```bash
python - <<'PY'
import sys, types, pytest
sys.modules['readline'] = types.ModuleType('readline')
raise SystemExit(pytest.main(['-q', 'algos/res_mccfr_true/tests']))
PY
```

## Truthful nonclaims

- H3 plus a restricted action abstraction is not a full-game Nash equilibrium.
- External-sampling MCCFR is asymptotic; 4,000 iterations is an operational
  cluster setting, not a convergence proof for these replays.
- The leaf value is a documented config-scaled public-state convention, not an
  oracle for play after H3.
- Runtime policy promotion is exact-state and exact-action-ID only; feature
  distance remains an offline diagnostic, not a deployment authorization.
- The solver reuses the validated mechanics implementation; it does not claim
  to independently revalidate engine combat semantics.
- Local source execution expects the sibling `algos/res_cfr` mechanics assets.
  Build a standalone upload tree (vendoring those mechanics unchanged) with
  `python -m tools.res_mccfr_true.build_submission --zip --force`.
