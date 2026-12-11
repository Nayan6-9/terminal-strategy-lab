# WORK ORDER — fix search_v8_l00's defense-favored-config weakness (worst-case robustness)

## Roles
You are the IMPLEMENTATION EXECUTOR. The reviewer is planner/manager + INDEPENDENT verifier.
Implement rigorously, report HONESTLY, do NOT overclaim (whether it "fixed" the weakness is the reviewer's call
from cluster data). Working dir: `/Users/your-user/Dev/terminal`.

## Engineering intent (the diagnosed weakness)
`search_v8_l00` (the matrix-game champion, #1 at 100% on competition) **collapses on the defense-favored config**
`configs/pc_defense.json` — 40% vs `search_v7`'s 95% (`STRATEGY_LOG.md` #17). Hypothesis: the aggressive
EV-maximizing matrix-game **over-commits offense** that a buffed defense (turret dmg 8/range 3.0, walls 100/300)
punishes — it keeps firing shielded cannons into a fortress that eats them, and/or under-values its own defense.
Goal: improve v8_l00 on defense-favored/high-defense configs WITHOUT losing competition-config dominance. Because
the sim is config-driven and exact, the fix is likely in the **commit discipline / value weighting**, not the sim:
the EV should already see that attacks die into buffed turrets — so either the threat/plan set lacks a strong-enough
defensive line for the ENEMY (so our attacks are over-valued), or our commit threshold is too aggressive.

## Read first
- `algos/search_v8_l00/oracle/{search,enumerator,value,opponent_model,params}.py` — the matrix-game planner + value fn.
- `docs/elite_analysis.md`, `configs/pc_defense.json` vs `configs/competition.json` (the buffed-defense deltas).
- Diagnose EMPIRICALLY first: run `python3 engine/harness.py run algos/search_v8_l00 algos/zoo/accel_def --config configs/pc_defense.json`
  (and vs jpaulson) and inspect with `python3 tools/viz.py <replay> --breaches` / `--turn N`: is v8_l00 wasting MP on
  doomed cannons? losing the defensive race? Report what you SEE before changing anything.

## Task
1. Copy `algos/search_v8_l00` → `algos/search_v8_l00_def`.
2. Based on the diagnosis, apply a CONFIG-RELATIVE fix (no hardcoded stats) — likely one or more of:
   (a) raise the attack-commit bar when the config's turret/wall strength is high relative to our mobiles (so we bank
   instead of feeding a fortress); (b) ensure the enemy's predicted DEFENSE in the payoff matrix reflects the buffed
   turret dmg/range (so doomed attacks score correctly-bad and banking wins the argmax); (c) shift value weight toward
   our own structure survival when the config favors defense. Expose any new knob config-relatively in `params.json`.

## Acceptance criteria (ALL; each with evidence)
1. **pc_defense improves:** `search_v8_l00_def` on `configs/pc_defense.json` reaches **≥60%** (up from v8_l00's 40%)
   vs the field {search_v8_l00, search_v7, baseline, jpaulson_edge5, accel_def}, both sides, n=2 — ideally approaching v7's 95%.
2. **Competition NOT regressed:** on `configs/competition.json`, `_def` keeps **≥95%** vs the same field (near v8_l00's 100%).
3. Report the FULL 5-config table (`_def` vs `v8_l00` vs `v7`) with mean + worst-case, via `engine/slurm.py run --cpus 48 --workers 16 --timeout 600`.

## Verification protocol
- Write the final report to **`results/wo_v8_defense_report.md`**: the empirical diagnosis (with replay evidence), the
  fix you applied, the cluster job name(s), and an HONEST self-assessment (did pc_defense improve? at what cost to
  competition? any config where it got worse?). Do NOT claim the weakness is "fixed" — the reviewer judges the cluster table.

## Constraints
Write ONLY under `algos/search_v8_l00_def/`, `tools/experiments/v8def/`, `results/`, and the report. Do NOT modify
`sim/` or `algos/search_v1..v8*` (except the new `_def` copy). Preserve never-crash, time-safety, compiled core, config-relative.
