import unittest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

try:
    from algos.hybrid_clean.core.opponent.rnr import TAU_SWEEP, pure_rnr, rnr_tau_sweep
except ModuleNotFoundError:  # pragma: no cover - direct pytest collection fallback
    from rnr import TAU_SWEEP, pure_rnr, rnr_tau_sweep


class RNRTests(unittest.TestCase):
    # With equal belief this has (EV, security) rows (9,0), (8,4), (7,6).
    MATRIX = ((18.0, 0.0), (12.0, 4.0), (8.0, 6.0))

    def test_tau_zero_is_pure_belief_ev_and_tau_sweep_is_ordered(self):
        result = pure_rnr(self.MATRIX, (0.5, 0.5), 0.0)
        self.assertEqual(result.selected_index, 0)
        sweep = rnr_tau_sweep(self.MATRIX, (0.5, 0.5))
        self.assertEqual(tuple(result.tau for result in sweep), TAU_SWEEP)
        self.assertTrue(sweep[0].selected_index == 0)

    def test_affine_floor_is_translation_invariant_for_signed_utilities(self):
        shifted = tuple(tuple(value + 1.0e12 for value in row) for row in self.MATRIX)
        original = pure_rnr(self.MATRIX, (0.5, 0.5), 0.5)
        translated = pure_rnr(shifted, (0.5, 0.5), 0.5)
        self.assertEqual(original.selected_index, 1)
        self.assertEqual(translated.selected_index, original.selected_index)
        self.assertAlmostEqual(translated.security_floor, original.security_floor + 1.0e12)
        self.assertEqual(original.feasible, translated.feasible)

        # Relative isclose against the absolute origin used to turn this real
        # 0.5 advantage into a tie after the large shift.
        small = ((0.0, 0.0), (0.5, 0.5))
        large = tuple(tuple(value + 1.0e12 for value in row) for row in small)
        self.assertEqual(pure_rnr(small, None, 0.0).selected_index, 1)
        self.assertEqual(pure_rnr(large, None, 0.0).selected_index, 1)

        # A row just below the security floor must not become feasible merely
        # because a large common offset inflates a relative tolerance.
        edge = ((4.0, 0.499), (1.0, 1.0), (0.0, 0.0))
        edge_shifted = tuple(tuple(value + 1.0e12 for value in row) for row in edge)
        base_edge = pure_rnr(edge, (0.5, 0.5), 0.5)
        shifted_edge = pure_rnr(edge_shifted, (0.5, 0.5), 0.5)
        self.assertEqual(base_edge.selected_index, 1)
        self.assertEqual(shifted_edge.selected_index, 1)
        self.assertEqual(base_edge.feasible, shifted_edge.feasible)

    def test_frontier_anchors_to_attainable_maximin(self):
        midpoint = pure_rnr(self.MATRIX, (0.5, 0.5), 0.5)
        self.assertEqual(midpoint.security_floor, 3.0)
        self.assertEqual(midpoint.selected_index, 1)
        endpoint = pure_rnr(self.MATRIX, (0.5, 0.5), 1.0)
        self.assertEqual(endpoint.security_floor, 6.0)
        self.assertEqual(endpoint.v_mm, 6.0)
        self.assertEqual(endpoint.feasible, (False, False, True))
        self.assertFalse(endpoint.used_maximin_fallback)

        sweep = rnr_tau_sweep(self.MATRIX, (0.5, 0.5))
        self.assertTrue(all(any(result.feasible) for result in sweep))
        self.assertEqual([result.security_floor for result in sweep],
                         sorted(result.security_floor for result in sweep))

    def test_negative_values_do_not_trigger_multiplicative_floor_failure(self):
        result = pure_rnr(((-5.0, -1.0), (-3.0, -3.0)), (0.5, 0.5), 0.5)
        self.assertEqual(result.selected_index, 1)
        self.assertFalse(result.used_maximin_fallback)
        self.assertLess(result.security_floor, 0.0)

    def test_equal_maximin_ties_keep_deterministic_row_order(self):
        result = pure_rnr(((-10.0, 0.0), (-10.0, 0.0)), (0.5, 0.5), 1.0)
        self.assertFalse(result.used_maximin_fallback)
        self.assertEqual(result.selected_index, 0)

    def test_exact_ev_and_fallback_ties_keep_row_order(self):
        regular = pure_rnr(((2.0, 2.0), (2.0, 2.0)), (0.5, 0.5), 0.0)
        fallback = pure_rnr(((-10.0, 0.0), (-10.0, 0.0)), (0.5, 0.5), 1.0)
        self.assertEqual(regular.selected_index, 0)
        self.assertEqual(fallback.selected_index, 0)

    def test_nonuniform_belief_is_used_only_for_ev(self):
        result = pure_rnr(((0.0, 10.0), (5.0, 5.0)), (0.9, 0.1), 0.0)
        self.assertEqual(result.selected_index, 1)

    def test_signed_floor_and_huge_finite_belief_weights(self):
        signed = pure_rnr(((-1.0, -9.0), (-5.0, -5.0)), (1.0, 0.0), 0.5)
        self.assertEqual(signed.security_floor, -7.0)
        self.assertEqual(signed.selected_index, 1)
        huge = pure_rnr(((40.0, 40.0), (0.0, 100.0)), (1e308, 1e308), 0.0)
        self.assertEqual(huge.selected_index, 1)

    def test_full_finite_utility_span_does_not_overflow(self):
        result = pure_rnr(((-1e308, 1e308), (0.0, 0.0)), (0.5, 0.5), 0.5)
        self.assertEqual(result.selected_index, 1)
        self.assertTrue(all(abs(value) <= 1e308 for value in result.row_evs))
        self.assertEqual(result.v_mm, 0.0)
        self.assertEqual(result.security_floor, -5e307)
        self.assertFalse(result.used_maximin_fallback)


if __name__ == "__main__":
    unittest.main()
