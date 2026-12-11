"""Parse SoG2 debug telemetry and harness results without modifying shared tooling.

Usage: ``python3 strat_zoo/sog2/evaluate.py strat_zoo/results/<run-dir>``.
"""
from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path


METRIC = re.compile(r"\[sog2\] METRIC\s+(.*)")
FIELD = re.compile(r"([A-Za-z_]+)=([^\s]+)")


def _percentile(values, q):
    return values[max(0, min(len(values) - 1, math.ceil(q * len(values)) - 1))]


def parse(run_dir):
    run_dir = Path(run_dir)
    rows = []
    for log in sorted(run_dir.rglob("engine_out.log")):
        for line in log.read_text(errors="replace").splitlines():
            match = METRIC.search(line)
            if not match:
                continue
            data = dict(FIELD.findall(match.group(1)))
            if "latency_ms" in data:
                rows.append(data)
    if not rows:
        raise ValueError(f"no SoG2 METRIC rows under {run_dir}")
    latencies = sorted(float(row["latency_ms"]) for row in rows)
    numeric = lambda name: [float(row.get(name, 0.0)) for row in rows]
    summary = {
        "turns": len(rows),
        "latency_ms": {
            "p50": _percentile(latencies, .50), "p95": _percentile(latencies, .95),
            "p99": _percentile(latencies, .99), "max": latencies[-1],
        },
        "means": {
            name: round(sum(numeric(name)) / len(rows), 3)
            for name in ("tree_expansions", "forward_tree_expansions", "node_expansions",
                         "cfr_sweeps", "sim_rollouts", "rollout_requests", "cache_hits",
                         "cache_misses", "raw_candidates", "unique_prepared", "samples",
                         "net_evals", "net_cache_hits", "net_ms")
        },
        "value_net_enabled_turns": sum(int(row.get("net_enabled", "0")) for row in rows),
        "deadline_hits": sum(int(row.get("deadline_hit", "0")) for row in rows),
        "restricted_turns": sum(int(row.get("restricted", "0")) for row in rows),
    }
    results = run_dir / "results.json"
    if results.exists():
        matches = json.loads(results.read_text())
        summary["matches"] = len(matches)
        summary["harness_timeouts"] = sum(bool(match.get("timed_out")) for match in matches)
        players = [player for match in matches for player in (match.get("p1"), match.get("p2"))
                   if isinstance(player, dict) and player.get("name") == "sog2_val"]
        summary["sog2_val_crashes"] = sum(bool(player.get("crashed")) for player in players)
        summary["sog2_val_timeout_deaths"] = sum(bool(player.get("timeout_death")) for player in players)
    return summary


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: evaluate.py <harness run directory>")
    print(json.dumps(parse(sys.argv[1]), indent=2, sort_keys=True))
