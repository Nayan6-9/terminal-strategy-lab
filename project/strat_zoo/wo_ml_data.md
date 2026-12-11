# WORK ORDER — ML PIVOT Day 0-2: the DATA CONTRACT (schema + replay extractor + self-play gen). Build under tools/ml/

The reviewer verifies. Read strat_zoo/results/sol_pivot.md (the FULL plan — state
representation, action-space representation, training data contract sections), tools/mlctrl/* (reuse the
oracle/state-capture machinery), engine/harness.py, engine/replay.py, configs/special.json FIRST. Working dir
/Users/your-user/Dev/terminal. Write ONLY under tools/ml/.

## Goal (Day 0-2 foundation for the learned-policy/value pivot)
Build the canonical DATA CONTRACT + tooling. NO model training yet — just the schema, extractor, and self-play
generator, so the training corpus can be produced. stdlib-only for extraction; deterministic; cluster-scalable.

1. tools/ml/schema.py — the canonical record `mlterm.rec.v1`: (state, our_action, opp_action, next_state,
   outcome{wdl,final_hp,tiebreak}, metadata{turn, phase, opponent_id, family, seed, side}). Define the
   PERSPECTIVE-CANONICAL feature encoding per sol: a 28x28 multi-plane tensor (mobile occupancy / most-recent
   action-phase pressure, engine-derived passability + path-distance maps, current turret/support coverage +
   damage/shield maps, recent breach/spawn/placement maps over a short history window) + GLOBAL/history scalars
   (both HP/SP/MP/income/caps, turn + turns-remaining, stationary board value, spend/bank trends, breach
   history, recent unit-type/lane mixtures), all config-normalized; left-right mirror augmentation flag; never
   include the opponent's current simultaneous action. Also define the HIERARCHICAL legality-masked ACTION
   representation (budget/intent heads; per-cell stationary head {none,wall,turret,support,upgrade,remove};
   1-2 mobile packets {unit type, spawn edge/cell, count/budget-fraction bin incl max-affordable}) + the
   constrained decoder contract (decoder owns legality/affordability/path-safety/ordering/serialization).
2. tools/ml/extract_replays.py — parse a .replay -> canonical records from BOTH player perspectives, with
   phase (early<=15 / mid 16-30 / late 30+) + family + time metadata for whole-game/opponent/time splits
   (NEVER split adjacent frames across folds). Run it on data/replays_seed/*.replay to emit the seed dataset
   + a manifest (counts by phase/opponent/outcome). Reuse engine/replay.py.
3. tools/ml/selfplay_gen.py + a cluster recipe — generate self-play games on the cluster: a LEAGUE (cb=
   strat_zoo/cfr2_edge, algos/cfr2_tune, algos/search_v8_l00_hard5, the zoo, + injectable exploiters) paired
   round-robin/PSRO-sampled, via the harness, keep_replay, then feed extract_replays -> records. Emit the
   cluster sbatch recipe (secondary/scavenger, many workers) to scale to thousands of games. Balance phases.

## Acceptance (the reviewer verifies): stdlib self-test; extract_replays produces schema-valid canonical records
## from data/replays_seed with a phase/opponent/outcome manifest; feature tensors are perspective-canonical +
## config-normalized (document the plane list + scalar list); the self-play recipe is documented + dry-run-valid.
## NO training, NO torch/numpy in the runtime path (extraction may use stdlib only). Report -> strat_zoo/results/ml_data_report.md.
