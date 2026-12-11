# CONSULT #2 — architecture direction (you = 5.6 sol, PI/expert advisor). Advise, do NOT code.

Read STRATEGY_LOG.md (esp #24-#28), strat_zoo/results/sol_strategy.md (your prior rec), and this brief. Give
a decisive, ROI-focused recommendation. Working dir /Users/your-user/Dev/terminal.

## Two questions from the user
1. Is it worth potentially going for a **deep / NN-based CFR** (learned eval and/or policy over our search)?
2. Is it worth a **retune/retrain with a clearer optimization/solve goal**? If so, what should the goal be?

## Current architecture & state
- `cfr2` = a hand-built, config-relative CFR/matrix search bot in PYTHON, with the heavy sim rollouts already
  in Rust (`sim_rs.so`). It scores our candidate defense/offense macros with a 1-ply exact sim + a CFR+ matrix
  selector, a hand value function, an opponent model, and macro candidate generators (fortress skeleton,
  reactive, cannon, interceptor screen). Live version v3 = 37/43 on our 43-bot zoo; live rank fell 2->5.
- HARD RUNTIME BUDGET: real container = **1 CPU / 3.5GB / amd64**, ~3.75s/turn (soft 5s, hard 35s). A 3.75s
  monotonic watchdog guarantees a legal move. Any NN must do INFERENCE inside this on 1 CPU (tiny nets only).
  Stdlib-only at runtime (no numpy — forfeits at boot); we'd need a hand-rolled or compiled-Rust inference path.
- Special ruleset (confirmed from the official page): Wall HP 40, Support shield 2/range 2.5, Demolisher
  dmg 6/cost 2, Interceptor dmg 15; base turret range 4.5 / upgrade range 3.5 dmg 16 (a range-for-damage
  tradeoff). Config is authoritative and correct.
- We have: a UIUC Slurm cluster (big CPU, some GPU) for offline training; INFINITE-quota cheap
  execution capacity for brute-force/measurement; the parity Rust sim for fast self-play data generation.

## The measurement problem (critical — shapes the retrain question)
Our 43-bot zoo does NOT stress our defense: cfr2 beats the field by OFFENSE (out-racing), so the zoo can't
reward defensive robustness. Our real losses are to strong ADAPTIVE pure-scout floods that breach our open
scoring corners/tip — an archetype ABSENT from the zoo, and we could not build a synthetic bot that breaches
cfr2 (4 attempts failed; cfr2's gaps only open under real top-tier pressure). So our current CMA-ES objective
(maximin win-rate over the zoo) is optimizing a MISSPECIFIED distribution. STRATEGY_LOG deep-research notes
also flagged: learned-eval per-config NON-TRANSFER (event configs change), training is HEAVY, and
"eval-quality dominates online; don't over-invest in exact CFR/equilibrium solvers."

## What I need from you
For EACH question, a decisive verdict with ROI reasoning under our constraints (mid-competition, bleeding
rank NOW, 1-CPU inference budget, misspecified eval distribution, infinite cheap brute-force + cluster):
- **Deep/NN-CFR:** worth it or not? If yes, the MINIMUM viable form that fits 1-CPU/3.75s + stdlib/Rust
  inference (e.g. tiny learned value over our macros via imitation from the Rust sim, vs a full NN policy),
  the data source, the transfer risk, and the expected win over the hand value fn at equal search budget.
  If no, say so plainly and where the effort should go instead.
- **Retune/retrain with a clearer goal:** is the highest-value fix actually FIXING THE OBJECTIVE/DISTRIBUTION
  (not the model class)? Propose the concrete objective + opponent distribution that would make tuning reward
  defensive robustness (e.g., add captured-real-loss states / a scripted strong-flood family / self-play
  league / a breach-margin term), and whether to retune params (CMA-ES) or retrain a learned eval.
- A single prioritized roadmap: what to do THIS week (while v3 earns rank) vs later, and the ONE highest-EV
  bet. Be blunt about what NOT to do.

## Output → strat_zoo/results/sol_architecture.md (verdicts + roadmap + the one highest-EV bet).
