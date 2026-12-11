from __future__ import annotations

import unittest

from algos.terminal_sog_moe.oracle.adapter import EF
from algos.terminal_sog_moe.oracle.enumerator import Candidate
from algos.terminal_sog_moe.oracle.experts import restrict_candidates
from algos.terminal_sog_moe.oracle.precompute import state_hash
from algos.terminal_sog_moe.simlib.pathfinder import target_edge_for_spawn
from algos.terminal_sog_moe.simlib.state import Mobile, Player, State, Structure


class PrecomputeSafetyTests(unittest.TestCase):
    def test_python_shield_scratch_is_part_of_rollout_key(self):
        support = Structure((13, 1), EF, False, 1.0, "1", 1)
        mobile = Mobile((13, 0), 3, 1.0, 0.0, "100", 1, (13, 0),
                        target_edge_for_spawn(13, 0))
        empty = State(1, Player(30, 0, 0), Player(30, 0, 0), [support], [mobile])
        shielded = empty.clone()
        shielded.structures[0].shielded_already.add("100")
        self.assertNotEqual(state_hash(empty), state_hash(shielded))

    def test_invalid_restricted_domain_is_fail_closed(self):
        candidates = [Candidate([], [], "fortress+hold"), Candidate([], [], "fortress+scout_lane")]
        selected, expert = restrict_candidates(candidates, "not-registered", restricted=True)
        self.assertEqual("fortress", expert.name)
        self.assertEqual(["fortress+hold"], [candidate.label for candidate in selected])


if __name__ == "__main__":
    unittest.main()
