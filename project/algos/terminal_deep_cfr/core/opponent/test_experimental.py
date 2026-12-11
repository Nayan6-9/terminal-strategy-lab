import unittest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

try:
    from algos.hybrid_clean.core.opponent.dbr import (
        DBRConfig,
        ExistingTelemetryEvidence,
        confidence_adaptive_tau,
        confidence_from_existing_telemetry,
        dbr_tau_from_existing_telemetry,
        experimental_dbr_from_existing_telemetry,
        experimental_dbr_rnr,
    )
    from algos.hybrid_clean.core.opponent.mixed_rnr import (
        DistributionSampleRequest,
        MixedRNRDisabledError,
        MixedRNRRequest,
        SeededDistributionSampler,
        SeededMixedRNRScaffold,
        seeded_mixed_rnr,
        seeded_policy_sample,
    )
    from algos.hybrid_clean.core.opponent.posterior import (
        DirichletOpponentPosterior,
        ObservableEvidence,
    )
except ModuleNotFoundError:  # pragma: no cover - direct pytest collection fallback
    from dbr import (
        DBRConfig,
        ExistingTelemetryEvidence,
        confidence_adaptive_tau,
        confidence_from_existing_telemetry,
        dbr_tau_from_existing_telemetry,
        experimental_dbr_from_existing_telemetry,
        experimental_dbr_rnr,
    )
    from mixed_rnr import (
        DistributionSampleRequest,
        MixedRNRDisabledError,
        MixedRNRRequest,
        SeededDistributionSampler,
        SeededMixedRNRScaffold,
        seeded_mixed_rnr,
        seeded_policy_sample,
    )
    from posterior import DirichletOpponentPosterior, ObservableEvidence


class ExperimentalPolicyTests(unittest.TestCase):
    def test_dbr_is_explicit_and_more_conservative_with_thin_evidence(self):
        low = confidence_adaptive_tau(0.75, 0.0)
        high = confidence_adaptive_tau(0.75, 1.0)
        self.assertGreater(low, high)
        result = experimental_dbr_rnr(((1.0, 0.0), (0.0, 1.0)), (0.5, 0.5), 0.75, 0.0)
        self.assertTrue(result.experimental)
        self.assertAlmostEqual(result.effective_tau, low)

    def test_neutral_seeded_sampler_is_reproducible_and_large_weight_safe(self):
        sampler = SeededDistributionSampler()
        probabilities = (0.2, 0.3, 0.5)
        first = sampler.select(probabilities, game_seed=17, turn=4)
        second = sampler.select(probabilities, game_seed=17, turn=4)
        convenience = seeded_policy_sample(DistributionSampleRequest(probabilities, 17, 4))
        self.assertEqual(first, second)
        self.assertEqual(first, convenience)
        self.assertIn(first, range(len(probabilities)))
        self.assertIn(sampler.select((1e308, 1e308), game_seed=17, turn=4), (0, 1))
        self.assertEqual(
            {sampler.select((1e308, 1e308), game_seed=seed, turn=4) for seed in range(64)},
            {0, 1},
        )
        # Turn is part of the deterministic local stream.
        stream = tuple(sampler.select(probabilities, game_seed=17, turn=turn) for turn in range(8))
        self.assertEqual(stream, tuple(sampler.select(probabilities, game_seed=17, turn=turn)
                                       for turn in range(8)))

    def test_uncertified_mixed_rnr_api_fails_closed(self):
        request = MixedRNRRequest((0.5, 0.5), 17, 4)
        with self.assertRaises(MixedRNRDisabledError):
            seeded_mixed_rnr(request)
        with self.assertRaises(MixedRNRDisabledError):
            SeededMixedRNRScaffold().select((0.5, 0.5), game_seed=17, turn=4)

    def test_existing_telemetry_endpoints_override_generic_entropy(self):
        early = ExistingTelemetryEvidence(turn=2)
        thin = ExistingTelemetryEvidence(turn=12, observed_waves=2, consistent_waves=1)
        trusted = ExistingTelemetryEvidence(turn=12, observed_waves=3, consistent_waves=3)
        latched = ExistingTelemetryEvidence(turn=1, observed_waves=1, consistent_waves=0,
                                            jpaulson_latched=True)
        inconsistent = ExistingTelemetryEvidence(turn=12, observed_waves=3, consistent_waves=1)
        self.assertEqual(confidence_from_existing_telemetry(early), 0.0)
        self.assertEqual(confidence_from_existing_telemetry(thin), 0.0)
        self.assertEqual(confidence_from_existing_telemetry(trusted), 1.0)
        self.assertEqual(confidence_from_existing_telemetry(latched), 1.0)
        self.assertEqual(confidence_from_existing_telemetry(inconsistent), 0.0)
        self.assertEqual(dbr_tau_from_existing_telemetry(0.75, early), 0.9375)
        self.assertEqual(dbr_tau_from_existing_telemetry(0.75, thin), 0.9375)
        self.assertEqual(dbr_tau_from_existing_telemetry(0.75, inconsistent), 0.9375)
        self.assertEqual(dbr_tau_from_existing_telemetry(0.75, trusted), 0.375)
        self.assertEqual(dbr_tau_from_existing_telemetry(0.75, latched), 0.375)
        self.assertEqual(dbr_tau_from_existing_telemetry(0.0, early), 0.0)
        result = experimental_dbr_from_existing_telemetry(
            ((18.0, 0.0), (12.0, 4.0), (8.0, 6.0)),
            (0.5, 0.5), 0.75, trusted,
        )
        self.assertEqual(result.confidence, 1.0)

    def test_three_consistent_lanes_trust_even_when_other_labels_vary(self):
        # The categorical posterior intentionally sees three distinct complete
        # signatures because spend changes.  Live DBR must use the existing
        # same-lane wave gate instead of treating that entropy as mistrust.
        posterior = DirichletOpponentPosterior.from_history([
            ObservableEvidence("scouts", "left", 3, "steady"),
            ObservableEvidence("scouts", "left", 4, "steady"),
            ObservableEvidence("scouts", "left", 5, "steady"),
        ]).snapshot()
        self.assertLess(posterior.confidence, 1e-12)
        telemetry = ExistingTelemetryEvidence(
            turn=12, observed_waves=3, consistent_waves=3,
        )
        self.assertEqual(dbr_tau_from_existing_telemetry(0.75, telemetry), 0.375)

    def test_reversed_dbr_scales_are_rejected(self):
        with self.assertRaises(ValueError):
            DBRConfig(low_confidence_scale=0.1, high_confidence_scale=1.0)
        with self.assertRaises(ValueError):
            DBRConfig(low_confidence_scale=1.0, high_confidence_scale=2.0)


if __name__ == "__main__":
    unittest.main()
