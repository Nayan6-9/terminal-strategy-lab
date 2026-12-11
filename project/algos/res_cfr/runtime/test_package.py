from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.candidates.model import FullAction, StationaryOp
from runtime.live_adapter import LivePlayer, LivePublicState, adapt_for_mechanics, public_state_from_live, replay_full_action
from runtime.res_cfr_agent import coerce_public_state


class PackageTests(unittest.TestCase):
    def test_entrypoint_and_packaging_files_are_stdlib_importable(self):
        self.assertTrue((ROOT / "run.sh").is_file())
        self.assertTrue((ROOT / "run.ps1").is_file())
        metadata = json.loads((ROOT / "algo.json").read_text())
        self.assertEqual("python", metadata["language"])
        owned_paths = [ROOT / "algo_strategy.py", ROOT / "runtime", ROOT / "core" / "candidates"]
        source = "\n".join(
            path.read_text() for owned in owned_paths
            for path in ([owned] if owned.is_file() else owned.rglob("*.py"))
        )
        self.assertNotIn("import " + "numpy", source)
        spec = importlib.util.spec_from_file_location("hybrid_clean_entry", ROOT / "algo_strategy.py")
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)
        self.assertTrue(hasattr(module, "AlgoStrategy"))

    def test_entrypoint_submits_exactly_once_when_matrix_feature_is_absent(self):
        spec = importlib.util.spec_from_file_location("hybrid_clean_entry_submit", ROOT / "algo_strategy.py")
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)
        from core.candidates.test_compiler import test_config

        class FakeState:
            SP, MP = "SP", "MP"
            my_health, enemy_health = 30, 30
            turn_number = 1
            game_map = []

            def __init__(self):
                self._player_resources = [{"SP": 40, "MP": 20}, {"SP": 40, "MP": 20}]
                self.submits = 0
                self.commands = []

            def suppress_warnings(self, value):
                return None

            def get_resource(self, resource, player):
                return self._player_resources[player][resource]

            def attempt_spawn(self, unit, loc, count=1):
                self.commands.append((unit, tuple(loc), count))
                return count

            def attempt_upgrade(self, loc):
                self.commands.append(("UP", tuple(loc), 1))
                return 1

            def attempt_remove(self, loc):
                self.commands.append(("RM", tuple(loc), 1))
                return 1

            def submit_turn(self):
                self.submits += 1

        algo = module.AlgoStrategy()
        algo.on_game_start(test_config())
        state = FakeState()
        algo.on_turn(state)
        self.assertEqual(1, state.submits)

    def test_entrypoint_config_guard_requires_all_canonical_unit_shorthands(self):
        spec = importlib.util.spec_from_file_location("hybrid_clean_entry_guard", ROOT / "algo_strategy.py")
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)
        from core.candidates.test_compiler import test_config

        cfg = json.loads(json.dumps(test_config()))
        cfg["unitInformation"][2]["shorthand"] = "not-a-turret"
        algo = module.AlgoStrategy()
        algo.on_game_start(cfg)
        self.assertFalse(algo._ready)

    def test_live_replay_uses_config_shorthand_not_unit_information_position(self):
        from core.candidates.test_compiler import test_config

        cfg = json.loads(json.dumps(test_config()))
        entries = cfg["unitInformation"]
        # The canonical DF token is deliberately no longer at index two.
        cfg["unitInformation"] = [entries[2], entries[0], entries[1], *entries[3:]]

        class Sink:
            def __init__(self):
                self.calls = []

            def attempt_spawn(self, unit, loc, count=1):
                self.calls.append((unit, tuple(loc), count))
                return count

            def attempt_upgrade(self, loc):
                self.calls.append(("UP", tuple(loc), 1))
                return 1

            def attempt_remove(self, loc):
                self.calls.append(("RM", tuple(loc), 1))
                return 1

        sink = Sink()
        replay_full_action(sink, FullAction((StationaryOp("build", 2, 10, 10),)), cfg)
        self.assertEqual([("DF", (10, 10), 1)], sink.calls)

    def test_live_source_adapter_is_not_mistaken_for_a_public_state_bridge(self):
        public = LivePublicState(1, LivePlayer(30, 10, 5), LivePlayer(30, 9, 4), ())

        class Provider:
            def public_state_from_live(self, _game_state):
                raise AssertionError("source adapter must not be called")

        self.assertIs(public, adapt_for_mechanics(public, Provider()))

    def test_live_breach_history_crosses_core_as_history_event_mappings(self):
        from core.candidates.test_compiler import test_config

        spec = importlib.util.spec_from_file_location("res_cfr_breach_history", ROOT / "algo_strategy.py")
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)
        algo = module.AlgoStrategy()
        algo.on_action_frame({
            "turnInfo": [1, 7, 3],
            "events": {"breach": [[[2, 13], 1, 0, "enemy-uid", 2]]},
        })
        self.assertEqual(1, len(algo._breach_history))
        record = algo._breach_history[0]
        self.assertEqual("breach", record["kind"])
        self.assertEqual([2, 13], record["payload"]["xy"])

        live = LivePublicState(
            8, LivePlayer(30, 10, 5), LivePlayer(30, 9, 4), (),
            history=tuple(algo._breach_history),
        )
        public = coerce_public_state(live, test_config())
        self.assertEqual(1, len(public.history))
        self.assertEqual("breach", public.history[0].kind)
        self.assertEqual([2, 13], public.history[0].payload_dict()["xy"])

    def test_live_adapter_upgrades_legacy_breach_coordinate_tuples(self):
        from core.candidates.test_compiler import test_config

        class State:
            SP, MP = "SP", "MP"
            my_health = enemy_health = 30
            turn_number = 8
            game_map = []
            config = test_config()

            def get_resource(self, resource, player):
                del player
                return 10 if resource == self.SP else 5

        live = public_state_from_live(State(), history=((2, 13),))
        self.assertEqual("breach", live.history[0]["kind"])
        self.assertEqual([2, 13], live.history[0]["payload"]["xy"])
        public = coerce_public_state(live, test_config())
        self.assertEqual("breach", public.history[0].kind)

    def test_live_public_state_preserves_raw_uid_and_monotonic_age(self):
        from core.candidates.test_compiler import test_config

        class Unit:
            stationary = True
            x, y = 10, 10
            unit_type = "DF"
            player_index = 0
            upgraded = False
            pending_removal = False
            health = 75

        class GameMap:
            def __iter__(self):
                return iter(((10, 10),))

            def __getitem__(self, key):
                return [Unit()]

        class State:
            SP, MP = "SP", "MP"
            my_health, enemy_health = 30, 30
            turn_number = 2
            game_map = GameMap()
            config = test_config()

            def __init__(self):
                self._player_resources = [{"SP": 10, "MP": 5}, {"SP": 9, "MP": 4}]

            def get_resource(self, resource, player):
                return self._player_resources[player][resource]

        raw = {"p1Units": [[], [], [[10, 10, 75, 991]]], "p2Units": [[], [], []]}
        first = public_state_from_live(State(), raw_turn_state=raw)
        structure = first.structures[0]
        self.assertTrue(first.identity_complete)
        self.assertEqual("live:1:991", structure.creation_id)
        self.assertEqual(991, structure.engine_uid)
        self.assertEqual(0, structure.age)

        second = public_state_from_live(
            State(), raw_turn_state=raw, previous_ages={structure.creation_id: structure.age},
        )
        self.assertEqual(1, second.structures[0].age)

    def test_live_numeric_unit_indices_are_mapped_through_reordered_config(self):
        from core.candidates.test_compiler import test_config

        cfg = json.loads(json.dumps(test_config()))
        entries = cfg["unitInformation"]
        cfg["unitInformation"] = [entries[2], entries[0], entries[1], *entries[3:]]

        class Unit:
            stationary = True
            x, y = 10, 10
            unit_type = 0  # Engine position zero now contains DF.
            player_index = 0
            upgraded = False
            pending_removal = False
            health = 75

        class GameMap:
            def __iter__(self):
                return iter(((10, 10),))

            def __getitem__(self, _key):
                return [Unit()]

        class State:
            SP, MP = "SP", "MP"
            my_health, enemy_health = 30, 30
            turn_number = 2
            game_map = GameMap()
            config = cfg

            def __init__(self):
                self._player_resources = [{"SP": 10, "MP": 5}, {"SP": 9, "MP": 4}]

            def get_resource(self, resource, player):
                return self._player_resources[player][resource]

        public = public_state_from_live(
            State(), raw_turn_state={"p1Units": [[[10, 10, 75, 991]], [], []], "p2Units": [[], [], []]},
        )
        self.assertEqual(2, public.structures[0].unit)
        self.assertEqual("live:1:991", public.structures[0].creation_id)

    def test_live_non_numeric_uid_disables_exact_matrix_identity(self):
        from core.candidates.test_compiler import test_config

        class Unit:
            stationary = True
            x, y = 10, 10
            unit_type = "DF"
            player_index = 0
            upgraded = False
            pending_removal = False
            health = 75

        class GameMap:
            def __iter__(self):
                return iter(((10, 10),))

            def __getitem__(self, _key):
                return [Unit()]

        class State:
            SP, MP = "SP", "MP"
            my_health, enemy_health = 30, 30
            turn_number = 2
            game_map = GameMap()
            config = test_config()

            def __init__(self):
                self._player_resources = [{"SP": 10, "MP": 5}, {"SP": 9, "MP": 4}]

            def get_resource(self, resource, player):
                return self._player_resources[player][resource]

        public = public_state_from_live(
            State(), raw_turn_state={"p1Units": [[], [], [[10, 10, 75, "text-id"]]], "p2Units": [[], [], []]},
        )
        self.assertFalse(public.identity_complete)

    def test_live_absolute_player_field_is_not_reinterpreted_as_zero_based(self):
        from core.candidates.test_compiler import test_config

        class Unit:
            stationary = True
            x, y = 10, 10
            unit_type = "DF"
            player = 1
            upgraded = False
            pending_removal = False
            health = 75

        class GameMap:
            def __iter__(self):
                return iter(((10, 10),))

            def __getitem__(self, _key):
                return [Unit()]

        class State:
            SP, MP = "SP", "MP"
            my_health, enemy_health = 30, 30
            turn_number = 2
            game_map = GameMap()
            config = test_config()

            def __init__(self):
                self._player_resources = [{"SP": 10, "MP": 5}, {"SP": 9, "MP": 4}]

            def get_resource(self, resource, player):
                return self._player_resources[player][resource]

        public = public_state_from_live(
            State(), raw_turn_state={"p1Units": [[], [], [[10, 10, 75, 991]]], "p2Units": [[], [], []]},
        )
        self.assertEqual(1, public.structures[0].player)

    def test_tagged_deadline_is_not_swallowed_by_live_replay(self):
        class TaggedDeadline(RuntimeError):
            _terminal_deadline = True

        class Sink:
            def attempt_spawn(self, *_args):
                raise TaggedDeadline("stop")

        with self.assertRaises(TaggedDeadline):
            replay_full_action(Sink(), FullAction((StationaryOp("build", 2, 10, 10),)), {})

    def test_deadline_during_replay_submits_once_without_appending_fallback(self):
        spec = importlib.util.spec_from_file_location("hybrid_clean_deadline_submit", ROOT / "algo_strategy.py")
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)
        from core.candidates.test_compiler import test_config

        class State:
            SP, MP = "SP", "MP"
            my_health, enemy_health = 30, 30
            turn_number = 1
            game_map = []

            def __init__(self):
                self._player_resources = [{"SP": 40, "MP": 20}, {"SP": 40, "MP": 20}]
                self.attempts = 0
                self.submits = 0

            def suppress_warnings(self, _value):
                return None

            def get_resource(self, resource, player):
                return self._player_resources[player][resource]

            def attempt_spawn(self, *_args, **_kwargs):
                self.attempts += 1
                raise module._TurnDeadline("replay deadline")

            def attempt_upgrade(self, *_args):
                self.attempts += 1
                raise module._TurnDeadline("replay deadline")

            def attempt_remove(self, *_args):
                self.attempts += 1
                raise module._TurnDeadline("replay deadline")

            def submit_turn(self):
                self.submits += 1

        algo = module.AlgoStrategy()
        algo.on_game_start(test_config())
        class ForcedActionAgent:
            def plan(self, *_args, **_kwargs):
                return type("Decision", (), {
                    "action": FullAction((StationaryOp("build", 2, 10, 10),)),
                    "used_matrix": False,
                    "reason": "forced-replay",
                })()

        algo._agent = ForcedActionAgent()
        state = State()
        algo.on_turn(state)
        self.assertEqual(1, state.attempts)
        self.assertEqual(1, state.submits)


if __name__ == "__main__":
    unittest.main()
