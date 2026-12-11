# CONSULT #4 — HARD PIVOT decision to ML/NN (you = 5.6 sol, PI/advisor). Decide, don't code.
Read strat_zoo/results/sol_architecture.md + sol_mlp_controller.md (your PRIOR "learned=last, don't pivot"
verdicts) + STRATEGY_LOG #24-#28 FIRST. This consult REVISITS those verdicts with decisive NEW live evidence.

## NEW decisive evidence (changes the picture)
- Our best agent `cb` (= v3 flood-fix + a no-op circuit-breaker; 37/44 on our zoo) is now LIVE and the user
  has watched it: it CLUSTERS at ~1700 Elo, 7th-8th of ~15, rank 1 = 2100. It only beats sub-1600 bots. It
  MISPLAYS consistently (SP-hoards persist in losses: 33/75/20 SP idle; a turn-79 turtle stalemate loss where
  the opponent hoarded 182 SP; a fast turn-25 loss). It also CRASHED live once (empty player-error file =
  killed with no traceback => timeout/OOM/hard-kill on the real 1 CPU, NOT a caught exception — the watchdog
  can't save a kill). The zoo gate (37/44) badly overstates real strength; the eval is fundamentally wrong.
- WHAT WE ACTUALLY HAVE (be blunt): "cfr2" is NOT a real CFR solver. It is a DEPTH-1 matrix game with a CFR+
  selector over ~hand-built macros (fortress skeleton, reactive, cannon, interceptor screen) + a HAND value
  function + a hand opponent model. 1-ply + hand eval = the bottleneck. Patching it (circuit-breakers, retunes)
  has plateaued.
- KEY NEW ASSET: every game (WIN or LOSS) can become training data. The hand-tuned stack cannot self-improve;
  an ML stack can. The user is now convinced we need ML/NN, and floated: MCTS+RL (early or full game), SoG
  (Student of Games), a learned policy/value, or something else.

## Constraints (unchanged)
Runtime = 1 CPU / 3.5GB / ~3.75s per turn, stdlib-Python-or-Rust (torch/numpy FORFEIT at boot — any net must
export to a hand-rolled/Rust forward pass). Simultaneous-move game; huge action space (structure placements
across the board + unit spawns/counts). Mid-competition, field DOUBLED in size. Offline: UIUC Slurm cluster
(GPU), large-scale execution capacity, effectively unlimited offline training budget + the fast Rust sim
for self-play. We have ~thousands of our own replays (and growing) as a data source.

## Decide (this is the pivotal call)
1. Is the fundamental problem the EVAL (hand value fn), the SEARCH DEPTH (1-ply), or the ARCHITECTURE (macros)?
   Is a hard pivot warranted, or is there a non-ML fix (deeper search / better eval) that gets us past 1700 faster?
2. Given the live mediocrity + the self-improve-from-replays asset, is a HARD PIVOT to ML now justified — YES/NO,
   overriding your prior "not now"? Be decisive; weigh timeline/risk mid-competition vs the plateau we're on.
3. If YES: rank the concrete architectures for THIS game (simultaneous-move, 1-CPU/3.75s/Rust runtime,
   replays-as-data): (a) AlphaZero-style MCTS+RL self-play, (b) SoG / growing-tree CFR with learned models,
   (c) learned policy+value guiding a shallow simultaneous-move search, (d) pure learned policy net (no search),
   (e) imitation-bootstrap from cb+replays then RL self-play. Which FITS the runtime + simultaneous-move + data
   + timeline? What's the MINIMUM viable ML that could beat 1700, its state/action representation, training
   pipeline, and rough timeline? Address the huge placement/spawn action space + how much net/search fits 3.75s
   on 1 CPU. And the migration (keep cb live while building; bootstrap from replays).
4. If NO pivot: exactly what non-ML change breaks the 1700 plateau, and why ML still loses on ROI.

## Output -> strat_zoo/results/sol_pivot.md (decisive verdict + ranked architecture + minimal-viable plan + timeline + migration).
