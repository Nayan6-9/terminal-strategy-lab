"""Alternating external-sampling Deep CFR traversal and target collection."""
from __future__ import annotations

from dataclasses import dataclass
import random
from typing import Any, Dict, Mapping, Sequence, Tuple

from core.solvers.actions import action_records
from core.solvers.game import begin_node, infoset_key

from .contracts import ADVANTAGE_SAMPLE_SCHEMA, STRATEGY_SAMPLE_SCHEMA, ContractError
from .reservoir import AdvantageReservoir, StrategyReservoir


@dataclass(frozen=True)
class TraversalConfig:
    iterations: int
    seed: int
    advantage_capacity: int
    strategy_capacity: int

    def __post_init__(self) -> None:
        if type(self.iterations) is not int or self.iterations < 1:
            raise ValueError("iterations must be positive")
        if type(self.seed) is not int:
            raise ValueError("seed must be an integer")
        if type(self.advantage_capacity) is not int or self.advantage_capacity < 1:
            raise ValueError("advantage_capacity must be positive")
        if type(self.strategy_capacity) is not int or self.strategy_capacity < 1:
            raise ValueError("strategy_capacity must be positive")


class ZeroAdvantagePredictor(object):
    """The deterministic initial advantage strategy is uniform by regret matching."""

    def scores(self, _state: Sequence[float], actions: Sequence[Sequence[float]]) -> list[float]:
        return [0.0 for _ in actions]


def advantage_matching(values: Sequence[float]) -> list[float]:
    positives = [max(0.0, float(value)) for value in values]
    total = sum(positives)
    if total <= 0.0:
        return [1.0 / len(positives) for _ in positives]
    return [value / total for value in positives]


