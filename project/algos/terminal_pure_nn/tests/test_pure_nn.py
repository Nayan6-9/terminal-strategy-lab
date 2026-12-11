"""Small deterministic checks for the pure-NN ABI and decoder.

The Rust command is intentionally left to the parent because this worker is
code-only and may not compile or execute it.  ``test_parity_fixture`` creates
the exact artifact/fixture consumed by that command.
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from algos.terminal_pure_nn.contract import BOARD_SIZE, FEATURE_VERSION, PLANE_NAMES, SCALAR_NAMES
from algos.terminal_pure_nn.decoder import LegalDecoder
from algos.terminal_pure_nn.encoder import LiveEncoder
from algos.terminal_pure_nn.export import export_rust_abi, parity_fixture
from algos.terminal_pure_nn.network import PolicyLogits, PureNetwork, new_zero_checkpoint
from algos.terminal_pure_nn.runtime import CheckpointPolicy, PolicyUnavailable, explicit_crash_fallback
from tools.experiments.terminal_pure_nn.data import WholeGameBehaviorLoader, build_split_manifest
from tools.experiments.terminal_pure_nn.posttraining import TargetContractError, parse_posttraining_example


def config() -> dict:
    units = []
    for shorthand, category, sp, mp in (("FF", 0, 1, 0), ("EF", 0, 4, 0), ("DF", 0, 3, 0),
                                         ("PI", 1, 0, 1), ("EI", 1, 0, 3), ("SI", 1, 0, 1)):
        units.append({"shorthand": shorthand, "unitCategory": category, "cost1": sp, "cost2": mp,
                      "startHealth": 40, "attackRange": 3.5, "attackDamageWalker": 4,
                      "shieldRange": 2.5, "shieldPerUnit": 2,
                      "upgrade": {"cost1": 2, "cost2": 0, "startHealth": 60}})
    units.extend(({"shorthand": "RM"}, {"shorthand": "UP"}))
    return {"unitInformation": units, "resources": {"startingHP": 30, "startingCores": 40,
            "startingBits": 5, "maxBits": 150, "coresPerRound": 5, "bitsPerRound": 5,
            "bitGrowthRate": 1, "turnIntervalForBitSchedule": 10},
            "timingAndReplay": {"waitTimeBotSoft": 5000, "waitTimeBotMax": 35000}}


class FakeMap:
    def __init__(self) -> None:
        self.cells = {}
    def __iter__(self):
        return iter([[13, 0], [14, 0], [13, 1], [14, 1]])
    def __getitem__(self, xy):
        return self.cells.get((int(xy[0]), int(xy[1])), [])


class FakeState:
    SP = 0
    MP = 1
    def __init__(self, source: dict) -> None:
        self.config = source
        self.game_map = FakeMap()
        self.turn_number = 2
        self.my_health, self.enemy_health = 30, 30
        self.resources = {0: 7.0, 1: 5.0}
        self.calls = []
    def get_resource(self, kind, player=0):
        return self.resources[kind] if player == 0 else self.resources[kind]
    def attempt_spawn(self, shorthand, xy, count=1):
        self.calls.append(("spawn", shorthand, tuple(xy), count))
        return count
    def attempt_upgrade(self, xy):
        self.calls.append(("upgrade", tuple(xy)))
        return 1
    def attempt_remove(self, xy):
        self.calls.append(("remove", tuple(xy)))
        return 1


def feature() -> dict:
    return {"format": FEATURE_VERSION, "plane_names": list(PLANE_NAMES), "scalar_names": list(SCALAR_NAMES),
            "tensor": [[[0.0 for _x in range(BOARD_SIZE)] for _y in range(BOARD_SIZE)] for _plane in range(40)],
            "scalars": [0.0] * 38}


def logits_for_wall() -> PolicyLogits:
    cells = [[0.0] * (BOARD_SIZE * BOARD_SIZE) for _ in range(5)]
    cells[0][13] = 10.0
    mobile_cells = [[0.0] * (BOARD_SIZE * BOARD_SIZE) for _ in range(2)]
    return PolicyLogits((0, 10, 0, 0, 0, 0, 0), (10, 0, 0, 0), (10, 0, 0, 0, 0),
                        tuple(tuple(row) for row in cells), (10, 0, 0), ((0, 0, 0), (0, 0, 0)),
                        tuple(tuple(row) for row in mobile_cells), ((0, 0, 0, 0, 0), (0, 0, 0, 0, 0)),
                        (0, 0, 0, 0, 10), (0, 0, 0, 0, 10), (0, 0, 0), (0, 0, 0), (0, 0, 0), (0, 0))


class PureNNTests(unittest.TestCase):
    def test_encoder_shape_and_config_values(self):
        encoded = LiveEncoder(config()).encode(FakeState(config()))
        self.assertEqual((40, 28, 28), (len(encoded["tensor"]), len(encoded["tensor"][0]), len(encoded["tensor"][0][0])))
        self.assertEqual(38, len(encoded["scalars"]))
        self.assertEqual(1.0, encoded["tensor"][0][0][13])

    def test_checkpoint_consumption_rejects_tensor_corruption(self):
        source = new_zero_checkpoint()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "model.json"
            path.write_text(json.dumps(source), encoding="utf-8")
            output = PureNetwork.load(path).forward(feature())
            self.assertEqual(7, len(output.intent))
            self.assertEqual((5, BOARD_SIZE * BOARD_SIZE), (len(output.stationary_cell), len(output.stationary_cell[0])))
            self.assertEqual((2, 3), (len(output.mobile_unit), len(output.mobile_unit[0])))
            self.assertEqual((2, 5), (len(output.mobile_count), len(output.mobile_count[0])))
            corrupt = copy.deepcopy(source)
            corrupt["tensors"]["intent.bias"]["data"][0] = 1.0
            path.write_text(json.dumps(corrupt), encoding="utf-8")
            with self.assertRaises(ValueError):
                PureNetwork.load(path)

    def test_decoder_masks_illegal_cells_and_executes_neural_choice(self):
        state = FakeState(config())
        plan = LegalDecoder(config()).decode(state, logits_for_wall(), "fixture")
        self.assertEqual("build", plan.intent)
        self.assertEqual(1, len(plan.stationary))
        self.assertLess(plan.stationary[0].xy[1], 14)
        self.assertEqual("wall", plan.stationary[0].operation)
        LegalDecoder.execute(state, plan)
        self.assertEqual(("spawn", "FF", plan.stationary[0].xy, 1), state.calls[0])

    def test_config_variation_and_explicit_fallback(self):
        varied = config()
        for unit in varied["unitInformation"][:3]:
            unit["cost1"] = 99
        plan = LegalDecoder(varied).decode(FakeState(varied), logits_for_wall(), "fixture")
        self.assertTrue(plan.is_hold)
        self.assertEqual("crash_fallback_hold", explicit_crash_fallback().intent)
        with tempfile.TemporaryDirectory() as directory:
            missing = str(Path(directory) / "missing-trained-checkpoint.json")
            with patch.dict(os.environ, {"TERMINAL_PURE_NN_CHECKPOINT": missing}):
                with self.assertRaises(PolicyUnavailable):
                    CheckpointPolicy.from_config(varied)

    def test_whole_game_splits_cannot_leak_frames(self):
        records = [{"record_id": "a", "metadata": {"game_id": "same"}, "state": feature(), "our_action": {}},
                   {"record_id": "b", "metadata": {"game_id": "same"}, "state": feature(), "our_action": {}}]
        manifest = build_split_manifest(records)
        self.assertEqual(1, len(manifest["assignments"]))
        split = manifest["assignments"]["same"]
        self.assertEqual(2, len(WholeGameBehaviorLoader(records, split)))

    def test_python_rust_parity_fixture_and_abi(self):
        checkpoint = new_zero_checkpoint()
        artifact = export_rust_abi(checkpoint)
        fixture = parity_fixture(checkpoint, feature())
        self.assertEqual("terminal.pure_nn.rust.v1", artifact["format"])
        self.assertEqual("terminal.pure_nn.parity_fixture.v1", fixture["format"])
        self.assertEqual(5, len(fixture["expected"]["stationary_cell"]))

    def test_posttraining_requires_simulator_support_and_advantages(self):
        with self.assertRaises(TargetContractError):
            parse_posttraining_example({"schema_version": "terminal.pure_nn.posttrain.v1", "provenance": {"source": "replay"}})
        row = parse_posttraining_example({
            "schema_version": "terminal.pure_nn.posttrain.v1", "game_id": "game", "turn": 2, "config_id": "cfg",
            "rollout_id": "rollout", "feature": feature(), "legal_action_hashes": ["a", "b"],
            "policy_target": [0.25, 0.75], "advantage_target": [-1.0, 1.0], "provenance": {"source": "selfplay"},
        })
        self.assertEqual(("a", "b"), row.legal_action_hashes)


if __name__ == "__main__":
    unittest.main()
