#!/usr/bin/env bash
# Stage the RL pipeline to the cluster and submit the CPU self-play -> extract -> train job.
# Idempotent: re-run to re-stage + re-submit. Run from the Mac (needs ssh as rianatri).
set -euo pipefail

CLUSTER="your-user@your-cluster"
STAGE="/u/your-user/scratch/terminal-rl"
VENV="${STAGE}/venv"
LOCAL="/Users/your-user/Dev/terminal"

echo "==> 1. remote stage dir"
ssh "${CLUSTER}" "mkdir -p '${STAGE}'"

echo "==> 2. rsync agents + engine + configs + pipelines (exclude replays/results/pyc/venv)"
rsync -az --delete \
  --exclude='__pycache__/' --exclude='*.pyc' --exclude='results/' --exclude='replays/' \
  --exclude='venv/' --exclude='target/' --exclude='*.replay' \
  --relative \
  "${LOCAL}/./algos/search_v8_l00_hard5" \
  "${LOCAL}/./algos/baseline" \
  "${LOCAL}/./algos/zoo/jpaulson_edge5" \
  "${LOCAL}/./algos/zoo/lostkids_2l" \
  "${LOCAL}/./algos/zoo/snorkeldink_v3_3" \
  "${LOCAL}/./algos/zoo/spf51_v7" \
  "${LOCAL}/./algos/zoo/midwest_funnel" \
  "${LOCAL}/./algos/zoo/mymg70_pinkvenom" \
  "${LOCAL}/./strat_zoo/cfr2" \
  "${LOCAL}/./strat_zoo/sog2" \
  "${LOCAL}/./engine" \
  "${LOCAL}/./configs" \
  "${LOCAL}/./pipelines" \
  "${LOCAL}/./C1GamesStarterKit/engine.jar" \
  "${LOCAL}/./C1GamesStarterKit/game-configs.json" \
  "${CLUSTER}:${STAGE}/"

echo "==> 3. build (or reuse) a CPU torch + numpy venv on the LOGIN node (internet; NFS-shared to compute)"
ssh "${CLUSTER}" "bash -lc '
  set -e
  if [ ! -x \"${VENV}/bin/python3\" ]; then python3 -m venv \"${VENV}\"; fi
  source \"${VENV}/bin/activate\"
  python3 -m pip install --upgrade pip >/dev/null
  python3 -c \"import torch\" 2>/dev/null || python3 -m pip install torch --index-url https://download.pytorch.org/whl/cpu
  python3 -c \"import numpy\" 2>/dev/null || python3 -m pip install numpy
  python3 -c \"import torch,numpy,platform; print(\\\"venv ok:\\\", torch.__version__, numpy.__version__, platform.machine())\"
'"

echo "==> 4. submit (scavenger, 16 CPU, 32G, no -A)"
JOBID=$(ssh "${CLUSTER}" "cd '${STAGE}' && sbatch --parsable pipelines/rl/rl_cpu.sbatch")
echo "    submitted job ${JOBID}"
echo ""
echo "==> watch:  ssh ${CLUSTER} 'squeue -j ${JOBID}'"
echo "    log:    ssh ${CLUSTER} 'tail -f ${STAGE}/terminal_rl-${JOBID}.out'"
echo "    pull:   scp ${CLUSTER}:${STAGE}/results/value_net.pt ${LOCAL}/results/"
