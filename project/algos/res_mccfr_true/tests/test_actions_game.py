from __future__ import annotations

from dataclasses import dataclass, field

import pytest

from algos.res_cfr.core.candidates.mechanics import actor_xy
from algos.res_cfr.core.candidates.model import FullAction, MobileOp, StationaryOp
from algos.res_cfr.core.game import HistoryEvent, PlayerState, PublicState, StructureState, rotate_public_state
from algos.res_cfr.core.game.model import FullAction as MechanicsFullAction
from algos.res_cfr.runtime.live_adapter import replay_full_action
from algos.res_mccfr_true.actions import (
    AbstractionSpec,
    ActionChoice,
    ActionSupport,
    CompleteActionGenerator,
)
from algos.res_mccfr_true.game import (
    RestrictedPublicGame,
    candidate_action_to_mechanics,
    leaf_utility,
)


def _hold(actions):
    return next(choice for choice in actions if choice.action.is_hold)


def _pure_build(actions):
    return next(
        choice for choice in actions
        if choice.action.stationary
        and not choice.action.mobile
        and all(operation.kind == "build" for operation in choice.action.stationary)
    )


def _pure_mobile(actions):
    return min(
        (choice for choice in actions if choice.action.mobile and not choice.action.stationary),
        key=lambda choice: sum(operation.count for operation in choice.action.mobile),
    )


def _history_payload(transition):
    return transition.metadata["observation"]["public_history_tail"]["payload"]


def test_parameterized_support_covers_every_reachable_family(public_state, special_config):
    support = CompleteActionGenerator(AbstractionSpec(max_actions=12)).generate(
        public_state, 1, special_config,
    )
    assert support.complete, support.diagnostics
    assert len(support.actions) == 12
    assert {
        "bank", "build", "repair", "upgrade",
        "mobile_pi", "mobile_ei", "mobile_si", "mobile_mixed", "combined",
    }.issubset(support.family_names())
    mobile_types = {operation.unit for choice in support.actions for operation in choice.action.mobile}
    assert {3, 4, 5}.issubset(mobile_types)
    assert any("build:prefix:1" in token for choice in support.actions for token in choice.tokens)
    assert any("build:prefix:2" in token for choice in support.actions for token in choice.tokens)
    assert any(
        "upgrade" in choice.families
        and any(operation.kind == "upgrade" for operation in choice.action.stationary)
        for choice in support.actions
    )
    assert all(
        any(operation.kind == "upgrade" for operation in choice.action.stationary)
        for choice in support.actions if "upgrade" in choice.families
    )


def test_coverage_cap_forces_exact_hold_and_safe_no_mobile_reserve(public_state, special_config):
    support = CompleteActionGenerator(AbstractionSpec(max_actions=12)).generate(
        public_state, 1, special_config,
    )
    assert support.complete
    holds = [choice for choice in support.actions if choice.action.is_hold]
    safe = [
        choice for choice in support.actions
        if '{"m":"none","s":"reserve:safe"}' in choice.tokens
    ]
    assert len(holds) == 1
    assert len(safe) == 1
    assert safe[0].action.stationary and not safe[0].action.mobile
    assert all(operation.kind == "build" for operation in safe[0].action.stationary)


def test_safe_reserve_advances_to_unoccupied_cells_on_h3_child(public_state, special_config):
    generator = CompleteActionGenerator(AbstractionSpec(max_actions=12))
    game = RestrictedPublicGame(public_state, special_config, generator=generator)
    root = game.begin()
    first = next(
        choice for choice in game.actions(root, 1)
        if '{"m":"none","s":"reserve:safe"}' in choice.tokens
    )
    transition = game.step_joint(root, first, _hold(game.actions(root, 2)))
    assert transition.complete
    second = next(
        choice for choice in game.actions(transition.next_node, 1)
        if '{"m":"none","s":"reserve:safe"}' in choice.tokens
    )
    child_actions = game.actions(transition.next_node, 1)
    assert set((operation.x, operation.y) for operation in first.action.stationary).isdisjoint(
        (operation.x, operation.y) for operation in second.action.stationary
    )
    for family, kind in (("upgrade", "upgrade"), ("remove", "remove")):
        credited = [choice for choice in child_actions if family in choice.families]
        assert credited
        assert all(
            any(operation.kind == kind for operation in choice.action.stationary)
            for choice in credited
        )


