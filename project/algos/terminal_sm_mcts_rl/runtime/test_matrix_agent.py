from __future__ import annotations

import dataclasses
import json
import time
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from runtime.matrix_agent import (
    MatrixAgent,
    SolverResult,
    _MechanicsCaller,
    _import_mechanics_module,
    _mechanics_module_names,
    generate_mechanics_provider,
    solve_root_matrix,
)
from core.candidates import FullAction


def config():
    from core.candidates.test_compiler import test_config
    return test_config()


class Player:
    def __init__(self, hp=30, sp=40, mp=20):
        self.hp, self.sp, self.mp = hp, sp, mp


class State:
    turn = 1
    structures = ()

    def __init__(self):
        self.p1 = Player()
        self.p2 = Player()


class Transition:
    def __init__(self, utility):
        self.terminal_utility = utility
        self.terminal_reason = "test-terminal"
        self.complete = True
        self.action_phase_complete = True
        self.backend = "fake"


class DocumentedTerminalTransition:
    """The later mechanics API's terminal shape: no generic terminal flag."""

    def __init__(self, utility):
        self.terminal_utility_p1 = utility
        self.terminal_reason = "documented-terminal"
        self.complete = True
        self.action_phase_complete = True
        self.backend = "documented"


def action_score(action):
    return len(action.stationary) + sum(mobile.count for mobile in action.mobile)


class ExactProvider:
    backend = "fake-compiled"

    def __init__(self, fail_at=None):
        self.calls = []
        self.fail_at = fail_at

    def begin(self, state):
        return state

    def step_joint(self, node, action_p1, action_p2, cfg):
        self.calls.append((action_p1, action_p2))
        if self.fail_at is not None and len(self.calls) == self.fail_at:
            raise RuntimeError("sim fail")
        return Transition(action_score(action_p1) - action_score(action_p2))


class CompiledFallbackProvider(ExactProvider):
    backend = "rust-bundled"

    def step_joint(self, node, action_p1, action_p2, cfg):
        self.calls.append((action_p1, action_p2))
        raise RuntimeError("compiled panic")

    def python_step_joint(self, node, action_p1, action_p2, cfg):
        return Transition(action_score(action_p1) - action_score(action_p2))


