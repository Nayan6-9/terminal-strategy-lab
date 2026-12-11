# Reviewer guide

1. **Turn orchestration:** [algo_strategy.py](../project/strat_zoo/cfr2_flood/algo_strategy.py) reads the board, assembles plans and threats, evaluates them, and submits a bounded action.
2. **Game-theoretic policy:** [oracle/cfr.py](../project/strat_zoo/cfr2_flood/oracle/cfr.py) implements regret matching and a one-turn CFR+ matrix-game policy. An opponent belief prior can affect the mixture.
3. **Candidate plans and opponent models:** [oracle](../project/strat_zoo/cfr2_flood/oracle/) contains enumeration, defensive responses, opponent modeling, safety checks, and value estimation.
4. **Simulation:** [simlib](../project/strat_zoo/cfr2_flood/simlib/) evaluates action-phase outcomes. Historical simulator validation and limitations are documented in the project notes.
5. **Tests:** [tests](../project/strat_zoo/cfr2_flood/tests/) exercises policy, legality, configuration, and defensive behavior.
6. **Data generation:** [mutant_creator](../project/mutant_creator/) contains the uploaded generator and its usage description. This is separate from evidence that any downstream model was successfully trained.

The latest source and the latest documented promotion are not necessarily the same version. In particular, [submission/BEST.md](../project/submission/BEST.md) describes v92b, while the source commit includes later changes. Do not assign v92b's recorded results to all later versions.
