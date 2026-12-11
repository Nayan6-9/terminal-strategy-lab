# WORK ORDER — wire the compact featurizer into train.py (self-play records are mlterm.compact.v1)
Read tools/ml/train/train.py (_read_rows ~L200, validate path), tools/ml/leanstore.py
(featurize_compact_record L397, featurize_compact_state L375), tools/ml/schema.py (validate_feature_state).
Working dir /Users/your-user/Dev/terminal. Edit tools/ml/train/train.py only.

## Problem
Training FAILS: `ValueError: not an mlterm.feature.v1 state`. The self-play corpus records are
`mlterm.compact.v1` (lean format), but train.py's loader expects fully-featurized `mlterm.feature.v1`. The
featurizer already exists (leanstore.featurize_compact_record) — train.py just doesn't call it.

## Fix (surgical)
1. In train.py's record loader (_read_rows), DETECT the record format: if a record is `mlterm.compact.v1`
   (state schema = mlterm.compact.state.v1), convert it with `leanstore.featurize_compact_record(record)`
   BEFORE validate_record/use, so downstream sees `mlterm.feature.v1`. If it's already featurized, pass
   through. Handle both `state` and `next_state`.
2. Add a `--max-rows N` CLI arg (default: no limit) that stops after N records — for fast iteration/proof.
3. Featurize-on-load is fine for now; do NOT re-featurize every epoch (featurize once into the in-memory
   training tensors during _read_rows). Keep memory bounded — if --max-rows is set, only load that many.
4. Verify: `python3 tools/ml/train/train.py --data <a small slice of a compact records.jsonl> --max-rows 500
   --epochs 1 --device cpu` runs end-to-end (make a tiny local fixture from tools/ml/ if needed).

## Acceptance (the reviewer verifies on cluster): train.py loads mlterm.compact.v1 self-play records via the
## featurizer + trains; --max-rows works. Report the exact loader change. Report -> tools/ml/train/train_fix_report.md.
