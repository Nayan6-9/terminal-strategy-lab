# cfr2_flood v88

This is the current promoted development bot. It is a Python strategy backed by the
bundled Rust action-phase simulator in `simlib/sim_rs`; it does not need a separate
Rust build for ordinary Linux or Apple Silicon use.

The policy uses board state, resources, observed unit behavior, paths, and damage. It
does not inspect the opponent's name. Production defaults are deterministic; the
experimental refinement switches remain off unless explicitly enabled.

## Quick start

From the repository root, with Python 3 and Java available:

```bash
python3 -m pytest -q strat_zoo/cfr2_flood/tests
make smoke-cfr
```

Run the standard 15-opponent, seat-balanced gate under the authoritative season
configuration:

```bash
make gate-cfr
```

Run a custom two-seat matchup:

```bash
python3 - <<'PY'
from pathlib import Path
from engine.harness import run_series

a = "strat_zoo/cfr2_flood"
b = "zoo/dwei_mew1"
run_series(
    [(a, b), (b, a)],
    run_name="cfr2-flood-vs-mew",
    workers=2,
    config_path=Path("game-configs.json"),
    timeout=900,
)
PY
```

Generated match output is written under `results/` and is intentionally ignored by
Git.

## Build an upload folder

```bash
make package-cfr
```

This creates:

- `submission/latest_best_v88_upload/cfr2_flood/` — select this folder directly in
  the Terminal upload dialog.
- `submission/cfr2_flood_v88_latest_best.tar.gz` — equivalent transport archive.

Both outputs are generated and intentionally ignored. The canonical source to review
and commit is this `strat_zoo/cfr2_flood/` directory.

## Current validation snapshot

- Frozen v70 control: 2–0, 19 to −4 at turn 43 in both seats.
- Standard widened gate: 15/15 opponents, 30–0 seat-balanced matches, no errors.
- All-40 zoo sweep: 37/40 opponents beaten 2–0; `pangdx_2l_adpt` 1–1 (v70: 0–2);
  `accel_def3` and `mymg70_tk421` both 2–0.
- Confirmed wins include `lostkids_2l` and `snorkeldink_v3_3` in both seats.
- Remaining confirmed blockers: `dwei_mew1`, `dwei_phi_2`, and `demen_gg`.
- Production timing: worst turn 799 ms pinned to a single core with single-threaded
  rayon (production allows ~5 s on ~1 CPU); turn budget capped at 4 s.
- No `4c` implementation is currently present in this repository.

See `submission/BEST.md` for exact result paths and additional caveats.
