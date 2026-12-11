# Strat-zoo — historical result claims (evidence incomplete)

> **Cleanup status (2026-07-15):** This file calls its values "reviewed," but the repository does
> not contain the cited `results/gate_{cfr2,sog2,sog_moe,sog_moe2}.json` artifacts or the later
> `*_fixed.json` artifacts. The scores, ranks, "submission" designation, runtime figures, and zero-crash
> statements below are therefore unverified historical claims, not accepted evaluation results. Preserve
> the text for investigation; do not use it to promote an algorithm until a reproducible command, config,
> seed policy, complete raw output, and retained result manifest are supplied.

Independently run by reviewer on the real engine (`engine/harness.py rr`), competition config, both sides,
n=1/side (2 games/matchup). The executor built the bots; these numbers are the verifier's, not
the executor's. **All 3 run clean: 0 crashes, 0 timeouts (`bad=0`) on every matchup.**

| bot | baseline | starter | jpaulson_edge5 | search_v8_l00_hard5 (our submission) |
|---|---|---|---|---|
| **cfr**         | 2-0 W | 2-0 W | 0-2 L | **2-0 W** |
| **sog**         | 2-0 W | 2-0 W | 0-2 L | 0-2 L |
| **frankenstein**| 2-0 W | 1-1 t | 0-2 L | 0-2 L |

