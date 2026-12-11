# CONSULT #3 — pressure-test a phase-aware MLP CONTROLLER (you = 5.6 sol, advisor). Advise, don't code.
Read strat_zoo/results/sol_architecture.md (your prior "learned=last" verdict) + STRATEGY_LOG #24-#28 first.

## New evidence + the user's proposal
CONFIRMED from real losses: we NEVER lose early. First breach turn 16-29, death turn 30-54. Losses are pure
MID/LATE, driven by the SP-hoard (fortress plan completes ~turn 15, enumerator has no mid/late defensive
action, SP climbs 12->72 unspent while a lane repeatedly breaches). Phases ~ early 0-15, mid 16-30, late 30+.
User's proposal: KEEP cfr2's CFR search for EARLY game (it works), and use an MLP as an ASSISTANT/CONTROLLER
for MID/LATE point-spending decisions (where CFR provably fails). NOT a value net, NOT NN-CFR replacement.

## Question
Your prior verdict rejected learned approaches partly on evidence that a value net was coin-flip on EARLY
states — but that's the wrong phase for this proposal. Reconsider SPECIFICALLY: is a phase-gated, mid/late
POINT-ALLOCATION controller (choose among a bounded defensive action space + resource split) viable and
worth it? Address: (a) does it still require the mid/late ACTION SPACE + captured-state oracle FIRST (i.e. is
it strictly downstream of the current circuit-breaker work)? (b) minimal viable form (a tiny classifier/ranker
over the enumerated suffixes + spend level, trained on captured mid/late states with a breach-margin
objective, exported to Rust) vs overkill; (c) what would make it BEAT the enumerate+CMA-ES controller sol
already recommended — i.e. when is "learned" actually justified over "enumerate+tune"? (d) transfer/runtime
risk on 1 CPU. Give a decisive: is this the right next bet AFTER the action space exists, or still premature?
## Output -> strat_zoo/results/sol_mlp_controller.md.
