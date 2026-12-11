# WORK ORDER — mid/late flood DATASET generator (the gating piece for the MLP). Build under tools/mlctrl/

The reviewer verifies + scales generation on the cluster. Read
tools/captured_breach_oracle.py (reuse its rehydrate+counterfactual sim), strat_zoo/loss_replays/*.replay,
strat_zoo/results/sol_mlp_controller.md (the label/feature spec) + sol_architecture.md FIRST. Working dir
/Users/your-user/Dev/terminal. Write ONLY under tools/mlctrl/.

## Goal
A dataset generator for a mid/late residual-defense decision, per sol's spec. It must produce MANY INDEPENDENT
mid/late flood states (not 8), each with counterfactual-labeled candidate actions, for training + a family-
split held-out eval. Stdlib-only, deterministic, cluster-runnable (heavy generation goes to the cluster).

## State sources (diversify — 8 real captures alone => memorization)
1. REAL captures: the mid/late pre-lethal states from strat_zoo/loss_replays/*.replay (the anchors).
2. SYNTHETIC at scale: run cfr2 (strat_zoo/cfr2_edge or algos/cfr2_tune) vs a PARAMETERIZED flood family
   (vary: scoring lane/corner/tip target, burst cadence, wave size, scout purity, bank trend — reuse
   algos/scout_flood + algos/flood_adaptive as bases) via the harness on the cluster; SNAPSHOT public board
   state at turns 15-40 whenever we are edge/tip-breached or a lane is under sustained scout pressure. cfr2
   need not LOSE the game — we only need the mid/late pressured STATE. Emit each snapshot's stationary units
   (+upgrade/HP), resources, and the incoming wave(s).

## Per-state labels (counterfactual, via the oracle sim)
For each state, enumerate the legal candidate action set = { no-op } ∪ { pre-vetted path-safe base-turret
suffix (1-3 turrets covering the failed tile) × discrete spend/cap level }. For EVERY candidate on the SAME
state, measure over the next 1-2 adversarial waves (sweep wave size ±around the recorded/parameterized wave):
breaches, own-HP lost, and CRITICAL-WAVE MARGIN (extra scouts needed to first-breach), plus SP cost. Store
the full label vector per candidate (not just best) so we can train a ranker or a policy.

## Features (compact, config-normalized, per sol): fortress-complete flag, norm turn, own HP/SP/SP-trend,
reserve+affordability, v3 response type + turns-since, breached tile/lane + repeat count + recent breach dmg,
enemy pure-scout share + burst sizes/cadence + bank trend + wave pressure, base/upgraded turret counts+HP,
range coverage/overlapping DPS on the failed lane, nearest uncovered path segment, and per-candidate features
(cost, added coverage/DPS, distance-to-breach, redundancy, spend level). NO raw 28x28 board, NO final-winner label.

## Output: tools/mlctrl/dataset.jsonl (one row per (state,candidate): features + label vector) + a
family_id per row (replay/param-family) for leave-family-out splits + a manifest of coverage. Provide a CLI:
`python3 tools/mlctrl/gen_dataset.py --states <src> --out dataset.jsonl` and a small self-test.

## Acceptance (the reviewer verifies): generator runs deterministically; produces a schema-valid dataset from the
8 real captures (smoke) AND a documented recipe to scale synthetic generation on the cluster to >=hundreds of
INDEPENDENT families; family_id present; oracle labels match tools/captured_breach_oracle.py on the anchors.
## Report -> strat_zoo/results/datagen_report.md.
