#!/usr/bin/env python3
"""Defense-only ablation of the v5.4 edge-cannon hybrid."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "algos" / "rescue_strat_adversarial_v54" / "algo_strategy.py"
spec = importlib.util.spec_from_file_location("rescue_v54_hybrid", SOURCE)
if spec is None or spec.loader is None:
    raise RuntimeError("cannot load {}".format(SOURCE))
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)


class AlgoStrategy(module.AlgoStrategy):
    EDGE_CANNON_ROUTE_OFFENSE = False


if __name__ == "__main__":
    AlgoStrategy().start()
