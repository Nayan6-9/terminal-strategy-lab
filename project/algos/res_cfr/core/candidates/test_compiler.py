from __future__ import annotations

import random
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.candidates import FullAction, MobileOp, StationaryOp, generate_candidates
from core.candidates.mechanics import own_territory, shortest_path


def test_config():
    return {
        "unitInformation": [
            {"shorthand": "FF", "cost1": 1, "startHealth": 40, "upgrade": {"cost1": 1, "startHealth": 120}},
            {"shorthand": "EF", "cost1": 4, "startHealth": 30,
             "shieldRange": 2.5, "shieldPerUnit": 2, "upgrade": {"cost1": 2, "shieldRange": 7}},
            {"shorthand": "DF", "cost1": 2, "startHealth": 75, "attackRange": 4.5,
             "attackDamageWalker": 5, "upgrade": {"cost1": 4, "attackRange": 3.5, "attackDamageWalker": 16}},
            {"shorthand": "PI", "cost2": 1, "startHealth": 15, "attackRange": 3.5},
            {"shorthand": "EI", "cost2": 2, "startHealth": 5, "attackRange": 4.5},
            {"shorthand": "SI", "cost2": 1, "startHealth": 40, "attackRange": 4.5},
        ],
        "resources": {"startingHP": 30, "coresPerRound": 5, "bitsPerRound": 5, "maxBits": 150},
    }


class Player:
    def __init__(self, hp=30, sp=40, mp=20):
        self.hp, self.sp, self.mp = hp, sp, mp


class Structure:
    def __init__(self, x, y, unit, player, upgraded=False):
        self.x, self.y, self.unit, self.player, self.upgraded = x, y, unit, player, upgraded
        self.pending_removal = False
        self.hp = 10


class State:
    def __init__(self, p1=None, p2=None, structures=()):
        self.turn = 5
        self.p1 = p1 or Player()
        self.p2 = p2 or Player()
        self.structures = tuple(structures)


