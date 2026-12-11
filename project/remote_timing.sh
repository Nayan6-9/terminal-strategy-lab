#!/bin/bash
# Timing audit: aegis vs meta_fortress, --workdir /root/wt
set -e
WD=/root/wt
KDIR=/root/terminal/C1GamesStarterKit
ALGOS_DIR=/root/terminal

mkdir -p "$WD"
cp "$ALGOS_DIR/configs/special.json" "$WD/game-configs.json"

LOG="$WD/timing_match.log"
echo "Starting timing match aegis vs meta_fortress..."
timeout 300 python3 "$KDIR/scripts/run_match.py" \
    "$ALGOS_DIR/aegis" \
    "$ALGOS_DIR/aegis_spar/meta_fortress" \
    --workdir "$WD" \
    > "$LOG" 2>&1 || true

echo "Match done, parsing timing..."

# Extract p1Stats time lines
python3 - <<'PYEOF'
import json, re, sys

log_path = "/root/wt/timing_match.log"
# Also try the replay for timing
import glob, os

times_p1 = []
times_p2 = []

# Parse from log - look for p1Stats and p2Stats JSON lines
with open(log_path, 'r') as f:
    for line in f:
        line = line.strip()
        # Look for timing in JSON format
        try:
            if '"p1Stats"' in line or '"p2Stats"' in line:
                # Could be partial JSON or full turn state
                data = json.loads(line)
                if 'p1Stats' in data and isinstance(data['p1Stats'], list):
                    # p1Stats[5] or similar may have timing
                    pass
        except:
            pass
        # Also look for timing lines like "Turn X time: Y ms"
        m = re.search(r'[Pp]1.*?(\d+\.?\d*)\s*ms', line)
        if m:
            times_p1.append(float(m.group(1)))
        m = re.search(r'[Pp]2.*?(\d+\.?\d*)\s*ms', line)
        if m:
            times_p2.append(float(m.group(1)))

# Try replay file
replay_files = glob.glob('/root/wt/replays/*.replay') + glob.glob('/root/wt/*.replay')
if not replay_files:
    replay_files = glob.glob('/root/terminal/C1GamesStarterKit/*.replay')

turn_times_p1 = []
turn_times_p2 = []

for rf in replay_files[:1]:
    print(f"Parsing replay: {rf}")
    with open(rf, 'r') as f:
        for line in f:
            try:
                data = json.loads(line.strip())
                # Check for turn stats with timing info
                if 'p1Stats' in data:
                    stats = data['p1Stats']
                    if isinstance(stats, list) and len(stats) > 5:
                        # Common format: [cores, bits, hp, time_ms, ...]
                        # or stats may contain timing
                        pass
                if 'events' in data:
                    pass
                # Look for 'time' field
                if isinstance(data, dict):
                    for k in ['timeTaken', 'time', 'p1Time', 'p2Time']:
                        if k in data:
                            val = data[k]
                            if isinstance(val, (int, float)):
                                if 'p1' in k or k == 'timeTaken':
                                    turn_times_p1.append(float(val))
                                elif 'p2' in k:
                                    turn_times_p2.append(float(val))
                # Check for list format timing
                if 'p1Stats' in data and isinstance(data['p1Stats'], list):
                    ps = data['p1Stats']
                    # p1Stats format varies; check if last element looks like timing
                    if len(ps) >= 6:
                        t = ps[5]
                        if isinstance(t, (int, float)) and 0 < t < 50000:
                            turn_times_p1.append(float(t))
                if 'p2Stats' in data and isinstance(data['p2Stats'], list):
                    ps = data['p2Stats']
                    if len(ps) >= 6:
                        t = ps[5]
                        if isinstance(t, (int, float)) and 0 < t < 50000:
                            turn_times_p2.append(float(t))
            except:
                pass

if turn_times_p1:
    turn_times_p1.sort()
    n = len(turn_times_p1)
    p95_idx = int(0.95 * n)
    print(f"P1 (aegis) turn times ({n} turns):")
    print(f"  max={max(turn_times_p1):.0f}ms  p95={turn_times_p1[p95_idx]:.0f}ms  total={sum(turn_times_p1):.0f}ms")
    over = [t for t in turn_times_p1 if t > 3000]
    print(f"  turns >3000ms: {len(over)} {over[:5]}")
else:
    print("No p1 turn times found in replay - checking log...")
    print(f"Log lines mentioning time (first 20):")
    with open(log_path, 'r') as f:
        count = 0
        for line in f:
            if 'time' in line.lower() or 'ms' in line.lower():
                print(f"  {line.rstrip()}")
                count += 1
                if count >= 20:
                    break

if turn_times_p2:
    turn_times_p2.sort()
    n = len(turn_times_p2)
    p95_idx = int(0.95 * n)
    print(f"P2 (meta_fortress) turn times ({n} turns):")
    print(f"  max={max(turn_times_p2):.0f}ms  p95={turn_times_p2[p95_idx]:.0f}ms  total={sum(turn_times_p2):.0f}ms")

# Show match result
print("\n--- Match log tail ---")
with open(log_path, 'r') as f:
    lines = f.readlines()
    for line in lines[-20:]:
        print(line.rstrip())
PYEOF
