# WORK ORDER — Frankenstein composite heuristic (+ the base hand-heuristic template)

## Roles
You are the IMPLEMENTATION EXECUTOR. The reviewer is planner + INDEPENDENT verifier
(runs the harness; you do NOT self-grade). Read `strat_zoo/SPEC.md` FIRST. Working dir:
`/Users/your-user/Dev/terminal`. Target: `strat_zoo/frankenstein/`.

## Task
Build a strong **search-free hand-heuristic** agent by distilling the best ideas from the OSS/zoo bots
into one coherent, config-relative, tunable policy — and structure it as the reusable BASE TEMPLATE for
hand-heuristics.

Mine the actual code of these zoo bots (`algos/zoo/`) and pick the strongest, composable ideas:
- **jpaulson_edge5 / jpaulson_main** — static funnel fortress + shielded-scout "cannon" + MP-banking.
- **lostkids_2l** — symmetric arc funnel + MP-threshold edge-sealing + weaker-side attack.
- **pangdx_funnel_midwest / midwest_funnel** — maze/funnel routing that channels + forces self-destructs.
- **demen_lam_new4 / mymg70_pinkvenom** — economy (Support/shield) curves + adaptive mode-switch on breach.
- **accel_def** — tiered V-funnel + interceptor plug vs rushes.
Plus our own **config-relative defense-bias** (see `algos/search_v8_l00_hard5/oracle/defense_bias.py`) and
the corner-seal + gate ideas.

Compose into ONE policy with clear, documented **phases/knobs** (a `params.json`): opening fortress
geometry (config-relative, mirror both flanks), upgrade-timing, MP-bank-then-cannon offense with a
commit threshold, an interceptor screen vs detected rushes, and breach-reactive patching. Everything
read from cfg (never hardcode stats). No search / no sim needed — pure heuristic.

Then generalize the structure into **`strat_zoo/template/`**: the same skeleton with the knobs exposed
and a `README.md` documenting the optimization patterns (which knobs to sweep, common failure modes,
how to add a phase) so a teammate can fork it into a new heuristic quickly.

## Acceptance (evidence)
1. `strat_zoo/frankenstein/` runs in the real engine (run.sh + gamelib), 0 crashes/timeouts, legal moves,
   p99 turn time < 1s (it's heuristic), deterministic.
2. Beats `algos/baseline` and `algos/starter` decisively on competition config, both sides; report win%
   vs {baseline, starter, jpaulson_edge5, search_v8_l00_hard5}. Honest if it loses the strong ones.
3. `strat_zoo/template/` is a clean, documented fork-able skeleton (README with the knob/optimization guide).

## Report → `strat_zoo/results/frankenstein_report.md`: which ideas from which bots, the knob list, the eval table.
## Constraints: write ONLY under `strat_zoo/frankenstein/`, `strat_zoo/template/`, `strat_zoo/results/`. Don't touch `sim/`, `engine/`, `algos/`.
