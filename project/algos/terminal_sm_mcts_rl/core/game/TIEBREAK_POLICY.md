# Terminal tie-break boundary

`NoGuessTerminalPolicy` is the default mechanics policy. It resolves a
health-depletion terminal and a turn-cap game with unequal HP. It deliberately
leaves a turn-cap equal-HP game unresolved. A simultaneous HP depletion is
also unresolved by default: a caller with an authoritative double-KO rule may
opt into its draw policy explicitly.

`JavaEngineTimingTiebreakPolicy` is the explicit opt-in for the bundled Java
engine. `GameMain.processEndGame` first compares HP and, only if HP is equal,
compares cumulative `PlayerStats.totalTimeSpent`: the lower total wins. This
also covers simultaneous KOs. If both totals are equal, the Java engine calls
`Random.nextBoolean()`; the policy intentionally returns an incomplete,
unresolved terminal instead of inventing a reproducible winner. Supply the
two public metrics as `p1_total_computation_time` and
`p2_total_computation_time` in terminal context.

The default remains conservative because integrations may target a different
engine build or event rules. Do not silently replace an unresolved result with
a draw, an implicit hash order, or locally sampled randomness.

An integration owner with authoritative event rules can inject
`ExplicitLexicographicTiebreakPolicy` and pass the matching public terminal
metrics. `test_explicit_tiebreak_policy_is_opt_in` and
`test_java_engine_timing_tiebreak_policy_is_opt_in` lock these boundaries down.
