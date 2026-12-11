# WORK ORDER — ML PIVOT Day 2-5: TRAINING HARNESS (spatial policy/value/Q net + Rust inference export)

Read strat_zoo/results/sol_pivot.md (network size/heads/state-rep + training
pipeline sections), tools/ml/schema.py + README.md + seed_corpus.jsonl FIRST. Working dir
/Users/your-user/Dev/terminal. Write under tools/ml/train/ + tools/ml/rustnet/.

## Goal (a FIRST trained student + a Rust forward pass with parity) — bootstrap only, prove the pipeline
1. tools/ml/train/model.py — the small spatial net per sol: perspective-canonical 28x28 multi-plane input +
   global/history scalars -> 24-32 channels, 3-5 small residual/depthwise-separable blocks -> heads: POLICY
   (hierarchical: budget/intent, per-cell stationary logits, mobile packets), VALUE (wdl + final-hp/tiebreak),
   OPPONENT-POLICY head (predict opp next action from public history — this is the anti-adaptive-opponent
   feature, make it first-class), and an ACTION-PAIR Q(s,a,b) head. Target ~0.15-0.35M params. Torch OK for
   TRAINING (offline/cluster only).
2. tools/ml/train/train.py — supervised BOOTSTRAP on seed_corpus_full.jsonl from BOTH perspectives:
   behavior-cloning the action syntax + top-K proposal recall (advantage/quality-weighted, NOT every move
   optimal), W/D/L + HP value targets, dense aux targets (1-5 turn breach dmg, HP swing, next pressure lane),
   opponent-policy CE, and pair-Q from recorded transitions. Leave-WHOLE-GAME/opponent-out splits (never split
   adjacent frames). Report phase-stratified value calibration + top-K action recall on a held-out family.
3. tools/ml/rustnet/ — export the trained weights to a FIXED Rust forward pass (frozen FP32, preallocated
   fixed-shape buffers, simple activations; NO torch/numpy/onnx at runtime) + a parity test proving the Rust
   forward pass matches the torch model bit/decision-wise on golden states, and a 1-CPU latency micro-benchmark
   for the root encode + all heads (target: root inference well under the per-turn budget).
Training uses the cluster GPU if useful (document the sbatch); keep the net tiny.

## Acceptance (the reviewer verifies): train.py runs on seed_corpus_full.jsonl end-to-end (even if the model is weak
## on 77 games — this is a PLUMBING proof), emits a checkpoint + calibration/recall report; the Rust export
## matches torch on golden states; root-inference latency measured on 1 CPU. Honest that 77 games underfits;
## the point is a validated schema->train->Rust pipeline ready for self-play-scale data.
## Report -> tools/ml/train/train_report.md.
