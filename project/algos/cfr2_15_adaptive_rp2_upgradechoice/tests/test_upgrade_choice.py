from __future__ import annotations

from dataclasses import replace
import json
import sys
import unittest
from pathlib import Path

ALGO = Path(__file__).resolve().parents[1]
ROOT = ALGO.parents[1]
sys.path.insert(0, str(ALGO))
sys.path.insert(0, str(ALGO / "simlib"))

from algo_strategy import AlgoStrategy, _dedupe_resolved_candidates
from config_sim import SimConfig
from gameconfig import has_material_upgrade
from oracle.adapter import Board, DF, SSpec, resolve_my_plan
from oracle.enumerator import enumerate_candidates, fortress_plan
from oracle.params import Params
from oracle.responses import project_opponent


def raw_config():
    return json.loads((ROOT / "configs" / "special.json").read_text())


def config(raw=None):
    return SimConfig(raw=raw if raw is not None else raw_config())


def board(cfg, *, my_sp=40.0, my_mp=0.0, opp_sp=40.0, opp_mp=0.0,
          my_structs=(), opp_structs=()):
    mine, theirs = list(my_structs), list(opp_structs)
    return Board(cfg, 1, 30.0, 30.0, my_sp, my_mp, opp_sp, opp_mp,
                 mine, theirs, {(s.x, s.y) for s in mine + theirs})


class MaterialUpgradeTests(unittest.TestCase):
    def test_every_live_gamelib_upgrade_field_is_material(self):
        fields = (
            "health", "dmg_mobile", "dmg_struct", "attack_range", "shield_range",
            "shield_per_unit", "shield_bonus_per_y", "speed",
        )
        base = config().stat(DF, False)
        for field in fields:
            with self.subTest(field=field):
                self.assertTrue(has_material_upgrade(base, replace(
                    base, **{field: getattr(base, field) + 1.0})))

    def test_cost_only_upgrade_is_not_material(self):
        base = config().stat(DF, False)
        self.assertFalse(has_material_upgrade(base, replace(base, cost_sp=base.cost_sp + 4.0)))

    def test_special_destructor_upgrade_has_live_projected_parity(self):
        cfg = config()
        base, upgraded = cfg.stat(DF, False), cfg.stat(DF, True)
        self.assertEqual((base.dmg_mobile, base.attack_range), (5.0, 4.5))
        self.assertEqual((upgraded.dmg_mobile, upgraded.attack_range), (16.0, 3.5))
        self.assertEqual(base.upgrade_cost(), 4.0)
        self.assertTrue(has_material_upgrade(base, upgraded))

        mine = SSpec(3, 12, DF, False, cfg.full_hp(DF, False), 1, False, 1)
        theirs = SSpec(24, 15, DF, False, cfg.full_hp(DF, False), 2, False, 2)
        snapshot = board(cfg, my_sp=4.0, opp_sp=4.0,
                         my_structs=[mine], opp_structs=[theirs])

        live = resolve_my_plan(snapshot, [("upg", None, 3, 12)], [])
        projected, projected_sp = project_opponent(snapshot, [("upg", None, 3, 12)])
        self.assertEqual(live.ops, [("upg", DF, 3, 12, 1)])
        self.assertTrue(live.structs[0].up)
        self.assertEqual(live.sp_left, 0.0)
        self.assertTrue(projected[0].up)
        self.assertEqual(projected_sp, 0.0)

    def test_cost_only_upgrade_is_rejected_by_both_resolvers(self):
        raw = raw_config()
        raw["unitInformation"][DF]["upgrade"] = {"cost1": 4.0}
        cfg = config(raw)
        mine = SSpec(3, 12, DF, False, cfg.full_hp(DF, False), 1, False, 1)
        theirs = SSpec(24, 15, DF, False, cfg.full_hp(DF, False), 2, False, 2)
        snapshot = board(cfg, my_sp=4.0, opp_sp=4.0,
                         my_structs=[mine], opp_structs=[theirs])

        live = resolve_my_plan(snapshot, [("upg", None, 3, 12)], [])
        projected, projected_sp = project_opponent(snapshot, [("upg", None, 3, 12)])
        self.assertEqual(live.ops, [])
        self.assertFalse(live.structs[0].up)
        self.assertEqual(live.sp_left, 4.0)
        self.assertFalse(projected[0].up)
        self.assertEqual(projected_sp, 4.0)


class UpgradeChoiceCandidateTests(unittest.TestCase):
    def test_basefire_and_upgraded_fortress_are_distinct_deterministic_capped_rows(self):
        cfg = config()
        snapshot = board(cfg, my_sp=500.0, my_mp=0.0)
        params = Params({"enumeration": {"max_candidates": 2}})

        first = enumerate_candidates(snapshot, params, [], False)
        second = enumerate_candidates(snapshot, params, [], False)
        labels = [candidate.label for candidate in first]
        self.assertEqual(labels, ["fortress_basefire+hold", "fortress_upgraded+hold"])
        self.assertEqual(labels, [candidate.label for candidate in second])
        self.assertEqual(len(first), 2)

        by_label = {candidate.label: candidate for candidate in first}
        turret_tiles = {(op[2], op[3]) for op in fortress_plan()
                        if op[0] == "build" and op[1] == DF}
        basefire = by_label["fortress_basefire+hold"]
        upgraded = by_label["fortress_upgraded+hold"]
        self.assertNotEqual(basefire.defense_ops, upgraded.defense_ops)
        self.assertFalse(any(op[0] == "upg" and (op[2], op[3]) in turret_tiles
                             for op in basefire.defense_ops))
        self.assertTrue(any(op[0] == "upg" and (op[2], op[3]) in turret_tiles
                            for op in upgraded.defense_ops))

        basefire_prep = resolve_my_plan(snapshot, basefire.defense_ops, [])
        upgraded_prep = resolve_my_plan(snapshot, upgraded.defense_ops, [])
        self.assertFalse(any(s.t == DF and s.up for s in basefire_prep.structs))
        self.assertTrue(any(s.t == DF and s.up for s in upgraded_prep.structs))

    def test_unaffordable_upgrade_choice_dedupes_by_resolved_signature(self):
        cfg = config()
        snapshot = board(cfg, my_sp=0.0, my_mp=0.0)
        candidates = enumerate_candidates(snapshot, Params({"enumeration": {"max_candidates": 2}}),
                                          [], False)
        preps = [resolve_my_plan(snapshot, candidate.defense_ops, [])
                 for candidate in candidates]
        deduped_candidates, deduped_preps = _dedupe_resolved_candidates(candidates, preps)
        self.assertEqual([candidate.label for candidate in deduped_candidates],
                         ["fortress_basefire+hold"])
        self.assertEqual(deduped_preps[0].sig, ())


class BasefireFallbackTests(unittest.TestCase):
    def test_deadline_fallback_never_forces_a_destructor_upgrade(self):
        class GameState:
            def __init__(self):
                self.spawns = []

            def attempt_spawn(self, *args):
                self.spawns.append(args)

            def attempt_upgrade(self, *_args):
                raise AssertionError("base-fire fallback must not force an upgrade")

        strategy = AlgoStrategy()
        strategy.sh_turret, strategy.sh_wall, strategy.sh_scout = "DF", "FF", "PI"
        state = GameState()
        strategy.safe_fallback(state)
        self.assertEqual(len(state.spawns), 3)


if __name__ == "__main__":
    unittest.main()
