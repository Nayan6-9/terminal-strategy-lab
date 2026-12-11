#!/usr/bin/env bash
#SBATCH --job-name=terminal_rl
#SBATCH --partition=scavenger
#SBATCH --cpus-per-task=16
#SBATCH --mem=32G
#SBATCH --time=06:00:00
#SBATCH --output=%x-%j.out
#SBATCH --error=%x-%j.err
#
# RL post-training iteration 1 (CPU / scavenger — self-play is engine-game-bound, the value MLP is tiny).
# self-play (strong agents vs a diverse field) -> extract (state,outcome) -> train the learned value net.
# Produces results/value_net.pt -> the learned CVPN oracle for strat_zoo/sog2 (the RSL loop; see
# pipelines/rl/POSTTRAIN.md). Staged + submitted by pipelines/rl/submit_rl.sh.
set -euo pipefail

STAGE="/u/rianatri/scratch/terminal-rl"
VENV="${STAGE}/venv"
cd "$STAGE"

echo "==== NODE ===="; hostname; nproc; python3 --version
source "$VENV/bin/activate"
python3 -c "import torch,numpy; print('torch',torch.__version__,'numpy',numpy.__version__,'threads',torch.get_num_threads())"
java -version 2>&1 | head -1 || { echo "FATAL: no java (engine.jar needs it)"; exit 1; }
export TERMINAL_ENGINE_JAR="${STAGE}/C1GamesStarterKit/engine.jar"

echo "==== 1) SELF-PLAY (strong agents vs diverse field) ===="
python3 pipelines/selfplay/selfplay.py \
  --agents algos/search_v8_l00_hard5 strat_zoo/cfr2 strat_zoo/sog2 algos/baseline \
           algos/zoo/jpaulson_edge5 algos/zoo/lostkids_2l algos/zoo/snorkeldink_v3_3 \
           algos/zoo/spf51_v7 algos/zoo/midwest_funnel algos/zoo/mymg70_pinkvenom \
  --configs configs/competition.json \
  --games 3 --workers 16 --timeout 300 --out results/rl_selfplay

echo "==== 2) EXTRACT (state, deploys, outcome) records ===="
python3 pipelines/selfplay/extract.py \
  --glob "results/rl_selfplay*/**/*.replay" --out results/rl_data.jsonl
wc -l results/rl_data.jsonl

echo "==== 3) TRAIN value net (CPU) ===="
python3 pipelines/rl/train_value.py \
  --data results/rl_data.jsonl --out results/value_net.pt --epochs 60

echo "==== DONE ===="
ls -la results/value_net.pt results/rl_data.jsonl
