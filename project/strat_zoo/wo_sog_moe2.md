# WORK ORDER — sog_moe2: fix the MoE regression (generalist-default gate) → strat_zoo/sog_moe2

## Roles
The reviewer is planner + INDEPENDENT verifier (runs
`tools/run_gate.py strat_zoo/sog_moe2`; you do NOT self-grade). Read **`strat_zoo/RESULTS.md` (the
sog_moe section — the diagnosis)**, `strat_zoo/results/sog_moe_report.md`, and
`strat_zoo/sog_moe/oracle/moe_gate.py` FIRST. Working dir `/Users/your-user/Dev/terminal`. Target:
**`strat_zoo/sog_moe2/`** (copy `strat_zoo/sog_moe/` first; leave `sog_moe/` untouched).

## The problem (verified by the reviewer on the widened 15-bot gate)
`sog_moe` **regressed to 6/15** vs the `sog2` baseline's **10/15**. It lost snorkeldink_v3_3,
owenz_sakura_v4, spf51_v7 (all sog2 WINS) and recovered NONE of sog2's losses. **Root cause:** the gate
shortlist (`oracle/moe_gate.py:decide`) never includes `all` — it hard-restricts every turn to one
specialist's macro-subset **at the same search depth** as sog2. Equal-depth restriction only *loses*
options, so it loses the matchups sog2 won with unrestricted search. Secondary: expert score
`1.0·mean(G3) + 0.02·mean(CVPN)` is offense-biased and under-ranks the patient defensive line that
beats snorkeldink (CVPN weight 0.02 is far too low).

## Task — make the MoE ≥ sog2 by construction, then let specialists earn wins on top
1. **`all` generalist as the default candidate.** Add `all` (the unrestricted SoG2 search domain) to
   **every** shortlist as the baseline. The gate scores it with the same shared-rollout machinery as
   the specialists. This alone guarantees `sog_moe2 ≥ sog2` because the gate can always choose to *be*
   sog2. `all` must be scoreable in the G3 loop (its "plan" = the full unrestricted search's chosen row).
2. **Value-primary scoring + margin override (hysteresis).** Rebalance the expert score so the search's
   own **value estimate is primary**, not the one-frame breach bonus — e.g.
   `score = mean(CVPN_value) + w_g3·mean(G3)` with `w_g3` small (G3 as tiebreak, not driver). Then a
   **specialist overrides the generalist `all` only if its score exceeds `all`'s by a margin `δ`**
   (config knob, default a few % of the value scale). Ties/near-ties → stay on `all`. This stops
   offense-biased noise from pushing us off the winning generalist line (the snorkeldink failure).
3. **(Optional but preferred) deepen-on-restrict.** When a specialist IS chosen, spend the branching
   savings on MORE rollouts / one extra ply **within that domain** (anytime, same deadline), so a
   specialist can find lines the generalist's shallow full search misses — this is what can make the
   portfolio *beat* sog2 rather than merely equal it. Expose depth/rollout knobs per-domain in params.
4. Keep everything else: determinism (fixed seed), never-forfeit fortress fallback, never-TLE
   (monotonic + alarm reserve), per-turn `[sog_moe] GATE`/`METRIC` telemetry. Config-relative, no
   hardcoded stats (reuse `revalidate(cfg)`).

## Acceptance (the reviewer verifies via `tools/run_gate.py strat_zoo/sog_moe2`, widened 15-bot gate)
- **MANDATORY floor: `sog_moe2` wins ≥ 10/15** (must NOT regress below sog2). 0 crashes/timeouts,
  **p99 < 8s**. Report the full per-opponent table.
- Report whether specialists add **net** wins over the pure generalist: the per-turn chosen-expert
  histogram must show `all` chosen on the matchups sog2 wins (snorkeldink/owenz/spf51) and specialists
  chosen only where they help. **Honest if the portfolio adds nothing over sog2** (then `all`-always is
  the right answer and we keep sog2) — say so explicitly with the evidence.

## Report → `strat_zoo/results/sog_moe2_report.md`: the shortlist/scoring diff vs sog_moe, the
per-opponent gate table, the chosen-expert histogram on snorkeldink/owenz/spf51 (confirming `all`),
latency, and the honest verdict (does the portfolio beat sog2, or just tie it via the generalist?).
## Constraints: write ONLY under `strat_zoo/sog_moe2/`, `strat_zoo/results/`. Reuse (don't modify)
`sim/`, `algos/`, `strat_zoo/{sog2,sog_moe}/`.
