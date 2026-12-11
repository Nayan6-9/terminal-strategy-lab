# Pressure Relay

Pressure Relay is a deterministic, deployable Terminal strategy aimed at the
30 HP / 40 SP / 5 MP event configuration while remaining driven by the config
it receives at runtime.

Its real behavior is deliberately simple:

- It spends the opening SP on paired corner anchors plus a shallow central
  catch line, then adds offensive supports and extra depth from later income.
- Turn 0 is a two-route scout probe. Later attacks bank MP for larger bursts,
  score legal spawn routes with the official pathfinder and observed turret
  exposure, and repeat a route only after its units have actually breached.
- It uses a small demolisher component only when the observed wall/support
  population offers real structure targets and is not dwarfed by turret count.
- It records exact friendly mobile spawn IDs and breach events, so lane success
  is measured rather than inferred from a label. Enemy breaches add decaying
  heat to the left, center, or right defensive region and buy region-specific
  walls/turrets. Interceptors are reserved for a proven leak plus banked enemy MP.

There is no search, simulator rollout, payoff matrix, CFR, ML model, or random
choice. Route probing is bounded to ten fixed legal edge candidates and the
per-turn optional-work deadline is capped at 0.8 seconds. `submit_turn` runs in
a `finally` block, with an empty-turn protocol fallback if state construction
or submission fails.

The bundled `gamelib` is copied unchanged from this repository's non-Flint
`algos/baseline` starter library. The strategy code is original to this folder;
local policies and user replays were consulted only for API/event semantics and
for the observed importance of repeated corner-ending scout waves.

Run a local match from the starter-kit directory, for example:

```sh
python3 scripts/run_match.py ../algos/rescue_strat_pressure ../algos/baseline
```

This README makes no win-rate or ladder-strength claim. Smoke matches establish
protocol safety, both-seat operation, and basic behavior, not broad quality.

## Focused smoke evidence

The final code was run on 2026-07-15 against `algos/baseline` with the
starter-kit `game-configs.json`, once per seat. Both deterministic matches ended
on turn 23 with Pressure Relay winning 31 breaches to 21. The engine reported no
crash or timeout in either seat; cumulative strategy compute was 817 ms as P1
and 813 ms as P2, and the largest reported turn time was 43/44 ms. Each run
actually deployed 80 scouts, 18 demolishers, and 3 post-leak interceptors.

`python3 -m unittest gamelib.tests` also passes all 8 bundled library tests, and
`ruff check algo_strategy.py` reports no strategy-code issues. These are narrow
local checks against one baseline, not an estimate of performance against the
field.
