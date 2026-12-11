#!/usr/bin/env bash
# Package any agent dir as a clean, container-safe `python-algo` folder ready to upload.
# Usage: bash tools/package_submission.sh <agent_dir> [out_dir]
set -euo pipefail
SRC="${1:?agent dir}"; OUT="${2:-submission/python-algo}"
rm -rf "$OUT"; mkdir -p "$(dirname "$OUT")"; cp -r "$SRC" "$OUT"
# strip extraneous / non-amd64 files
find "$OUT" -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true
find "$OUT" \( -name "*.pyc" -o -name "*.ps1" -o -name "errorFile*.txt" -o -name "params.pretune*.json" -o -name "evaluate*.py" -o -name "run_field*.py" -o -name "run_gate*.py" -o -name "*_test.py" \
  -o -name "sim_rs.Darwin*" -o -name "sim_rs.abi3.so" \) -delete 2>/dev/null || true
rm -rf "$OUT/results" "$OUT/replays" 2>/dev/null || true
echo "=== package: $OUT ==="
# container-safety checks
NUMPY=$(grep -rln "import numpy" "$OUT" 2>/dev/null | grep -v "\.so" || true)
[ -z "$NUMPY" ] && echo "  numpy: ABSENT (stdlib-only) ✓" || { echo "  NUMPY in: $NUMPY  <-- WILL FORFEIT AT BOOT"; }
SO=$(find "$OUT" -name "sim_rs.Linux-x86_64.abi3.so" | head -1)
if [ -n "$SO" ]; then
  file "$SO" | grep -q "x86-64" && echo "  amd64 .so: ELF x86-64 ✓" || echo "  amd64 .so: WRONG ARCH <--"
  echo "  glibc floor: $(strings "$SO" 2>/dev/null | grep -oE 'GLIBC_[0-9.]+' | sort -V | tail -1)"
else echo "  amd64 .so: MISSING (will fall to pure-Python) <--"; fi
for f in run.sh algo.json algo_strategy.py gamelib; do
  [ -e "$OUT/$f" ] && echo "  $f ✓" || echo "  $f MISSING <--"
done
# third-party imports beyond stdlib+internal
echo "  non-stdlib imports:"; grep -rhoE "^(import|from) [a-zA-Z_]+" "$OUT" 2>/dev/null | awk '{print $2}' | sort -u \
  | grep -vE "^(os|sys|json|time|random|traceback|signal|math|collections|itertools|functools|heapq|copy|struct|dataclasses|typing|__future__|abc|enum|pathlib|gamelib|oracle|simlib|importlib|platform|argparse|re|bisect|operator|queue|unittest|warnings|io|string|contextlib)$" | sed 's/^/    /' || echo "    (none)"
echo "  size: $(du -sh "$OUT" | awk '{print $1}')"
