from __future__ import annotations

from dataclasses import replace
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

from algos.hybrid_clean.core.game import PlayerState, PublicState
from algos.hybrid_clean.runtime.live_adapter import LivePlayer, LivePublicState
from algos.hybrid_clean.runtime.ml2_live_adapter import (
    ML2LiveAdapterError,
    ML2LiveDeadlineExceeded,
    apply_ml2_selection,
    load_frozen_catalog,
    prepare_ml2_live_batch,
    selected_action_to_core,
)
from tools.ml2.data.candidate_compiler import CATALOG_SCHEMA_VERSION
from tools.ml2.modeling.abi import (
    FullAction,
    MobilePacket,
    StationaryOperation,
    canonical_xy,
)


def config() -> dict:
    return {
        "unitInformation": [
            {
                "shorthand": "FF",
                "startHealth": 40,
                "cost1": 1,
                "upgrade": {"startHealth": 80, "cost1": 2},
            },
            {
                "shorthand": "EF",
                "startHealth": 30,
                "cost1": 4,
                "shieldRange": 2.5,
                "shieldPerUnit": 2,
                "upgrade": {"startHealth": 45, "cost1": 3, "shieldRange": 4},
            },
            {
                "shorthand": "DF",
                "startHealth": 75,
                "cost1": 2,
                "attackRange": 4.5,
                "attackDamageWalker": 5,
                "upgrade": {
                    "startHealth": 75,
                    "cost1": 4,
                    "attackRange": 3.5,
                    "attackDamageWalker": 16,
                },
            },
            {"shorthand": "PI", "startHealth": 15, "cost2": 1},
            {"shorthand": "EI", "startHealth": 5, "cost2": 2},
            {"shorthand": "SI", "startHealth": 40, "cost2": 1},
        ],
        "resources": {
            "startingHP": 30,
            "startingCores": 40,
            "startingBits": 5,
            "coresPerRound": 5,
            "bitsPerRound": 5,
            "maxBits": 150,
        },
    }


def catalog() -> dict:
    return {
        "schema_version": CATALOG_SCHEMA_VERSION,
        "catalog_id": "live-test",
        "catalog_version": "live-test.v1",
        "source_split": "train",
        "frozen": True,
        "templates": [
            {
                "template_id": "wall-scout",
                "stationary_ops": [{"op": "wall", "xy": [12, 1]}],
                "mobile_packets": [{"unit": "PI", "spawn": [13, 0], "count": 3}],
            }
        ],
    }


def live_state() -> LivePublicState:
    return LivePublicState(
        turn=7,
        p1=LivePlayer(30, 40, 20),
        p2=LivePlayer(30, 40, 20),
        structures=(),
        history=((13, 27), (13, 0)),
    )


