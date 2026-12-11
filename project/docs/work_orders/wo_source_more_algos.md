# WORK ORDER — source MORE Terminal algorithms + techniques to experiment on

## Roles
You are the RESEARCH EXECUTOR. The reviewer is planner/manager + verifier. Find REAL,
VERIFIABLE things (resolving URLs, runnable repos, concrete techniques) — do NOT invent repos or citations.
Mark anything uncertain. Working dir: `/Users/your-user/Dev/terminal`.

## Context (what we ALREADY have — find things BEYOND this)
- `reference/harvest_catalog.md` / `.json` — **212 Terminal repos already catalogued**; `algos/zoo/` — 40 bots already
  integrated. `docs/strategy_bank/` — techniques + past-winners + game theory already mined. `docs/meta.md`,
  `docs/citadel_reference_spec.md`, `docs/discovery_methods_plan.md`. **Do NOT re-list what's already in these.**
- Tooling: `gh` CLI (GitHub API — `gh search repos/code`, `gh api`), `curl` for web. Our stack: exact sim + compiled
  core + cluster (`engine/slurm.py`) + Nash fitness (`engine/nash_eval.py`) + the search agent.

## Task
### A. Deeper ALGO harvest (repos we MISSED). Go past the obvious:
- GitHub: gists, forks-of-forks, non-English repos, university course repos (search school AI-club orgs, capstones),
  hackathon orgs, and code-search for Terminal-specific idioms not caught before (`attempt_upgrade`, `find_path_to_edge`,
  `get_target`, unit shorthands FF/EF/DF/PI/EI/SI). Verify each repo resolves + contains a real algo; cross-check against
  `reference/harvest_catalog.json` and EXCLUDE dupes.
- Non-GitHub: forum.c1games.com showcase/strategy threads, Medium "Terminal Player Strategies", Kaggle/Devpost, YouTube
  writeups with linked code, competitive-programming blogs. Capture repo/code URLs + claimed rank/provenance.

### B. Novel TECHNIQUES to experiment on (things we haven't tried). Mine adjacent fields for methods applicable to
Terminal's simultaneous-move, config-varying, 15s-search setting:
- Tower-defense / RTS / real-time strategy AI; MCTS variants (decoupled-UCT, information-set MCTS for simultaneous moves,
  regret-based); simultaneous-move game solving (CFR variants, double-oracle/PSRO — we've touched these); portfolio/
  hyper-heuristic methods; learned value/opponent priors that are cheap at inference; combinatorial optimization of
  build orders; robust/minimax optimization under model uncertainty; population-based & quality-diversity (MAP-Elites —
  we've touched); anything from the academic literature on this exact game (search "Correlation One Terminal" papers/theses).
- For EACH technique: what it is, why it might beat our current matrix-game search on THIS game, and a CONCRETE,
  falsifiable experiment we could run on our infra (sim + cluster + Nash fitness) to test it.

## Acceptance criteria
1. **New-repo catalog:** `results/wo_more_algos_repos.md` — a table of NEW Terminal algo repos (NOT already in
   `reference/harvest_catalog.json`) with {fullName, url, language, provenance, has-runnable-algo, priority}. Report how
   many are genuinely new. Be honest if the well is mostly dry (we already have 212).
2. **Technique/experiment queue:** `results/wo_more_techniques.md` — a ranked list of NEW techniques with, per item:
   what it is, the hypothesis (why it might beat our search on Terminal), the concrete experiment (what to build, what
   to measure, gated on Nash-skill vs the elite pool), and leverage/effort. Prioritize things testable on our existing infra.

## Verification protocol
- Final message: summary of (a) how many NEW repos found (net of the 212 already catalogued) + the top clone-worthy ones,
  and (b) the top 5 NEW techniques with their experiments. Cite sources (resolving URLs). Be HONEST about what's genuinely
  new vs already-covered — do not pad.

## Constraints
Write ONLY under `results/` and (if you clone a promising repo to inspect) `reference/clones/`. Do NOT modify `sim/`,
`algos/`, or existing docs. Do NOT run large tournaments (that's the reviewer's next step). Keep clones shallow.
