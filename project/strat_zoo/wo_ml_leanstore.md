# WORK ORDER — lean binary storage + on-the-fly featurizer (gates self-play scale).
Read tools/ml/schema.py + extract_replays.py + README.md. Working dir /Users/your-user/Dev/terminal, write under tools/ml/.
Problem: seed_corpus.jsonl is 445MB for 20 games (JSON-encoded float tensors). At self-play scale (thousands
of games) this is terabytes. FIX: store COMPACT records — the raw public game STATE (stationary units +
resources + a short action/breach history; small ints, packed binary e.g. a compact .npz-free stdlib binary
or base85) + the actions + outcome, NOT the materialized 28x28 float tensors. Add a featurizer function that
computes the sol feature planes/scalars ON THE FLY from a compact record (the SAME features schema.py defines),
used at train time. Keep the JSONL schema as an interoperability option but add a `--compact` mode to
extract_replays.py that is >=10x smaller. Verify: compact->featurize reproduces the same feature tensor as the
JSONL path on golden states (bit-parity); document the size reduction. stdlib-only, deterministic, self-test.
## Report -> tools/ml/leanstore_report.md.
