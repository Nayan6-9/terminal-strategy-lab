"""Fail-closed boundary tests for the shipped mechanics package."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[5]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from algos.hybrid_clean.core.game import (  # noqa: E402
    FullAction,
    PlayerState,
    PublicState,
    ReplayJointMetadata,
    action_from_record,
    public_state_from_record,
    resolve_joint,
)
import algos.hybrid_clean.core.game.mechanics as mechanics  # noqa: E402


def _special_config() -> dict:
    return json.loads((ROOT / "configs" / "special.json").read_text(encoding="utf-8"))


class _TaggedDeadline(RuntimeError):
    _terminal_deadline = True


class BoundaryHardeningTests(unittest.TestCase):
    def test_isolated_import_uses_packaged_three_tier_bridge(self) -> None:
        """A deployable package must not rely on source-tree ``sim/`` imports."""
        package_sim = ROOT / "algos" / "hybrid_clean" / "simlib"
        script = f"""
import json
from pathlib import Path
from algos.hybrid_clean.core.game import FullAction, PlayerState, PublicState, resolve_joint
from algos.hybrid_clean.core.game.mechanics import _sim_modules

modules = _sim_modules()
paths = [Path(module.__file__).resolve() for module in modules]
assert all(str(path).startswith({str(package_sim)!r}) for path in paths), paths
cfg = json.loads(Path({str(ROOT / 'configs' / 'special.json')!r}).read_text(encoding='utf-8'))
state = PublicState(0, PlayerState(30, 40, 5), PlayerState(30, 40, 5))
transition = resolve_joint(state, FullAction.hold(), FullAction.hold(), cfg)
assert transition.complete and transition.action_phase_complete, transition
"""
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run(
                [sys.executable, "-c", script], cwd=directory,
                env={**os.environ, "PYTHONPATH": str(ROOT), "PYTHONNOUSERSITE": "1"},
                text=True, capture_output=True, check=False,
            )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_tagged_deadline_and_process_control_are_not_swallowed(self) -> None:
        state = PublicState(0, PlayerState(30, 40, 5), PlayerState(30, 40, 5))
        hold = FullAction.hold()
        with patch.object(mechanics, "config_adapter", side_effect=_TaggedDeadline("budget")):
            with self.assertRaises(_TaggedDeadline):
                resolve_joint(state, hold, hold, {})
        with patch.object(mechanics, "config_adapter", side_effect=SystemExit(17)):
            with self.assertRaises(SystemExit):
                resolve_joint(state, hold, hold, {})
        with patch.object(mechanics, "_to_sim_state", side_effect=_TaggedDeadline("budget")):
            with self.assertRaises(_TaggedDeadline):
                resolve_joint(state, hold, hold, _special_config())

    def test_adapter_actor_and_schema_versions_fail_closed(self) -> None:
        with self.assertRaises(ValueError):
            action_from_record({}, actor=3)
        with self.assertRaises(ValueError):
            ReplayJointMetadata(version=2)
        with self.assertRaises(ValueError):
            public_state_from_record({
                "version": 2,
                "turn": 0,
                "players": {"1": {"hp": 30, "sp": 0, "mp": 0},
                            "2": {"hp": 30, "sp": 0, "mp": 0}},
            })


if __name__ == "__main__":
    unittest.main()
