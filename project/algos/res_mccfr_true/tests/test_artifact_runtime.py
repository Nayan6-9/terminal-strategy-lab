from __future__ import annotations

from types import SimpleNamespace

import pytest

from algos.res_cfr.core.game import HistoryEvent, PlayerState, PublicState
from algos.res_mccfr_true.actions import AbstractionSpec, CompleteActionGenerator
from algos.res_mccfr_true.artifact import (
    AveragePolicyArtifact,
    PolicyAction,
    PolicyEntry,
    public_features,
    state_hash,
)
from algos.res_mccfr_true.runtime import AveragePolicyRuntime
from algos.res_mccfr_true.types import InfoSetKey
from algos.res_mccfr_true.util import config_fingerprint
from tools.res_mccfr_true.merge_artifacts import main as merge_artifacts
from tools.res_mccfr_true import offline_solve


def _fixture(public_state, special_config):
    spec = AbstractionSpec(max_actions=12)
    generator = CompleteActionGenerator(spec)
    choices = generator.generate(public_state, 1, special_config).actions
    selected = choices[:2]
    entry = PolicyEntry(
        state_hash=state_hash(public_state),
        player=1,
        features=public_features(public_state, 1),
        actions=(
            PolicyAction(selected[0].token, selected[0].action_id.hex(), 0.4),
            PolicyAction(selected[1].token, selected[1].action_id.hex(), 0.6),
        ),
        average_weight=37.5,
        average_visits=100,
        source="unit-test",
    )
    artifact = AveragePolicyArtifact(
        config_hash=config_fingerprint(special_config),
        abstraction_hash=spec.digest(),
        horizon=3,
        entries=[entry],
        metadata={"abstraction_spec": dict(spec.canonical_dict())},
    )
    return generator, artifact, selected


def test_runtime_deployment_is_seeded_and_deterministic(public_state, special_config):
    generator, artifact, selected = _fixture(public_state, special_config)
    runtime = AveragePolicyRuntime(artifact, generator=generator)
    first = runtime.plan(public_state, special_config, seed=99)
    second = runtime.plan(public_state, special_config, seed=99)
    assert first.used_average_policy and first.exact_state
    assert first.action == second.action
    assert first.probabilities == second.probabilities
    assert first.action in {choice.action for choice in selected}
    assert sum(probability for _, probability in first.probabilities) == 1.0


def test_runtime_fails_closed_on_identity_deadline_and_config(public_state, special_config):
    generator, artifact, _ = _fixture(public_state, special_config)
    runtime = AveragePolicyRuntime(artifact, generator=generator)
    incomplete_identity = PublicState(
        turn=public_state.turn,
        p1=public_state.p1,
        p2=public_state.p2,
        structures=(),
        next_uid=1,
        identity_complete=False,
    )
    identity = runtime.plan(incomplete_identity, special_config)
    deadline = runtime.plan(public_state, special_config, deadline=lambda: True)
    bad_config = dict(special_config)
    bad_config["resources"] = {**special_config["resources"], "startingHP": 31}
    mismatch = runtime.plan(public_state, bad_config)
    assert identity.reason == "identity-unavailable" and identity.action.is_hold
    assert deadline.reason == "deadline-before-lookup" and deadline.action.is_hold
    assert mismatch.reason.startswith("artifact-mismatch") and mismatch.action.is_hold


def test_compact_artifact_round_trip_and_bounded_nearest_lookup(tmp_path, public_state, special_config):
    generator, artifact, _ = _fixture(public_state, special_config)
    path = tmp_path / "policy.json"
    artifact.save(path)
    loaded = AveragePolicyArtifact.load(path)
    loaded.validate_runtime(special_config, generator)
    exact = loaded.lookup(public_state, 1)
    assert exact is not None and exact.exact and exact.distance == 0.0

    nearby = PublicState(
        turn=public_state.turn + 1,
        p1=PlayerState(30, 39, 17),
        p2=PlayerState(30, 40, 16),
        structures=(),
        next_uid=1,
        identity_complete=True,
    )
    nearest = loaded.lookup(nearby, 1, max_distance=10.0)
    assert nearest is not None and not nearest.exact and nearest.distance > 0.0
    assert loaded.lookup(nearby, 1, max_distance=0.0) is None
    assert loaded.entries[0].average_weight == 37.5
    assert loaded.entries[0].average_visits == 100


