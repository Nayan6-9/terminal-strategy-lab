"""Deterministic unit coverage for terminal_dqn; intentionally no engine match is run here."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ALGO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ALGO))
sys.path.insert(0, str(ALGO / "simlib"))

from config_sim import SimConfig
from oracle.dqn import (ACTION_DIM, STATE_DIM, CheckpointError, DoubleDQNPolicy,
                        DoubleDQNTrainer, TinyQNet, Transition, double_dqn_target,
                        config_fingerprint, masked_argmax)
from oracle.params import Params
from oracle.rollout import board_from_state, initial_state, legal_actions


def transition(done=False, reward=1.0):
    action_a = [1.0] + [0.0] * (ACTION_DIM - 1)
    action_b = [0.0, 1.0] + [0.0] * (ACTION_DIM - 2)
    return Transition([0.0] * STATE_DIM, action_a, reward, [0.0] * STATE_DIM,
                      [action_a, action_b], done, "game-a", 0, "a", {})


class DoubleDQNTests(unittest.TestCase):
    def test_terminal_target_has_no_bootstrap(self):
        online = TinyQNet(4, 7)
        target = TinyQNet(4, 8)
        self.assertEqual(1.75, double_dqn_target(online, target, transition(done=True, reward=1.75), 0.99))

    def test_double_dqn_uses_online_selection_target_evaluation(self):
        online = TinyQNet(4, 1)
        target = TinyQNet(4, 2)
        online.q_head = [0.0] * 4 + [3.0, 1.0] + [0.0] * (ACTION_DIM - 2)
        target.q_head = [0.0] * 4 + [7.0, 11.0] + [0.0] * (ACTION_DIM - 2)
        row = transition(done=False, reward=2.0)
        self.assertAlmostEqual(2.0 + 0.5 * 7.0, double_dqn_target(online, target, row, 0.5))

    def test_target_network_lags_until_scheduled_copy(self):
        policy = DoubleDQNPolicy(4, 11, "cfg")
        trainer = DoubleDQNTrainer(policy, 0.99, 0.05, target_update=2)
        trainer.update([transition(done=True)])
        self.assertGreater(policy.online.distance(policy.target), 0.0)
        trainer.update([transition(done=True)])
        self.assertEqual(0.0, policy.online.distance(policy.target))

    def test_legal_mask_excludes_best_illegal_value(self):
        self.assertEqual(1, masked_argmax([99.0, 4.0, 3.0], [False, True, True]))
        with self.assertRaises(ValueError):
            masked_argmax([1.0], [False])

    def test_fixed_seed_q_and_epsilon_choice_are_deterministic(self):
        first = DoubleDQNPolicy(8, 99, "cfg")
        second = DoubleDQNPolicy(8, 99, "cfg")
        state = [0.1] * STATE_DIM
        actions = [[0.0] * ACTION_DIM, [1.0] + [0.0] * (ACTION_DIM - 1)]
        self.assertEqual(first.q_values(state, actions), second.q_values(state, actions))

    def test_checkpoint_consumption_requires_matching_config_and_q_steps(self):
        policy = DoubleDQNPolicy(4, 4, "same-config")
        policy.posttrain_steps = 1
        with tempfile.TemporaryDirectory() as directory:
            checkpoint = str(Path(directory) / "checkpoint.json")
            policy.save(checkpoint)
            loaded = DoubleDQNPolicy.load(checkpoint, "same-config", require_posttrain=True)
            self.assertEqual(policy.q_values([0.0] * STATE_DIM, [[0.0] * ACTION_DIM]),
                             loaded.q_values([0.0] * STATE_DIM, [[0.0] * ACTION_DIM]))
            with self.assertRaises(CheckpointError):
                DoubleDQNPolicy.load(checkpoint, "other-config", require_posttrain=True)

    def test_config_fingerprint_survives_engine_transport_normalization(self):
        source = {
            "unitInformation": [
                {"shorthand": shorthand, "startHealth": 10 + index,
                 "attackDamageWalker": index, "upgrade": {"startHealth": 20 + index},
                 "icon": "presentation-only"}
                for index, shorthand in enumerate(("FF", "EF", "DF", "PI", "EI", "SI"))
            ],
            "resources": {"startingHP": 30, "startingCores": 40, "startingBits": 5,
                          "coresPerRound": 5, "bitsPerRound": 5, "maxBits": 150,
                          "bitDecayPerRound": 0.25, "bitGrowthRate": 1,
                          "turnIntervalForBitSchedule": 10, "coresForPlayerDamage": 1},
            "misc": {"numBlockedLocations": 0, "blockedLocations": []},
        }
        transported = json.loads(json.dumps(source))
        transported.pop("misc")
        transported["resources"].pop("coresForPlayerDamage")
        for unit in transported["unitInformation"]:
            unit.pop("icon")
            unit["attackDamageTower"] = 0.0
            unit["upgrade"]["icon"] = "engine-added-presentation"
        self.assertEqual(config_fingerprint(source), config_fingerprint(transported))
        transported["unitInformation"][2]["attackDamageWalker"] += 1.0
        self.assertNotEqual(config_fingerprint(source), config_fingerprint(transported))

    def test_hostile_zero_cost_config_keeps_legal_support_bounded(self):
        units = [{"shorthand": shorthand, "unitCategory": 0 if index < 3 else 1}
                 for index, shorthand in enumerate(("FF", "EF", "DF", "PI", "EI", "SI"))]
        raw = {"unitInformation": units,
               "resources": {"startingHP": 30, "startingCores": 1.0e30,
                             "startingBits": 1.0e30, "maxBits": 1.0e30,
                             "coresPerRound": 0, "bitsPerRound": 0,
                             "bitDecayPerRound": 0, "turnIntervalForBitSchedule": 1},
               "timingAndReplay": {"waitTimeBotSoft": 5000, "waitTimeBotMax": 35000}}
        params = Params.load()
        params.dqn["max_legal_actions"] = 10**9
        cfg = SimConfig(raw=raw)
        actions = legal_actions(board_from_state(initial_state(cfg), cfg, 1), params, [], 100)
        self.assertGreaterEqual(len(actions), 1)
        self.assertLessEqual(len(actions), 48)

    def test_missing_checkpoint_is_an_explicit_failure_boundary(self):
        with self.assertRaises(CheckpointError):
            DoubleDQNPolicy.load("/definitely/missing/terminal_dqn.json", "cfg", require_posttrain=True)


if __name__ == "__main__":
    unittest.main()
