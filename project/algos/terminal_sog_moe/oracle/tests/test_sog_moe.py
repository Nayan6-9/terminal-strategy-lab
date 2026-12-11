"""Small deterministic tests for the research-only SoG/MoE contracts."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from algos.terminal_sog_moe.oracle.sog_moe import (
    CHECKPOINT_SCHEMA, FEATURE_VERSION, CheckpointPolicyValue, CounterfactualRegretSolver,
    GateUsage, JointTransition, PublicTreeBuilder, RestrictedAction, SearchLimits,
    SearchTarget, SoGError, dense_parameter_count, moe_parameter_count,
    target_from_result,
)
from algos.terminal_sog_moe.oracle.sog_moe_runtime import TerminalSoGMoE


def _action(label):
    return RestrictedAction(label, {"label": label}, (1.0, 0.0), label)


def _matching_builder():
    rows, cols = (_action("left"), _action("right")), (_action("up"), _action("down"))
    values = {("left", "up"): 1.0, ("left", "down"): -1.0,
              ("right", "up"): -1.0, ("right", "down"): 1.0}

    def provider(state, player, depth):
        del state, depth
        return rows if player == 1 else cols

    def resolve(state, row, col, depth):
        del state, depth
        return JointTransition(terminal_value=values[(row.label, col.label)])

    return PublicTreeBuilder(provider, resolve, lambda state: state, lambda state: 0.0)


def _checkpoint_payload(feature_dim=2, action_dim=2, experts=2):
    def expert(index):
        return {
            "name": "expert_%d" % index,
            "policy_state": [0.2 * (index + 1)] * feature_dim,
            "policy_action": [0.1 * (index + 1)] * action_dim,
            "policy_bias": 0.0,
            "value_state": [0.3 * (index + 1)] * feature_dim,
            "value_bias": 0.0,
            "advantage_state": [0.4 * (index + 1)] * feature_dim,
            "advantage_action": [0.5 * (index + 1)] * action_dim,
            "advantage_bias": 0.0,
        }
    return {
        "schema": CHECKPOINT_SCHEMA, "architecture": "moe", "feature_dim": feature_dim,
        "action_dim": action_dim, "expert_count": experts,
        "parameter_count": moe_parameter_count(feature_dim, action_dim, experts),
        "metadata": {"test": True, "feature_version": FEATURE_VERSION},
        "gate": {"weight": [[float(index + 1)] * feature_dim for index in range(experts)],
                 "bias": [0.0] * experts},
        "experts": [expert(index) for index in range(experts)],
    }


class PublicTreeTests(unittest.TestCase):
    def test_simultaneous_infoset_and_counterfactual_targets(self):
        tree = _matching_builder().build("root", SearchLimits(max_depth=1, max_joint_cells=16))
        self.assertTrue(tree.complete)
        root = tree.root()
        # P2's information set is one public key regardless of which P1 action
        # will be paired during hidden simultaneous resolution.
        self.assertEqual(root.infoset_key(2), (root.public_key, 2, root.support_version(2)))
        result = CounterfactualRegretSolver(tree, SearchLimits(max_depth=1)).solve(300)
        self.assertTrue(result.complete)
        self.assertAlmostEqual(sum(result.p1_policy.values()), 1.0, places=12)
        self.assertAlmostEqual(sum(result.p2_policy.values()), 1.0, places=12)
        self.assertAlmostEqual(result.value, 0.0, delta=0.12)
        self.assertAlmostEqual(sum(result.p1_policy.values()), 1.0, places=12)
        self.assertEqual(set(result.p1_advantages), {"left", "right"})
        target = target_from_result((0.0, 1.0), root.p1_actions, result, tree, "unit")
        self.assertEqual(target.source, "search_cfr")
        self.assertEqual(tuple(target.advantages), tuple(result.p1_advantages[action.action_id]
                                                          for action in root.p1_actions))
        self.assertEqual(target.tree_metadata["root_columns"], 2)

    def test_explicit_depth_transitions_and_determinism(self):
        action = _action("only")

        def provider(state, player, depth):
            del state, player, depth
            return (action,)

        def resolve(state, row, col, depth):
            del row, col
            return JointTransition(child_state=int(state) + 1) if depth < 3 else JointTransition(terminal_value=0.25)

        limits = SearchLimits(max_depth=3, max_joint_cells=32)
        first = PublicTreeBuilder(provider, resolve, lambda state: state, lambda state: float(state)).build(0, limits)
        second = PublicTreeBuilder(provider, resolve, lambda state: state, lambda state: float(state)).build(0, limits)
        self.assertTrue(first.complete)
        self.assertEqual(sorted(node.depth for node in first.nodes.values()), [0, 1, 2, 3])
        one = CounterfactualRegretSolver(first, limits).solve(4)
        two = CounterfactualRegretSolver(second, limits).solve(4)
        self.assertEqual(one.p1_policy, two.p1_policy)
        self.assertEqual(one.p1_advantages, two.p1_advantages)

    def test_incomplete_and_deadline_fail_closed(self):
        tree = _matching_builder().build("root", SearchLimits(max_depth=1, max_joint_cells=1))
        self.assertFalse(tree.complete)
        deadline_tree = _matching_builder().build("root", SearchLimits(max_depth=1, should_stop=lambda: True))
        self.assertFalse(deadline_tree.complete)
        # A missing checkpoint returns the supplied legal safe index before it
        # touches engine state.
        decision = TerminalSoGMoE(None).choose((), (), None, (), (), None, None, lambda: False, 0)
        self.assertFalse(decision.complete)
        self.assertEqual(decision.index, 0)


class CheckpointTests(unittest.TestCase):
    def test_checkpoint_runtime_gate_usage_and_consumption(self):
        payload = _checkpoint_payload()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "runtime.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            model = CheckpointPolicyValue.load(path)
            output = model.predict((1.0, 2.0), ((1.0, 0.0), (0.0, 1.0)))
        self.assertEqual(output.architecture, "moe")
        self.assertAlmostEqual(sum(output.gate), 1.0, places=12)
        self.assertEqual(len(output.policy_logits), 2)
        self.assertGreater(output.value, 1.0)  # raw search utility is not tanh-clipped
        usage = GateUsage(2)
        usage.add(output.gate)
        report = usage.report()
        self.assertEqual(report["examples"], 1)
        self.assertEqual(len(report["mean_gate"]), 2)

    def test_search_target_rejects_replay_supervision(self):
        target = {
            "schema": "terminal.sog_moe.search_target.v1", "source": "replay_wdl",
            "feature_version": FEATURE_VERSION,
            "state_features": [0.0, 1.0],
            "actions": [{"action_id": "a", "label": "a", "features": [1.0, 0.0], "payload": {}}],
            "search_policy": [1.0], "search_value": 0.0, "search_advantages": [0.0],
            "tree": {"complete": True, "depth": 1, "joint_cells": 1,
                     "root_rows": 1, "root_columns": 1}, "checkpoint_id": "x",
        }
        with self.assertRaises(SoGError):
            SearchTarget.from_mapping(target)

    def test_same_capacity_dense_formula(self):
        self.assertEqual(moe_parameter_count(12, 8, 4), dense_parameter_count(12, 8, 4))


class GradientTests(unittest.TestCase):
    def test_expert_and_gate_gradients(self):
        try:
            import torch
            from tools.experiments.terminal_sog_moe.train import TorchMoEPolicyValue
        except ImportError:
            self.skipTest("PyTorch is unavailable")
        torch.manual_seed(9)
        model = TorchMoEPolicyValue(2, 2, 3)
        output = model(torch.tensor([[1.0, 2.0]]), torch.tensor([[[1.0, 0.0], [0.0, 1.0]]]))
        loss = output["policy"].sum() + output["value"].sum() + output["advantage"].sum()
        loss.backward()
        self.assertGreater(float(model.gate.weight.grad.abs().sum()), 0.0)
        self.assertIsNotNone(model.policy_state.grad)
        self.assertTrue(all(float(model.policy_state.grad[index].abs().sum()) > 0.0 for index in range(3)))
        self.assertAlmostEqual(float(output["gate"].sum()), 1.0, places=6)


if __name__ == "__main__":
    unittest.main()
