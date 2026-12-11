"""Focused mechanics contract tests kept with the owned core implementation."""
from __future__ import annotations

import copy
import glob
import json
from pathlib import Path
import random
import sys
import unittest


ROOT = Path(__file__).resolve().parents[5]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from algos.hybrid_clean.core.game import (  # noqa: E402
    ArenaEdge,
    ArenaNode,
    ExplicitLexicographicTiebreakPolicy,
    FullAction,
    HistoryEvent,
    MobileDeploy,
    NodeArena,
    NoGuessTerminalPolicy,
    PlayerState,
    PublicState,
    ReplayJointMetadata,
    StationaryOp,
    StructureState,
    action_from_record,
    action_hash,
    canonical_action,
    canonical_public_state,
    canonical_state,
    config_adapter,
    information_set_key,
    joint_actions_from_replay_frame,
    public_state_from_live,
    public_state_from_record,
    public_state_from_replay_frame,
    public_state_from_sim,
    resolve_joint,
    resolve_replay_joint,
    rotate_action,
    rotate_public_state,
)
from algos.hybrid_clean.core.game.policy import JavaEngineTimingTiebreakPolicy  # noqa: E402


def special_config() -> dict:
    return json.loads((ROOT / "configs" / "special.json").read_text(encoding="utf-8"))


