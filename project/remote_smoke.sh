#!/bin/bash
# Smoke test: unzip aegis_submission.zip to /root/pkg2, run vs meta_rush and meta_fortress
set -e

KDIR=/root/terminal/C1GamesStarterKit
ALGOS_DIR=/root/terminal
PKG=/root/pkg2
ZIP=/root/aegis_submission.zip
RESULTS=/root/smoke_results.log

echo "=== Smoke Test ===" | tee "$RESULTS"
echo "Unzipping to $PKG..." | tee -a "$RESULTS"
rm -rf "$PKG"
mkdir -p "$PKG"
cd "$PKG"
unzip -q "$ZIP"
echo "Unzip done. Contents:" | tee -a "$RESULTS"
ls -la "$PKG/aegis/" | tee -a "$RESULTS"

# Match 1: pkg2/aegis vs meta_rush
WD1=/root/wt_smoke1
mkdir -p "$WD1"
cp "$ALGOS_DIR/configs/special.json" "$WD1/game-configs.json"
echo "" | tee -a "$RESULTS"
echo "=== Smoke Match 1: pkg2/aegis vs meta_rush ===" | tee -a "$RESULTS"
timeout 300 python3 "$KDIR/scripts/run_match.py" \
    "$PKG/aegis" \
    "$ALGOS_DIR/aegis_spar/meta_rush" \
    --workdir "$WD1" \
    > "$WD1/match.log" 2>&1 || echo "match1 returned non-zero"

# Parse result
python3 - <<'PYEOF'
import glob, json
log = open('/root/wt_smoke1/match.log').read()
# Check for winner
won = False
crashed = False
if 'crashed' in log.lower() or 'error' in log.lower() or 'traceback' in log.lower():
    crashed = True
# Look for winner line
for line in log.split('\n'):
    if 'wins' in line.lower() or 'winner' in line.lower() or 'player 1' in line.lower():
        print(f"MATCH1 RESULT: {line.strip()}")
        if 'player 1' in line.lower() or 'p1' in line.lower():
            won = True
# Check replay for winner
replays = glob.glob('/root/wt_smoke1/replays/*.replay') + glob.glob('/root/wt_smoke1/*.replay')
for rf in replays[:1]:
    lines = open(rf).readlines()
    for l in lines[-5:]:
        try:
            d = json.loads(l)
            if 'winner' in d:
                print(f"MATCH1 WINNER: {d['winner']} (1=p1/aegis)")
                won = d.get('winner') == 1
            if 'endStats' in d:
                print(f"MATCH1 endStats: {d['endStats']}")
        except:
            pass
if crashed:
    print("MATCH1 CRASHED - check log!")
    lines = open('/root/wt_smoke1/match.log').readlines()
    for l in lines[-30:]:
        print(l.rstrip())
else:
    # Show last few lines
    lines = open('/root/wt_smoke1/match.log').readlines()
    print("MATCH1 LOG TAIL:")
    for l in lines[-15:]:
        print(l.rstrip())
PYEOF

# Match 2: pkg2/aegis vs meta_fortress
WD2=/root/wt_smoke2
mkdir -p "$WD2"
cp "$ALGOS_DIR/configs/special.json" "$WD2/game-configs.json"
echo "" | tee -a "$RESULTS"
echo "=== Smoke Match 2: pkg2/aegis vs meta_fortress ===" | tee -a "$RESULTS"
timeout 300 python3 "$KDIR/scripts/run_match.py" \
    "$PKG/aegis" \
    "$ALGOS_DIR/aegis_spar/meta_fortress" \
    --workdir "$WD2" \
    > "$WD2/match.log" 2>&1 || echo "match2 returned non-zero"

python3 - <<'PYEOF'
import glob, json
log = open('/root/wt_smoke2/match.log').read()
crashed = False
if 'crashed' in log.lower() or 'traceback' in log.lower():
    crashed = True
for line in log.split('\n'):
    if 'wins' in line.lower() or 'winner' in line.lower() or 'player 1' in line.lower():
        print(f"MATCH2 RESULT: {line.strip()}")
replays = glob.glob('/root/wt_smoke2/replays/*.replay') + glob.glob('/root/wt_smoke2/*.replay')
for rf in replays[:1]:
    lines = open(rf).readlines()
    for l in lines[-5:]:
        try:
            d = json.loads(l)
            if 'winner' in d:
                print(f"MATCH2 WINNER: {d['winner']} (1=p1/aegis)")
            if 'endStats' in d:
                print(f"MATCH2 endStats: {d['endStats']}")
        except:
            pass
if crashed:
    print("MATCH2 CRASHED!")
    lines = open('/root/wt_smoke2/match.log').readlines()
    for l in lines[-30:]:
        print(l.rstrip())
else:
    lines = open('/root/wt_smoke2/match.log').readlines()
    print("MATCH2 LOG TAIL:")
    for l in lines[-15:]:
        print(l.rstrip())
PYEOF

echo "" | tee -a "$RESULTS"
echo "=== Smoke tests complete ===" | tee -a "$RESULTS"
