# Repository cleanup audit

**Audit date:** 2026-07-15
**Scope:** repository hygiene and provenance only. No matches, training, or other high-memory work was run.

## Scope guard

The following were intentionally not modified: every path or name containing `aegis`, `algos/cfr2_15*`,
`algos/*actionfix*`, `sim/`, active rescue tools, `results/submissions/`, and immutable submission ZIPs.
This ledger also does not treat any protected artifact as evidence for or against a claim.

## Evidence collected

- `git log --oneline -8` reports that `main` has no commits. `git status --short --untracked-files=all`
  lists the repository as untracked, so there is no versioned baseline from which to infer ownership or
  freshness.
- The working tree contains large, mixed-provenance stores: `reference/` about 2.0 GB, `strat_zoo/` about
  2.7 GB, `tools/` about 663 MB, `data/` about 282 MB, and `algos/` about 141 MB. Size alone is not a
  deletion criterion.
- `strat_zoo/RESULTS.md` cites `results/gate_cfr2.json`, `gate_sog2.json`, `gate_sog_moe.json`,
  `gate_sog_moe2.json`, and later `*_fixed.json` artifacts. A direct existence check found none of those
  named files. The document's verification and promotion language was therefore not supportable from the
  retained repository evidence.
- `strat_zoo/manifest.json` includes rank, win-rate, and submission labels but no required evidence fields.
  It is an index, not a result manifest.
- Root `--help.zip` was an empty ZIP (`file` reported “Zip archive data (empty)”) and no non-excluded text
  reference to it was found. `run1.stderr.log` and `run2.stderr.log` were zero bytes. Root Python-tool
  caches were rebuildable.

## Keep / quarantine / delete / fix ledger

| Disposition | Path or class | Evidence and action |
|---|---|---|
| **KEEP** | `C1GamesStarterKit/` | About 236 MB and plausibly the engine/SDK vendor tree. It may be needed for runnable validation; no provenance-safe deletion was made. |
| **KEEP** | `reference/` catalogs and `data/` | Large research/data stores need a source manifest and retention decision, not size-based deletion. `reference/clones/` is already ignored, which is appropriate for regenerable clones. |
| **QUARANTINE / INDEX** | `Users 2/saurabhatri/Dev/terminal/4l/` | 232 KB nested absolute-path-shaped copy with no discovered provenance manifest. Left in place. Do not treat as a current algorithm or package it until an owner either supplies provenance or removes it. |
| **QUARANTINE / INDEX** | Historical result/rank claims in `strat_zoo/RESULTS.md` and `strat_zoo/manifest.json` | The named raw result artifacts are absent. Kept as investigation history, explicitly downgraded from verified/promoted status. Re-run with retained raw outputs before use. |
| **DELETE (done)** | `--help.zip` | Empty, unreferenced root artifact; removed. |
| **DELETE (done)** | `run1.stderr.log`, `run2.stderr.log` | Zero-byte root logs; removed. |
| **DELETE (done)** | Non-protected `.DS_Store` files, `.pytest_cache/`, `.ruff_cache/` | OS/editor or rebuildable local caches; removed. |
| **FIX (done)** | `.gitignore` | Keeps generated `results/*` ignored while explicitly retaining this human-authored audit; adds root cache ignores. |
| **FIX (done)** | `HANDOFF_TO_SOL.md` | Replaced the unsupported blanket “every claim ... verified” assertion with a time-bounded provenance warning. |
| **FIX (done)** | `AGENT_PLAN.md` | Marked a pre-event plan as historical so desired acceptance criteria cannot be mistaken for delivered current status. |
| **FIX (done)** | `docs/baseline_heuristic.md` | Added a caveat that labels and headline scores are historical working claims pending reproducible evidence. |
| **FIX (done)** | `docs/strategy_bank/README.md` | Clarified that this is research navigation, not a certified leaderboard or implementation record. |
| **FIX (done)** | `strat_zoo/RESULTS.md` | Marked missing-artifact claims as historical and unverified, while preserving the text for investigation. |
| **FIX (done)** | `strat_zoo/manifest.json` | Added provenance-status metadata so algorithm labels, ranks, and percentages cannot be mistaken for certified facts. |

## Required evidence for future promotion

For any strength, rank, zero-crash, performance, or “submission” claim, retain and link all of:

1. exact runnable path and immutable source revision or content hash;
2. command line, engine/config hash, opponent manifest, seed policy, and both-side schedule;
3. complete raw outputs, failure/timeout accounting, and a summary derived from those outputs; and
4. a rerunnable result-manifest path that exists in the repository.

Until then, algorithm names such as `CFR`, `search`, `SoG`, `elite`, `#1`, and `submission` are labels only;
they do not prove the claimed method, parity, robustness, or competitive result.

## Root judgment still needed

- Establish a real initial commit or another ownership baseline before broad deletion. With no commit history
  and a fully untracked tree, provenance cannot be reconstructed safely.
- Decide whether to retain, archive outside the repository, or regenerate the multi-GB `reference/`,
  `strat_zoo/`, `tools/`, and `data/` stores. Their current contents are too mixed to delete safely.
- Choose the canonical active algorithm and evaluation evidence location, then quarantine or retire all
  noncanonical variants only after owners confirm they are not in use.
