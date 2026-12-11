# WORK ORDER — make the anti-jpaulson detector CONFIG-RELATIVE (fix off-config false-positives)

## Roles
You are the IMPLEMENTATION EXECUTOR. The reviewer is planner/manager + INDEPENDENT verifier.
Implement rigorously, report HONESTLY, do NOT overclaim (a claim that "it's robust now" is decided by
the reviewer from cluster data, not you). Working dir: `/Users/your-user/Dev/terminal`.

## Engineering intent (the diagnosed bug)
`search_v5`'s (inherited by v7 and v8_l00) anti-jpaulson counter uses a detector with **ABSOLUTE thresholds**
(≈ upgraded-structures ≥6, turrets ≥8, supports ≥2, MP-sawtooth dumps ≥2). On the competition config jpaulson
*just* trips these; but in **looser/richer economies** ordinary dense bots blow past them (e.g. up=26, tur=20,
dumps=8 — a 5-MP "dump" is trivial when MP is abundant), so the detector FALSE-POSITIVES off-config, firing the
competition-tuned interceptor screen where it doesn't belong. This cost off-config performance (v7 starter/defense;
v8_l00 too — `STRATEGY_LOG.md` #11/#17). Fix: make the detection bars **config-RELATIVE** (scale by the economy —
expected structure counts given SP income, and "dump" as a fraction of the opponent's projected MP), **calibrated
to reproduce the competition-config trip values** so the competition specificity (0 field false-positives) is preserved.

## Read first
- `algos/search_v8_l00/algo_strategy.py` — `_update_jpaulson_detection` (the ABSOLUTE bars) + `_anti_cannon_turn` + the `jpaulson` param namespace in `oracle/params.json`/`params.py`. (v8_l00 is the PRIMARY submission; fix its detector.)
- `docs/elite_analysis.md` (jpaulson archetype), `configs/{competition,starter,pc_noshield,pc_richecon,pc_defense}.json`, `engine/gameconfig.py` (read config-derived quantities: SP income, MP income, structure costs).

## Task
1. Copy `algos/search_v8_l00` → `algos/search_v8_l00_cr`.
2. In `_update_jpaulson_detection`, replace the absolute thresholds with config-relative ones (read the config at
   `on_game_start`): e.g. density bars as a fraction of "how many upgraded structures the SP economy can afford by
   this turn", and the MP-sawtooth "dump" as a fraction of the opponent's PROJECTED MP (use the config's MP income
   + decay, like `gameconfig.project_mp`). Calibrate so the bars reproduce the SAME trip decision on the competition
   config that the current absolute bars produce (verify: it still latches vs jpaulson on competition, still 0 field FPs).
3. Expose the new relative coefficients in `oracle/params.json` (the `jpaulson` namespace).

## Acceptance criteria (ALL; each with evidence)
1. **Competition specificity preserved:** on `configs/competition.json`, `search_v8_l00_cr` still beats `jpaulson_edge5`
   (report the score) AND the gate fires ONLY vs jpaulson, 0/field false-positives (audit the gate-fire counts vs a
   few field bots). It must NOT regress the competition standing vs plain v8_l00.
2. **Off-config false-positives DROP:** across the 5 configs, report the per-config gate-fire count vs non-jpaulson
   bots (should be ~0 everywhere now, vs the current v8_l00 which false-fires in loose/rich economies).
3. **Worst-case config win% improves (or at least does not regress):** run `search_v8_l00_cr` vs `search_v8_l00`,
   `search_v7`, `baseline`, `jpaulson_edge5`, `accel_def` across all 5 configs (both sides, n=2) via
   `engine/slurm.py run --cpus 48 --workers 16 --timeout 600`. Report the per-config table + mean + worst-case for
   `_cr` vs plain `v8_l00`. HYPOTHESIS: `_cr` keeps competition (~100%) and improves the weak configs (starter/defense).

## Verification protocol
- Write the final report to **`results/wo_detector_configrel_report.md`**: what you changed (the config-relative
  formula + calibration), the competition specificity evidence, the per-config gate-fire audit, the cluster job
  name(s), and an HONEST self-assessment. Do NOT claim it's "more robust" — that's the reviewer's call from the cluster table.

## Constraints
Write ONLY under `algos/search_v8_l00_cr/`, `tools/experiments/detector/`, `results/`, and the report. Do NOT modify
`sim/` or `algos/search_v1..v8*` (except the new `_cr` copy). Preserve never-crash, time-safety, compiled core, config-relative.
