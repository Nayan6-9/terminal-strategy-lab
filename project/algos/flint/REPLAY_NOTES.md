# FLINT — replay-mined notes

Source: `/Users/your-user/Downloads/replays` labeled sets
(`promoted_1_4k`, `promoted_2_4k`, `4k_revision`, `cfr_experimental`, `aegis_1`).

## What separates wins from losses

| Signal | Wins | Losses |
|---|---|---|
| Opp breach tiles | rare; leftover (27,13) | **(27,13) / (0,13)** dominate |
| Our score tiles | enemy flanks (3,17),(1,15),(17,24)… | almost nothing |
| Mid structures | ~26 walls, ~23 turrets, supports | fewer turrets/supports |
| First our score | ~T14 | ~T19 (or never) |
| Attack spawns | **(16,2), (11,2)** primary | starved / wrong lane |
| Cadence | bank ~6 turns, dump big scout waves | trickle or no-op |

## Winning opening (promoted_1_4k T1 — repeated across wins)

- y=13 walls **only** at `[0,1,26,27]` (corner plugs — not a full seal)
- Diagonal funnel staircase walls down both flanks into a tip near (14–17,3)
- Turrets: `(2,12),(3,10),(4,10),(25,11),(26,12)` then fill along the funnel
- Supports from ~T8, stacked to ~7 by T20
- Scout dumps on T6/13/19/25… from `(16,2)` / `(11,2)`

## Failure modes to avoid (seen in labels)

- **aegis_1**: total no-op (0 structures, 0 mobiles) — config/crash path
- **Corner farm**: right plug dies → 30–40 scores at (27,13)
- Full y=13 seal + center gap: lets enemies walk in (early flint mistake)

## Bot policy

`algos/flint` clones the mined fortress + cadence. No custom oracle, no mode FSM.
