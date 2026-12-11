# hybrid_clean worker contract

This tree is the only implementation base for the rescue family. Existing
agents and submissions are immutable controls.

## Stable objects

- `PublicState`: neutral absolute coordinates, players 1/2, current deploy
  turn, HP/SP/MP, stationary units with stable creation IDs/age, and bounded
  public history. It contains neither player's current hidden deploy.
- `FullAction`: the complete stationary and mobile deploy for one player.
  It has a pure, versioned canonical byte representation and SHA-256 hash.
- `Transition`: next public deploy state or exact terminal utility, plus the
  action-phase summary and completeness/backend metadata.
- `CandidateSet`: deterministically ordered `FullAction` values generated only
  from `(PublicState, player, config, support version)`. It must not depend on
  the other player's hidden pending action.
- `SolverResult`: average root strategies for both players, zero-sum value,
  iterations/simulator calls, completion state, selected deterministic action,
  and diagnostics.

## Required interfaces

```python
canonical_state(state, player, *, mirror=False) -> FeatureState
canonical_action(action, player) -> bytes
generate_candidates(state, player, cfg, width, deadline) -> CandidateSet
begin(state) -> NodeId
step_joint(node_id, action_p1, action_p2, cfg) -> Transition
solve_root_matrix(matrix, limits) -> SolverResult
solve_restricted_game(game, limits) -> SolverResult
```

## Invariants

1. Both players use the same actor-canonical code and config-derived stats.
2. A simultaneous turn is represented as P1 action followed by a P2
   information set shared across every hidden P1 action; reveal only after both.
3. Candidate sets and P2 information-set keys are invariant to hidden P1 action.
4. Utilities and nonterminal leaves are finite, antisymmetric, and zero-sum.
5. Hold/bank, a deterministic incremental safe action, and an unprefixed mobile
   attack are forced into every affordable width-3 runtime support before
   deduplication. A distinct current hard-policy action is an optional wider-
   support variant and may not displace those three live slots.
6. No incomplete root matrix or search may override the safe action.
7. All stochastic behavior is derived from an explicit game/turn/solver seed.
8. Runtime remains stdlib plus bundled Rust; model/core failure disables the
   feature and reaches the procedural fallback.

## Ownership

- `core/game/`: mechanics worker only.
- `core/candidates/` and runtime agent glue: integration worker only.
- `core/solvers/`: CFR worker only.
- `tools/ml2/`: ML/Rust worker only.
- `tools/experiments/hybrid_clean/`: verification/data workers only.

Workers may add tests inside their owned subtree. They must not edit existing
`submission/`, `_hard`, `_rnr`, or other algorithm directories.
