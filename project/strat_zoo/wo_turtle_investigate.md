# WORK ORDER — INVESTIGATE the turtle-stalemate tiebreaker loss (R2), propose a v4 fix (do NOT implement yet)

## Roles
Scope: (INVESTIGATION only — return findings + a concrete proposal; do NOT modify
any agent). The reviewer decides the fix. Working dir `/Users/your-user/Dev/terminal`.

## Context (one confirmed loss, a NEW pattern orthogonal to the flood fix)
Replay `/Users/your-user/Downloads/6-2-2026-17-20-2.replay`: our bot (cfr2, P2) vs a PASSIVE TURTLE.
0-0 game to turn 100 (both held 30 HP, neither breached). We LOST the turn-100 tiebreaker: leftover
stationary resource 168 (us) vs 198 (them). We dumped ~912 MP on ~868 mobile units (≈749 interceptors!)
that never cracked their 64-structure turtle (34 turrets, 28 walls); they hoarded MP (≈820 spoiled) and
out-boarded us on core/structure value. This is offense/economy, NOT defense.

## Investigate and REPORT (no code changes)
1. **The exact turn-100 tiebreaker rule.** From `C1GamesStarterKit/engine.jar` behavior + `configs/special.json`
   (fields like `stationaryUnitInformation`, `resources`, any tiebreak/`maxTurns`/`endgame` keys) + the R2
   replay's final frame: what EXACTLY decides a turn-100 tie? Is it total stationary structure-point value on
   board (SP invested), leftover SP, leftover cores, most-recently-damaged, or something else? Quote the
   deciding numbers from the replay (the 168 vs 198). Confirm precisely what metric we must maximize.
2. **Why 749 interceptors?** Read `strat_zoo/cfr2_edge/algo_strategy.py` (the CFR candidate selection +
   `anti_jpaulson_interceptor` candidate ~L640-672) and the base offense logic. Determine WHY cfr2 deploys
   hundreds of interceptors against a passive turtle — is a candidate (anti-cannon interceptor screen, or the
   default offense) being selected every turn because nothing scores? Is this inherited by cfr2_edge v3
   (would v3 ALSO lose R2 the same way)? Quantify the MP waste.
3. **Can we crack this turtle at all, or must we play the tiebreaker?** From the replay, did we EVER get
   close to breaching (any near-miss)? Is demolisher/heavy pressure viable, or is banking for the tiebreaker
   the right call?
4. **Propose a concrete v4 fix** (offense/economy, gated so it does NOT regress the 37/43 field): detect
   "we cannot crack a heavy static defense after N turns of ~zero breach progress" → STOP dumping MP on
   ineffective mobiles → convert the game to WIN the turn-100 tiebreaker (whatever metric #1 says — likely
   maximize our on-board structure value / minimize wasted resource). Specify the exact predicate + action,
   and the risk of regressing games we currently win by out-racing.

## Report → `strat_zoo/results/turtle_investigation.md` (findings + proposed fix + regression risk).
## Constraints: READ-ONLY investigation. Do NOT modify any agent/config/sim. No heavy local games.
