# WORK ORDER — reset cfr2_edge to CLEAN v3 + a TRULY-DORMANT residual circuit-breaker (fix 28/44)

The reviewer verifies on the cluster. Edit strat_zoo/cfr2_edge in place.
Read your defense_spend.py + algo_strategy.py commit path + STRATEGY_LOG #28 + sol_strategy.md first.

## What failed
cfr2_edge = 28/44 with 6 timeouts, REGRESSED 10 field opponents (dwei_zeta_v10, ericxin_horizon3,
jpaulson_border/edge5/main, lostkids_2l, owenz_yunjin_v4, sebdixon_gretchen, snorkeldink_v2, spf51_v7) +
demen_gg timeout. The circuit-breaker was supposed to be NO-OP on the field but it is TRIGGERING there and/or
leftover standing SP-spend (densifier-v2) remains. v3 baseline = 37/43. Clean this up.

## Requirements (no-op equivalence is the hard gate)
1. REMOVE every standing SP addition. The ONLY SP action allowed beyond v3 is the residual circuit-breaker.
   On EVERY non-trigger turn the emitted ops must equal v3's `prepared.ops` BYTE-FOR-BYTE. Verify by diff.
2. The breaker must TRIGGER ZERO TIMES on the 43-bot zoo. Its full trigger = ALL of: v3 seamless-flood
   predicate (>=90% pure-scout enemy spend, fresh enemy scoring-edge/tip breach, turn>=12, our CUMULATIVE
   scores on them <=4 [this excludes every field bot we out-race]) AND residual failure (v3's screen already
   fired AND the SAME scoring tile re-breaches within the window). If cumulative-scores>4 (we're out-racing),
   NEVER fire. Add a per-turn trace flag; on local smokes vs jpaulson_main, dwei_zeta_v10, sebdixon_gretchen
   confirm the trace shows 0 triggers AND we still win those (== v3).
3. Diagnose + fix the demen_gg timeout (likely board bloat or a slow path; the breaker/densifier must be
   O(structs), deadline-guarded, and dormant here).
4. Keep the adapter upgrade-modeling fix + the oracle (tools/captured_breach_oracle.py) as-is.

## Acceptance (the reviewer gates on cluster): full-43 == 37/43 (0 regressions vs v3, sebdixon retained), 0
## timeouts, breaker triggers 0x on the field; oracle still shows breach reduction on the 8 real-loss captures.
## Report -> strat_zoo/results/cb_clean_report.md. Edit ONLY strat_zoo/cfr2_edge/.