def test_cap_uses_exact_hold_when_no_reserve_build_is_affordable(special_config):
    state = PublicState(
        turn=8,
        p1=PlayerState(30, 0, 20),
        p2=PlayerState(30, 0, 20),
        structures=(),
        next_uid=1,
        identity_complete=True,
    )
    support = CompleteActionGenerator(AbstractionSpec(max_actions=12)).generate(
        state, 1, special_config,
    )
    assert support.complete, support.diagnostics
    assert len([choice for choice in support.actions if choice.action.is_hold]) == 1
    assert not any(choice.action.stationary for choice in support.actions)
    assert {"mobile_pi", "mobile_ei", "mobile_si"}.issubset(support.family_names())


def test_low_sp_root_remains_a_complete_real_h3_after_restore(special_config):
    state = PublicState(
        turn=8,
        p1=PlayerState(30, 0, 0),
        p2=PlayerState(30, 0, 0),
        structures=(),
        next_uid=1,
        identity_complete=True,
    )
    generator = CompleteActionGenerator(AbstractionSpec(max_actions=12))
    game = RestrictedPublicGame(state, special_config, generator=generator, horizon=3)
    node = game.begin()
    assert tuple(game.actions(node, 1))[0].action.is_hold
    for depth in (1, 2, 3):
        transition = game.step_joint(
            node,
            _hold(game.actions(node, 1)),
            _hold(game.actions(node, 2)),
        )
        assert transition.complete
        if depth < 3:
            node = transition.next_node
            assert _hold(game.actions(node, 1)).action.is_hold
            if depth == 1:
                assert any(choice.action.stationary for choice in game.actions(node, 1))
        else:
            assert transition.is_terminal


def test_coverage_cap_fails_instead_of_dropping_reachable_families(public_state, special_config):
    support = CompleteActionGenerator(AbstractionSpec(max_actions=3)).generate(
        public_state, 1, special_config,
    )
    assert not support.complete
    assert support.actions == ()
    assert any("cannot retain" in diagnostic for diagnostic in support.diagnostics)


def test_legal_mobile_allocations_survive_a_statically_sealed_target_edge(special_config):
    top_edge = [(y - 14, y) for y in range(14, 28)] + [(41 - y, y) for y in range(14, 28)]
    structures = tuple(StructureState(
        creation_id=str(index), player=2, unit_type=0, xy=xy, hp=40,
        engine_uid=index, paid_sp=1,
    ) for index, xy in enumerate(top_edge, 1))
    state = PublicState(
        turn=20,
        p1=PlayerState(30, 20, 24),
        p2=PlayerState(30, 12, 8),
        structures=structures,
        next_uid=len(structures) + 1,
        identity_complete=True,
    )
    support = CompleteActionGenerator(AbstractionSpec(max_actions=12)).generate(state, 1, special_config)
    assert support.complete
    assert {"mobile_pi", "mobile_ei", "mobile_si", "mobile_mixed"}.issubset(support.family_names())
    assert {3, 4, 5}.issubset({operation.unit for choice in support.actions for operation in choice.action.mobile})


def test_action_generation_is_actor_symmetric(public_state, special_config):
    generator = CompleteActionGenerator(AbstractionSpec(max_actions=None, include_cross_product=False))
    rotated = rotate_public_state(public_state)
    p1 = generator.generate(public_state, 1, special_config)
    p2 = generator.generate(rotated, 2, special_config)
    assert p1.complete and p2.complete
    assert {choice.action.canonical_bytes(1) for choice in p1.actions} == {
        choice.action.canonical_bytes(2) for choice in p2.actions
    }


class TinyGenerator:
    def __init__(self):
        self.spec = AbstractionSpec(max_actions=None, include_cross_product=False)

    def generate(self, state, player, cfg, *, deadline=None):
        del state, cfg, deadline
        x, y = actor_xy(13, 9, player, 28)
        raw = (
            (FullAction(label="hold"), ("hold",), ("bank", "mobile_none")),
            (FullAction((StationaryOp("build", 2, x, y),), label="build"),
             ("build-one",), ("build", "mobile_none")),
        )
        choices = tuple(ActionChoice(action, player, tokens, families) for action, tokens, families in raw)
        return ActionSupport(choices, player, True, self.spec.digest())


@dataclass
class FakeSummary:
    turn: int

    def as_dict(self):
        return {"frames": 1, "p1_breaches": self.turn % 2, "p2_breaches": 0}


@dataclass
class FakeResolved:
    next_state: PublicState | None
    complete: bool = True
    action_phase_complete: bool = True
    terminal_utility_p1: float | None = None
    terminal_reason: str | None = None
    backend: str = "fake-exact"
    summary: FakeSummary | None = None
    diagnostics: dict = field(default_factory=lambda: {"accepted": [], "rejected": []})


