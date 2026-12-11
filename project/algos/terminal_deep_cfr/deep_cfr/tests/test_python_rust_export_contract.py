from __future__ import annotations

import sys
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


class PythonRustReferenceContractTests(unittest.TestCase):
    def test_ml2_reference_abi_remains_explicit_and_not_falsely_reused(self):
        """Deep CFR v1 uses its own stdlib artifact, while preserving ML2 ABI reference facts."""
        from tools.ml2.modeling.abi import ACTION_TENSOR_VERSION, FEATURE_VERSION, PLANE_NAMES, SCALAR_NAMES
        from tools.ml2.modeling.export import artifact_contract
        contract = artifact_contract()
        self.assertEqual(contract["feature_version"], FEATURE_VERSION)
        self.assertEqual(contract["action_tensor_version"], ACTION_TENSOR_VERSION)
        self.assertEqual(len(PLANE_NAMES), 40)
        self.assertEqual(len(SCALAR_NAMES), 38)
        rust_source = (ROOT / "tools" / "ml2" / "rustnet" / "src" / "lib.rs").read_text(encoding="utf-8")
        self.assertIn("mlterm.rustnet.v2", rust_source)
