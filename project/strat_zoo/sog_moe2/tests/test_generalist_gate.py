from __future__ import annotations

from types import SimpleNamespace
import unittest
from unittest.mock import patch

from strat_zoo.sog_moe2.oracle.moe_gate import GateDecision
from strat_zoo.sog_moe2.oracle.sog_search import SearchMetrics, choose
from strat_zoo.sog2.oracle.sog_search import SearchMetrics as SoG2Metrics
from strat_zoo.sog2.oracle.sog_search import choose as choose_sog2


class _Cfg:
    @staticmethod
    def mp_income(_turn):
        return 5.0


class _Value:
    @staticmethod
    def score(post, _summary, _mobiles):
        return post.value


class _Memo:
    def evaluate(self, state, _cfg, _frames, _metrics, _simulator):
        return state, {"p1_breaches": state.g3, "p2_hp_delta": 0.0}, False


class GeneralistGateTests(unittest.TestCase):
    def test_all_is_baseline_and_does_not_hide_specialists(self):
        decision = GateDecision(("all", "siege", "fortress"), "siege", {}, (), "left")
        self.assertTrue(decision.allows("anything+legal"))
        self.assertEqual("siege", decision.row_expert("siege+demolisher_line"))
        self.assertEqual("all", decision.row_expert("maze+serpentine_demo"))
        self.assertTrue(decision.allows_specialist("siege+demolisher_line"))
        self.assertFalse(decision.allows_specialist("maze+serpentine_demo"))

    def _result(self, specialist_value):
        params = SimpleNamespace(
            search={"max_rollouts": 8, "max_frames": 1, "cfr_sweeps": 1,
                    "cfr_regret_clip": 1000, "policy_weight": 0.0, "max_depth": 1,
                    "forward_top_k": 0, "expansion_budget": 0, "seed": 1337,
                    "sample_vs_argmax": "argmax"},
            safety={"max_mobiles_per_player": 1}, raw={},
        )
        board = SimpleNamespace(turn=1, my_hp=30, opp_hp=30, my_mp=0, cfg=_Cfg())
        sample = SimpleNamespace(mobiles=[], sp_left=0, mp_left=0, adversarial=False)
        all_prep = SimpleNamespace(value=100.0, g3=0.0, n_mobiles=0)
        specialist_prep = SimpleNamespace(value=float(specialist_value), g3=0.0, n_mobiles=0)
        candidates = [SimpleNamespace(label="fortress+hold"),
                      SimpleNamespace(label="siege+demolisher_line")]
        with patch("strat_zoo.sog_moe2.oracle.sog_search.TurnRolloutMemo", _Memo), \
                patch("strat_zoo.sog_moe2.oracle.sog_search.build_state", side_effect=lambda *_args: _args[1]):
            return choose(
                [all_prep, specialist_prep], candidates, board, [], [sample], _Value(), _Cfg(),
                params, lambda: False, metrics=SearchMetrics(), row_experts=["all", "siege"],
                generalist_count=1, specialist_rollout_bonus=2, cvpn_weight=1.0, g3_weight=0.0,
                specialist_margin_abs=10.0, specialist_margin_rel=0.0,
                domain_budgets={"default": {"rollout_bonus": 2, "max_depth": 2}},
            )

    def test_ties_and_near_ties_stay_on_all(self):
        self.assertEqual("all", self._result(110.0).expert_name)
        self.assertEqual("all", self._result(109.9).expert_name)

    def test_specialist_requires_a_strict_margin_override(self):
        result = self._result(110.1)
        self.assertEqual("siege", result.expert_name)
        self.assertEqual(1, result.index)

    def test_each_domain_has_its_own_rollout_allowance(self):
        params = SimpleNamespace(
            search={"max_rollouts": 8, "max_frames": 1, "cfr_sweeps": 1,
                    "cfr_regret_clip": 1000, "policy_weight": 0.0, "max_depth": 1,
                    "forward_top_k": 0, "expansion_budget": 0, "seed": 1337,
                    "sample_vs_argmax": "argmax"},
            safety={"max_mobiles_per_player": 1}, raw={},
        )
        board = SimpleNamespace(turn=1, my_hp=30, opp_hp=30, my_mp=0, cfg=_Cfg())
        sample = SimpleNamespace(mobiles=[], sp_left=0, mp_left=0, adversarial=False)
        preps = [SimpleNamespace(value=value, g3=0.0, n_mobiles=0)
                 for value in (100.0, 111.0, 112.0)]
        candidates = [SimpleNamespace(label=label) for label in
                      ("fortress+hold", "siege+demolisher_line", "maze+serpentine_demo")]
        with patch("strat_zoo.sog_moe2.oracle.sog_search.TurnRolloutMemo", _Memo), \
                patch("strat_zoo.sog_moe2.oracle.sog_search.build_state", side_effect=lambda *_args: _args[1]):
            result = choose(
                preps, candidates, board, [], [sample], _Value(), _Cfg(), params, lambda: False,
                metrics=SearchMetrics(), row_experts=["all", "siege", "maze"], generalist_count=1,
                specialist_rollout_bonus=2, cvpn_weight=1.0, g3_weight=0.0,
                specialist_margin_abs=10.0, specialist_margin_rel=0.0,
                domain_budgets={"default": {"rollout_bonus": 1, "max_depth": 2}},
            )
        self.assertEqual({"all", "maze", "siege"}, set(result.expert_scores))
        self.assertEqual("maze", result.expert_name)

    def test_deferred_factory_can_return_a_committable_specialist_row(self):
        params = SimpleNamespace(
            search={"max_rollouts": 8, "max_frames": 1, "cfr_sweeps": 1,
                    "cfr_regret_clip": 1000, "policy_weight": 0.0, "max_depth": 1,
                    "forward_top_k": 0, "expansion_budget": 0, "seed": 1337,
                    "sample_vs_argmax": "argmax"},
            safety={"max_mobiles_per_player": 1}, raw={},
        )
        board = SimpleNamespace(turn=1, my_hp=30, opp_hp=30, my_mp=0, cfg=_Cfg())
        sample = SimpleNamespace(mobiles=[], sp_left=0, mp_left=0, adversarial=False)
        preps = [SimpleNamespace(value=100.0, g3=0.0, n_mobiles=0)]
        candidates = [SimpleNamespace(label="fortress+hold")]
        row_experts = ["all"]
        specialist_prep = SimpleNamespace(value=111.0, g3=0.0, n_mobiles=0)
        specialist_candidate = SimpleNamespace(label="siege+demolisher_line")

        def factory():
            # The strategy factory mutates these commit arrays only after the all plan exists.
            preps.append(specialist_prep)
            candidates.append(specialist_candidate)
            row_experts.append("siege")
            return [specialist_prep], [specialist_candidate], ["siege"]

        with patch("strat_zoo.sog_moe2.oracle.sog_search.TurnRolloutMemo", _Memo), \
                patch("strat_zoo.sog_moe2.oracle.sog_search.build_state", side_effect=lambda *_args: _args[1]):
            result = choose(
                preps, candidates, board, [], [sample], _Value(), _Cfg(), params, lambda: False,
                metrics=SearchMetrics(), row_experts=row_experts, generalist_count=1,
                specialist_rollout_bonus=1, cvpn_weight=1.0, g3_weight=0.0,
                specialist_margin_abs=10.0, specialist_margin_rel=0.0,
                domain_budgets={"default": {"rollout_bonus": 1, "max_depth": 2}},
                specialist_rows_factory=factory,
            )
        self.assertEqual("siege", result.expert_name)
        self.assertEqual(1, result.index)
        self.assertEqual(2, len(preps))

    def test_all_search_matches_sog2_before_specialists(self):
        params = SimpleNamespace(
            search={"max_rollouts": 8, "max_frames": 1, "cfr_sweeps": 1,
                    "cfr_regret_clip": 1000, "policy_weight": 0.0, "max_depth": 1,
                    "forward_top_k": 0, "expansion_budget": 0, "seed": 1337,
                    "sample_vs_argmax": "argmax"},
            safety={"max_mobiles_per_player": 1}, raw={},
        )
        board = SimpleNamespace(turn=1, my_hp=30, opp_hp=30, my_mp=0, cfg=_Cfg())
        sample = SimpleNamespace(mobiles=[], sp_left=0, mp_left=0, adversarial=False)
        preps = [SimpleNamespace(value=100.0, g3=0.0, n_mobiles=0),
                 SimpleNamespace(value=80.0, g3=0.0, n_mobiles=0)]
        candidates = [SimpleNamespace(label="fortress+hold"), SimpleNamespace(label="anchor+hold")]
        patches = [
            patch("strat_zoo.sog_moe2.oracle.sog_search.TurnRolloutMemo", _Memo),
            patch("strat_zoo.sog_moe2.oracle.sog_search.build_state", side_effect=lambda *_args: _args[1]),
            patch("strat_zoo.sog2.oracle.sog_search.TurnRolloutMemo", _Memo),
            patch("strat_zoo.sog2.oracle.sog_search.build_state", side_effect=lambda *_args: _args[1]),
        ]
        with patches[0], patches[1], patches[2], patches[3]:
            baseline = choose_sog2(preps, candidates, board, [], [sample], _Value(), _Cfg(), params,
                                   lambda: False, metrics=SoG2Metrics())
            generalist = choose(preps, candidates, board, [], [sample], _Value(), _Cfg(), params,
                                lambda: False, metrics=SearchMetrics(), row_experts=["all", "all"],
                                generalist_count=2, specialist_rollout_bonus=0,
                                domain_budgets={"default": {"max_depth": 2}})
        self.assertEqual(baseline.index, generalist.index)
        self.assertEqual(baseline.metrics.matrix_cells, generalist.metrics.matrix_cells)


if __name__ == "__main__":
    unittest.main()
