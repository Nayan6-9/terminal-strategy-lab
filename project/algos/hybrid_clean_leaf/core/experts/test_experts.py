import unittest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

try:
    from algos.hybrid_clean.core.experts import (
        CandidateSeed,
        EXPERT_NAMES,
        ProposalContext,
        allocate_slots,
        propose_all,
        six_proposal_experts,
    )
except ModuleNotFoundError:  # pragma: no cover - direct pytest collection fallback
    from experts import CandidateSeed, EXPERT_NAMES, ProposalContext, allocate_slots, propose_all, six_proposal_experts


class _Action:
    def __init__(self, token):
        self.token = token

    def canonical_bytes(self):
        return self.token.encode("ascii")


class ExpertTests(unittest.TestCase):
    def test_registry_contains_exactly_six_proposal_experts(self):
        experts = six_proposal_experts()
        self.assertEqual(tuple(expert.name for expert in experts), EXPERT_NAMES)
        self.assertEqual(len(experts), 6)

    def test_proposals_are_deterministic_candidate_seeds_and_not_selection(self):
        context = ProposalContext(
            state=object(),
            observable_features={"lane": {"right": 2}, "wave": "burst"},
            slots=2,
            seed=123,
        )
        first = tuple(expert.propose(context) for expert in six_proposal_experts())
        second = tuple(expert.propose(context) for expert in six_proposal_experts())
        self.assertEqual(first, second)
        self.assertEqual(propose_all(context), first)
        for proposal in first:
            self.assertEqual(len(proposal.items), 2)
            self.assertTrue(all(isinstance(item, CandidateSeed) for item in proposal.items))
            self.assertFalse(hasattr(proposal, "selected"))
            self.assertFalse(hasattr(proposal, "score"))

    def test_identity_features_are_rejected(self):
        context = ProposalContext(state=None, observable_features={"opponent_id": "x"})
        with self.assertRaises(ValueError):
            six_proposal_experts()[0].propose(context)

    def test_materializer_may_supply_full_actions_without_expert_selection(self):
        def materialize(name, ordinal, state, features, seed):
            return _Action(f"{name}:{ordinal}:{seed}")

        context = ProposalContext(
            state="public-state",
            observable_features={"turn": 3},
            slots=1,
            seed=9,
            materialize=materialize,
        )
        for expert in six_proposal_experts():
            proposal = expert.propose(context)
            self.assertEqual(len(proposal.items), 1)
            self.assertIsInstance(proposal.items[0], _Action)

    def test_generalist_floor_is_at_least_half_for_every_slot_count(self):
        for total in range(0, 21):
            allocation = allocate_slots(total, EXPERT_NAMES)
            self.assertGreaterEqual(allocation.generalist_slots, (total + 1) // 2)
            self.assertEqual(len(allocation.slots), total)
            self.assertEqual(allocation.specialist_slots, total - allocation.generalist_slots)
            self.assertNotIn("selected", allocation.__dataclass_fields__)

    def test_specialist_round_robin_is_canonical_and_generalist_only_is_safe(self):
        allocation = allocate_slots(7, ("reactive", "siege", "generalist"))
        self.assertEqual(allocation.owners[:4], ("generalist",) * 4)
        self.assertEqual(allocation.owners[4:], ("reactive", "siege", "reactive"))
        only_generalist = allocate_slots(3, ("generalist",))
        self.assertEqual(only_generalist.owners, ("generalist",) * 3)


if __name__ == "__main__":
    unittest.main()
