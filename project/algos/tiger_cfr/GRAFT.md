# tiger_cfr — what survived adversarial verification (2026-07-15/16)

Base: TigerCodeHub/TerminalAlgo2026 commit 53b4e66, submission/best_so_far_upload/cfr2_flood.

## Final delta vs the buddy's bot: ONE reactive change
`algo_strategy.py _breach_reinforcement_ops`: deep-flank fast path — edge-diagonal
tiles y<=9 trigger reinforcement at 2 breaches with no recurrence requirement
(was: >=3 hits across >=2 turns, y>=4 only). Inert until breaches actually occur,
so it cannot fight the CFR's plan optimizer. fortress_plan() is UNTOUCHED.

## Ranked autopsy (tiger_v1, 11 replays — corrected record 7-4)
All 4 losses: massed floods on the open edge diagonals — (6,7)x21+(2,11)x8;
(11,2)x12+(12,1)x10+(9,4)x9; two mirrored corner-launch flood games from T3.
Near-loss (won 5-4): (27,13)x25. Reinforcement always landed one wave late.
NOTE: identify tiger's seat by compute signature (CFR 150-650ms/turn vs ~5ms),
not by opening fingerprint — it cost me a wrong 4-7 read initially.

## The fortress graft that was tried and REVERTED (evidence)
A "Tier 0.5" (slide-band covers (5,8)/(20,7)/(11,4)/(16,4), left-edge plugs
(8,5)/(9,4), early corner upgrades) looked free on the archetype gate (20-0
pre AND post) but failed adversarial tests:
- vs shielded_flood (new ranked-strength spar): survival T70 -> T44.
- vs flint_c1 v4.9 (live flint submission): WIN T49 -> LOSS T91, both slim and
  full variants. Pre-graft attribution matches: the graft, not the opponent.
Lesson: static insertions into a CFR-optimized build plan divert SP the pilot
would spend better; the same "playbook never landed clean" failure as flint v4.10.

## Verification of the final build (vast boxes 45041569/45042473, live config)
- Archetype gate 20-0 both seats (8 spars + python-algo + flint_c1 v4.10b);
  fortress identical to that run's pre-graft baseline, fast path inert there.
- flint_c1 v4.9 (current live flint): WIN T49 both seats, 0 breaches conceded.
- flank_flood 34-0-class win preserved; shielded_flood: still a LOSS (T70,
  31 breaches vs 34 pre) — see below.

## Known open weaknesses (pilot-level, NOT addressed — do not "fix" with statics)
1. shielded_flood (algos/flint_spar/shielded_flood, 2-4 supports + 15-20 scout
   corner dumps): tiger loses the race T70 while flint_c1 v4.9 WINS T36 by
   out-attacking it through the gappy row. Tiger's CFR grinds value too slowly
   vs bank-and-flood opponents. Candidate fix lives in the pilot: an aggression/
   race mode when the opponent banks 15+ MP behind a thin-offense profile.
2. SP hoarding in T100 stalemates (173-274 banked in ranked wins 21-51-44/47)
   + 26s-vs-16s total compute = tiebreak exposure in true HP ties.

Evidence: results/flint_gate/tiger_{baseline,graft}.jsonl (raw winner fields —
the runner's WIN/LOSS labels assume the algo is named "flint"; ignore them).