class DeepCFRTrainer(object):
    """Collect actual Deep CFR targets over a simultaneous public game.

    Each iteration alternates traversers.  At a traverser node, the opponent
    action is sampled exactly once and every legal traverser action is expanded.
    The stored target is ``u(a, sampled_opp) - u(sigma, sampled_opp)`` for the
    traverser's own utility.  It is not replay imitation or a value label.
    """

    def __init__(self, config: TraversalConfig, predictors: Mapping[int, Any] = None) -> None:
        self.config = config
        self.rng = random.Random(config.seed)
        supplied = predictors or {}
        self.predictors = {
            1: supplied.get(1, ZeroAdvantagePredictor()),
            2: supplied.get(2, ZeroAdvantagePredictor()),
        }
        self.advantage_buffers = {
            1: AdvantageReservoir(config.advantage_capacity, config.seed * 17 + 1),
            2: AdvantageReservoir(config.advantage_capacity, config.seed * 17 + 2),
        }
        self.strategy_buffers = {
            1: StrategyReservoir(config.strategy_capacity, config.seed * 31 + 1),
            2: StrategyReservoir(config.strategy_capacity, config.seed * 31 + 2),
        }
        self.simulator_calls = 0

    def run(self, game: Any) -> Dict[str, Any]:
        root = begin_node(game)
        for iteration in range(1, self.config.iterations + 1):
            for traverser in (1, 2):
                self._traverse(game, root, iteration, traverser, 1.0, 1.0, 1.0)
        return {
            "iterations": self.config.iterations,
            "simulator_calls": self.simulator_calls,
            "advantage_rows": {player: len(buffer.rows()) for player, buffer in self.advantage_buffers.items()},
            "strategy_rows": {player: len(buffer.rows()) for player, buffer in self.strategy_buffers.items()},
        }

    def _strategy(self, game: Any, node: Any, player: int, actions: Sequence[Any]) -> Tuple[list[float], list[float], list[list[float]], list[str]]:
        if not actions:
            raise ContractError("Deep CFR encountered empty legal support")
        try:
            state, action_features, hashes = game.deep_cfr_features(node, player, actions)
        except AttributeError:
            # Compact frozen games used in solver tests can opt in by exposing
            # a deterministic public feature callback with the same contract.
            raise ContractError("restricted game lacks deep_cfr_features")
        if len(action_features) != len(actions) or len(hashes) != len(actions):
            raise ContractError("Deep CFR feature support does not align with actions")
        predictor = self.predictors[player]
        scores = predictor.scores(state, action_features)
        if len(scores) != len(actions):
            raise ContractError("advantage predictor returned wrong candidate count")
        return advantage_matching(scores), list(state), list(action_features), [str(item) for item in hashes]

    def _store_strategy(self, game: Any, node: Any, player: int, iteration: int,
                        realization: float, state: list[float], actions: list[list[float]],
                        hashes: list[str], policy: list[float]) -> None:
        key = infoset_key(game, node, player)
        metadata = game.restricted_game_metadata(node) if hasattr(game, "restricted_game_metadata") else {}
        self.strategy_buffers[player].add({
            "schema": STRATEGY_SAMPLE_SCHEMA,
            "player": player,
            "iteration": iteration,
            "iteration_weight": float(iteration),
            "realization_weight": max(0.0, float(realization)),
            "state_features": state,
            "action_features": actions,
            "action_hashes": hashes,
            "average_strategy_target": policy,
            "infoset_key": key.public_state.hex() + ":" + key.support_version.hex(),
            "restricted_game": metadata,
            "label_source": "deep_cfr_average_strategy_visit",
        })

    def _traverse(self, game: Any, node: Any, iteration: int, traverser: int,
                  reach_p1: float, reach_p2: float, sampling_reach: float) -> float:
        if game.is_terminal(node):
            return float(game.terminal_utility(node))
        p1_actions = tuple(game.actions(node, 1))
        p2_actions = tuple(game.actions(node, 2))
        sigma1, state1, action_features1, hashes1 = self._strategy(game, node, 1, p1_actions)
        sigma2, state2, action_features2, hashes2 = self._strategy(game, node, 2, p2_actions)
        if traverser == 1:
            self._store_strategy(game, node, 1, iteration, reach_p1, state1, action_features1, hashes1, sigma1)
            sampled = self._sample(sigma2)
            values = []
            for index, action in enumerate(p1_actions):
                child = game.step_joint(node, action, p2_actions[sampled], getattr(game, "cfg", None))
                self.simulator_calls += 1
                if not child.complete or (child.next_node is None and not child.is_terminal):
                    raise ContractError("exact restricted transition is incomplete")
                value = float(child.utility) if child.is_terminal else self._traverse(
                    game, child.next_node, iteration, traverser,
                    reach_p1 * sigma1[index], reach_p2 * sigma2[sampled], sampling_reach * sigma2[sampled],
                )
                values.append(value)
            baseline = sum(probability * value for probability, value in zip(sigma1, values))
            self._store_advantage(game, node, 1, iteration, sampling_reach, state1, action_features1, hashes1,
                                  [value - baseline for value in values])
            return baseline
        self._store_strategy(game, node, 2, iteration, reach_p2, state2, action_features2, hashes2, sigma2)
        sampled = self._sample(sigma1)
        values = []
        for index, action in enumerate(p2_actions):
            child = game.step_joint(node, p1_actions[sampled], action, getattr(game, "cfg", None))
            self.simulator_calls += 1
            if not child.complete or (child.next_node is None and not child.is_terminal):
                raise ContractError("exact restricted transition is incomplete")
            p1_value = float(child.utility) if child.is_terminal else self._traverse(
                game, child.next_node, iteration, traverser,
                reach_p1 * sigma1[sampled], reach_p2 * sigma2[index], sampling_reach * sigma1[sampled],
            )
            values.append(-p1_value)
        baseline = sum(probability * value for probability, value in zip(sigma2, values))
        self._store_advantage(game, node, 2, iteration, sampling_reach, state2, action_features2, hashes2,
                              [value - baseline for value in values])
        return -baseline

    def _store_advantage(self, game: Any, node: Any, player: int, iteration: int,
                         sampling_reach: float, state: list[float], actions: list[list[float]],
                         hashes: list[str], advantages: list[float]) -> None:
        key = infoset_key(game, node, player)
        metadata = game.restricted_game_metadata(node) if hasattr(game, "restricted_game_metadata") else {}
        self.advantage_buffers[player].add({
            "schema": ADVANTAGE_SAMPLE_SCHEMA,
            "player": player,
            "iteration": iteration,
            "iteration_weight": float(iteration),
            "sampling_reach": max(float(sampling_reach), 1.0e-300),
            "state_features": state,
            "action_features": actions,
            "action_hashes": hashes,
            "instantaneous_advantages": advantages,
            "infoset_key": key.public_state.hex() + ":" + key.support_version.hex(),
            "restricted_game": metadata,
            "label_source": "external_sampling_counterfactual_advantage",
        })

    def _sample(self, probabilities: Sequence[float]) -> int:
        target = self.rng.random()
        total = 0.0
        for index, probability in enumerate(probabilities):
            total += float(probability)
            if target < total:
                return index
        return len(probabilities) - 1
