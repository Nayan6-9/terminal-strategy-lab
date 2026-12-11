# External technique leads & design validations (deep-research pass 2, 2026-07-10)

Adversarially-verified web research (2-of-3 refutes to kill). **Repo vein confirmed DRY** — of 4 "new" repos the workflow
surfaced, reviewer's dedup found **3 already in our catalog** (PForet/TC1, TaoXU0/CS5446Project-C1Terminal, hatmer/CompetitionBot);
only `shu1/terminal` is genuinely new (modest custom multi-mode defense — note: its claimed "6-mode adaptive/breach-sector" system
was **REFUTED 0-3**; only a plain custom-defense core is real). C1's documented no-share policy (winners asked to remove strategy
code — confirmed on `luckystarufo`) structurally caps how many top-rank public sources exist. **So the value below is TECHNIQUES +
external validation of our existing design, not new code.**

## A. Strategic VALIDATIONS — what to keep doing / not waste time on  ⭐ highest value
- **Eval-function quality DOMINATES online strength; offline-equilibrium winners are NOT the best online players.** Under a tight
  per-move budget in large simultaneous-move games, SM-MCTS+RegretMatching / plain UCT often beat the offline exploitability-convergence
  winner (OOS/MCCFR). **[HIGH]** dke.maastrichtuniversity.nl/m.winands/documents/sm-journal.pdf
  ⇒ **Validates our matrix-game + strong-eval + shallow-search line. Do NOT over-invest in exact CFR/equilibrium solvers** (DOalphabeta/
  SMAB exist and are fast offline, but eval quality decides the actual game). Also retro-justifies why RNR/DBR (equilibrium-flavored) lost.
- **"Learned policy over scripted MACRO-strategies" beats raw heuristic AND per-config models do NOT transfer.** EA SEED (IEEE CoG 2024)
  trained a small PPO MLP to pick among ~4 scripted macros (not the full placement grid) → 57.1% vs 47.9% heuristic; agents trained on
  level-subsets failed to beat per-level agents or even the heuristic → authors recommend **a separate model per level**. **[HIGH]**
  media.contentapi.ea.com/.../seed-cog2024-rl-strategic-control-tower-defense-paper.pdf , arxiv.org/html/2406.07980v1
  ⇒ **Validates BOTH (a) our macro-action design and (b) the day-0 per-config re-tune.** A single universal net would fight the day-of
  config change — exactly the trap. (Cite the design + headline numbers only; the exact 88-dim/2×1024 arch detail was SPLIT 1-2.)
- **Imitation-learning bootstrap is what makes RL beat strong scripted bots** (MimicBot won Bot Bowl III via imitation+RL; pure-RL/
  curriculum attempts failed). **[HIGH]** arxiv.org/abs/2108.09478 ⇒ if we ever do ML, **bootstrap from a teacher, not from scratch** —
  and we have an ideal teacher (`search_v8_l00_hard`) + a parity sim to generate imitation data.

## B. New candidate experiments (added to STRATEGY_LOG backlog)
- **Imitation-bootstrapped learned value/policy over our macro-actions** — teacher = `search_v8_l00_hard`, data = parity-sim self-play,
  small CPU-cheap MLP (fits 15s, no GPU at inference). Rationale = A above (macros + imitation + cheap-inference all validated).
  ⚠️ **Caveat:** per-config non-transfer ⇒ needs per-config retraining, likely too slow for the 1hr day-0 window → this is a
  RESEARCH-phase lever (could speed up/deepen search via a learned eval), NOT a day-0 tool. **Any training = HEAVY → offload to cluster.**
- **Opponent turn-budget split** — a top Smash-the-Code (simultaneous-move, 100ms) player split budget 15% opponent-search / 85% own.
  **[MEDIUM]** codingame.com/blog/smash-code-contest-report/ ⇒ formalize how much of our 15s goes to opponent-column modeling vs own-plan search.
- **Portfolio Greedy Search (PGS)** — Churchill&Buro linear-cost anytime hill-climb over a script portfolio; budget-tunable to 15s.
  **[HIGH]** skatgame.net/mburo/ps/combat13.pdf ⚠️ **NOT strictly better than tree search** (that claim REFUTED 0-3) — a cheap
  anytime *complement/fallback*, not an upgrade to our matrix search.
- **Mine the Battlecode postmortem archive** (30+ winning-team PDFs, 2019-2026: grid + resource-economy bot design) as a NEW writeup
  corpus for transferable macro/micro + tuning ideas. **[HIGH]** battlecode.org/past.html

## C. Honest open gaps (what this pass did NOT deliver)
- **Concrete Terminal play-pattern writeups (funnel/maze/cannon/interceptor/self-destruct/opening build-orders WITH counters) are still
  thin** — surviving evidence is repo/technique-level, not documented tactic-with-counter. `forum.c1games.com` + Wayback strategy threads
  still need dedicated mining (live forum often unreachable → use Wayback).
- **No budget-fitting PSRO/EGTA/alpha-rank solver** for a 15s/turn unexploitable-portfolio was found (requested, unanswered).
- **Non-English / GitLab / Bitbucket long-tail** not exhaustively confirmed dry (examined candidates were English GitHub).
- **TaoXU0 PPO has NO reported win-rate vs baseline** — if we exploit that template, MEASURE it against the starter/elite first.
