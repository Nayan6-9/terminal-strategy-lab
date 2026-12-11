#!/usr/bin/env bash
# run_full_verification.sh — Run on the vast.ai box.
# Steps:
#   1) Unit suite
#   2) Replay regression (AEGIS_HEAVY=1)
#   3) Ladder: aegis vs [python-algo, balanced, shield_rush, meta_rush, meta_fortress, turret_spam]
#              x3 per side + 2 mirrors = 38 matches, --jobs 8
#   4) For each aegis loss, rerun once with --workdir /root/keep_<n>
# Outputs: /root/unit_suite.log, /root/replay_regression.log, /root/ladder_results.jsonl, /root/ladder.log

set -euo pipefail

BASE=/root/terminal
AEGIS=$BASE/aegis
TOOLS=$BASE/aegis_tools
TESTS=$BASE/aegis_tests
DOCS=$BASE/aegis_docs

echo "=== [1] Unit suite ===" | tee /root/unit_suite.log
cd /root/terminal
timeout 900 python3 -m unittest discover aegis_tests -v 2>&1 | tee -a /root/unit_suite.log
echo "Unit suite exit: $?" | tee -a /root/unit_suite.log

echo "=== [2] Replay regression ===" | tee /root/replay_regression.log
cd /root/terminal
AEGIS_HEAVY=1 timeout 1200 python3 -m unittest aegis_tests.test_replay_regression -v 2>&1 | tee -a /root/replay_regression.log
echo "Replay regression exit: $?" | tee -a /root/replay_regression.log

echo "=== [3] Generate ladder pairs ===" | tee /root/ladder.log
python3 $BASE/aegis_docs/gen_ladder_pairs.py 2>&1 | tee -a /root/ladder.log

echo "=== [4] Run ladder (38 matches, --jobs 8) ===" | tee -a /root/ladder.log
rm -f /root/ladder_results.jsonl
timeout 3600 python3 $TOOLS/run_batch.py /root/ladder_pairs.json \
    --jobs 8 \
    --results /root/ladder_results.jsonl \
    2>&1 | tee -a /root/ladder.log
echo "Ladder exit: $?" | tee -a /root/ladder.log

echo "=== [5] Rerun each aegis loss with --workdir ===" | tee -a /root/ladder.log
python3 - <<'PYEOF' 2>&1 | tee -a /root/ladder.log
import json, os, subprocess, sys

AEGIS = "/root/terminal/aegis"
TOOLS = "/root/terminal/aegis_tools"
results = []
with open("/root/ladder_results.jsonl") as f:
    for line in f:
        line = line.strip()
        if line:
            results.append(json.loads(line))

losses = []
for r in results:
    p1 = r.get("p1_algo", "")
    p2 = r.get("p2_algo", "")
    winner = r.get("winner")
    if "aegis" in p1 and winner == 2:
        losses.append((p1, p2, r))
    elif "aegis" in p2 and winner == 1:
        losses.append((p1, p2, r))

print(f"Aegis losses to rerun: {len(losses)}")
for idx, (p1, p2, _) in enumerate(losses):
    wdir = f"/root/keep_{idx}"
    os.makedirs(wdir, exist_ok=True)
    cmd = [
        "python3", f"{TOOLS}/run_match.py",
        p1, p2,
        "--workdir", wdir,
        "--timeout", "300",
    ]
    print(f"Rerunning loss {idx}: {p1} vs {p2} -> {wdir}")
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=360)
    print("stdout:", result.stdout.strip())
    if result.stderr:
        print("stderr:", result.stderr.strip()[:500])
PYEOF

echo "=== DONE ===" | tee -a /root/ladder.log
