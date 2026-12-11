"""Exact recursive depth-two matrix-Nash evaluation of frozen public trees."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Sequence

from .actions import ActionRecord, action_records, canonical_object_bytes
from .common import (ActionId, DeadlineExceeded, IncompleteGameError, NodeId, SolveLimits,
                     check_budget, check_deadline, coerce_limits, finite_float)
from .game import SimultaneousExtensiveGame, Transition, begin_node, call_step_joint
from .matrix import MatrixGame, MatrixNash, solve_matrix_nash


@dataclass(frozen=True)
class RecursiveNashResult:
    """Certified Nash result at one public joint-action node."""

    node_id: NodeId
    depth: int
    p1_strategy: Mapping[ActionId, float]
    p2_strategy: Mapping[ActionId, float]
    value: float
    lower_bound: float
    upper_bound: float
    nash_gap: float
    matrix: tuple[tuple[float, ...], ...]
    p1_actions: tuple[ActionId, ...]
    p2_actions: tuple[ActionId, ...]
    child_values: Mapping[tuple[ActionId, ActionId], float] = field(default_factory=dict)


def _records_for(game: SimultaneousExtensiveGame, node_id: NodeId, player: int) -> tuple[ActionRecord, ...]:
    provider = getattr(game, "action_records", None)
    if callable(provider):
        records = tuple(provider(node_id, player))
        if records:
            return tuple(sorted(records, key=lambda record: record.action_id))
    return action_records(game.actions(node_id, player))


class RecursiveMatrixNashOracle:
    """Evaluate every cell of a frozen tree, recursively solving child matrices.

    The word *exact* describes exhaustive restricted-tree evaluation and a
    certified maximin/minimax matrix solve.  It does not promise arbitrary
    precision floating-point arithmetic for arbitrary user payoff values.
    """

    def __init__(self, game: SimultaneousExtensiveGame,
                 *, leaf_evaluator: Callable[[NodeId], float] | None = None,
                 limits: SolveLimits | Mapping[str, Any] | Any | None = None,
                 max_vertices: int = 200_000,
                 initial_simulator_calls: int = 0,
                 preloaded_joint_transitions: Mapping[tuple[bytes, ActionId, ActionId], Transition] | None = None) -> None:
        self.game = game
        self.leaf_evaluator = leaf_evaluator
        self.limits = coerce_limits(limits)
        self.max_vertices = int(max_vertices)
        self.simulator_calls = max(0, int(initial_simulator_calls))
        self._joint_cache: dict[tuple[bytes, ActionId, ActionId], Transition] = dict(
            preloaded_joint_transitions or {})
        self._chance_cache: dict[tuple[bytes, ActionId], Transition] = {}
        self._cache: dict[tuple[bytes, int], RecursiveNashResult] = {}

    def solve(self, *, node_id: NodeId | None = None, depth: int | None = None) -> RecursiveNashResult:
        node = begin_node(self.game) if node_id is None else node_id
        remaining = int(self.limits.target_depth if depth is None else depth)
        if remaining < 0:
            raise ValueError("depth cannot be negative")
        return self._value(node, remaining)

    def _value(self, node_id: NodeId, remaining: int) -> RecursiveNashResult:
        self._check()
        if self.game.is_terminal(node_id):
            utility = finite_float(self.game.terminal_utility(node_id), name="terminal utility")
            return RecursiveNashResult(
                node_id=node_id,
                depth=remaining,
                p1_strategy={}, p2_strategy={}, value=utility,
                lower_bound=utility, upper_bound=utility, nash_gap=0.0,
                matrix=(), p1_actions=(), p2_actions=(), child_values={},
            )
        if self._is_chance(node_id):
            return self._chance_value(node_id, remaining)
        if remaining == 0:
            utility = self._leaf_value(node_id)
            return RecursiveNashResult(
                node_id=node_id,
                depth=0,
                p1_strategy={}, p2_strategy={}, value=utility,
                lower_bound=utility, upper_bound=utility, nash_gap=0.0,
                matrix=(), p1_actions=(), p2_actions=(), child_values={},
            )

        cache_key = (canonical_object_bytes(node_id), remaining)
        cached = self._cache.get(cache_key)
        if cached is not None:
            return cached

        rows = _records_for(self.game, node_id, 1)
        cols = _records_for(self.game, node_id, 2)
        if not rows or not cols:
            raise IncompleteGameError("frozen simultaneous node has an empty support")
        child_values: dict[tuple[ActionId, ActionId], float] = {}
        matrix: list[tuple[float, ...]] = []
        for first in rows:
            row: list[float] = []
            for second in cols:
                transition = self._joint_transition(node_id, first, second)
                if not transition.complete:
                    raise IncompleteGameError("exact D2 oracle encountered an incomplete matrix cell")
                if transition.is_terminal:
                    value = finite_float(transition.utility, name="terminal utility")
                else:
                    if transition.next_node is None:
                        raise IncompleteGameError("nonterminal transition lacks a next node")
                    value = self._value(transition.next_node, remaining - 1).value
                row.append(value)
                child_values[(first.action_id, second.action_id)] = value
            matrix.append(tuple(row))
        game = MatrixGame(tuple(matrix), tuple(record.action for record in rows),
                          tuple(record.action for record in cols))
        equilibrium = solve_matrix_nash(game, tolerance=self.limits.nash_tolerance,
                                        max_vertices=self.max_vertices)
        if equilibrium.nash_gap > max(1.0e-10, self.limits.nash_tolerance * 10.0):
            raise IncompleteGameError(
                f"matrix Nash certificate gap {equilibrium.nash_gap:.3g} exceeds tolerance")
        result = self._result(node_id, remaining, game, equilibrium, child_values)
        # Only a completed subtree is cacheable.  Deadline/error paths never
        # publish a partial matrix to a later solve.
        self._cache[cache_key] = result
        return result

    def _result(self, node_id: NodeId, remaining: int, game: MatrixGame,
                equilibrium: MatrixNash,
                child_values: Mapping[tuple[ActionId, ActionId], float]) -> RecursiveNashResult:
        return RecursiveNashResult(
            node_id=node_id,
            depth=remaining,
            p1_strategy={action_id: probability
                         for action_id, probability in zip(game.p1_ids, equilibrium.p1_strategy)},
            p2_strategy={action_id: probability
                         for action_id, probability in zip(game.p2_ids, equilibrium.p2_strategy)},
            value=equilibrium.value,
            lower_bound=equilibrium.lower_bound,
            upper_bound=equilibrium.upper_bound,
            nash_gap=equilibrium.nash_gap,
            matrix=game.values,
            p1_actions=game.p1_ids,
            p2_actions=game.p2_ids,
            child_values=dict(child_values),
        )

    def _check(self) -> None:
        check_deadline(self.limits)

    def _joint_transition(self, node_id: NodeId, first: ActionRecord,
                          second: ActionRecord) -> Transition:
        key = (canonical_object_bytes(node_id), first.action_id, second.action_id)
        cached = self._joint_cache.get(key)
        if cached is not None:
            return cached
        check_budget(self.limits, self.simulator_calls)
        try:
            transition = call_step_joint(self.game, node_id, first.action, second.action, self.limits.cfg)
        finally:
            # A simulator invocation occurred even if its implementation raised.
            self.simulator_calls += 1
        self._check()  # Native simulations can overrun their deadline.
        if not isinstance(transition, Transition):
            raise TypeError("step_joint must return a solvers.game.Transition")
        if transition.complete:
            self._joint_cache[key] = transition
        return transition

    def _is_chance(self, node_id: NodeId) -> bool:
        predicate = getattr(self.game, "is_chance", None)
        return bool(predicate(node_id)) if callable(predicate) else False

    def _chance_value(self, node_id: NodeId, remaining: int) -> RecursiveNashResult:
        outcomes_fn = getattr(self.game, "chance_outcomes", None)
        step_fn = getattr(self.game, "step_chance", None)
        if not callable(outcomes_fn) or not callable(step_fn):
            raise IncompleteGameError("chance node lacks chance_outcomes/step_chance")
        outcomes = tuple(outcomes_fn(node_id))
        if not outcomes:
            raise IncompleteGameError("chance node has no outcomes")
        total = 0.0
        value = 0.0
        for action, probability in outcomes:
            probability = finite_float(probability, name="chance probability")
            if probability < 0.0:
                raise ValueError("chance probability cannot be negative")
            total += probability
            transition = self._chance_transition(node_id, action)
            if not transition.complete:
                raise IncompleteGameError("chance node contains an incomplete transition")
            if transition.is_terminal:
                child = finite_float(transition.utility, name="terminal utility")
            else:
                if transition.next_node is None:
                    raise IncompleteGameError("nonterminal chance transition lacks a next node")
                child = self._value(transition.next_node, remaining).value
            value += probability * child
        if abs(total - 1.0) > 1.0e-10:
            raise ValueError("chance probabilities must sum to one")
        return RecursiveNashResult(
            node_id=node_id, depth=remaining, p1_strategy={}, p2_strategy={},
            value=value, lower_bound=value, upper_bound=value, nash_gap=0.0,
            matrix=(), p1_actions=(), p2_actions=(), child_values={},
        )

    def _chance_transition(self, node_id: NodeId, action: Any) -> Transition:
        record = action_records((action,))[0]
        key = (canonical_object_bytes(node_id), record.action_id)
        cached = self._chance_cache.get(key)
        if cached is not None:
            return cached
        check_budget(self.limits, self.simulator_calls)
        try:
            transition = self.game.step_chance(node_id, action)  # type: ignore[attr-defined]
        finally:
            self.simulator_calls += 1
        self._check()
        if not isinstance(transition, Transition):
            raise TypeError("step_chance must return a solvers.game.Transition")
        if transition.complete:
            self._chance_cache[key] = transition
        return transition

    def _leaf_value(self, node_id: NodeId) -> float:
        if self.leaf_evaluator is not None:
            return finite_float(self.leaf_evaluator(node_id), name="leaf utility")
        evaluator = getattr(self.game, "leaf_utility", None)
        if callable(evaluator):
            return finite_float(evaluator(node_id), name="leaf utility")
        raise IncompleteGameError("depth cutoff needs an explicit leaf_evaluator")


def solve_exact_d2(game: SimultaneousExtensiveGame, *, depth: int = 2,
                   leaf_evaluator: Callable[[NodeId], float] | None = None,
                   limits: SolveLimits | Mapping[str, Any] | Any | None = None,
                   max_vertices: int = 200_000) -> RecursiveNashResult:
    """Public convenience entry point for the exact recursive D2 oracle."""

    bound = coerce_limits(limits)
    # An explicit depth argument takes precedence over a generic limits object.
    if depth != bound.target_depth:
        bound = SolveLimits(**{**bound.__dict__, "target_depth": int(depth)})
    oracle = RecursiveMatrixNashOracle(game, leaf_evaluator=leaf_evaluator,
                                       limits=bound, max_vertices=max_vertices)
    return oracle.solve(depth=depth)


solve_recursive_d2 = solve_exact_d2
solve_d2_oracle = solve_exact_d2
