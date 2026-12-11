# WORK ORDER — SP circuit-breaker + captured-state oracle (sol-specified, de-risked)

## Roles
The reviewer is INDEPENDENT verifier. Read strat_zoo/results/sol_strategy.md
(the full spec), STRATEGY_LOG.md #24-#27, strat_zoo/cfr2_edge/oracle/defense_spend.py, algo_strategy.py
(v3 flood predicate `_under_scout_flood`), configs/special.json FIRST. Working dir /Users/your-user/Dev/terminal.

## Context
Our live fix v3 (37/43) handles most floods via an interceptor screen. A DEEPER bug: we HOARD structure
points (SP) while being breached. Every STANDING SP-spender we tried regressed the field (densifier-v2 =
34/44) because the zoo doesn't breach us, so extra defense is wasted/harmful there. Sol's call: make the SP
fix a **circuit breaker** that is a NO-OP everywhere except on a REAL sustained flood that beats v3.

## Part A — Captured-state breach oracle (the measurement tool)  → tools/captured_breach_oracle.py
This is how we MEASURE the fix without a full synthetic boss (avoids interactive replay divergence). For a
given real-loss `.replay` + the turn of a qualifying lethal scout wave:
1. Rehydrate the PUBLIC state at that deploy frame: OUR stationary units (walls/turrets/supports w/ upgrade
   flags + HP) and resources, and the enemy scout wave that breaches (spawn tiles + counts from action frames).
2. Using the bundled sim (`simlib/sim_rs` — the same backend cfr2 uses; or the parity Python sim), resolve
   the action phase for that board + wave and COUNT breaches on our scoring edge/tip (and survivor scouts).
3. Provide a function `breach_margin(our_structs, extra_ops)` → returns breaches/survivors with a candidate
   set of `extra_ops` (base turret builds) added — so we can compare WITH vs WITHOUT the circuit-breaker's
   turrets on the REAL losing states. Include our 6 confirmed-loss replays (paths in STRATEGY_LOG #24/#26 or
   /Users/your-user/Downloads/6-2-2026-17-34-*.replay etc. — the reviewer will supply exact paths) as the eval set.
Keep it stdlib-only, deterministic, CLI-runnable: `python3 tools/captured_breach_oracle.py <replay> [--extra ...]`.

## Part B — Convert densifier-v2 into the CIRCUIT BREAKER (edit strat_zoo/cfr2_edge in place)
Sol's exact spec — DISABLE the standing densifier; keep the good adapter upgrade-modeling fix. The breaker
fires ONLY when ALL hold:
1. v3 seamless-flood predicate: >=90% pure-scout mobile spend, fresh enemy scoring-edge/tip breach, turn>=12,
   cumulative our-scores <=4.
2. RESIDUAL FAILURE: v3's screen/reinforcement has ALREADY fired AND the opponent breaches the SAME scoring
   lane AGAIN within a short window (so we do NOT spend in cases v3 already fixes).
On trigger, add ONLY a small CAPPED per-breach-tile fixed suffix of BASE turrets (range 4.5, NOT upgraded)
whose 4.5 range covers the breached scoring tile. NO generic walls, NO turret upgrades (range tradeoff), NO
placement search / pathfinding / per-candidate sim in the live turn. Leave the chosen MP plan BYTE-FOR-BYTE
unchanged. O(1), post-selection, deadline-guarded. On every non-trigger turn, behavior == v3 EXACTLY.

## Acceptance (the reviewer verifies)
- NO-OP EQUIVALENCE (hard): on the 43-bot field the breaker triggers ZERO times → field == v3's 37/43,
  sebdixon retained, 0 crashes/timeouts, p99<4s on 1 CPU.
- ORACLE (the upside): on the captured real-loss states, adding the breaker's base turrets REDUCES breaches/
  survivors on the breached tile vs v3-without-breaker. Report the per-replay breach margin (before/after).
- Report: the exact trigger predicate, the per-tile base-turret suffix, and both results. HONEST if it can't
  clear no-op equivalence — then we keep v3 and shelve this.

## Reports → strat_zoo/results/circuit_breaker_report.md + tools/captured_breach_oracle.py.
## Constraints: edit ONLY strat_zoo/cfr2_edge/ + tools/captured_breach_oracle.py + strat_zoo/results/.
Quick smokes only; The reviewer gates on the cluster + runs the oracle.

## Oracle eval set (staged): strat_zoo/loss_replays/*.replay (real confirmed losses; seamless pure-scout floods breaching corners/tip)
