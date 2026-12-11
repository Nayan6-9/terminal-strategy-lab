"""Small deterministic tests for the typed-tool controller contract.

These tests use only fake game-boundary objects; they do not start Terminal,
the simulator, a subprocess, or a training job.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path


HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from controller import (  # noqa: E402
    FEATURE_DIM,
    DeterministicTools,
    HeuristicBaseline,
    LearnedToolController,
    Operation,
    PublicMemory,
    PublicView,
    ToolCall,
    ToolResult,
    execute_operations,
    public_view_from_mapping,
    run_sequence,
)


def sample_view():
    return PublicView(12, 27.0, 30.0, 8.0, 10.0, 6.0, 9.0, 3, 2, 1,
                      (2.0, 5.0, 1.0), (0.0, 1.0, 0.0), 5)


def sample_tools():
    return DeterministicTools({"wall": "FF", "turret": "DF", "scout": "PI", "demolisher": "EI", "interceptor": "SI"})


class FakeGameState:
    def __init__(self):
        self.calls = []
        self.allowed = {("FF", (3, 12)), ("DF", (4, 11)), ("PI", (14, 0))}

    def can_spawn(self, unit, xy, count):
        return (unit, tuple(xy)) in self.allowed and count <= 3

    def attempt_spawn(self, unit, xy, count):
        self.calls.append((unit, tuple(xy), count))
        return count

    def attempt_upgrade(self, xy):
        self.calls.append(("UP", tuple(xy), 1))
        return 1


class ToolSchemaTests(unittest.TestCase):
    def test_tool_schema_and_operation_schema(self):
        self.assertEqual(ToolCall.from_wire({"name": "probe", "lane": "left", "strength": 2}).name, "probe")
        with self.assertRaises(ValueError):
            ToolCall("unknown", "left", 1).validate()
        with self.assertRaises(ValueError):
            Operation("delete", "FF", (3, 12)).validate()

    def test_memory_is_public_and_bounded(self):
        memory = PublicMemory()
        result = ToolResult(ToolCall("bank", "middle", 0), True, "bank")
        for turn in range(20):
            memory.append(turn, result)
        self.assertEqual(len(memory.entries), 8)
        self.assertEqual(memory.entries[0]["turn"], 12)
        self.assertEqual(memory.summary()[0], 1.0)

    def test_invalid_call_recovery(self):
        result = sample_tools().invoke(ToolCall("not-a-tool", "middle", 0), sample_view(), PublicMemory())
        self.assertFalse(result.accepted)
        self.assertTrue(result.reason.startswith("invalid-call:"))


class RuntimeLegalityTests(unittest.TestCase):
    def test_executor_rechecks_legality(self):
        state = FakeGameState()
        applied, failed = execute_operations(state, (
            Operation("build", "FF", (3, 12)), Operation("mobile", "PI", (14, 0), 2),
            Operation("mobile", "EI", (14, 0), 1),
        ))
        self.assertEqual(applied, 3)
        self.assertEqual(failed, 1)
        self.assertEqual(len(state.calls), 2)

    def test_tool_sequence_has_typed_execution_boundary(self):
        model = LearnedToolController()
        memory = PublicMemory()
        view = sample_view()
        choice = model.select(view, memory)
        results, applied, failed = run_sequence(sample_tools(), choice, view, memory, FakeGameState())
        self.assertEqual(results[0].call.name, "observe")
        self.assertEqual(results[-1].call.name, "execute")
        self.assertGreaterEqual(applied + failed, 0)
        self.assertLessEqual(len(memory.entries), 8)


class LearningTests(unittest.TestCase):
    def test_controller_gradient_and_critic_target(self):
        model = LearnedToolController()
        features = [1.0] + [0.0] * (FEATURE_DIM - 1)
        next_features = [0.5] + [0.0] * (FEATURE_DIM - 1)
        before = model.policy[1][0]
        result = model.update({"features": features, "next_features": next_features, "action_index": 1,
                               "gate_open": True, "reward": 2.0}, policy_lr=0.1, critic_lr=0.1, gate_lr=0.1, gamma=0.5)
        self.assertEqual(result["td_target"], 2.0)
        self.assertNotEqual(model.policy[1][0], before)
        self.assertNotEqual(model.critic[0], 0.0)
        self.assertTrue(model.trained)

    def test_checkpoint_consumption_is_strict(self):
        model = LearnedToolController()
        model.update({"features": [1.0] + [0.0] * (FEATURE_DIM - 1), "next_features": [0.0] * FEATURE_DIM,
                      "action_index": 2, "gate_open": False, "reward": 1.0})
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "checkpoint.json"
            path.write_text(json.dumps(model.checkpoint()), encoding="utf-8")
            loaded = LearnedToolController.load(path)
            self.assertTrue(loaded.trained)
            payload = loaded.checkpoint()
            payload["action_names"] = ["wrong"]
            with self.assertRaises(ValueError):
                LearnedToolController.from_checkpoint(payload)

    def test_deterministic_selection(self):
        model = LearnedToolController(seed=77)
        one = model.select(sample_view(), PublicMemory(), sample=False)
        two = model.select(sample_view(), PublicMemory(), sample=False)
        self.assertEqual(one, two)

    def test_heuristic_is_explicit_baseline_not_learned_controller(self):
        baseline = HeuristicBaseline()
        self.assertEqual(baseline.label, "heuristic-baseline-if-else-router")
        self.assertIn(baseline.choose(sample_view()), range(9))


class HostileStateTests(unittest.TestCase):
    def test_hostile_public_state_is_bounded(self):
        state = {"turn": "bad", "players": {"1": {"hp": float("nan"), "sp": -9, "mp": "bad"},
                 "2": {"hp": 30, "sp": 0, "mp": float("inf")}},
                 "structures": [{"player": 1, "type": 2, "upgraded": True}, {"player": 2, "type": 2}],
                 "mobiles": [{"player": 2, "type": 4, "xy": [999, -8]}], "history": {"breaches": {"2": []}}}
        view = public_view_from_mapping(state, 1)
        self.assertEqual(view.turn, 0)
        self.assertEqual(view.own_sp, 0.0)
        self.assertEqual(len(view.features(PublicMemory())), FEATURE_DIM)

    def test_hostile_config_rejected_before_runtime(self):
        with self.assertRaises(ValueError):
            DeterministicTools({"wall": "FF"})


if __name__ == "__main__":
    unittest.main()