class MatrixAgentTests(unittest.TestCase):
    def test_mechanics_discovery_is_relative_to_the_bound_candidate_abi(self):
        names = _mechanics_module_names()
        self.assertEqual("core.game", names[0])
        self.assertEqual(len(names), len(set(names)))

    def test_python39_dataclass_slots_bridge_is_scoped_to_game_import(self):
        modern_dataclass = dataclasses.dataclass

        # Match the relevant Python 3.9 behavior: the decorator itself works,
        # but passing the newer ``slots`` keyword is an error.
        def legacy_dataclass(_cls=None, /, **kwargs):
            if "slots" in kwargs:
                raise TypeError("dataclass() got an unexpected keyword argument 'slots'")
            if _cls is None:
                return modern_dataclass(**kwargs)
            return modern_dataclass(_cls, **kwargs)

        sentinel = object()

        def import_game(name):
            self.assertEqual("core.game", name)

            @dataclasses.dataclass(frozen=True, slots=True)
            class LegacyRecord:
                value: int

            self.assertEqual(7, LegacyRecord(7).value)
            return sentinel

        with mock.patch.object(dataclasses, "dataclass", legacy_dataclass):
            with mock.patch("runtime.matrix_agent.importlib.import_module", side_effect=import_game):
                self.assertIs(sentinel, _import_mechanics_module("core.game"))
            # The process-wide decorator is restored even while the outer test
            # patch remains active.
            self.assertIs(dataclasses.dataclass, legacy_dataclass)

    def test_discovered_core_provider_resolves_one_exact_joint_action(self):
        provider = generate_mechanics_provider()
        self.assertIsNotNone(provider)
        self.assertTrue(callable(getattr(provider, "begin", None)))
        self.assertTrue(callable(getattr(provider, "step_joint", None)))

        from core.game import PlayerState, PublicState

        cfg_path = ROOT.parents[1] / "configs" / "special.json"
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        # Match the engine-to-bot wire, which discards repository-only
        # provenance fields from the checked-in config.
        cfg.pop("_official", None)
        cfg.pop("_source", None)
        caller = _MechanicsCaller(provider)
        state = PublicState(0, PlayerState(30, 40, 5), PlayerState(30, 40, 5))
        mechanics_cfg = caller.coerce_config(cfg)
        self.assertEqual("legacy", mechanics_cfg["resources"]["economyRestoreRule"])
        self.assertNotIn("economyRestoreRule", cfg["resources"])
        node = caller.begin(state)
        transition = caller.step_joint(node, FullAction(), FullAction(), mechanics_cfg)
        self.assertTrue(transition.complete)
        self.assertTrue(transition.action_phase_complete)
        self.assertIn(transition.backend, {"rust-installed", "rust-bundled", "python-fallback"})

    def test_exact_12_by_12_matrix_calls_every_joint_action(self):
        provider = ExactProvider()
        decision = MatrixAgent(mechanics=provider, solver_iterations=32).plan(State(), 1, config())
        self.assertTrue(decision.used_matrix)
        self.assertTrue(decision.certificate.accepted)
        self.assertEqual(144, decision.certificate.evaluated_cells)
        self.assertEqual(144, decision.certificate.simulator_calls)
        self.assertEqual(144, len(provider.calls))
        self.assertEqual(12, len({id(row) for row, _column in provider.calls}))
        self.assertEqual(12, len({id(column) for _row, column in provider.calls}))
        self.assertIn(decision.action, decision.row_candidates.actions)

    def test_player_two_selects_a_full_column_action_not_a_row(self):
        provider = ExactProvider()
        decision = MatrixAgent(mechanics=provider, solver_iterations=16).plan(State(), 2, config())
        self.assertTrue(decision.used_matrix)
        self.assertIn(decision.action, decision.column_candidates.actions)
        self.assertEqual(144, len(provider.calls))

    def test_every_partial_matrix_path_stays_on_safe_action(self):
        for failure in (1, 17, 72, 144):
            provider = ExactProvider(fail_at=failure)
            decision = MatrixAgent(mechanics=provider, solver_iterations=8).plan(State(), 1, config())
            self.assertFalse(decision.used_matrix, failure)
            self.assertIs(decision.action, decision.row_candidates.safe_action)
            self.assertFalse(decision.certificate.accepted)
            self.assertEqual(failure - 1, decision.certificate.evaluated_cells)

    def test_deadline_before_matrix_never_calls_mechanics(self):
        provider = ExactProvider()
        decision = MatrixAgent(mechanics=provider).plan(State(), 1, config(), deadline=time.monotonic() - 0.001)
        self.assertFalse(decision.used_matrix)
        self.assertTrue(decision.certificate.deadline_hit)
        self.assertEqual([], provider.calls)

    def test_compiled_mid_matrix_failure_never_mixes_backends(self):
        provider = CompiledFallbackProvider()
        decision = MatrixAgent(mechanics=provider, solver_iterations=8).plan(State(), 1, config())
        self.assertFalse(decision.used_matrix)
        self.assertEqual("python-fallback", decision.certificate.backend)
        self.assertEqual("backend-switched-during-matrix", decision.reason)
        self.assertEqual(1, len(provider.calls))

    def test_compiled_circuit_breaker_persists_and_restarts_next_turn_on_fallback(self):
        provider = CompiledFallbackProvider()
        agent = MatrixAgent(mechanics=provider, solver_iterations=8)
        first = agent.plan(State(), 1, config())
        second = agent.plan(State(), 1, config())
        self.assertFalse(first.used_matrix)
        self.assertTrue(second.used_matrix)
        self.assertTrue(second.certificate.accepted)
        # Only the first turn attempted the compiled primary; the second used
        # the explicit Python method for all 144 cells.
        self.assertEqual(1, len(provider.calls))

    def test_transition_backend_change_never_mixes_a_matrix(self):
        class ChangingBackendProvider(ExactProvider):
            def step_joint(self, node, action_p1, action_p2, cfg):
                self.calls.append((action_p1, action_p2))
                transition = Transition(action_score(action_p1) - action_score(action_p2))
                transition.backend = "compiled" if len(self.calls) == 1 else "python-fallback"
                return transition

        provider = ChangingBackendProvider()
        decision = MatrixAgent(mechanics=provider, solver_iterations=8).plan(State(), 1, config())
        self.assertFalse(decision.used_matrix)
        self.assertEqual("transition-backend-changed-during-matrix", decision.reason)
        self.assertEqual(1, decision.certificate.evaluated_cells)
        self.assertEqual("compiled", decision.certificate.backend)

    def test_malformed_transition_never_becomes_a_pre_state_leaf(self):
        class BadProvider(ExactProvider):
            def step_joint(self, node, action_p1, action_p2, cfg):
                self.calls.append((action_p1, action_p2))
                return None

        provider = BadProvider()
        decision = MatrixAgent(mechanics=provider).plan(State(), 1, config())
        self.assertFalse(decision.used_matrix)
        self.assertEqual(0, decision.certificate.evaluated_cells)
        self.assertIn("joint-transition-failed", decision.reason)

    def test_documented_terminal_utility_is_accepted_without_extra_terminal_flag(self):
        class DocumentedProvider(ExactProvider):
            def step_joint(self, node, action_p1, action_p2, cfg):
                self.calls.append((action_p1, action_p2))
                return DocumentedTerminalTransition(action_score(action_p1) - action_score(action_p2))

        provider = DocumentedProvider()
        decision = MatrixAgent(mechanics=provider, solver_iterations=8).plan(State(), 1, config())
        self.assertTrue(decision.used_matrix)
        self.assertTrue(decision.certificate.accepted)
        self.assertEqual(144, len(provider.calls))

    def test_clean_tuple_transition_adapter_requires_metadata_and_accepts_it_when_present(self):
        class TupleProvider:
            backend = "tuple-provider"

            def __init__(self, complete=True):
                self.complete = complete
                self.calls = 0

            def begin(self, state):
                return state

            def step_joint(self, node, action_p1, action_p2, cfg):
                self.calls += 1
                meta = {"backend": "tuple", "complete": self.complete,
                        "action_phase_complete": self.complete}
                summary = SimpleNamespace(
                    frames=1,
                    p1_hp_delta=0.0, p2_hp_delta=0.0,
                    p1_hp_end=30.0, p2_hp_end=30.0,
                    p1_sp_end=40.0, p2_sp_end=40.0,
                    p1_mp_end=20.0, p2_mp_end=20.0,
                )
                return State(), summary, meta

        valid = TupleProvider()
        accepted = MatrixAgent(mechanics=valid, solver_iterations=8).plan(State(), 1, config())
        self.assertTrue(accepted.used_matrix)
        self.assertEqual(144, valid.calls)

        invalid = TupleProvider(complete=False)
        rejected = MatrixAgent(mechanics=invalid, solver_iterations=8).plan(State(), 1, config())
        self.assertFalse(rejected.used_matrix)
        self.assertEqual(0, rejected.certificate.evaluated_cells)

    def test_malformed_completed_solver_result_never_overrides_safe_action(self):
        def bad_solver(_matrix, _limits):
            return SolverResult((), (), float("nan"), 0, 0, True, 0, 0)

        decision = MatrixAgent(mechanics=ExactProvider(), solver=bad_solver).plan(State(), 1, config())
        self.assertFalse(decision.used_matrix)
        self.assertFalse(decision.certificate.solver_complete)
        self.assertEqual("solver-invalid:row-strategy-invalid", decision.reason)

    def test_solver_cannot_report_a_value_inconsistent_with_its_strategies(self):
        uniform = tuple(1.0 / 12 for _ in range(12))

        def lying_solver(_matrix, _limits):
            return SolverResult(uniform, uniform, 999.0, 1, 0, True, 0, 0)

        decision = MatrixAgent(mechanics=ExactProvider(), solver=lying_solver).plan(State(), 1, config())
        self.assertFalse(decision.used_matrix)
        self.assertEqual("solver-invalid:value-inconsistent", decision.reason)

    def test_root_width_is_always_the_required_twelve(self):
        provider = ExactProvider()
        decision = MatrixAgent(root_width=5, mechanics=provider, solver_iterations=4).plan(State(), 1, config())
        self.assertTrue(decision.used_matrix)
        self.assertEqual(12, decision.certificate.root_width)
        self.assertEqual(144, len(provider.calls))

    def test_core_positional_config_is_normalized_by_shorthand_before_exact_rollout(self):
        cfg = config()
        entries = list(cfg["unitInformation"])
        cfg["unitInformation"] = [entries[2], entries[0], entries[1], *entries[3:]]

        class CoreProvider:
            __name__ = "core.game"

        normalized = _MechanicsCaller(CoreProvider()).coerce_config(cfg)
        self.assertEqual(["FF", "EF", "DF", "PI", "EI", "SI"],
                         [entry["shorthand"] for entry in normalized["unitInformation"][:6]])
        self.assertEqual("legacy", normalized["resources"]["economyRestoreRule"])
        self.assertNotIn("economyRestoreRule", cfg["resources"])

    def test_explicit_economy_provenance_is_never_overridden(self):
        class CoreProvider:
            __name__ = "core.game"

        cfg = config()
        cfg["_source"] = "replay-derived-newer-engine"
        normalized = _MechanicsCaller(CoreProvider()).coerce_config(cfg)
        self.assertIs(normalized, cfg)
        self.assertNotIn("economyRestoreRule", normalized)

    def test_zero_sum_solver_rejects_bad_matrix_and_is_deterministic(self):
        bad = solve_root_matrix(((1.0, float("nan")),))
        self.assertFalse(bad.complete)
        first = solve_root_matrix(((1.0, -1.0), (-1.0, 1.0)), {"iterations": 128})
        second = solve_root_matrix(((1.0, -1.0), (-1.0, 1.0)), {"iterations": 128})
        self.assertTrue(first.complete)
        self.assertEqual(first, second)
        self.assertAlmostEqual(1.0, sum(first.row_strategy))
        self.assertAlmostEqual(1.0, sum(first.column_strategy))


if __name__ == "__main__":
    unittest.main()
