from __future__ import annotations

import unittest

from deep_cfr.contracts import ContractError


try:
    from deep_cfr.networks import masked_advantage_loss, masked_strategy_loss, padded_batch, torch_module
    torch_module()
    TORCH_AVAILABLE = True
except RuntimeError:
    TORCH_AVAILABLE = False


@unittest.skipUnless(TORCH_AVAILABLE, "torch is required for training-only loss tests")
class NetworkTests(unittest.TestCase):
    def test_padding_is_excluded_from_advantage_loss(self):
        torch, _nn = torch_module()
        scores = torch.tensor([[1.0, 99.0]], dtype=torch.float32)
        target = torch.tensor([[0.0, -99.0]], dtype=torch.float32)
        mask = torch.tensor([[True, False]])
        loss = masked_advantage_loss(scores, target, mask, torch.tensor([1.0]))
        self.assertAlmostEqual(float(loss), 1.0, places=6)

    def test_strategy_mask_rejects_padding_probability(self):
        torch, _nn = torch_module()
        with self.assertRaises(ContractError):
            masked_strategy_loss(torch.zeros((1, 2)), torch.tensor([[0.5, 0.5]]),
                                 torch.tensor([[True, False]]), torch.tensor([1.0]))

    def test_padded_batch_marks_only_legal_candidates(self):
        rows = [{"state_features": [0.0] * 32, "action_features": [[0.0] * 24],
                 "instantaneous_advantages": [1.0], "iteration_weight": 1.0},
                {"state_features": [0.0] * 32, "action_features": [[0.0] * 24, [1.0] * 24],
                 "instantaneous_advantages": [1.0, -1.0], "iteration_weight": 2.0}]
        _state, _actions, _target, mask, _weight = padded_batch(rows, "instantaneous_advantages")
        self.assertEqual(mask.tolist(), [[True, False], [True, True]])
