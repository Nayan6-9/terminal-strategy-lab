"""Small import bridge to the isolated, engine-faithful CFR simulator.

The response lab is deliberately a separate package.  It reuses the existing simulator as a
read-only mechanics oracle; it does not import or modify the promoted algorithm.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SIM_ROOT = ROOT / "algos" / "cfr2_15"
if str(SIM_ROOT) not in sys.path:
    sys.path.insert(0, str(SIM_ROOT))

from simlib.config_sim import SimConfig  # noqa: E402
from simlib.pathfinder import (  # noqa: E402
    BL,
    BR,
    TL,
    TR,
    edge_tiles,
    in_bounds,
    target_edge_for_spawn,
)
from simlib.simulator import simulate_action_phase  # noqa: E402
from simlib.state import Mobile, Player, State, Structure  # noqa: E402

__all__ = [
    "BL", "BR", "TL", "TR", "SimConfig", "Mobile", "Player", "State", "Structure",
    "edge_tiles", "in_bounds", "target_edge_for_spawn", "simulate_action_phase",
]
