# Terminal SoG/MoE — research only

This package is an honest, depth-limited restricted-game adaptation of Student of Games. It is not full-game GTO and is not an upload candidate until a trained checkpoint completes deterministic package and cluster evaluations.

At a public pre-deploy state, both players receive their legal restricted supports before any action resolves. Root rows are legality-resolved own ordered `Prepared` operation streams; root columns are opponent mobile-threat macros over an explicitly documented inherited-defense abstraction. A joint root cell is resolved through the real action-phase simulator. Its public post-action state grows a finite continuation tree with simultaneous `{bank, upgrade-turret, scout}` operation actions. P2's information-set key contains only the resolved public state and its support version, never P1's pending action.

`oracle/sog_moe.py` runs synchronous CFR+ on this tree. Its regret increment is opponent-reach weighted counterfactual action value minus node value; policy/value/advantage labels are emitted only after a complete tree and solve. A replay WDL record is rejected as a policy or CFR-advantage target.

`oracle/sog_moe_runtime.py` consumes a strict stdlib JSON checkpoint with multiple learned policy/value/advantage experts and a trainable softmax gate. The gate seeds legal root regrets and mixes leaf values; it cannot add, remove, or serialize actions. It reports expert usage, entropy, and load-balance diagnostics. `tools/experiments/terminal_sog_moe/train.py --architecture dense` supplies the no-routing, equal-parameter-count dense ablation.

All unit statistics, costs, income, affordability, and timing are read from the live configuration. The default planning limit is 3.75 seconds, preserving reserve below the 5-second soft and 35-second hard boundaries. Any missing checkpoint, malformed transition, incomplete support/tree, or deadline commits the legal `fortress+hold` safe row rather than an old shallow matrix result.

Limitations: the root opponent support is a constrained threat/action abstraction, continuations contain only three operation schemas, and depth/caps are finite. Report results as a depth-limited restricted-game search, never as full-game equilibrium play.
