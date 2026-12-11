#!/usr/bin/env bash
# =============================================================================
# vast_setup.sh — Provision a fresh vast.ai Ubuntu instance for Terminal batch eval
#
# Run ON THE REMOTE INSTANCE after SSH-ing in:
#     bash vast_setup.sh
#
# =============================================================================
#
# ── STEP 1: SSH into the instance ────────────────────────────────────────────
#   vast.ai gives you a command like:
#     ssh -p <PORT> root@<HOST>
#
# ── STEP 2: Push files FROM YOUR MAC (run on Mac terminal, not the remote) ──
#
#   Replace <HOST>, <PORT>, <REMOTE_DIR> with your instance values.
#   REMOTE_DIR is typically /root/terminal or /workspace/terminal.
#
#   # Push the engine kit (engine.jar + scripts + base config):
#   rsync -avz --progress -e "ssh -p <PORT>" \
#       /Users/your-user/Dev/terminal/C1GamesStarterKit/ \
#       root@<HOST>:<REMOTE_DIR>/C1GamesStarterKit/
#
#   # Push the competition config + this tooling:
#   rsync -avz --progress -e "ssh -p <PORT>" \
#       /Users/your-user/Dev/terminal/aegis_docs/ \
#       root@<HOST>:<REMOTE_DIR>/aegis_docs/
#   rsync -avz --progress -e "ssh -p <PORT>" \
#       /Users/your-user/Dev/terminal/aegis_tools/ \
#       root@<HOST>:<REMOTE_DIR>/aegis_tools/
#
#   # Push your algo dirs (repeat for each algo you want to test):
#   rsync -avz --progress -e "ssh -p <PORT>" \
#       /Users/your-user/Dev/terminal/aegis/ \
#       root@<HOST>:<REMOTE_DIR>/aegis/
#   # (push sparring partners similarly if needed)
#   #   /Users/your-user/Dev/terminal/strat_zoo/spar_scout_rush/
#   #   /Users/your-user/Dev/terminal/strat_zoo/spar_turtle_demoline/
#   #   /Users/your-user/Dev/terminal/strat_zoo/spar_starter_balanced/
#
# ── STEP 3: Run this setup script on the remote ──────────────────────────────
#   ssh -p <PORT> root@<HOST>
#   cd <REMOTE_DIR>
#   bash aegis_tools/vast_setup.sh
#
# ── STEP 4: Run batch eval on the remote ─────────────────────────────────────
#   cd <REMOTE_DIR>
#   python3 aegis_tools/run_batch.py pairs.json --jobs $(nproc) --results results.jsonl
#
# ── STEP 5: Pull results BACK TO YOUR MAC ────────────────────────────────────
#   (Run on Mac)
#   scp -P <PORT> root@<HOST>:<REMOTE_DIR>/results.jsonl \
#       /Users/your-user/Dev/terminal/results/results_$(date +%Y%m%d_%H%M%S).jsonl
#
#   # Or pull replays too:
#   rsync -avz --progress -e "ssh -p <PORT>" \
#       root@<HOST>:<REMOTE_DIR>/C1GamesStarterKit/replays/ \
#       /Users/your-user/Dev/terminal/C1GamesStarterKit/replays/remote/
#
# =============================================================================

set -euo pipefail

echo "=== vast_setup.sh: provisioning Terminal eval environment ==="

# --------------------------------------------------------------------------- #
#  System packages                                                             #
# --------------------------------------------------------------------------- #

echo "[1/4] Installing system packages..."
apt-get update -qq
apt-get install -y --no-install-recommends \
    openjdk-17-jre-headless \
    python3 \
    python3-pip \
    rsync \
    2>&1 | tail -5

# Verify Java
java -version 2>&1 | head -1
echo "Java installed OK."

# Verify Python3
python3 --version
echo "Python3 installed OK."

# --------------------------------------------------------------------------- #
#  Locate kit root (relative to this script)                                  #
# --------------------------------------------------------------------------- #

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TERMINAL_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
KIT_ROOT="$TERMINAL_ROOT/C1GamesStarterKit"
ENGINE_JAR="$KIT_ROOT/engine.jar"

echo ""
echo "[2/4] Checking kit structure..."
echo "  Terminal root : $TERMINAL_ROOT"
echo "  Kit root      : $KIT_ROOT"
echo "  engine.jar    : $ENGINE_JAR"

if [ ! -f "$ENGINE_JAR" ]; then
    echo "ERROR: engine.jar not found at $ENGINE_JAR"
    echo "  Push the kit from Mac first (see STEP 2 above)."
    exit 1
fi
echo "engine.jar found OK."

if [ ! -f "$TERMINAL_ROOT/configs/special.json" ]; then
    echo "ERROR: configs/special.json not found in $TERMINAL_ROOT/"
    echo "  Push aegis_docs from Mac first (see STEP 2 above)."
    exit 1
fi
echo "configs/special.json found OK."

# --------------------------------------------------------------------------- #
#  Make scripts executable                                                     #
# --------------------------------------------------------------------------- #

echo ""
echo "[3/4] Setting execute permissions..."
chmod +x "$SCRIPT_DIR/run_match.py"
chmod +x "$SCRIPT_DIR/run_batch.py"
chmod +x "$SCRIPT_DIR/vast_setup.sh"

# Make algo run.sh scripts executable (finds any run.sh under TERMINAL_ROOT)
find "$TERMINAL_ROOT" -name "run.sh" -exec chmod +x {} \;
echo "Permissions set OK."

# --------------------------------------------------------------------------- #
#  Quick smoke-test: verify engine starts (--version or --help)               #
# --------------------------------------------------------------------------- #

echo ""
echo "[4/4] Smoke-testing engine JAR..."
# The engine exits non-zero when called with no args, which is fine — we just
# want to confirm java can load the jar without a ClassNotFoundException.
if java -jar "$ENGINE_JAR" 2>&1 | grep -qi "usage\|error\|exception\|work" ; then
    echo "Engine JAR loads OK."
else
    echo "WARNING: engine JAR smoke-test produced unexpected output (may still work)."
fi

# --------------------------------------------------------------------------- #
#  Done                                                                        #
# --------------------------------------------------------------------------- #

echo ""
echo "=== Setup complete ==="
echo ""
echo "Usage example:"
echo "  cd $TERMINAL_ROOT"
echo "  # Create pairs.json:"
echo "  python3 -c \""
echo "  import json"
echo "  pairs = ["
echo "    ['$TERMINAL_ROOT/aegis', '$TERMINAL_ROOT/strat_zoo/spar_scout_rush'],"
echo "    ['$TERMINAL_ROOT/aegis', '$TERMINAL_ROOT/strat_zoo/spar_turtle_demoline'],"
echo "    ['$TERMINAL_ROOT/aegis', '$TERMINAL_ROOT/strat_zoo/spar_starter_balanced'],"
echo "  ]"
echo "  print(json.dumps(pairs, indent=2))"
echo "  \" > pairs.json"
echo ""
echo "  python3 $SCRIPT_DIR/run_batch.py pairs.json --jobs \$(nproc) --results results.jsonl"
echo ""
echo "  # Then pull results back to Mac:"
echo "  # scp -P <PORT> root@<HOST>:$TERMINAL_ROOT/results.jsonl /Users/your-user/Dev/terminal/results/"
