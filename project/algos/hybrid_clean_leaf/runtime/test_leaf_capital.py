from __future__ import annotations

import glob
import json
from pathlib import Path
from types import SimpleNamespace
import unittest

from core.candidates import generate_candidates
from core.candidates.mechanics import ConfigView
from core.game import public_state_from_replay_frame
from runtime.matrix_agent import (
    _MechanicsCaller,
    _stationary_capital,
    generate_mechanics_provider,
    procedural_leaf,
)


REPO = Path(__file__).resolve().parents[3]


def _special_config():
    return json.loads((REPO / "configs" / "special.json").read_text(encoding="utf-8"))


class LeafCapitalTests(unittest.TestCase):
    def test_equal_cost_sp_to_structure_preserves_stationary_capital(self):
        cfg = _special_config()
        view = ConfigView(cfg)
        turret_cost = view.unit(2).cost_sp
        player = lambda sp: SimpleNamespace(hp=view.starting_hp, sp=sp, mp=0.0)
        liquid = SimpleNamespace(
            p1=player(turret_cost), p2=player(0.0), structures=(),
        )
        built = SimpleNamespace(
            p1=player(0.0), p2=player(0.0),
            structures=(SimpleNamespace(
                x=13, y=12, unit=2, player=1, upgraded=False,
                pending_removal=False, hp=view.unit(2).hp,
            ),),
        )
        self.assertGreater(turret_cost, 0.0)
        self.assertAlmostEqual(
            _stationary_capital(liquid, 1, view),
            _stationary_capital(built, 1, view),
            places=12,
        )

    def test_captured_m0000_turn_zero_hold_is_not_strictly_dominant(self):
        matches = sorted(glob.glob(str(
            REPO / "results" / "hybrid_clean_cluster" / "exact_package_smoke_9507410"
            / "m0000_python-algo_vs_cb" / "replays" / "*.replay"
        )))
        self.assertTrue(matches, "captured job-9507410 m0000 replay is required")
        records = [json.loads(line) for line in Path(matches[0]).read_text().splitlines() if line.strip()]
        cfg = records[0]
        deploy = next(
            frame for frame in records
            if frame.get("turnInfo", [None, None])[:2] == [0, 0]
        )
        state = public_state_from_replay_frame(deploy, cfg=cfg)
        rows = generate_candidates(state, 1, cfg)
        columns = generate_candidates(state, 2, cfg)
        self.assertEqual("hold-bank", rows.actions[0].label)

        caller = _MechanicsCaller(generate_mechanics_provider())
        mechanics_cfg = caller.coerce_config(cfg)
        node = caller.begin(state)
        matrix = [
            [
                procedural_leaf(
                    caller.step_joint(node, row, column, mechanics_cfg), cfg, state,
                )
                for column in columns.actions
            ]
            for row in rows.actions
        ]
        hold_strictly_dominates_all_rows = all(
            all(matrix[0][column] > matrix[row][column] + 1.0e-12
                for column in range(len(columns)))
            for row in range(1, len(rows))
        )
        self.assertFalse(hold_strictly_dominates_all_rows)
        self.assertTrue(any(
            matrix[row][column] >= matrix[0][column] - 1.0e-12
            for row in range(1, len(rows))
            for column in range(len(columns))
        ))


if __name__ == "__main__":
    unittest.main()
