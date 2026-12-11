from __future__ import annotations

import unittest
from unittest import mock

from deep_cfr.artifacts import StrategyArtifact, export_strategy_artifact, read_strategy_artifact, write_strategy_artifact
from deep_cfr.runtime import DeepCFRRuntime


try:
    from deep_cfr.networks import candidate_network, torch_module
    torch_module()
    TORCH_AVAILABLE = True
except RuntimeError:
    TORCH_AVAILABLE = False


@unittest.skipUnless(TORCH_AVAILABLE, "torch is required to make the training artifact fixture")
class ArtifactRuntimeTests(unittest.TestCase):
    def test_exported_strategy_is_loaded_without_torch_runtime_dependency(self):
        import tempfile
        from pathlib import Path
        model = candidate_network()
        artifact = export_strategy_artifact(model, 1, {"fixture": "deterministic", "completed_epoch": 1,
                                                       "identity": {"fixture": "trained"}})
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "strategy.json")
            write_strategy_artifact(path, artifact)
            loaded = read_strategy_artifact(path)
            probabilities = loaded.probabilities([0.0] * 32, [[0.0] * 24, [1.0] * 24])
        self.assertEqual(len(probabilities), 2)
        self.assertAlmostEqual(sum(probabilities), 1.0, places=6)
        self.assertEqual(loaded.player, 1)

class RuntimeSelectionTests(unittest.TestCase):
    def test_live_runtime_selects_loaded_average_strategy_over_legal_candidates(self):
        class Artifact(object):
            player = 1

            def probabilities(self, state, actions):
                self.seen = (state, actions)
                return [0.1, 0.9]

        class Candidates(object):
            actions = ("safe", "trained-choice")
            safe_action = "safe"

        artifact = Artifact()
        runtime = DeepCFRRuntime(artifact, "fixture.json")
        with mock.patch("deep_cfr.runtime.generate_candidates", return_value=Candidates()), \
                mock.patch("deep_cfr.runtime.state_features", return_value=[0.0] * 32), \
                mock.patch("deep_cfr.runtime.action_matrix", return_value=[[0.0] * 24, [1.0] * 24]):
            decision = runtime.choose(object(), 1, {}, width=2)
        self.assertTrue(decision.used_strategy_network)
        self.assertEqual(decision.action, "trained-choice")
        self.assertEqual(decision.probabilities, (0.1, 0.9))
