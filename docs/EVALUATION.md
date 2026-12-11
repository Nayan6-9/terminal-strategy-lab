# Evaluation and limitations

## Current verification

The main CFR agent's **95 unit tests passed** after reorganizing this public snapshot (Windows, Python 3.13). No new full tournament, broad opponent gate, or pinned-runtime benchmark was performed during publication cleanup.

## Historical evidence

[submission/BEST.md](../project/submission/BEST.md) records v92b improving against the known `dwei_mew1` opponent from 0–2 to 2–0, and records 2–0 outcomes for seeds 1337, 7, 42, and 99. The same document explicitly says the broad zoo gate and pinned single-core benchmark had **not** been rerun for that promotion. These are historical development notes, not freshly reproduced results.

[tools/run_gate.py](../project/tools/run_gate.py) defines a 15-opponent benchmark and tests both player positions. The harness uses engine-reported algorithm names to interpret results. Those external opponents are omitted from this public export; use an independently obtained, authorized collection with `--zoo` to run that benchmark.

The [results directory](../project/results/) and [strategy log](../project/STRATEGY_LOG.md) retain development records. Configurations, versions, seeds, and opponent sets differ between experiments, so their scores should not be combined into one headline win rate.

## What these tests do not establish

- Improved results against opponents used during development do not establish performance on unseen opponents.
- The available benchmark setup does not, by itself, demonstrate a clean held-out opponent evaluation.
- A functioning generator does not establish that all proposed MoE or reinforcement-learning training was executed.
- The source snapshot does not establish an exact official competition placement or participant count. No such result is claimed here.
- Unit tests do not establish the accuracy of every simulator outcome or compliance with a competition's runtime limit.

The most useful reading is the connection between a concrete failure, the resulting strategy change, and the specific test used to check it. Broader claims require separate evidence.
