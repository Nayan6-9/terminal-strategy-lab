from __future__ import annotations

import json
from pathlib import Path
import unittest

from strat_zoo.sog_moe2.oracle.experts import resolve_expert_set
from strat_zoo.sog_moe2.oracle.moe_experts import revalidate
from strat_zoo.sog_moe2.simlib.config_sim import SimConfig
from strat_zoo.sog_moe2.simlib.pathfinder import HALF, in_bounds


class MoEExpertTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[3]
        cls.cfg = SimConfig(raw=json.loads((root / "configs/competition.json").read_text()))

    def test_live_config_revalidation_makes_legal_fast_sim_maze(self):
        layout = revalidate(self.cfg)
        self.assertTrue(layout.maze_fast_valid)
        self.assertGreater(layout.wall_hp, 0)
        self.assertEqual(10, layout.front_density_threshold)  # 4 * live 2.5-tile turret range
        self.assertTrue(all(y < HALF and in_bounds(x, y) for x, y in layout.maze_walls))

    def test_specialist_domains_are_exact_and_factory_is_disabled(self):
        self.assertTrue(resolve_expert_set("siege", True).allows("siege+demolisher_line"))
        self.assertFalse(resolve_expert_set("siege", True).allows("scout_rush+least_damage_wave"))
        self.assertFalse(revalidate(self.cfg).factory_available)


if __name__ == "__main__":
    unittest.main()