def test_runtime_rejects_nearest_promotion_even_when_caller_requests_it(public_state, special_config):
    generator, artifact, _ = _fixture(public_state, special_config)
    nearby = PublicState(
        turn=public_state.turn,
        p1=public_state.p1,
        p2=public_state.p2,
        structures=(),
        history=(HistoryEvent(
            turn=public_state.turn - 1,
            kind="live-only-diagnostic",
            payload={"creation_id_note": "unreconciled"},
        ),),
        next_uid=1,
        identity_complete=True,
    )
    nearest = artifact.lookup(nearby, 1, max_distance=0.0)
    assert nearest is not None and not nearest.exact and nearest.distance == 0.0
    runtime = AveragePolicyRuntime(artifact, generator=generator, max_lookup_distance=10.0)
    decision = runtime.plan(nearby, special_config, seed=9)
    support = generator.generate(nearby, 1, special_config)
    safe = next(
        choice.action for choice in support.actions
        if '{"m":"none","s":"reserve:safe"}' in choice.tokens
    )

    assert not decision.used_average_policy
    assert decision.reason == "policy-state-miss"
    assert not decision.exact_state and decision.lookup_distance is None
    assert decision.action == safe
    assert decision.action.stationary and not decision.action.mobile


class _OneNodeGame:
    def __init__(self, state, key, choices):
        self._nodes = {"root": SimpleNamespace(node_id="root", state=state)}
        self.key = key
        self.choices = choices

    def infoset_key(self, node_id, player):
        assert node_id == "root" and player == self.key.player
        return self.key

    def actions(self, node_id, player):
        assert node_id == "root" and player == self.key.player
        return self.choices


def test_artifact_skips_zero_accumulation_and_carries_infoset_weight(public_state, special_config):
    spec = AbstractionSpec(max_actions=12)
    generator = CompleteActionGenerator(spec)
    choices = generator.generate(public_state, 1, special_config).actions[:2]
    key = InfoSetKey(b"p" * 32, 1, b"s" * 32)
    game = _OneNodeGame(public_state, key, choices)
    artifact = AveragePolicyArtifact(
        config_hash=config_fingerprint(special_config),
        abstraction_hash=spec.digest(),
    )
    policy = {key: {choices[0].action_id: 0.5, choices[1].action_id: 0.5}}
    zero = SimpleNamespace(
        complete=True,
        average_strategy=policy,
        average_weights={key: 0.0},
        average_visits={key: 0},
        iterations=999,
    )
    assert artifact.add_game_result(game, zero) == 0
    assert artifact.entries == []

    accumulated = SimpleNamespace(
        complete=True,
        average_strategy=policy,
        average_weights={key: 2.5},
        average_visits={key: 4},
        iterations=999,
    )
    assert artifact.add_game_result(game, accumulated, source="positive") == 1
    assert artifact.entries[0].average_weight == 2.5
    assert artifact.entries[0].average_visits == 4


def test_policy_merge_weights_by_infoset_accumulation_not_global_iterations(public_state, special_config):
    spec = AbstractionSpec(max_actions=12)
    choices = CompleteActionGenerator(spec).generate(public_state, 1, special_config).actions[:2]
    artifact = AveragePolicyArtifact(
        config_hash=config_fingerprint(special_config),
        abstraction_hash=spec.digest(),
    )
    common = {
        "state_hash": state_hash(public_state),
        "player": 1,
        "features": public_features(public_state, 1),
    }
    artifact.add_entry(PolicyEntry(
        **common,
        actions=(PolicyAction(choices[0].token, choices[0].action_id.hex(), 1.0),),
        average_weight=1.0,
        average_visits=2,
        source="small",
    ))
    artifact.add_entry(PolicyEntry(
        **common,
        actions=(PolicyAction(choices[1].token, choices[1].action_id.hex(), 1.0),),
        average_weight=3.0,
        average_visits=7,
        source="large",
    ))

    merged = artifact.entries[0]
    probabilities = {action.action_id: action.probability for action in merged.actions}
    assert probabilities[choices[0].action_id.hex()] == 0.25
    assert probabilities[choices[1].action_id.hex()] == 0.75
    assert merged.average_weight == 4.0
    assert merged.average_visits == 9