def _exact_diagnostics(action1, action2):
    accepted = []
    for player, action in ((1, action1), (2, action2)):
        for order, operation in enumerate(action.ordered_stationary()):
            entry = {
                "player": player,
                "stream": "stationary",
                "order": order,
                "kind": operation.kind,
                "xy": list(operation.xy),
            }
            if operation.kind == "build":
                entry["type"] = operation.unit_type
            accepted.append(entry)
    for player, action in ((1, action1), (2, action2)):
        for order, operation in enumerate(action.ordered_mobile()):
            accepted.append({
                "player": player,
                "stream": "mobile",
                "order": order,
                "type": operation.unit_type,
                "xy": list(operation.xy),
                "requested": operation.count,
                "count": operation.count,
            })
    return {"accepted": accepted, "rejected": []}


def fake_resolver(state, action1, action2, cfg, *, max_frames):
    del cfg, max_frames
    diagnostics = _exact_diagnostics(action1, action2)
    event = HistoryEvent(
        turn=state.turn,
        kind="joint_action_resolved",
        payload={
            "summary": {"p1_breaches": state.turn % 2, "p2_breaches": 0},
            "accepted": diagnostics["accepted"],
        },
    )
    next_state = PublicState(
        turn=state.turn + 1,
        p1=PlayerState(state.p1.hp, state.p1.sp + 5, state.p1.mp + 1),
        p2=PlayerState(state.p2.hp, state.p2.sp + 5, state.p2.mp + 1),
        structures=state.structures,
        history=state.history + (event,),
        history_limit=12,
        next_uid=state.next_uid,
        identity_complete=state.identity_complete,
    )
    return FakeResolved(next_state, summary=FakeSummary(state.turn), diagnostics=diagnostics)


def test_h3_is_three_public_transitions_not_a_matrix(public_state, special_config):
    game = RestrictedPublicGame(
        public_state, special_config, generator=TinyGenerator(), horizon=3, resolver=fake_resolver,
    )
    node = game.begin()
    visited = []
    for expected_depth in (1, 2, 3):
        action1, action2 = game.actions(node, 1)[0], game.actions(node, 2)[0]
        transition = game.step_joint(node, action1, action2)
        visited.append(transition.metadata["depth"])
        if expected_depth < 3:
            assert transition.next_node is not None and transition.utility is None
            node = transition.next_node
        else:
            assert transition.is_terminal and transition.next_node is None
    assert visited == [1, 2, 3]
    assert game.transitions_by_depth == {0: 1, 1: 1, 2: 1}
    assert len(game.observations) == 3
    assert game.observations[-1]["resources"]["p1"] == [30.0, 55.0, 19.0]
    assert game.observations[-1]["public_history_tail"]["kind"] == "joint_action_resolved"


def test_h3_hold_path_uses_validated_mechanics_and_between_turn_restore(public_state, special_config):
    game = RestrictedPublicGame(
        public_state, special_config, generator=TinyGenerator(), horizon=3,
    )
    node = game.begin()
    for depth in (1, 2, 3):
        transition = game.step_joint(node, game.actions(node, 1)[0], game.actions(node, 2)[0])
        assert transition.complete
        assert transition.metadata["backend"] in {"rust-installed", "rust-bundled", "python"}
        if depth < 3:
            node = transition.next_node
            child = game.node(node).state
            assert child.turn == public_state.turn + depth
            assert len(child.history) == depth
            assert child.p1.sp == child.p2.sp == public_state.p1.sp + 5 * depth
        else:
            assert transition.utility == pytest.approx(0.0)


def test_generated_build_changes_state_sp_and_accepted_stream(public_state, special_config):
    generator = CompleteActionGenerator(AbstractionSpec(max_actions=None, include_cross_product=False))
    game = RestrictedPublicGame(public_state, special_config, generator=generator)
    root = game.begin()
    hold = game.step_joint(root, _hold(game.actions(root, 1)), _hold(game.actions(root, 2)))
    build = game.step_joint(root, _pure_build(game.actions(root, 1)), _hold(game.actions(root, 2)))

    assert hold.complete and build.complete
    hold_state = game.node(hold.next_node).state
    build_state = game.node(build.next_node).state
    assert build_state.p1.sp < hold_state.p1.sp
    assert len(build_state.structures) > len(hold_state.structures)
    assert _history_payload(hold)["accepted"] == []
    accepted = _history_payload(build)["accepted"]
    assert accepted and accepted[0]["stream"] == "stationary"
    assert accepted[0]["kind"] == "build" and accepted[0]["player"] == 1


