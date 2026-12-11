gen_data.py — MoE training-data generator. Creates 12 behaviorally-extreme param-mutants of a base agent (personality corners: rusher,
megabank, turtle, hair-trigger, pacifist, etc. — see the PROFILES dict, add your own there), round-robins them against each other plus
a spar list, and harvests every replay with both players + seed encoded in the filename (that's the training label).
Setup: drop the script anywhere under the repo (it resolves the root two levels up — eval/tuner/ matches how I run it), 
and place the attached var_v_upload folder at agents/var_v (it's our current best build — Fable's full change-log for it
is in eval/ if you want to review before using it as the base; any agent folder with oracle/params.json works as --base,
including your algos/cfr2_tune). The spar list defaults to six zoo bots + agents/sub_1c + agents/var_v — edit the --spar
defaults to match your paths (you have submission/1c, not agents/sub_1c).
Run from the repo root:
python3 eval/tuner/gen_data.py --base agents/var_v --mutants 12 --games-per-pair 4 --workers 16 --out data/moe_replays
At 16 workers that's ~760 games in a few hours; scale --games-per-pair to taste. Not resumable — a stopped run keeps everything
already harvested. Failures are swallowed (one lost replay each, never the run).
One suggestion: also feed the MoE the ~85 existing distinct behaviors — zoo (40), your algos/ lineage (~30), Fable's session variants
(~15, all staged in eval/variants/ with diffs) — by putting them in the spar list across a few runs. The mutants cover the weird corners;
the existing pool covers the realistic ones.