class ML2LiveAdapterTests(unittest.TestCase):
    def test_catalog_mapping_and_path_have_separate_content_and_file_hashes(self) -> None:
        from_mapping = load_frozen_catalog(catalog())
        raw = json.dumps(catalog(), indent=2, sort_keys=False).encode("utf-8")
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "catalog.json"
            path.write_bytes(raw)
            from_path = load_frozen_catalog(
                path,
                expected_catalog_sha256=from_mapping.sha256,
                expected_file_sha256=hashlib.sha256(raw).hexdigest(),
            )
        self.assertEqual(from_mapping, from_path)

    def test_core_public_state_and_flat_layout_import(self) -> None:
        state = PublicState(7, PlayerState(30, 40, 20), PlayerState(30, 40, 20))
        batch = prepare_ml2_live_batch(state, {}, 2, True, config(), catalog())
        self.assertEqual(batch.public_state["turn"], 7)
        self.assertEqual(batch.support.actor, 2)
        self.assertTrue(batch.support.mirror)

        # Block repository-qualified imports while exposing the upload's
        # runtime/core roots.  The adapter must bind the shared core under the
        # ABI's repository name without importing Torch or a model runtime.
        script = """
import importlib.abc, pathlib, sys
root = pathlib.Path(sys.argv[1])
sys.path[:0] = [str(root / 'algos' / 'hybrid_clean'), str(root)]
class BlockAlgos(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == 'algos' or fullname.startswith('algos.'):
            raise ModuleNotFoundError('blocked repository layout', name=fullname)
        return None
sys.meta_path.insert(0, BlockAlgos())
import runtime.ml2_live_adapter as adapter
from tools.ml2.modeling.abi import FullAction, MobilePacket
action = FullAction(
    actor=2, mirror=True, intent='attack',
    mobile_packets=(MobilePacket('PI', (13, 0), 4),),
)
resolved = adapter.selected_action_to_core(
    action, actor=2, mirror=True, expected_action_hash=action.action_hash,
)
assert resolved.mobile[0].count == 4
assert 'torch' not in sys.modules
"""
        completed = subprocess.run(
            [sys.executable, "-I", "-c", script, str(__file__).split("/algos/")[0]],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)

    def test_actor_mirror_batches_are_deterministic_and_round_trip(self) -> None:
        batches = {}
        for actor in (1, 2):
            for mirror in (False, True):
                first = prepare_ml2_live_batch(
                    live_state(), None, actor, mirror, config(), catalog()
                )
                second = prepare_ml2_live_batch(
                    live_state(), None, actor, mirror, config(), catalog()
                )
                self.assertEqual(first.canonical_state, second.canonical_state)
                self.assertEqual(first.support.training_mapping(), second.support.training_mapping())
                self.assertEqual(first.support.cap, 64)
                self.assertEqual(first.support.base_width, 12)
                self.assertEqual(first.support.actor, actor)
                self.assertIs(first.support.mirror, mirror)
                self.assertEqual(first.canonical_state["state_source"], "public_predeploy")
                self.assertEqual(first.support.order_sha256, second.support.order_sha256)
                self.assertEqual(
                    first.support.hashes,
                    tuple(item.action.action_hash for item in first.support.candidates),
                )
                self.assertTrue(0 <= first.support.bank_index < len(first.support.candidates))
                self.assertTrue(0 <= first.support.safe_index < len(first.support.candidates))
                selection = first.selection(first.support.safe_index)
                absolute = apply_ml2_selection(first, selection, lambda action: action)
                source = first.support.actions[first.support.safe_index]
                for ml2_op, core_op in zip(source.stationary_ops, absolute.stationary):
                    self.assertEqual(canonical_xy((core_op.x, core_op.y), actor, mirror), ml2_op.xy)
                for ml2_packet, core_packet in zip(source.mobile_packets, absolute.mobile):
                    self.assertEqual(
                        canonical_xy((core_packet.x, core_packet.y), actor, mirror),
                        ml2_packet.spawn,
                    )
                    self.assertEqual(core_packet.count, ml2_packet.count)
                batches[actor, mirror] = first

        reference = batches[1, False]
        for batch in batches.values():
            self.assertEqual(reference.support.hashes, batch.support.hashes)
            self.assertEqual(reference.support.bank_index, batch.support.bank_index)
            self.assertEqual(reference.support.safe_index, batch.support.safe_index)

    def test_action_conversion_preserves_every_operation_and_packet_count(self) -> None:
        for actor in (1, 2):
            for mirror in (False, True):
                action = FullAction(
                    actor=actor,
                    mirror=mirror,
                    intent="mixed",
                    stationary_ops=(
                        StationaryOperation("wall", (12, 1)),
                        StationaryOperation("turret", (13, 2)),
                        StationaryOperation("support", (14, 2)),
                        StationaryOperation("upgrade", (12, 2)),
                        StationaryOperation("remove", (15, 2)),
                    ),
                    mobile_packets=(
                        MobilePacket("PI", (13, 0), 7),
                        MobilePacket("EI", (14, 0), 3),
                        MobilePacket("SI", (12, 1), 2),
                    ),
                )
                converted = selected_action_to_core(
                    action,
                    actor=actor,
                    mirror=mirror,
                    expected_action_hash=action.action_hash,
                )
                self.assertEqual(
                    [(op.kind, op.unit) for op in converted.stationary],
                    [
                        ("build", 0),
                        ("build", 2),
                        ("build", 1),
                        ("upgrade", None),
                        ("remove", None),
                    ],
                )
                self.assertEqual([packet.unit for packet in converted.mobile], [3, 4, 5])
                self.assertEqual([packet.count for packet in converted.mobile], [7, 3, 2])
                for source, target in zip(action.stationary_ops, converted.stationary):
                    self.assertEqual(canonical_xy((target.x, target.y), actor, mirror), source.xy)
                for source, target in zip(action.mobile_packets, converted.mobile):
                    self.assertEqual(canonical_xy((target.x, target.y), actor, mirror), source.spawn)

    def test_current_action_is_never_accepted_as_public_input(self) -> None:
        public = {
            "schema_version": "mlterm.public_state.v1",
            "turn": 7,
            "players": {
                1: {"hp": 30, "sp": 40, "mp": 20},
                2: {"hp": 30, "sp": 40, "mp": 20},
            },
            "structures": [],
            "mobiles": [],
            "current_action": {"stationary_ops": []},
        }
        with self.assertRaisesRegex(ML2LiveAdapterError, "failed closed"):
            prepare_ml2_live_batch(public, {}, 1, False, config(), catalog())

    def test_invalid_selection_and_deadline_fail_before_mutation(self) -> None:
        batch = prepare_ml2_live_batch(live_state(), None, 1, False, config(), catalog())
        selected = batch.selection(batch.support.safe_index)
        mutations = []

        invalid = replace(selected, action_hash="0" * 64)
        with self.assertRaisesRegex(ML2LiveAdapterError, "action hash mismatch"):
            apply_ml2_selection(batch, invalid, mutations.append)
        self.assertEqual(mutations, [])

        actor_mismatch = replace(selected, actor=2)
        with self.assertRaisesRegex(ML2LiveAdapterError, "actor mismatch"):
            apply_ml2_selection(batch, actor_mismatch, mutations.append)
        self.assertEqual(mutations, [])

        mirror_mismatch = replace(selected, mirror=True)
        with self.assertRaisesRegex(ML2LiveAdapterError, "mirror mismatch"):
            apply_ml2_selection(batch, mirror_mismatch, mutations.append)
        self.assertEqual(mutations, [])

        feature_mismatch = replace(selected, feature_sha256="1" * 64)
        with self.assertRaisesRegex(ML2LiveAdapterError, "feature hash mismatch"):
            apply_ml2_selection(batch, feature_mismatch, mutations.append)
        self.assertEqual(mutations, [])

        with self.assertRaises(ML2LiveDeadlineExceeded):
            apply_ml2_selection(
                batch,
                selected,
                mutations.append,
                deadline=time.monotonic() - 1.0,
            )
        self.assertEqual(mutations, [])

        with self.assertRaisesRegex(ML2LiveAdapterError, "content hash mismatch"):
            prepare_ml2_live_batch(
                live_state(),
                None,
                1,
                False,
                config(),
                catalog(),
                expected_catalog_sha256="f" * 64,
            )
        self.assertEqual(mutations, [])


if __name__ == "__main__":
    unittest.main()
