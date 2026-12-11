from __future__ import annotations

import tempfile
from pathlib import Path
import unittest

from deep_cfr.checkpoint import load_checkpoint, save_checkpoint


try:
    from deep_cfr.networks import candidate_network, torch_module
    torch_module()
    TORCH_AVAILABLE = True
except RuntimeError:
    TORCH_AVAILABLE = False


@unittest.skipUnless(TORCH_AVAILABLE, "torch is required for checkpoint test")
class CheckpointTests(unittest.TestCase):
    def test_checkpoint_rejects_identity_drift_and_restores(self):
        torch, _nn = torch_module()
        model = candidate_network()
        optimizer = torch.optim.Adam(model.parameters(), lr=0.001)
        identity = {"seed": 12, "corpus": "fixed", "architecture": "candidate_mlp_32_24_h64"}
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "deep_cfr.pt")
            save_checkpoint(path, {"models": {"strategy_p1": model.state_dict()},
                                   "optimizers": {"strategy_p1": optimizer.state_dict()},
                                   "progress": {"epoch": 1}}, identity)
            restored = load_checkpoint(path, identity)
            self.assertEqual(restored["progress"]["epoch"], 1)
            with self.assertRaises(Exception):
                load_checkpoint(path, {"seed": 13, "corpus": "fixed", "architecture": "candidate_mlp_32_24_h64"})
