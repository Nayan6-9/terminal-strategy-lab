# WORK ORDER — Restricted Nash Response / Data-Biased Response decision rule (technique #1)

## Roles
You are the IMPLEMENTATION EXECUTOR. The reviewer is planner/manager + INDEPENDENT
verifier + final judgment. Report HONESTLY with cluster evidence; do NOT self-grade; a clean NEGATIVE
("RNR does not beat the pure-EV matrix game") is a fully acceptable, valuable result — we already
rejected a naive worst-case floor (STRATEGY_LOG #15), so do NOT force a win. Working dir:
`/Users/your-user/Dev/terminal`.

## Background (read first)
- `results/wo_more_techniques.md` §1 (RNR/DBR) — the technique. `STRATEGY_LOG.md` #15 — we already REJECTED
  the FIXED belief-independent floor `s1=(1-λ)EV+λ·min_j` (it hurt monotonically). RNR is the PRINCIPLED
  alternative: instead of a fixed λ blend, solve a tiny per-turn LP that maximizes exploitation of the
  belief `q` SUBJECT TO an explicit security floor, tracing the exploitation-vs-security frontier.
- The ingredients ALREADY EXIST in the agent (`algos/search_v8_l00_hard`):
  - `oracle/search.py` builds the per-turn payoff matrix `M[i,j]` (candidate row i × threat column j) via CRN
    sim; phase-2 commit currently = `matrix_game_score(vals, weights, lambda_floor)` in `oracle/value.py`
    with `lambda_floor≈0`. The threat columns + `belief_weight` (the prior `q`) come from
    `oracle/opponent_model.py::sample_opponents`. That belief `q` and the adversarial column set are the
    two things RNR/DBR needs — they are already computed.

## Target
NEW variant `algos/search_v8_l00_rnr` (copy of `search_v8_l00_hard` — do NOT modify `_hard`, our live
submission). Keep the hardening (never-forfeit boundary, deadlines, config guards, compiled-core fallback).

## Task
Replace the phase-2 (and depth-2) commit rule with an **RNR/DBR decision rule** over the already-built `M`:
1. **RNR (pure-strategy, deterministic default):** among the phase-2 survivor rows, pick the row that
   maximizes belief-weighted EV `Σ_j q_j·M[i,j]` **subject to** a security constraint `min_j M[i,j] ≥ v_sec`,
   where `v_sec = τ · maximin_row_value` (the maximin row = the current safe fallback). Sweep the security
   fraction **τ ∈ {0.0, 0.5, 0.75, 0.9, 1.0}** (τ=0 ⇒ pure best-response-to-belief; τ=1 ⇒ maximin). This is a
   trivial filter+argmax over the small matrix — NO new heavy dependency; do NOT add scipy if it isn't already
   vendored (a 1-line linear scan suffices for the pure-strategy version).
2. **DBR twist (confidence-weighted):** instead of a global τ, weight the security constraint by how much we
   TRUST the belief — e.g. scale τ up early-game / when opponent evidence is thin (few observed waves) and down
   when the opponent is well-identified (the anti-jpaulson gate has latched, or ≥3 consistent waves observed).
   Use the evidence signals already tracked in `opponent_model.py` — do NOT invent new telemetry.
3. Keep it **deterministic** given a fixed seed (needed for the reproducible battery). If you also try a MIXED
   RNR (deploy-time randomized over rows), it MUST be seeded per-turn and reported as a SEPARATE variant — do
   not make the default nondeterministic.
4. NOTHING hardcoded from the config (τ is a strategy knob, not a game stat). Read all unit/econ stats from cfg.

## Acceptance criteria (each with cluster evidence)
1. **No-regression on competition:** `search_v8_l00_rnr` (best τ) vs the elite field {search_v8_l00_hard,
   search_v8_l00_def, search_v7, baseline, jpaulson_edge5, accel_def, owenz_sakura_v4, demen_lam_new4,
   ericxin_horizon3, mymg70_pinkvenom}, competition config, both sides, n≥2, via
   `engine/slurm.py run --cpus 48 --workers 16 --timeout 600`. Must stay **≈ `_hard`'s ~96%** (report the table + job name).
2. **The actual RNR hypothesis — reduced exploitability:** RNR should keep most of the win vs predictable
   scripted bots while REDUCING punishment from an adaptive / misclassified opponent. Test on the setting where
   the belief prior is WRONG: (a) the **off-config transfer metas** (`configs/pc_*.json`, esp. defense-favored &
   richecon, where `_def`/`_hard` over-commit) and/or (b) a **belief-poisoning opponent** you construct (a bot
   that shows one wave then switches lanes/mode to punish a pure best-response). Measure win% + worst-case vs
   `_hard`. RNR is a WIN only if it improves worst-case/off-belief robustness **without** losing >~2% on competition.
3. **τ-frontier reported:** a small table of {τ → competition win%, off-belief/adaptive win%} showing the
   exploitation-vs-security tradeoff, so we can pick the knob (or reject if no τ dominates the pure-EV rule).
4. **Battery-clean:** 0 crashes / 0 timeouts / deterministic under fixed seed (reuse `tools/experiments/audit/`
   probes on `_rnr`); worst-case turn time under 35s with margin (the LP adds negligible cost).

## Verification protocol
Write the final report to **`results/wo_rnr_dbr_report.md`**: the decision-rule diff, the τ-frontier table, the
competition no-regression table + job name, the adaptive/off-belief result, worst-case turn time, and an HONEST
verdict (ADOPT which τ, or REJECT with the data). The reviewer independently re-tallies the cluster jobs + reproduces
the τ-frontier before accepting. Do NOT claim a win the matrix doesn't support.

## Constraints
Write ONLY under `algos/search_v8_l00_rnr/`, `configs/` (only if you must synthesize a belief-poisoning opponent
config), `tools/experiments/`, `results/`, and the report. Do NOT modify `sim/`, `algos/search_v1..v8*` (except
the new `_rnr` copy), or `_hard`/`_def`. Preserve the compiled-core 3-tier fallback + the hardening. Keep upload-clean
(no new heavy deps; a pure-Python linear scan for the RNR filter).
