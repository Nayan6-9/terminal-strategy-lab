import unittest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

try:
    from algos.hybrid_clean.core.opponent.posterior import (
        DirichletOpponentPosterior,
        ObservableEvidence,
    )
except ModuleNotFoundError:  # pragma: no cover - direct pytest collection fallback
    from posterior import DirichletOpponentPosterior, ObservableEvidence


def evidence(lane="left", spend="hold", wave="none", structure="steady", weight=1.0):
    return ObservableEvidence(wave, lane, spend, structure, weight)


class PosteriorTests(unittest.TestCase):
    def test_zero_weight_event_is_fully_ignored(self):
        posterior = DirichletOpponentPosterior()
        before = posterior.snapshot()
        posterior.observe(ObservableEvidence("scout", "left", 1, "wall", weight=0.0))
        after = posterior.snapshot()
        self.assertEqual(after.evidence_count, before.evidence_count)
        self.assertEqual(after.evidence_mass, before.evidence_mass)
        self.assertEqual(after.counts, before.counts)

    def test_history_order_and_canonical_mapping_order_do_not_change_posterior(self):
        first = evidence(lane={"x": 1, "y": 2}, spend={"mp": 3, "sp": 1})
        second = evidence(lane="right", spend="burst", wave="scouts", structure=("gap", 2))
        left = DirichletOpponentPosterior.from_history((first, second, first))
        right = DirichletOpponentPosterior.from_history((second, first, first))
        self.assertEqual(left.snapshot(), right.snapshot())

    def test_prior_shrinks_one_observation(self):
        dominant = evidence(lane="left")
        other = evidence(lane="right")
        posterior = DirichletOpponentPosterior(
            prior={dominant.key: 9.0, other.key: 1.0}
        )
        posterior.observe(other)
        snapshot = posterior.snapshot()
        self.assertAlmostEqual(snapshot.probability(dominant.key), 9.0 / 11.0)
        self.assertAlmostEqual(snapshot.probability(other.key), 2.0 / 11.0)

    def test_ess_and_entropy_drive_confidence(self):
        concentrated = DirichletOpponentPosterior.from_history(
            [evidence(lane="left") for _ in range(8)]
        ).snapshot()
        diffuse = DirichletOpponentPosterior.from_history(
            [evidence(lane="left"), evidence(lane="right")] * 4
        ).snapshot()
        self.assertAlmostEqual(concentrated.effective_sample_size, 8.0)
        self.assertAlmostEqual(diffuse.effective_sample_size, 8.0)
        self.assertGreater(concentrated.confidence, diffuse.confidence)
        self.assertAlmostEqual(diffuse.normalized_entropy, 1.0)

    def test_weighted_evidence_has_finite_effective_sample_size(self):
        snapshot = DirichletOpponentPosterior.from_history(
            [evidence(weight=1.0), evidence(weight=3.0)]
        ).snapshot()
        self.assertAlmostEqual(snapshot.effective_sample_size, 16.0 / 10.0)
        self.assertTrue(0.0 <= snapshot.confidence <= 1.0)

    def test_empty_history_is_low_confidence_and_has_no_identity_telemetry(self):
        snapshot = DirichletOpponentPosterior().snapshot()
        self.assertEqual(snapshot.evidence_count, 0)
        self.assertEqual(snapshot.probabilities, ())
        self.assertEqual(snapshot.confidence, 0.0)
        self.assertFalse(hasattr(ObservableEvidence, "opponent_id"))

    def test_public_mapping_coercion_rejects_identity_fields(self):
        posterior = DirichletOpponentPosterior.from_history([
            {"wave": "none", "lane": "left", "spend": "hold", "structure": "steady"}
        ])
        self.assertEqual(posterior.snapshot().evidence_count, 1)
        with self.assertRaises(ValueError):
            posterior.observe({
                "wave": "none",
                "lane": "left",
                "spend": "hold",
                "structure": "steady",
                "opponent_id": "private",
            })


if __name__ == "__main__":
    unittest.main()