def test_generated_mobile_spends_mp_and_changes_action_summary(public_state, special_config):
    generator = CompleteActionGenerator(AbstractionSpec(max_actions=None, include_cross_product=False))
    game = RestrictedPublicGame(public_state, special_config, generator=generator)
    root = game.begin()
    p2_hold = _hold(game.actions(root, 2))
    hold = game.step_joint(root, _hold(game.actions(root, 1)), p2_hold)
    mobile = game.step_joint(root, _pure_mobile(game.actions(root, 1)), p2_hold)

    assert hold.complete and mobile.complete
    assert game.node(mobile.next_node).state.p1.mp < game.node(hold.next_node).state.p1.mp
    assert mobile.metadata["observation"]["action_phase"] != hold.metadata["observation"]["action_phase"]
    accepted = _history_payload(mobile)["accepted"]
    assert accepted and all(item["stream"] == "mobile" for item in accepted)
    assert sum(item["count"] for item in accepted) > 0


def test_resolver_acceptance_exactly_matches_both_complete_action_streams(public_state, special_config):
    generator = CompleteActionGenerator(AbstractionSpec(max_actions=12))
    game = RestrictedPublicGame(public_state, special_config, generator=generator)
    root = game.begin()
    p1 = next(choice for choice in game.actions(root, 1) if choice.action.stationary and choice.action.mobile)
    p2 = next(choice for choice in game.actions(root, 2) if choice.action.stationary and choice.action.mobile)
    transition = game.step_joint(root, p1, p2)
    assert transition.complete

    expected = _exact_diagnostics(
        candidate_action_to_mechanics(p1.action),
        candidate_action_to_mechanics(p2.action),
    )["accepted"]
    actual = _history_payload(transition)["accepted"]
    assert len(actual) == len(expected)
    for observed, wanted in zip(actual, expected):
        for field_name in ("player", "stream", "order", "xy"):
            assert observed[field_name] == wanted[field_name]
        if wanted["stream"] == "stationary":
            assert observed["kind"] == wanted["kind"]
            assert observed.get("type") == wanted.get("type")
            assert "count" not in observed
        else:
            assert observed["type"] == wanted["type"]
            assert observed["requested"] == wanted["requested"]
            assert observed["count"] == wanted["count"]


def test_terminal_and_partial_resolver_operations_are_validated(public_state, special_config):
    generator = CompleteActionGenerator(AbstractionSpec(max_actions=None, include_cross_product=False))

    def exact_terminal(state, action1, action2, cfg, *, max_frames):
        del state, cfg, max_frames
        return FakeResolved(
            None,
            terminal_utility_p1=0.25,
            summary=FakeSummary(public_state.turn),
            diagnostics=_exact_diagnostics(action1, action2),
        )

    exact_game = RestrictedPublicGame(public_state, special_config, generator=generator, resolver=exact_terminal)
    root = exact_game.begin()
    exact = exact_game.step_joint(
        root,
        _pure_mobile(exact_game.actions(root, 1)),
        _hold(exact_game.actions(root, 2)),
    )
    assert exact.complete and exact.is_terminal and exact.utility == 0.25

    def partial_terminal(state, action1, action2, cfg, *, max_frames):
        del state, cfg, max_frames
        diagnostics = _exact_diagnostics(action1, action2)
        mobile = next(item for item in diagnostics["accepted"] if item["stream"] == "mobile")
        mobile["count"] -= 1
        diagnostics["rejected"].append({
            "player": mobile["player"],
            "stream": "mobile",
            "order": mobile["order"],
            "reason": "partially_unaffordable",
        })
        return FakeResolved(
            None,
            terminal_utility_p1=0.25,
            summary=FakeSummary(public_state.turn),
            diagnostics=diagnostics,
        )

    partial_game = RestrictedPublicGame(public_state, special_config, generator=generator, resolver=partial_terminal)
    root = partial_game.begin()
    partial = partial_game.step_joint(
        root,
        _pure_mobile(partial_game.actions(root, 1)),
        _hold(partial_game.actions(root, 2)),
    )
    assert not partial.complete
    assert partial.utility is None
    assert partial.metadata["reason"] == "resolver-operation-integrity:rejected-operations"


def test_distinct_action_hashes_produce_distinct_public_transitions(public_state, special_config):
    generator = CompleteActionGenerator(AbstractionSpec(max_actions=None, include_cross_product=False))
    game = RestrictedPublicGame(public_state, special_config, generator=generator)
    root = game.begin()
    p1_actions, p2_hold = game.actions(root, 1), _hold(game.actions(root, 2))
    selected = (_hold(p1_actions), _pure_build(p1_actions), _pure_mobile(p1_actions))
    transitions = tuple(game.step_joint(root, action, p2_hold) for action in selected)

    hashes = {_history_payload(transition)["p1_action_hash"] for transition in transitions}
    nodes = {transition.next_node for transition in transitions}
    assert len({action.action_id for action in selected}) == 3
    assert len(hashes) == 3
    assert len(nodes) == 3


