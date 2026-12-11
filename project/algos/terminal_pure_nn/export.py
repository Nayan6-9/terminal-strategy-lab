"""Export the validated Python checkpoint into the stable Rust/live ABI."""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, Mapping, Union

try:
    from .contract import RUST_EXPORT_FORMAT, checkpoint_manifest, sha256_json, validate_feature
    from .network import PureNetwork
except ImportError:  # pragma: no cover - extracted python-algo layout
    from contract import RUST_EXPORT_FORMAT, checkpoint_manifest, sha256_json, validate_feature  # type: ignore
    from network import PureNetwork  # type: ignore


def export_rust_abi(checkpoint: Mapping[str, Any]) -> dict[str, Any]:
    """Retag a fully validated checkpoint without changing a single FP32 value."""
    PureNetwork.from_mapping(checkpoint)
    artifact = copy.deepcopy(dict(checkpoint))
    artifact["format"] = RUST_EXPORT_FORMAT
    artifact["checksums"] = {"algorithm": "sha256", "manifest_sha256": sha256_json(checkpoint_manifest(artifact))}
    # The loader validates the artifact again, including every tensor byte hash.
    PureNetwork.from_mapping(artifact)
    return artifact


def write_rust_abi(path: Union[str, Path], checkpoint: Mapping[str, Any]) -> Path:
    artifact = export_rust_abi(checkpoint)
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    temporary.write_text(json.dumps(artifact, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n", encoding="utf-8")
    temporary.replace(destination)
    return destination


def parity_fixture(checkpoint: Mapping[str, Any], feature: Mapping[str, Any]) -> dict[str, Any]:
    """Golden fixture consumed by the dependency-free Rust runner."""
    validate_feature(feature)
    network = PureNetwork.from_mapping(checkpoint)
    output = network.forward(feature)
    return {
        "format": "terminal.pure_nn.parity_fixture.v1", "feature": dict(feature),
        "expected": {
            "intent": list(output.intent), "stationary_steps": list(output.stationary_steps),
            "stationary_op": list(output.stationary_op), "stationary_cell": [list(row) for row in output.stationary_cell],
            "mobile_packets": list(output.mobile_packets), "mobile_unit": [list(row) for row in output.mobile_unit],
            "mobile_cell": [list(row) for row in output.mobile_cell], "mobile_count": [list(row) for row in output.mobile_count],
            "sp_budget": list(output.sp_budget), "mp_budget": list(output.mp_budget), "wdl": list(output.wdl),
            "breach": list(output.breach), "route": list(output.route), "damage": list(output.damage),
        },
    }
