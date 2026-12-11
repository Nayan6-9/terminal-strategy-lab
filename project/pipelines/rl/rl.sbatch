#!/bin/bash
#SBATCH --job-name=terminal_rl
#SBATCH --partition=eng-research-gpu
#SBATCH -A jimeng-cs-eng
#SBATCH --nodes=1
#SBATCH --gres=gpu:A10:1
#SBATCH --cpus-per-task=16
#SBATCH --time=04:00:00
#SBATCH --output=/u/rianatri/scratch/terminal/results/terminal_rl-%j.out
set -e
cd /u/rianatri/scratch/terminal
echo "node: $(hostname)  gpu: $(nvidia-smi -L 2>/dev/null | head -1)  py: $(python3 --version)"

# One self-play -> extract -> train iteration. Loop this (or wrap in a driver) for RSL.
# 1) SELF-PLAY: generate games (CPU-parallel; big pools better on `scavenger`, see ~/dev/compute.md).
python3 pipelines/selfplay/selfplay.py \
  --agents algos/search_v8_l00_hard5 algos/baseline algos/zoo/jpaulson_edge5 algos/zoo/lostkids_2l \
  --configs configs/competition.json \
  --games 4 --workers 16 --out results/rl_selfplay

# 2) EXTRACT training data from the replays.
python3 pipelines/selfplay/extract.py \
  --glob "results/rl_selfplay_*/**/*.replay" --out results/rl_data.jsonl

# 3) TRAIN the value net (GPU).
python3 pipelines/rl/train_value.py \
  --data results/rl_data.jsonl --out results/value_net.pt --epochs 60

echo DONE
# Next iteration: plug value_net.pt into strat_zoo/sog/ CVPN oracle, re-run self-play with the stronger
# agent in the pool, re-extract, re-train. That loop is the RSL (reinforcement self-play learning) engine.