class MechanicsContractTests(unittest.TestCase):
    def test_pure_canonical_bytes_and_actor_rotation(self) -> None:
        state = PublicState(
            turn=8,
            p1=PlayerState(28, 8, 7), p2=PlayerState(25, 9, 3),
            structures=(
                StructureState("10", 1, 2, (13, 12), 70, age=2, engine_uid=10),
                StructureState("11", 2, 0, (14, 14), 40, age=4, engine_uid=11),
            ),
            history=(
                HistoryEvent(7, "public", 1, {"xy": [13, 12], "player": 1}),
                HistoryEvent(7, "joint_action_resolved", payload={
                    "p1_action_hash": "p1", "p2_action_hash": "p2",
                    "summary": {"p1_hp_end": 28, "p2_hp_end": 25, "frames": 3},
                    "accepted": [{"player": 1, "stream": "stationary", "order": 0,
                                  "xy": [13, 12], "uid": 10}],
                }),
            ),
        )
        action = FullAction(
            stationary=(StationaryOp("build", (12, 12), 0),),
            mobile=(MobileDeploy(3, (13, 0), 2),),
        )
        rotated_state = rotate_public_state(state)
        rotated_action = rotate_action(action)
        self.assertEqual(canonical_state(state, 1).canonical_bytes(), canonical_state(rotated_state, 2).canonical_bytes())
        self.assertEqual(canonical_action(action, 1), canonical_action(rotated_action, 2))
        self.assertEqual(action_hash(action, 1), action.stable_hash(1))
        # Repeated serialization has no hidden process/hash-randomness input.
        self.assertEqual(canonical_action(action, 1), canonical_action(action, 1))
        # The versioned wires are a lossless public boundary; action ``order``
        # is represented by stream order rather than hidden metadata.
        recovered_state = public_state_from_record(json.loads(canonical_public_state(state)), cfg=special_config())
        self.assertEqual(canonical_public_state(recovered_state), canonical_public_state(state))
        recovered_action = action_from_record(json.loads(canonical_action(rotated_action, 2)), actor=2)
        self.assertEqual(canonical_action(recovered_action, 2), canonical_action(rotated_action, 2))

    def test_hidden_action_independence_and_immutable_arena(self) -> None:
        cfg = special_config()
        state = PublicState(0, PlayerState(30, 40, 5), PlayerState(30, 40, 5))
        p2 = FullAction(mobile=(MobileDeploy(5, (14, 27), 2),))
        p2_key_before = information_set_key(state, 2)
        p2_action_before = canonical_action(p2, 2)
        # Varying the still-hidden P1 action cannot mutate P2's observation or
        # its complete action representation.
        t_hold = resolve_joint(state, FullAction.hold(), p2, cfg)
        t_build = resolve_joint(state, FullAction((StationaryOp("build", (13, 13), 2),), ()), p2, cfg)
        self.assertEqual(p2_key_before, information_set_key(state, 2))
        self.assertEqual(p2_action_before, canonical_action(p2, 2))
        self.assertNotEqual(t_hold.p1_action_hash, t_build.p1_action_hash)
        self.assertEqual(state.structures, ())

        arena = NodeArena()
        arena1, root = arena.with_begin(state)
        self.assertEqual(arena.nodes, ())
        arena2, transition = arena1.step_joint(root, FullAction.hold(), FullAction.hold(), cfg)
        self.assertEqual(len(arena1.nodes), 1)
        self.assertGreaterEqual(len(arena2.nodes), 1)
        self.assertTrue(transition.complete)

    def test_replay_uid_metadata_is_explicit_not_action_state(self) -> None:
        cfg = special_config()
        state = PublicState(0, PlayerState(30, 40, 5), PlayerState(30, 40, 5))
        action = FullAction((StationaryOp("build", (13, 13), 0),), ())
        action_bytes = canonical_action(action, 1)
        ordinary = resolve_joint(state, action, FullAction.hold(), cfg)
        replay = resolve_replay_joint(
            state, action, FullAction.hold(), cfg,
            ReplayJointMetadata(p1_stationary_uids=(73,)),
        )
        assert ordinary.next_state is not None and replay.next_state is not None
        # Server-assigned replay ids can reproduce a trace, but cannot enter
        # a player's canonical command/hash or contaminate ordinary search.
        self.assertEqual(canonical_action(action, 1), action_bytes)
        self.assertEqual(ordinary.p1_action_hash, replay.p1_action_hash)
        self.assertEqual(ordinary.next_state.structures[0].engine_uid, 1)
        self.assertEqual(replay.next_state.structures[0].engine_uid, 73)

    def test_replay_remove_event_preserves_same_cell_command_order(self) -> None:
        empty_units = [[], [], [], [], [], [], [], []]
        deploy = {"p1Units": copy.deepcopy(empty_units), "p2Units": copy.deepcopy(empty_units)}
        action_frame = {
            "events": {"spawn": [
                [[13, 13], 0, "31", 1],
                [[13, 13], 6, "31", 1],  # RM event, not a new engine unit
                [[14, 14], 7, "32", 2],
            ]},
            "p1Units": copy.deepcopy(empty_units),
            "p2Units": copy.deepcopy(empty_units),
        }
        action_frame["p1Units"][6] = [[13, 13, 1, "31"]]
        p1, p2, metadata = joint_actions_from_replay_frame(
            action_frame, deploy_frame=deploy, include_metadata=True,
        )
        self.assertEqual([op.kind for op in p1.ordered_stationary()], ["build", "remove"])
        self.assertEqual([op.kind for op in p2.ordered_stationary()], ["upgrade"])
        self.assertEqual(metadata.p1_stationary_uids, (31, None))
        self.assertFalse(metadata.ambiguous_removal_order)

    def test_arena_transpositions_are_content_and_edge_order_independent(self) -> None:
        root_a = PublicState(0, PlayerState(30, 40, 5), PlayerState(30, 40, 5))
        root_b = PublicState(0, PlayerState(29, 40, 5), PlayerState(30, 40, 5))
        child = PublicState(1, PlayerState(30, 45, 8.8), PlayerState(30, 45, 8.8))

        left = NodeArena()
        left, a_id = left.with_begin(root_a)
        left, b_id = left.with_begin(root_b)
        left, child_id = left.with_state(child, parent=a_id, via_p1_hash=None, via_p2_hash="b")
        left, _ = left.with_state(child, parent=b_id, via_p1_hash="a", via_p2_hash=None)

        right = NodeArena()
        right, b_id_2 = right.with_begin(root_b)
        right, a_id_2 = right.with_begin(root_a)
        right, child_id_2 = right.with_state(child, parent=b_id_2, via_p1_hash="a", via_p2_hash=None)
        right, _ = right.with_state(child, parent=a_id_2, via_p1_hash=None, via_p2_hash="b")

        self.assertEqual((a_id, b_id, child_id), (a_id_2, b_id_2, child_id_2))
        self.assertEqual(left, right)
        self.assertEqual(len(left.edges), 2)

    def test_arena_direct_construction_freezes_canonicalizes_and_validates_graph(self) -> None:
        root_a = PublicState(0, PlayerState(30, 40, 5), PlayerState(30, 40, 5))
        root_b = PublicState(0, PlayerState(29, 40, 5), PlayerState(30, 40, 5))
        child = PublicState(1, PlayerState(30, 45, 8.8), PlayerState(30, 45, 8.8))

        arena = NodeArena()
        arena, a_id = arena.with_begin(root_a)
        arena, b_id = arena.with_begin(root_b)
        arena, child_id = arena.with_state(child, parent=a_id, via_p1_hash=None, via_p2_hash="b")
        arena, _ = arena.with_state(child, parent=b_id, via_p1_hash="a", via_p2_hash=None)

        source_nodes = list(reversed(arena.nodes))
        source_edges = list(reversed(arena.edges))
        reconstructed = NodeArena(source_nodes, source_edges)
        source_nodes.clear()
        source_edges.clear()
        self.assertEqual(reconstructed, arena)
        self.assertIsInstance(reconstructed.nodes, tuple)
        self.assertIsInstance(reconstructed.edges, tuple)
        self.assertEqual([node.id for node in reconstructed.nodes], sorted(node.id for node in arena.nodes))
        self.assertEqual(reconstructed.edges, tuple(sorted(arena.edges, key=lambda edge: (
            edge.parent,
            0 if edge.p1_action_hash is None else 1, edge.p1_action_hash or "",
            0 if edge.p2_action_hash is None else 1, edge.p2_action_hash or "",
            edge.child,
        ))))

        root_node = arena.lookup(a_id)
        with self.assertRaises(ValueError):
            ArenaNode("not-the-state-id", root_a)
        with self.assertRaises(ValueError):
            NodeArena((root_node, root_node))
        with self.assertRaises(ValueError):
            NodeArena((root_node,), (ArenaEdge(a_id, None, None, child_id),))
        with self.assertRaises(ValueError):
            NodeArena(arena.nodes, (arena.edges[0], arena.edges[0]))

    def test_arena_rejects_unknown_parent_before_known_child_is_interned(self) -> None:
        root = PublicState(0, PlayerState(30, 40, 5), PlayerState(30, 40, 5))
        arena, root_id = NodeArena().with_begin(root)
        with self.assertRaises(KeyError):
            arena.with_state(root, parent="missing-parent")
        with self.assertRaises(ValueError):
            arena.with_state(root, via_p1_hash="without-a-parent")
        self.assertEqual(arena.state(root_id), root)

    def test_joint_application_is_actor_symmetric_after_rotation(self) -> None:
        cfg = special_config()
        state = PublicState(0, PlayerState(30, 40, 5), PlayerState(30, 40, 5))
        p1_action = FullAction((StationaryOp("build", (13, 13), 2),), (MobileDeploy(3, (13, 0), 1),))
        p2_action = FullAction((StationaryOp("build", (14, 14), 0),), (MobileDeploy(3, (14, 27), 1),))
        original = resolve_joint(state, p1_action, p2_action, cfg)
        mirrored = resolve_joint(
            rotate_public_state(state), rotate_action(p2_action), rotate_action(p1_action), cfg,
        )
        assert original.next_state is not None and mirrored.next_state is not None
        self.assertEqual(
            canonical_state(original.next_state, 1).canonical_bytes(),
            canonical_state(mirrored.next_state, 2).canonical_bytes(),
        )

    def test_upgrade_removal_uses_actual_paid_cost_and_preserves_identity(self) -> None:
        cfg = special_config()
        state = PublicState(0, PlayerState(30, 40, 5), PlayerState(30, 40, 5))
        build_upgrade = FullAction((
            StationaryOp("build", (13, 13), 0),
            StationaryOp("upgrade", (13, 13)),
        ), ())
        first = resolve_joint(state, build_upgrade, FullAction.hold(), cfg)
        self.assertIsNotNone(first.next_state)
        after_build = first.next_state
        assert after_build is not None
        wall = after_build.structures[0]
        self.assertEqual((wall.creation_id, wall.engine_uid, wall.age, wall.paid_sp), ("1", 2, 1, 2.0))
        self.assertEqual(wall.hp, 120.0)
        self.assertAlmostEqual(after_build.p1.sp, 43.0)

        marked = resolve_joint(after_build, FullAction((StationaryOp("remove", (13, 13)),), ()), FullAction.hold(), cfg)
        self.assertIsNotNone(marked.next_state)
        after_mark = marked.next_state
        assert after_mark is not None
        # With special.json's one-turn removal delay, the compiled action
        # phase settles a mark at turn 1 and the next deploy sees the unit
        # absent plus its actual-paid-cost refund.
        self.assertEqual(after_mark.structures, ())
        self.assertAlmostEqual(after_mark.p1.sp, 49.6, places=4)
        assert marked.summary is not None
        self.assertAlmostEqual(marked.summary.p1_sp_end, 43.0)

    def test_replay_fixture_action_phase_parity(self) -> None:
        replays = sorted(glob.glob(str(ROOT / "data" / "replays_seed" / "*.replay")))
        if not replays:
            self.skipTest("seed replay fixture unavailable")
        for value in (ROOT / "sim", ROOT / "tools", ROOT / "engine"):
            if str(value) not in sys.path:
                sys.path.insert(0, str(value))
        from compiled_core import simulate_action_phase_rs  # type: ignore
        from config_sim import SimConfig  # type: ignore
        from state_adapter import _removal_start_turns, build_state, load_turn_frames  # type: ignore

        replay = replays[0]
        cfg = SimConfig(ROOT / "configs" / "special.json")
        turns = load_turn_frames(replay)
        removal_starts = _removal_start_turns(replay)
        first_turn = min(turns)
        state = public_state_from_replay_frame(
            turns[first_turn]["deploy"], cfg=cfg, removal_starts=removal_starts,
        )
        checked = 0
        for turn, bundle in sorted(turns.items()):
            if state.turn != turn:
                self.fail(f"replay state stream drifted before turn {turn}: got {state.turn}")
            if not bundle["action"] or turn + 1 not in turns:
                if turn + 1 in turns:
                    state = public_state_from_replay_frame(
                        turns[turn + 1]["deploy"], cfg=cfg, prior_state=state,
                        removal_starts=removal_starts,
                    )
                continue
            p1_action, p2_action, replay_metadata = joint_actions_from_replay_frame(
                bundle["action"][0], deploy_frame=bundle["deploy"], include_metadata=True,
            )
            actual = resolve_replay_joint(state, p1_action, p2_action, cfg, replay_metadata)
            expected_pre_action = build_state(bundle, cfg, turn, removal_starts)
            expected_post, expected_summary, _meta = simulate_action_phase_rs(expected_pre_action, cfg, safe=True)

            self.assertTrue(actual.action_phase_complete, f"turn {turn}")
            self.assertIn(actual.backend, {"rust-import", "rust-bundled", "python", "python-fallback"})
            assert actual.summary is not None
            self.assertEqual(actual.summary.as_dict(), expected_summary, f"turn {turn}")
            assert actual.next_state is not None
            expected_next = public_state_from_replay_frame(
                turns[turn + 1]["deploy"], cfg=cfg, prior_state=state,
                removal_starts=removal_starts,
            )
            self.assertEqual((actual.next_state.p1, actual.next_state.p2),
                             (expected_next.p1, expected_next.p2), f"turn {turn}")
            structure_key = lambda item: (
                item.player, item.xy, item.unit_type, item.engine_uid, item.upgraded,
                round(item.hp, 4), item.removal_turn,
            )
            self.assertEqual([structure_key(item) for item in actual.next_state.structures],
                             [structure_key(item) for item in expected_next.structures], f"turn {turn}")
            state = expected_next
            checked += 1
        self.assertGreaterEqual(checked, 51)

    def test_config_fuzz_uses_config_not_special_constants(self) -> None:
        base = special_config()
        rng = random.Random(91731)
        for _case in range(24):
            cfg = copy.deepcopy(base)
            wall = cfg["unitInformation"][0]
            wall["cost1"] = rng.randint(1, 9)
            wall["startHealth"] = rng.randint(11, 123)
            wall["upgrade"] = {"cost1": rng.randint(1, 9), "startHealth": rng.randint(124, 250)}
            cfg["resources"]["coresPerRound"] = rng.randint(0, 11)
            cfg["resources"]["bitsPerRound"] = rng.randint(0, 14)
            cfg["resources"]["bitGrowthRate"] = rng.randint(0, 5)
            cfg["resources"]["maxBits"] = rng.randint(20, 160)
            cfg["resources"]["bitDecayPerRound"] = rng.choice([0.0, 0.1, 0.25, 0.5])
            cfg["resources"]["economyRestoreRule"] = "legacy"
            rules = config_adapter(cfg)
            state = PublicState(0, PlayerState(30, 100, 100), PlayerState(30, 100, 100))
            action = FullAction((StationaryOp("build", (13, 13), 0), StationaryOp("upgrade", (13, 13))), ())
            transition = resolve_joint(state, action, FullAction.hold(), cfg)
            self.assertTrue(transition.complete)
            self.assertIsNotNone(transition.next_state)
            next_state = transition.next_state
            assert next_state is not None
            self.assertAlmostEqual(next_state.structures[0].hp, float(wall["upgrade"]["startHealth"]))
            self.assertAlmostEqual(next_state.p1.sp, 100.0 - wall["cost1"] - wall["upgrade"]["cost1"] + rules.sp_per_round)
            self.assertAlmostEqual(next_state.p1.mp, rules.project_mp(100.0, 0, 1))

    def test_cfg_resource_generation_upgrade_and_economy_provenance(self) -> None:
        cfg = special_config()
        cfg["resources"]["economyRestoreRule"] = "legacy"
        support = cfg["unitInformation"][1]
        support["upgrade"] = {
            **support.get("upgrade", {}),
            "cost1": 3.0,
            "generatesResource1": 2.0,
            "generatesResource2": 4.0,
        }
        state = PublicState(0, PlayerState(30, 40, 5), PlayerState(30, 40, 5))
        action = FullAction((
            StationaryOp("build", (13, 13), 1),
            StationaryOp("upgrade", (13, 13)),
        ), ())
        transition = resolve_joint(state, action, FullAction.hold(), cfg)
        self.assertTrue(transition.complete)
        assert transition.next_state is not None
        # 40 - cfg build(4) - cfg upgrade(3) + cores(5) + upgraded EF(4).
        self.assertAlmostEqual(transition.next_state.p1.sp, 42.0)
        # Food decay/add and the upgraded EF's resource1 generation are both
        # cfg-driven; no special-season literal is permitted here.
        self.assertAlmostEqual(transition.next_state.p1.mp, 10.8)
        ef = transition.next_state.structures[0]
        self.assertTrue(ef.upgraded)
        self.assertEqual(ef.paid_sp, 7.0)

        unknown = special_config()
        unknown.pop("_official", None)
        unknown.pop("_source", None)
        unresolved = resolve_joint(state, FullAction.hold(), FullAction.hold(), unknown)
        self.assertFalse(unresolved.complete)
        self.assertEqual(unresolved.terminal_reason, "economy_rule_unavailable")

        competition = json.loads((ROOT / "configs" / "special.json").read_text(encoding="utf-8"))
        competition_rules = config_adapter(competition)
        self.assertEqual(competition_rules.economy_restore_rule, "round_start")
        # This boundary distinguishes GameMain's one-based round-start ramp
        # from the legacy special-replay schedule above.
        self.assertAlmostEqual(competition_rules.project_mp(10.0, 3, 1), 9.5)

        starter = json.loads((ROOT / "configs" / "starter.json").read_text(encoding="utf-8"))
        self.assertEqual(config_adapter(starter).economy_restore_rule, "unknown")
        # A replay/live integration must provide the historical schedule
        # explicitly when its raw config has no provenance marker.
        explicit = resolve_joint(
            state, FullAction.hold(), FullAction.hold(), starter,
            economy_restore_rule="turn_interval",
        )
        self.assertTrue(explicit.complete)

    def test_fractional_restore_order_and_uncapped_investment_food(self) -> None:
        # JAR GameMain order is capped base food/SP restore, then
        # InvestmentSystem (uncapped addToFood), then a newly due removal.
        # The deliberately fractional values make the mutator ordering visible.
        cfg = special_config()
        cfg["resources"].update({"economyRestoreRule": "legacy", "coresPerRound": 0.0, "bitsPerRound": 0.0})
        wall = cfg["unitInformation"][0]
        wall.update({"cost1": 1.0, "startHealth": 100.0, "refundPercentage": 1.0, "turnsRequiredToRemove": 1})
        pending = PublicState(
            0, PlayerState(30, 0.01, 0), PlayerState(30, 0, 0),
            structures=(StructureState("w", 1, 0, (13, 13), 4.0, removal_turn=0,
                                       paid_sp=1.0, engine_uid=1),),
        )
        removed = resolve_joint(pending, FullAction.hold(), FullAction.hold(), cfg)
        assert removed.next_state is not None
        # Base round: 0.01 -> 0.0; then refund 0.04 -> 0.0.  Reversing
        # those two mutations would incorrectly yield 0.1.
        self.assertEqual(removed.next_state.p1.sp, 0.0)
        self.assertEqual(removed.next_state.structures, ())

        cap_cfg = special_config()
        cap_cfg["resources"].update({"economyRestoreRule": "legacy", "maxBits": 10.0})
        cap_cfg["unitInformation"][1]["generatesResource1"] = 3.0
        capped_base = PublicState(0, PlayerState(30, 40, 10), PlayerState(30, 40, 10))
        investment = resolve_joint(
            capped_base, FullAction((StationaryOp("build", (13, 13), 1),), ()), FullAction.hold(), cap_cfg,
        )
        assert investment.next_state is not None
        # Base food caps at 10, but InvestmentSystem uses addToFood(float),
        # so cfg generation is intentionally allowed to take it to 13.
        self.assertEqual(investment.next_state.p1.mp, 13.0)

    def test_explicit_tiebreak_policy_is_opt_in(self) -> None:
        cfg = special_config()
        state = PublicState(100, PlayerState(30, 40, 5), PlayerState(30, 40, 5))
        unresolved = resolve_joint(state, FullAction.hold(), FullAction.hold(), cfg, turn_cap=100)
        self.assertIsNone(unresolved.terminal_utility)
        self.assertFalse(unresolved.complete)
        self.assertEqual(unresolved.terminal_reason, "turn_cap_equal_hp_tiebreak_unresolved")

        policy = ExplicitLexicographicTiebreakPolicy(("stationary_resource_left_on_board", "-total_computation_time"))
        resolved = resolve_joint(
            state, FullAction.hold(), FullAction.hold(), cfg, turn_cap=100, terminal_policy=policy,
            terminal_context={
                "p1_stationary_resource_left_on_board": 198,
                "p2_stationary_resource_left_on_board": 168,
                "p1_total_computation_time": 999,
                "p2_total_computation_time": 1,
            },
        )
        self.assertTrue(resolved.complete)
        self.assertEqual(resolved.terminal_utility, 1.0)

        double_ko = PublicState(3, PlayerState(0, 1, 1), PlayerState(0, 1, 1))
        no_guess = NoGuessTerminalPolicy().resolve(double_ko)
        self.assertFalse(no_guess.complete)
        self.assertEqual(no_guess.reason, "double_ko_policy_required")
        self.assertEqual(ExplicitLexicographicTiebreakPolicy(("board",)).resolve(double_ko), no_guess)
        self.assertEqual(
            ExplicitLexicographicTiebreakPolicy(("board",), double_ko_draw=True).resolve(double_ko).utility_p1,
            0.0,
        )
        invalid_metric = ExplicitLexicographicTiebreakPolicy(("board",)).resolve(
            state, turn_cap=100, context={"p1_board": float("nan"), "p2_board": 0},
        )
        self.assertFalse(invalid_metric.complete)
        self.assertEqual(invalid_metric.reason, "invalid_tiebreak_metric:board")

    def test_java_engine_timing_tiebreak_policy_is_opt_in(self) -> None:
        cfg = special_config()
        equal_hp = PublicState(100, PlayerState(30, 40, 5), PlayerState(30, 40, 5))
        policy = JavaEngineTimingTiebreakPolicy()

        default = resolve_joint(equal_hp, FullAction.hold(), FullAction.hold(), cfg, turn_cap=100)
        self.assertFalse(default.complete)
        self.assertEqual(default.terminal_reason, "turn_cap_equal_hp_tiebreak_unresolved")

        faster_p1 = policy.resolve(
            equal_hp, turn_cap=100,
            context={"p1_total_computation_time": 17, "p2_total_computation_time": 18},
        )
        self.assertEqual((faster_p1.utility_p1, faster_p1.complete, faster_p1.reason),
                         (1.0, True, "total_computation_time"))
        faster_p2 = policy.resolve(
            equal_hp, turn_cap=100,
            context={"p1_total_computation_time": 18, "p2_total_computation_time": 17},
        )
        self.assertEqual(faster_p2.utility_p1, -1.0)

        equal_time = policy.resolve(
            equal_hp, turn_cap=100,
            context={"p1_total_computation_time": 17, "p2_total_computation_time": 17},
        )
        self.assertFalse(equal_time.complete)
        self.assertEqual(equal_time.reason, "engine_random_tiebreak_unresolved")
        missing_time = policy.resolve(equal_hp, turn_cap=100, context={})
        self.assertEqual(missing_time.reason, "missing_tiebreak_metric:total_computation_time")
        invalid_time = policy.resolve(
            equal_hp, turn_cap=100,
            context={"p1_total_computation_time": -1, "p2_total_computation_time": 1},
        )
        self.assertEqual(invalid_time.reason, "invalid_tiebreak_metric:total_computation_time")

        higher_hp = PublicState(100, PlayerState(31, 40, 5), PlayerState(30, 40, 5))
        self.assertEqual(policy.resolve(higher_hp, turn_cap=100).utility_p1, 1.0)
        double_ko = PublicState(3, PlayerState(0, 1, 1), PlayerState(0, 1, 1))
        self.assertEqual(
            policy.resolve(
                double_ko,
                context={"p1_total_computation_time": 1, "p2_total_computation_time": 2},
            ).utility_p1,
            1.0,
        )

    def test_record_and_sim_shape_conversion(self) -> None:
        cfg = special_config()
        record = {
            "turn": 4,
            "players": {"1": {"hp": 27, "sp": 11, "mp": 6}, "2": {"hp": 25, "sp": 12, "mp": 4}},
            "structures": [{"xy": [13, 12], "type": 2, "player": 1, "hp": 75, "uid": "41", "upgraded": False}],
        }
        public = public_state_from_record(record, cfg=cfg)
        self.assertEqual((public.turn, public.p1.hp, public.structures[0].engine_uid), (4, 27.0, 41))

        if str(ROOT / "sim") not in sys.path:
            sys.path.insert(0, str(ROOT / "sim"))
        from state import Player, State, Structure  # type: ignore
        sim_state = State(4, Player(27, 11, 6), Player(25, 12, 4),
                          [Structure((13, 12), 2, False, 75, "41", 1)], [])
        converted = public_state_from_sim(sim_state, cfg=cfg, ages={41: 3}, removals={41: None})
        self.assertEqual((converted.structures[0].creation_id, converted.structures[0].age), ("41", 3))

        missing_uid = public_state_from_record({
            "turn": 4,
            "players": {"1": {"hp": 27, "sp": 11, "mp": 6}, "2": {"hp": 25, "sp": 12, "mp": 4}},
            "structures": [{"xy": [13, 12], "type": 2, "player": 1, "hp": 75}],
        }, cfg=cfg)
        self.assertFalse(missing_uid.identity_complete)
        refused = resolve_joint(missing_uid, FullAction.hold(), FullAction.hold(), cfg)
        self.assertEqual(refused.terminal_reason, "identity_unavailable")

        malformed = public_state_from_record({
            "turn": 4,
            "players": {"1": {"hp": 27, "sp": 11, "mp": 6}, "2": {"hp": 25, "sp": 12, "mp": 4}},
            "structures": [{"xy": ["not", "a cell"], "type": 2, "player": 1, "hp": 75, "uid": "9"}],
        }, cfg=cfg)
        self.assertFalse(malformed.identity_complete)
        with self.assertRaises(ValueError):
            PublicState(4, PlayerState(27, 11, 6), PlayerState(25, 12, 4), structures=(
                StructureState("one", 1, 2, (13, 12), 75, engine_uid=9),
                StructureState("two", 2, 2, (14, 12), 75, engine_uid=9),
            ))

    def test_live_shape_rotation_and_identity_fail_closed(self) -> None:
        cfg = special_config()

        class Unit:
            stationary = True
            unit_type = "FF"
            player_index = 0
            health = 40.0
            upgraded = False

        class GameMap:
            def __iter__(self):
                return iter(((13, 13),))

            def __getitem__(self, key):
                return [Unit()]

        class LiveState:
            SP = "SP"
            MP = "MP"
            my_health = 28
            enemy_health = 25
            turn_number = 4
            game_map = GameMap()
            config = cfg

            @staticmethod
            def get_resource(resource, player_index):
                return {("SP", 0): 11, ("MP", 0): 6, ("SP", 1): 12, ("MP", 1): 4}[(resource, player_index)]

        converted = public_state_from_live(LiveState(), actor=2, cfg=cfg)
        self.assertEqual((converted.p2.hp, converted.p1.hp), (28.0, 25.0))
        self.assertEqual((converted.structures[0].player, converted.structures[0].xy), (2, (14, 14)))
        self.assertFalse(converted.identity_complete)
        self.assertEqual(
            resolve_joint(converted, FullAction.hold(), FullAction.hold(), cfg).terminal_reason,
            "identity_unavailable",
        )


if __name__ == "__main__":
    unittest.main()