class CandidateCompilerTests(unittest.TestCase):
    def test_width_three_is_hold_incremental_defense_and_unprefixed_mobile_attack(self):
        state = State()
        p1 = generate_candidates(state, 1, test_config(), 3)
        p2 = generate_candidates(state, 2, test_config(), 3)

        self.assertEqual(3, len(p1))
        self.assertEqual(3, len(p2))
        self.assertEqual(p1.hashes(), p2.hashes())
        self.assertTrue(p1.hold_action.is_hold)
        self.assertTrue(p1.safe_action.stationary)
        self.assertFalse(p1.safe_action.mobile)
        attack = p1.action_for_tag("attack")
        self.assertIsNotNone(attack)
        assert attack is not None
        self.assertFalse(attack.stationary)
        self.assertGreater(sum(packet.count for packet in attack.mobile), 0)
        self.assertIn(attack, p1.actions)

    def test_symmetric_root_is_canonical_and_complete(self):
        state = State()
        p1 = generate_candidates(state, 1, test_config(), 12)
        p2 = generate_candidates(state, 2, test_config(), 12)
        self.assertEqual(12, len(p1))
        self.assertEqual(12, len(p2))
        self.assertEqual(p1.hashes(), p2.hashes())
        self.assertEqual(len(p1), len(set(p1.hashes())))
        self.assertIn("hold", p1.tags)
        self.assertIn("safe", p1.tags)
        self.assertIn("hard", p1.tags)
        self.assertTrue(any(action.mobile for action in p1.actions))

    def test_turret_damage_upgrade_is_reachable_even_when_range_drops(self):
        state = State(structures=(Structure(10, 10, 2, 1, False),))
        candidates = generate_candidates(state, 1, test_config(), 12)
        action = candidates.action_for_tag("turret-upgrade")
        self.assertIsNotNone(action)
        self.assertIn(("upgrade", 2, 10, 10),
                      [(op.kind, op.unit, op.x, op.y) for op in action.stationary])

    def test_zero_resources_fail_closed_to_bank(self):
        state = State(Player(sp=0, mp=0), Player(sp=0, mp=0))
        candidates = generate_candidates(state, 1, test_config(), 12)
        self.assertEqual(1, len(candidates))
        self.assertTrue(candidates.hold_action.is_hold)
        self.assertIs(candidates.safe_action, candidates.hold_action)
        self.assertIs(candidates.hard_action, candidates.hold_action)

    def test_public_current_hard_policy_action_is_a_required_resolved_support_member(self):
        state = State()
        state.hard_policy_action = FullAction(
            (StationaryOp("build", 2, 10, 10),),
            (MobileOp(3, 13, 0, 2),),
            label="legacy-hard-current",
        )
        candidates = generate_candidates(state, 1, test_config(), 12)
        hard = candidates.hard_action
        self.assertEqual("hard-policy-current", hard.label)
        self.assertIn(("build", 2, 10, 10),
                      [(op.kind, op.unit, op.x, op.y) for op in hard.stationary])
        self.assertIn((3, 13, 0, 2), [(op.unit, op.x, op.y, op.count) for op in hard.mobile])
        self.assertIn(("compiler", "current-hard-policy-injected"), candidates.diagnostics)

    def test_singleton_legacy_hard_action_is_mirrored_for_player_two_columns(self):
        state = State()
        state.hard_policy_action = FullAction(
            (StationaryOp("build", 2, 10, 10),),
            (MobileOp(3, 13, 0, 2),),
            label="legacy-p1-hard-current",
        )
        p1 = generate_candidates(state, 1, test_config(), 12)
        p2 = generate_candidates(state, 2, test_config(), 12)
        self.assertEqual(p1.hard_action.canonical_bytes(1), p2.hard_action.canonical_bytes(2))
        self.assertIn(("build", 2, 17, 17),
                      [(op.kind, op.unit, op.x, op.y) for op in p2.hard_action.stationary])
        self.assertIn((3, 14, 27, 2),
                      [(op.unit, op.x, op.y, op.count) for op in p2.hard_action.mobile])

    def test_small_requested_width_preserves_all_distinct_required_actions(self):
        candidates = generate_candidates(State(), 1, test_config(), 1)
        self.assertGreaterEqual(len(candidates), 1)
        self.assertIn("hold", candidates.tags)
        self.assertIn("safe", candidates.tags)
        self.assertIn("hard", candidates.tags)

    def test_each_realized_mobile_keeps_a_route_after_its_stationary_prefix(self):
        state = State()
        candidates = generate_candidates(state, 1, test_config(), 12)
        base_blocked = set()
        for action in candidates.actions:
            blocked = set(base_blocked)
            for op in action.stationary:
                if op.kind == "build":
                    self.assertTrue(own_territory(op.x, op.y, 1))
                    blocked.add((op.x, op.y))
            for op in action.mobile:
                self.assertIsNotNone(shortest_path((op.x, op.y), 1, blocked))

    def test_fuzzed_public_states_are_deterministic_and_legal(self):
        rng = random.Random(741)
        cfg = test_config()
        for _ in range(50):
            structures = []
            occupied = set()
            for _ in range(rng.randrange(20)):
                player = 1 if rng.randrange(2) == 0 else 2
                y = rng.randrange(0, 14) if player == 1 else rng.randrange(14, 28)
                row = y + 1 if y < 14 else 28 - y
                left = 14 - row
                x = rng.randrange(left, left + 2 * row)
                if (x, y) not in occupied:
                    occupied.add((x, y))
                    structures.append(Structure(x, y, rng.randrange(3), player, bool(rng.randrange(2))))
            state = State(Player(sp=rng.randrange(0, 50), mp=rng.randrange(0, 30)),
                          Player(sp=rng.randrange(0, 50), mp=rng.randrange(0, 30)), structures)
            for player in (1, 2):
                first = generate_candidates(state, player, cfg, 12)
                second = generate_candidates(state, player, cfg, 12)
                self.assertEqual(first.hashes(), second.hashes())
                self.assertEqual(len(first), len(set(first.hashes())))
                for action in first.actions:
                    for op in action.stationary:
                        self.assertTrue(own_territory(op.x, op.y, player))
                    for op in action.mobile:
                        self.assertTrue(own_territory(op.x, op.y, player))


if __name__ == "__main__":
    unittest.main()
