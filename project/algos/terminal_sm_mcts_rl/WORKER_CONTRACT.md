# terminal_sm_mcts_rl contract

This isolated package is a depth-limited simultaneous-move MCTS/RL research candidate.  It is not a normal-form matrix solver, full-game CFR, full-game GTO, replay imitation policy, or value-only controller.

Its public state and complete joint action semantics come from the vendored immutable `core/game` reference mechanics.  Every MCTS successor must go through `ExactJointModel.step_joint`; no caller may insert an approximate state transition.  Tree reuse requires exact public-state hash plus exact config/support/checkpoint context match.  Incomplete transitions and unresolved terminal ties fail closed.

`core/sm_mcts_rl/mcts.py` owns multi-turn public nodes, Exp3 concurrent selection, exact successor expansion, and signed depth backup.  `learning.py` owns a distinct legal-action policy head and value head.  `selfplay.py` is the only route that manufactures policy labels: labels are search visit distributions over a complete recorded support.  `algo_strategy.py` consumes a checkpoint as search priors/leaf values but falls back to one safe legal action under missing identity, error, or deadline.

The finite action support and depth cap define a restricted game.  Do not call results from it full-game GTO.  Do not substitute an observed replay action, root matrix cell, or value prediction for the stated search/policy target contracts.