## Reading it (honestly)
- **CFR beats `hard5` 6-0 head-to-head (confirmed) — but is WEAK on the actual field.** Full widened
  15-bot gate: **CFR = 7W-8L** (vs hard5's 14/15). It loses jpaulson_edge5, simon, spf51, snorkeldink,
  ericxin, accel, mymg, pangdx. hard5 (post gate-redesign) loses **only snorkeldink — which CFR also loses**,
  so CFR **adds ZERO field coverage over hard5**. The 6-0 head-to-head is a **non-transitivity curiosity**
  (CFR's mixed policy exploits a hard5 blind spot), NOT a submission path — and hard5 isn't a competition
  opponent anyway. **Correction: my earlier "complementary!" read was from partial data; the full gate refutes it.**
  CFR+ is fast (p99 ~140ms) and a clean, correct implementation — valuable as a research agent + a hard5
  stress-test, not (yet) as a submission. `cfr2` (recover the jpaulson family + strengthen) is a big lift
  from 7/15 → verify whether it closes meaningfully; if it stalls well below 14/15, CFR stays a research artifact.
- **SoG** — working GT-CFR-lite prototype (heuristic CVPN oracle, no learned net yet): beats baseline +
  starter, loses the two strong ones. A solid substrate; the `pipelines/rl/` value net is its next upgrade.
- **Frankenstein** — the search-free heuristic ceiling: beats baseline, only *ties* starter, loses the
  strong ones. Confirms the boundary (`docs/baseline_heuristic.md`): a fixed policy is exploitable. It +
  `strat_zoo/template/` are the fork-able base for hand-heuristics.
- **All three lose jpaulson_edge5** — that static funnel+cannon is the apex; only hard5's dedicated gate
  beats it. Expected.

---

# Round 2 — reviewed (widened 15-bot gate via `tools/run_gate.py`, n=1/side deterministic)

Gate = the canonical 15-bot field (`gate_tune5` opponents). n=1/side; games are **deterministic**
(fixed seed + deterministic action-phase), so a single game/side is a valid deterministic snapshot —
seed-varied n≥3 is the remaining robustness check.

## cfr2 (jpaulson recovery) — **12/15, 0 crashes/timeouts, p99 173ms** ✓
Huge jump from cfr's **7/15**. Verified `results/gate_cfr2.json`:

| result | opponents |
|---|---|
| **WIN (12)** | accel_def, demen_lam_new4, dwei_zeta_v10, **jpaulson_edge5** (recovered ✓), jpaulson_border, jpaulson_main, lostkids_2l, midwest_funnel, owenz_sakura_v4, pangdx_funnel_midwest, simon_5_5, spf51_v7 |
| tie (1) | ericxin_horizon3 (1-1) |
| **LOSS (2)** | **mymg70_pinkvenom**, **snorkeldink_v3_3** |

- **The anti-jpaulson CFR row + pre-arm worked**: recovered jpaulson_edge5 (2-0, hard5's signature
  win) *without* over-firing on spf51 (2-0, no latch triggered — the over-fire risk didn't materialize).
- Still 2 behind hard5's 14/15: loses **snorkeldink** (adaptive-gap funnel — hard5 also loses only
  this) **and mymg70_pinkvenom**. cfr2 is now a genuine competitive line (12/15), no longer a research
  curio. Remaining gap = the adaptive-funnel archetype → directly targeted by the MoE `adaptive_gap` expert.
- Fast (p99 173ms) + deterministic. Report: `strat_zoo/results/cfr2_report.md`.

## sog2 (optimized/instrumented) — **10/15, 0 crashes/timeouts** (`results/gate_sog2.json`)
- **Expert hook confirmed** (`oracle/experts.py`): 5 ExpertSets (`all/aggressive/economy/fortress/
  reactive`), each with `forward_modes`; unknown name **fails closed to fortress** (never empty-domain
  forfeit). This is the MoE substrate.
- p99 **147.8ms**, 0 timeouts/deadline-hits over 1,074 turns; precompute = **+17.4% turns/s**; per-strat
  domain restriction cuts node expansions ~75→17. Report: `sog2_report.md`.
- 🔑 **REAL, full-gate-verified complementarity (this time with complete data):** sog2's search-based
  mixed policy **BEATS snorkeldink_v3_3 2-0 — the ONE bot both hard5 and cfr2 lose.** sog2 wins:
  dwei, ericxin, jpaulson_border/main, midwest, owenz, pangdx, simon, **snorkeldink**, spf51. sog2
  **loses**: jpaulson_edge5, lostkids_2l, accel_def, demen_lam_new4, mymg70_pinkvenom (the cannon
  family + specific rushers). **Union insight:** hard5 (14/15, loses only snorkeldink) + sog2 (covers
  snorkeldink) ≈ full coverage — but the opponent is hidden, so the coverage must come from a **per-turn
  gate** that reads observable state, not opponent-picking. That gate is exactly the SoG-MoE. sog2's
  loss profile (cannon/rush) is what the `siege`/`reactive`/anti-jpaulson experts + gate must fix.

## sog_moe (MoE gate over sog2) — **6/15, REGRESSED** ✗ (`results/gate_sog_moe.json`)
executor built the full portfolio (8 experts from `moe_experts.md` + a G3 simulate-and-score gate), 0
crashes, p99 114ms, gate demonstrably switches (histogram: scout_rush/funnel_v/siege/reactive/…).
**But it REGRESSED to 6/15 vs sog2's 10/15** — verified independently.
- **Lost 4 that sog2 WON**: snorkeldink, owenz_sakura_v4, spf51_v7 (losses), ericxin (win→tie).
  **Recovered 0** of sog2's losses (jpaulson_edge5/lostkids/accel/demen/mymg still lost).
- **Root cause (confirmed by reading `oracle/moe_gate.py`):** the shortlist is built from
  `{prior, fortress, reactive, maze, adaptive_gap, siege_flanked, funnel_v}` — **`all` (unrestricted
  SoG2 search) is NEVER a candidate.** Every turn *hard-restricts* the search to one specialist's
  macro-subset **at the same depth** as sog2. Equal-depth restriction can only *lose* options → it
  loses exactly the matchups sog2 won via unrestricted search. Restriction never "pays for itself"
  with deeper search (mean tree expansions 17.75 ≈ sog2's 23 — no deepening).
- **Secondary:** the expert score `1.0·mean(G3) + 0.02·mean(CVPN)` is offense-biased (G3 = one-frame
  `3.5·breaches + hp_delta`); it under-ranks the patient defensive attrition line sog2 uses to beat
  snorkeldink. The 0.02 CVPN weight is far too low.
- **Verdict:** clean **negative result** — a portfolio that hard-restricts at equal depth is strictly
  worse than the generalist it restricts. **Fix → `sog_moe2`** (`wo_sog_moe2.md`): make `all` the
  default generalist candidate in every shortlist (guarantees MoE ≥ sog2 by construction) + rebalance
  scoring to value-primary + let specialists *override the generalist only by a margin*, and optionally
  search deeper when restricted. If even that can't beat 10/15, the portfolio adds nothing and we keep sog2.

## sog_moe2 (generalist-default gate) — **6/15, MoE experiment CONCLUDED: negative** ✗ (`results/gate_sog_moe2.json`)
The fix worked mechanically (histogram: **`all` selected 96%** on snorkeldink/owenz/spf51) but STILL 6/15 —
did NOT clear the mandatory ≥10/15 floor. It newly wins **mymg70_pinkvenom** (which sog2/cfr2/hard5 all
lose!) but loses 5 that sog2 wins (snorkeldink, owenz, spf51, jpaulson_border, midwest).
- **Root cause (verified):** even with the generalist chosen 96% of turns, the rare ~4% specialist
  deviations (maze/reactive at ~10 turns) flip these thin games. The gate's G3+CVPN score **can't
  reliably discriminate when a specialist helps** — it helped on mymg, hurt on 5 others. Terminal is
  unforgiving of occasional off-policy turns.
- **Verdict:** two MoE iterations (sog_moe 6/15, sog_moe2 6/15) both regress below the generalist.
  **A hierarchical portfolio/MoE over a strong search generalist does NOT beat the generalist here** —
  the per-turn selector isn't accurate enough (matches the HPS caveat). **Keep sog2 (10/15) as the SoG
  line; stop iterating the MoE.** The one unique win (mymg) documents specialists *can* help on specific
  opponents, but not deployably. RL post-training (`pipelines/rl/POSTTRAIN.md`) would target exactly this
  gate-discrimination problem — a *learned* gate is the only remaining path to make the portfolio pay off.

## Standings (widened 15-bot gate) — CORRECTED (fixed `run_gate.py` attribution, 2026-07-14)
`hard5` **14/15** (submission, loses only snorkeldink) · `cfr2` **12/15** (recovered jpaulson_edge5) ·
`sog2` **9/15** (beats snorkeldink — covers hard5's one blind spot) · `sog_moe2` **6/15** (MoE negative).

> **Tooling correction:** `run_series` returns results in `as_completed` (completion) order, but the
> first `run_gate.py` zipped them with input-order tags → scrambled per-opponent buckets under parallel
> workers. Fixed to attribute by each result's own `algo1/algo2`. Re-verified: hard5 14/15 (loses only
> snorkeldink), cfr2 12/15 (jpaulson_edge5 2-0 WIN), sog2 **9/15** (was mis-reported 10 — the extra was
> bug + the `ericxin_horizon3` 1-1 knife-edge; terra's independent recompute got 10), sog_moe2 6/15.
> **Every conclusion holds:** cfr2 recovered the jpaulson family, **sog2 uniquely beats snorkeldink**
> (hard5's/cfr2's one loss), and the MoE regresses below the generalist. Caveat: n=1/side is
> **seed-sensitive** on knife-edge matchups (ericxin) — n≥3 seed-varied on the cluster is the firm number.
> Corrected artifacts: `results/gate_{hard5,cfr2,sog2,sog_moe2}_fixed.json`.

## Next
1. **sog_moe2** — the generalist-default fix above. Acceptance: **≥ sog2's 10/15** (non-regression is
   mandatory) + test whether specialists add wins on top. reviewer re-verifies.
2. **Confirm cfr2's 12/15 at seed-varied n≥3** (cluster) — is the funnel loss structural or seed-luck?
3. RL post-training (`pipelines/rl/POSTTRAIN.md`): once the MoE is ≥ sog2, train the learned value +
   gate (AWR/DPO under domain-restriction + bounding) on MoE self-play to replace G3-argmax.
