# Terminal Strategy Lab

Team-developed algorithms, simulation tools, and experiments for the Terminal programming game. This public snapshot organizes the team's development repository for code review, with external opponent implementations excluded.

The main agent uses a small, simulated payoff matrix to compare deployment plans against modeled threats. A one-turn CFR+ solver produces a mixed policy; defensive rules and time limits keep decisions legal and bounded. This is a practical approximation, not a solver for the full game's equilibrium.

## Start here

| Read | Purpose |
| --- | --- |
| [Reviewer guide](docs/REVIEWER_GUIDE.md) | A short route through the implementation |
| [Contributions and provenance](docs/CONTRIBUTIONS.md) | Team credits, Nayan's documented contributions |
| [Evaluation notes](docs/EVALUATION.md) | What the recorded tests establish and their limits |
| [Main agent](project/strat_zoo/cfr2_flood/) | Latest main strategy source in this snapshot |
| [Mutant generator](project/mutant_creator/) | Parameterized strategy variants and replay generation tooling |
| [Earlier variants](project/variants/) | Uploaded experimental packages |

## Run the core unit tests

Use Python 3.11 or later. The core suite uses Python's standard-library `unittest` runner:

```sh
cd project
python -m unittest discover -s strat_zoo/cfr2_flood/tests -v
```

The reorganized snapshot passed **95 tests** on Windows with Python 3.13. Unit tests check implementation behavior; they do not establish tournament strength.

Game matches use the included Java engine and shell launchers. Use Linux, macOS, or WSL with Java installed. Optional training and compiled-simulator components have additional dependencies; consult their local documentation. Historical zoo benchmark commands require an independently supplied opponent collection, because this public repository deliberately contains no bundled external opponent bots.

## Layout

```text
docs/                  Reviewer-facing documentation
project/
  strat_zoo/           Team strategy families, including the main CFR agent
  mutant_creator/      Mutant/replay generator
  variants/            Uploaded experimental variants
  algos/               Earlier team agents and experiments
  sim/, engine/        Simulation and evaluation infrastructure
  tools/, training/    Analysis and training utilities
  submission/          Historical promoted/package snapshots
  results/             Retained development outputs
  docs/, aegis_docs/   Historical technical notes and work orders
```

Internal project paths were retained under `project/` so existing imports remain usable. Historical notes may describe incomplete plans, removed external opponents, or environment-specific workflows. They are development records rather than a promise that every archived command runs unchanged.

## Provenance and publication scope

Based on team source commit `98c2f7327236058e53193421894503d120114647` from `TigerCodeHub/TerminalAlgo2026`. The public repository starts with a curated snapshot; the original private history has not been published. See [publication notes](docs/PUBLICATION.md) for exclusions.

This is a collaborative project, not a claim of sole authorship by any one team member. The Terminal starter kit, `gamelib`, and game engine are Correlation One dependencies, not team inventions. Their existing [license notice](License.md) is preserved; no new blanket MIT license is asserted for this repository.
