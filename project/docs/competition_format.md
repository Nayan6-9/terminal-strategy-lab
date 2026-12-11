# Competition format & strategic intel (deep-research, 2026-07-09)

Source: a fan-out web-research pass with **adversarial verification** (2-of-3 refutes to kill a claim). Confidence
labels + sources below. **Where the web contradicts our own parity-sim / `competition.json`, trust ours** — we have
the real config; the web has old configs. This doc is for the things we CAN'T derive from the config: format, scoring,
and outside technique/exploit leads.

## 1. Format & scoring — how final standing actually works  ⭐ highest-value intel
- **Final standing = a fully-placed RECURSIVE ROUND-ROBIN, NOT a rating ladder.** Players are put in groups (≈3-6),
  everyone plays everyone, ranked by **win-count**; **top-2 advance** and recurse until 4 remain (bracket-of-4 decides
  3rd/4th). The open-phase **rating only SEEDS** these groups. **[HIGH]**
  — forum.c1games.com/t/global-competition-full-details/696, /t/terminal-competitions-full-details/1924, /t/terminal-tiered-competitions/1249
- **The exact open-phase rating system is UNCERTAIN.** A season-one top-10 **Elo snapshot** is confirmed; "Glicko-2
  during the ladder" was **REFUTED (0-3)**; tier-segregation (Bronze/Silver/Gold), two-group odd/even, single-elim,
  and weekly-tiered-points were all **REFUTED**. So: don't build submission strategy around a specific rating algorithm.
- **Every event ships a UNIQUE day-of rule-set by design; winners hold no carry-over advantage; there is no
  cross-event meta.** **[HIGH]** — citadel.com/careers/programs-and-events/terminal, forum 1924. (This *validates our
  entire day-0 re-tune plan* — see `DAY0_RUNBOOK.md`. Do NOT overfit to `competition.json`.)
- Public starter-kit `game-configs.json` is **legacy Season-5** (compatMode=5, old unit names), NOT 2026 stats. **[HIGH]**
  — github.com/correlation-one/C1GamesStarterKit (we already ship the real `configs/competition.json`).

### ⇒ Submission-strategy implications (actionable, no code change)
1. **Optimize total WIN-COUNT vs a DIVERSE field, not rating-climb.** In a round-robin you play *everyone* in the
   group, so breadth/robustness beats a narrow counter that only crushes specific bots. → our **Nash-fitness over a
   diverse zoo** and **config-robust mean win%** are exactly the right objective. Keep widening the zoo (the ~62 newly
   sourced repos help). A bot that goes 4-1 vs everyone beats one that goes 5-0 vs some and 0-5 vs others at equal record.
2. **Rating only seeds** → a marginally-better seed matters far less than raw round-robin strength. Don't burn effort
   micro-optimizing ladder rating; spend it on beating the widest set of opponents under the day-of config.
3. **Day-of config is king** → the `DAY0_RUNBOOK` re-tune is the single highest-leverage hour. Confirmed by intel.

### Open questions (unconfirmed — resolve day-of)
- Exact 2026 finals bracket / group sizes / #submissions allowed / tiebreakers.
- Precise 2026 unit stats + when the day-of config drops.

## 2. Candidate techniques to experiment on (peer-reviewed; NOT yet Terminal-validated)
Backlog experiments (gate: ΔNash-skill vs elite pool, p99 turn < budget, 0 crashes) — see STRATEGY_LOG backlog:
- **Decoupled UCT (DUCT) for simultaneous moves** — Lanctot 2014 found DUCT the most ROBUST SM-MCTS variant (68% of 9
  games); RM/Exp3 only win where mixing is optimal (else they collapse). → if our deploy needs mixing, try RM/Exp3;
  otherwise DUCT is the safe simultaneous-move search. **[HIGH]** mlanctot.info/files/papers/cig14-smmctsggp.pdf
- **CCE-approximation tree search** — swap the per-node Nash solve for a Coarse-Correlated-Equilibrium (no-regret)
  subroutine; tractable where Nash isn't. **[HIGH]** arxiv.org/abs/2406.10411 (2024).
- **SePoT** — safe test-time depth-limited search on a trained policy net via a learned critic (no train-time search),
  fits ~15s; stat-sig beat the raw net. **[HIGH]** arxiv.org/abs/2312.15220, ijcai.org/proceedings/2024/0480.pdf
- **DFBB build-order solver** — minimal-makespan, linear-memory, any-time build ordering (Churchill/Buro 2011) as a
  build sub-solver; caveat: ignores SP-banking, needs adaptation. **[HIGH]** cdn.aaai.org/ojs/12435/...
- **Opponent DIVERSITY → robustness** — robustness correlates with opponent-population size (Gleave 2023, adversarial-RL
  analogy). → keep expanding/diversifying the zoo. **[MEDIUM]** arxiv.org/pdf/2208.05083

## 3. Engine / exploit nuggets
- **Deterministic zig-zag pathfinding; `_get_idealness` weights the y-row 28× over x (`28*y + x`); a stuck unit
  self-destructs at its most-ideal reachable tile; no RNG; unchanged for 2026.** **[HIGH]**
  github.com/correlation-one/C1GamesStarterKit .../gamelib/navigation.py
  ⇒ **Actionable:** precompute enemy paths and shape defenses so forced **self-destructs land inside turret kill-zones**;
  the 28× y-weight means vertical progress dominates path choice — exploit for funnel/redirect design. (We have a parity
  sim so we likely already path-exploit; the *self-destruct-into-kill-zone* framing is the nugget — verify our defense does it.)
- **Do NOT trust web claims about config specifics** (e.g. "Support has 0 shield" and "Season-7 replaced Support with a
  Factory unit" were both **REFUTED**; our `competition.json` + parity sim are ground truth for stats).
