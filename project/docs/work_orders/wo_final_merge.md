# WORK ORDER — final merge: `search_v8_l00_def` (champion) + `_cr`'s config-relative detector = `search_v9`

## Roles
You are the IMPLEMENTATION EXECUTOR. The reviewer is planner/manager + INDEPENDENT verifier +
final judgment. Implement rigorously, report HONESTLY; do NOT claim it's the best — the reviewer decides from
the cluster tables. Working dir: `/Users/your-user/Dev/terminal`.

## Context (two independently-validated variants to merge)
- **`algos/search_v8_l00_def`** = our NEW #1 (competition 96.3%, beats v8_l00 h2h 4-2, v7 6-0; fixes the pc_defense
  weakness 40→80%; highest cross-config mean 68%). Its change vs `search_v8_l00` = a config-relative **defense-bias**
  branch (`oracle/defense_bias.py` + hooks in `oracle/{search,opponent_model,value,params}.py`) that switches to
  v7-style high-defense commit discipline when the config favors defense.
- **`algos/search_v8_l00_cr`** = a config-relative **anti-jpaulson DETECTOR** fix (in `algo_strategy.py`
  `_update_jpaulson_detection` + `oracle/params.json` `jpaulson` namespace) that eliminated off-config detector
  false-positives (10/50→0/50) while preserving competition specificity. (Standalone it was a strength wash — it lost
  pc_richecon because the OLD false-positive accidentally helped there; but `_def` already handles richecon via the
  defense-bias, so the clean detector may merge WITHOUT that regression — that is the hypothesis to test.)

## Task
1. Copy `algos/search_v8_l00_def` → `algos/search_v9`.
2. Port `_cr`'s **config-relative detector** into it: replace `search_v9`'s `_update_jpaulson_detection` (the ABSOLUTE
   bars inherited from v8_l00) with `_cr`'s config-relative version (SP-budget-relative density bars + projected-MP
   sawtooth), and bring over `_cr`'s `jpaulson` detector coefficients in `oracle/params.json`. Keep `_def`'s
   defense-bias branch UNCHANGED. Diff `_cr` vs `v8_l00` to isolate exactly the detector delta, then apply it on `_def`.

## Acceptance criteria (ALL; each with evidence — submit the cluster jobs + report names)
1. **Competition not regressed:** `search_v9` vs the FULL elite field {search_v8_l00_def, search_v8_l00, search_v7,
   baseline, jpaulson_edge5, accel_def, owenz_sakura_v4, demen_lam_new4, ericxin_horizon3, mymg70_pinkvenom},
   competition config, both sides, n=2 — v9 must stay top-tier (≥~90%) and still **beat jpaulson_edge5**. Gate audit:
   the detector fires ONLY vs jpaulson on competition (0 field false-positives).
2. **Off-config detector false-fires ≈ 0** across the 5 configs (the `_cr` win), AND
3. **Config-robustness kept:** `search_v9` vs {search_v8_l00_def, search_v7, baseline, jpaulson_edge5, accel_def} across
   all 5 configs (both sides, n=2) — v9's mean should be ≥ `_def`'s ~68% and it must NOT reintroduce a pc_richecon
   regression (the whole point of merging onto `_def`). Report the per-config table for v9 vs `_def`.
   Submit via `engine/slurm.py run --cpus 48 --workers 16 --timeout 600`.

## Verification protocol
- Write the final report to **`results/wo_final_merge_report.md`**: the exact detector delta ported, the competition
  standing + gate audit, the 5-config table (v9 vs `_def`), the cluster job name(s) + collect commands, and an HONEST
  self-assessment. Do NOT claim v9 > `_def` — the reviewer judges from the tables (v9 is adopted only if it keeps `_def`'s
  strength AND adds the 0-false-positive detector with no net regression).

## Constraints
Write ONLY under `algos/search_v9/`, `tools/experiments/finalmerge/`, `results/`, and the report. Do NOT modify `sim/`
or `algos/search_v1..v8*` (except the new `search_v9` copy). Preserve never-crash, time-safety, compiled core, config-relative.