def test_real_h3_branches_remain_action_dependent_through_depth(public_state, special_config):
    generator = CompleteActionGenerator(AbstractionSpec(max_actions=None, include_cross_product=False))
    game = RestrictedPublicGame(public_state, special_config, generator=generator, horizon=3)
    hold_node = active_node = game.begin()

    for depth in (1, 2, 3):
        hold_transition = game.step_joint(
            hold_node,
            _hold(game.actions(hold_node, 1)),
            _hold(game.actions(hold_node, 2)),
        )
        active_transition = game.step_joint(
            active_node,
            _pure_build(game.actions(active_node, 1)),
            _hold(game.actions(active_node, 2)),
        )
        assert hold_transition.complete and active_transition.complete
        assert _history_payload(hold_transition)["p1_action_hash"] != _history_payload(active_transition)["p1_action_hash"]
        assert hold_transition.metadata["observation"] != active_transition.metadata["observation"]
        if depth < 3:
            assert hold_transition.next_node != active_transition.next_node
            hold_node, active_node = hold_transition.next_node, active_transition.next_node
        else:
            assert hold_transition.is_terminal and active_transition.is_terminal


class _RecordingGameState:
    def __init__(self):
        self.commands = []

    def attempt_spawn(self, unit, location, count=1):
        self.commands.append(("spawn", unit, tuple(location), count))
        return count

    def attempt_upgrade(self, location):
        self.commands.append(("upgrade", tuple(location)))
        return 1

    def attempt_remove(self, location):
        self.commands.append(("remove", tuple(location)))
        return 1


def test_runtime_replay_is_semantically_equal_to_mechanics_conversion(special_config):
    candidate = FullAction(
        stationary=(
            StationaryOp("build", 2, 13, 9),
            StationaryOp("upgrade", 2, 3, 10),
            StationaryOp("remove", 0, 4, 10),
        ),
        mobile=(MobileOp(3, 13, 0, 2), MobileOp(5, 14, 0, 1)),
    )
    mechanics = candidate_action_to_mechanics(candidate)
    live = _RecordingGameState()
    replay_full_action(live, candidate, special_config)

    assert isinstance(mechanics, MechanicsFullAction)
    assert [operation.order for operation in mechanics.ordered_stationary()] == [0, 1, 2]
    assert [operation.order for operation in mechanics.ordered_mobile()] == [0, 1]
    assert [operation.unit_type for operation in mechanics.ordered_stationary()] == [2, None, None]

    shorthand = {index: unit["shorthand"] for index, unit in enumerate(special_config["unitInformation"])}
    mechanics_commands = []
    for operation in mechanics.ordered_stationary():
        if operation.kind == "build":
            mechanics_commands.append(("spawn", shorthand[operation.unit_type], operation.xy, 1))
        else:
            mechanics_commands.append((operation.kind, operation.xy))
    mechanics_commands.extend(
        ("spawn", shorthand[operation.unit_type], operation.xy, operation.count)
        for operation in mechanics.ordered_mobile()
    )
    assert live.commands == mechanics_commands


def test_candidate_action_conversion_fails_closed():
    with pytest.raises(TypeError):
        candidate_action_to_mechanics(object())
    with pytest.raises(ValueError, match="positive"):
        candidate_action_to_mechanics(FullAction(mobile=(MobileOp(3, 13, 0, 0),)))


def test_p2_infoset_never_contains_pending_hidden_p1_action(public_state, special_config):
    game = RestrictedPublicGame(
        public_state, special_config, generator=TinyGenerator(), horizon=3, resolver=fake_resolver,
    )
    rows = game.actions(game.begin(), 1)
    assert game.p2_infoset_key(game.begin(), rows[0]) == game.p2_infoset_key(game.begin(), rows[1])


def test_leaf_value_is_finite_and_antisymmetric(public_state, special_config):
    asymmetric = PublicState(
        turn=public_state.turn,
        p1=PlayerState(25, 11, 17),
        p2=PlayerState(18, 7, 4),
        structures=(),
        next_uid=1,
        identity_complete=True,
    )
    value = leaf_utility(asymmetric, special_config)
    opposite = leaf_utility(rotate_public_state(asymmetric), special_config)
    assert value == pytest.approx(-opposite, abs=1.0e-14)
    assert -1.0 < value < 1.0