def test_merge_preserves_cap_spec_and_loads_with_matching_runtime(tmp_path, public_state, special_config):
    generator, artifact, _ = _fixture(public_state, special_config)
    first = tmp_path / "first.json"
    second = tmp_path / "second.json"
    output = tmp_path / "merged.json"
    artifact.save(first)
    AveragePolicyArtifact.from_dict(artifact.as_dict()).save(second)

    assert merge_artifacts([
        "--input", str(second), str(first), "--output", str(output),
    ]) == 0
    merged = AveragePolicyArtifact.load(output)
    assert AbstractionSpec.from_dict(merged.metadata["abstraction_spec"]).canonical_dict() == generator.spec.canonical_dict()
    merged.validate_runtime(special_config, generator)
    runtime = AveragePolicyRuntime.from_path(output)
    decision = runtime.plan(public_state, special_config, seed=23)
    assert decision.used_average_policy and decision.exact_state


def test_merge_rejects_mismatched_top_level_abstraction_spec(tmp_path, public_state, special_config):
    _, artifact, _ = _fixture(public_state, special_config)
    first = tmp_path / "first.json"
    mismatched = tmp_path / "mismatched.json"
    output = tmp_path / "merged.json"
    artifact.save(first)
    bad = AveragePolicyArtifact.from_dict(artifact.as_dict())
    bad.metadata["abstraction_spec"] = {
        **bad.metadata["abstraction_spec"],
        "max_actions": 11,
    }
    bad.save(mismatched)

    with pytest.raises(SystemExit, match="metadata.abstraction_spec"):
        merge_artifacts([
            "--input", str(first), str(mismatched), "--output", str(output),
        ])
    assert not output.exists()


def test_offline_solve_passes_one_deadline_to_game_and_solver(
    monkeypatch, tmp_path, public_state, special_config,
):
    corpus = SimpleNamespace(
        path=tmp_path / "input.replay",
        config=special_config,
        states={public_state.turn: public_state},
        loss_player=2,
    )
    monkeypatch.setattr(offline_solve, "load_replay", lambda _path: corpus)
    monkeypatch.setattr(
        offline_solve,
        "selected_turns",
        lambda _corpus, _mode, _turns: (public_state.turn,),
    )
    real_game = offline_solve.RestrictedPublicGame
    game_deadlines = []

    class RecordingGame(real_game):
        def __init__(self, *args, **kwargs):
            game_deadlines.append(kwargs.get("deadline"))
            super().__init__(*args, **kwargs)

    solver_deadlines = []

    class NoWorkSolver:
        def __init__(self, game, *, limits):
            solver_deadlines.append(limits.deadline)
            assert game.deadline == limits.deadline

        def run(self, iterations):
            return SimpleNamespace(
                complete=True,
                termination="completed",
                average_strategy={},
                average_weights={},
                average_visits={},
                iterations=iterations,
                simulator_calls=0,
            )

    monkeypatch.setattr(offline_solve, "RestrictedPublicGame", RecordingGame)
    monkeypatch.setattr(offline_solve, "ExternalSamplingMCCFR", NoWorkSolver)
    output = tmp_path / "policy.json"
    assert offline_solve.main([
        "--replay", str(corpus.path),
        "--output", str(output),
        "--iterations", "1",
        "--deadline-seconds", "5",
    ]) == 0
    assert game_deadlines[0] is None  # coverage preview
    assert game_deadlines[1] is not None
    assert solver_deadlines == [game_deadlines[1]]
    assert output.exists()
