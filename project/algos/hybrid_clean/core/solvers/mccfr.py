"""Deterministic external-sampling MCCFR for frozen simultaneous trees."""

from __future__ import annotations

from dataclasses import dataclass, field
import random
from typing import Any, Mapping, Sequence

from .actions import ActionRecord, action_records, canonical_object_bytes
from .common import (ActionId, DeadlineExceeded, IncompleteGameError, NodeId, SolveLimits,
                     check_budget, check_deadline, coerce_limits, finite_float)
from .game import (InfoSetKey, SimultaneousExtensiveGame, Transition, begin_node, call_step_joint,
                   infoset_key)
from .matrix import uniform


@dataclass
class _SampleInfoTable:
    regrets: dict[ActionId, float] = field(default_factory=dict)
    strategy_sum: dict[ActionId, float] = field(default_factory=dict)


@dataclass(frozen=True)
class MCCFRResult:
    average_strategy: Mapping[InfoSetKey, Mapping[ActionId, float]]
    current_strategy: Mapping[InfoSetKey, Mapping[ActionId, float]]
    root_p1_strategy: Mapping[ActionId, float]
    root_p2_strategy: Mapping[ActionId, float]
    iterations: int
    simulator_calls: int
    complete: bool
    termination: str


def _records_for(game: SimultaneousExtensiveGame, node_id: NodeId, player: int) -> tuple[ActionRecord, ...]:
    provider = getattr(game, "action_records", None)
    if callable(provider):
        records = tuple(provider(node_id, player))
        if records:
            return tuple(sorted(records, key=lambda record: record.action_id))
    return action_records(game.actions(node_id, player))


class ExternalSamplingMCCFR:
    """External sampling with one alternating traverser per iteration.

    At a simultaneous node the opponent action is sampled once and reused for
    every traverser action.  This is the direct simultaneous analogue of
    serializing P1 then an unobserving P2 infoset.
    """

    def __init__(self, game: SimultaneousExtensiveGame, *, seed: int | None = None,
                 limits: SolveLimits | Mapping[str, Any] | Any | None = None) -> None:
        self.game = game
        bound = coerce_limits(limits)
        self.limits = bound if seed is None else SolveLimits(**{**bound.__dict__, "seed": int(seed)})
        self.rng = random.Random(int(self.limits.seed))
        self.tables: dict[InfoSetKey, _SampleInfoTable] = {}
        self.iterations = 0
        self.simulator_calls = 0
        self._joint_cache: dict[tuple[bytes, ActionId, ActionId], Transition] = {}
        self._chance_cache: dict[tuple[bytes, ActionId], Transition] = {}
        self._iteration_strategy: dict[InfoSetKey, tuple[tuple[ActionId, ...], tuple[float, ...]]] = {}
        self._pending_regret: dict[InfoSetKey, dict[ActionId, float]] = {}
        self._pending_average: dict[InfoSetKey, dict[ActionId, float]] = {}

    @property
    def regrets(self) -> Mapping[InfoSetKey, Mapping[ActionId, float]]:
        return {key: dict(table.regrets) for key, table in self.tables.items()}

    def iterate(self, traverser: int | None = None) -> int:
        """Run one sampled traversal and return its player number (1 or 2)."""

        if traverser is None:
            traverser = 1 if self.iterations % 2 == 0 else 2
        if traverser not in (1, 2):
            raise ValueError("traverser is player 1 or 2")
        self._iteration_strategy = {}
        self._pending_regret = {}
        self._pending_average = {}
        try:
            self._traverse(begin_node(self.game), traverser, 1.0, 1.0, 1.0)
        except Exception:
            self._pending_regret = {}
            self._pending_average = {}
            raise
        self._commit()
        self.iterations += 1
        return traverser

    def run(self, iterations: int | None = None) -> MCCFRResult:
        target = max(0, int(self.limits.max_iterations if iterations is None else iterations))
        complete = True
        termination = "completed"
        while self.iterations < target:
            if self.limits.stopped():
                complete, termination = False, "deadline"
                break
            try:
                self.iterate()
            except DeadlineExceeded:
                complete, termination = False, "deadline"
                break
        if self.iterations != target:
            complete = False
            if termination == "completed":
                termination = "iteration-budget"
        root_p1, root_p2 = self.root_strategies(average=True)
        return MCCFRResult(
            average_strategy=self.average_strategy(), current_strategy=self.current_strategy(),
            root_p1_strategy=root_p1, root_p2_strategy=root_p2,
            iterations=self.iterations, simulator_calls=self.simulator_calls,
            complete=complete, termination=termination,
        )

    def _traverse(self, node_id: NodeId, traverser: int, reach_p1: float,
                  reach_p2: float, sampling_reach: float) -> float:
        self._check()
        if self.game.is_terminal(node_id):
            value = finite_float(self.game.terminal_utility(node_id), name="terminal utility")
            return value if traverser == 1 else -value
        if self._is_chance(node_id):
            return self._sample_chance(node_id, traverser, reach_p1, reach_p2, sampling_reach)

        rows = _records_for(self.game, node_id, 1)
        cols = _records_for(self.game, node_id, 2)
        if not rows or not cols:
            raise IncompleteGameError("sampled simultaneous node has an empty support")
        key1, key2 = infoset_key(self.game, node_id, 1), infoset_key(self.game, node_id, 2)
        sigma1, sigma2 = self._strategy(key1, rows), self._strategy(key2, cols)

        if traverser == 1:
            # P2 is the sampled opponent.  Its average mass is recorded once at
            # this public node, not once for each hidden P1 row.
            self._add_average(key2, cols, sigma2,
                              self._average_weight(reach_p2, sampling_reach))
            column = self._sample_index(sigma2)
            selected = cols[column]
            values = tuple(self._child_value(
                node_id, first, selected, traverser,
                reach_p1 * sigma1[index], reach_p2 * sigma2[column],
                sampling_reach * sigma2[column],
            ) for index, first in enumerate(rows))
            node_value = sum(sigma1[index] * values[index] for index in range(len(rows)))
            self._add_regret(key1, rows, (values[index] - node_value for index in range(len(rows))))
            return node_value

        # Symmetric P2 traverser branch: sample P1 once, expand every P2 action.
        self._add_average(key1, rows, sigma1,
                          self._average_weight(reach_p1, sampling_reach))
        row = self._sample_index(sigma1)
        selected = rows[row]
        values = tuple(self._child_value(
            node_id, selected, second, traverser,
            reach_p1 * sigma1[row], reach_p2 * sigma2[index],
            sampling_reach * sigma1[row],
        ) for index, second in enumerate(cols))
        node_value = sum(sigma2[index] * values[index] for index in range(len(cols)))
        self._add_regret(key2, cols, (values[index] - node_value for index in range(len(cols))))
        return node_value

    def _child_value(self, node_id: NodeId, first: ActionRecord, second: ActionRecord,
                     traverser: int, reach_p1: float, reach_p2: float,
                     sampling_reach: float) -> float:
        transition = self._joint_transition(node_id, first, second)
        if not transition.complete:
            raise IncompleteGameError("MCCFR encountered an incomplete joint cell")
        if transition.is_terminal:
            value = finite_float(transition.utility, name="terminal utility")
            return value if traverser == 1 else -value
        if transition.next_node is None:
            raise IncompleteGameError("nonterminal transition lacks next node")
        return self._traverse(transition.next_node, traverser, reach_p1, reach_p2, sampling_reach)

    def _is_chance(self, node_id: NodeId) -> bool:
        predicate = getattr(self.game, "is_chance", None)
        return bool(predicate(node_id)) if callable(predicate) else False

    def _sample_chance(self, node_id: NodeId, traverser: int, reach_p1: float,
                       reach_p2: float, sampling_reach: float) -> float:
        outcomes_fn = getattr(self.game, "chance_outcomes", None)
        if not callable(outcomes_fn):
            raise IncompleteGameError("chance node lacks chance_outcomes")
        outcomes = tuple(outcomes_fn(node_id))
        if not outcomes:
            raise IncompleteGameError("chance node has no outcomes")
        probabilities = tuple(finite_float(probability, name="chance probability")
                              for _, probability in outcomes)
        if any(probability < 0.0 for probability in probabilities) or abs(sum(probabilities) - 1.0) > 1.0e-10:
            raise ValueError("invalid chance distribution")
        index = self._sample_index(probabilities)
        transition = self._chance_transition(node_id, outcomes[index][0])
        if not transition.complete:
            raise IncompleteGameError("MCCFR encountered an incomplete chance cell")
        if transition.is_terminal:
            value = finite_float(transition.utility, name="terminal utility")
            return value if traverser == 1 else -value
        if transition.next_node is None:
            raise IncompleteGameError("nonterminal chance transition lacks next node")
        return self._traverse(transition.next_node, traverser, reach_p1, reach_p2,
                              sampling_reach * probabilities[index])

    def _table(self, key: InfoSetKey, records: Sequence[ActionRecord]) -> _SampleInfoTable:
        table = self.tables.setdefault(key, _SampleInfoTable())
        for record in records:
            table.regrets.setdefault(record.action_id, 0.0)
            table.strategy_sum.setdefault(record.action_id, 0.0)
        return table

    def _strategy(self, key: InfoSetKey, records: Sequence[ActionRecord]) -> tuple[float, ...]:
        ids = tuple(record.action_id for record in records)
        cached = self._iteration_strategy.get(key)
        if cached is not None:
            if cached[0] != ids:
                raise IncompleteGameError("one infoset exposed different supports in one MCCFR iteration")
            return cached[1]
        table = self._table(key, records)
        positives = tuple(max(0.0, table.regrets[action_id]) for action_id in ids)
        total = sum(positives)
        strategy = tuple(value / total for value in positives) if total > 0.0 else uniform(len(ids))
        self._iteration_strategy[key] = (ids, strategy)
        return strategy

    def _add_regret(self, key: InfoSetKey, records: Sequence[ActionRecord], deltas: Any) -> None:
        pending = self._pending_regret.setdefault(key, {})
        for record, delta in zip(records, deltas):
            pending[record.action_id] = pending.get(record.action_id, 0.0) + finite_float(
                delta, name="sampled regret")

    @staticmethod
    def _average_weight(own_reach: float, sampling_reach: float) -> float:
        """External-sampling realization weight for one sampled infoset visit.

        ``own_reach`` is the acting player's realization probability; the
        denominator is the probability of sampled opponent/chance prefixes.
        This keeps descendant average strategies unbiased instead of adding a
        bare policy vector at every sampled visit.
        """

        if sampling_reach <= 0.0:
            raise IncompleteGameError("sampled a zero-probability history")
        return finite_float(own_reach / sampling_reach, name="average realization weight")

    def _add_average(self, key: InfoSetKey, records: Sequence[ActionRecord], strategy: Sequence[float],
                     realization_weight: float) -> None:
        pending = self._pending_average.setdefault(key, {})
        for record, probability in zip(records, strategy):
            pending[record.action_id] = pending.get(record.action_id, 0.0) + realization_weight * finite_float(
                probability, name="strategy probability")

    def _commit(self) -> None:
        for key, changes in self._pending_regret.items():
            table = self.tables[key]
            for action_id, delta in changes.items():
                table.regrets[action_id] = table.regrets.get(action_id, 0.0) + delta
        for key, changes in self._pending_average.items():
            table = self.tables[key]
            for action_id, delta in changes.items():
                table.strategy_sum[action_id] = table.strategy_sum.get(action_id, 0.0) + delta

    def _sample_index(self, probabilities: Sequence[float]) -> int:
        target = self.rng.random()
        total = 0.0
        for index, probability in enumerate(probabilities):
            total += probability
            if target < total:
                return index
        return len(probabilities) - 1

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
            self.simulator_calls += 1
        self._check()
        if not isinstance(transition, Transition):
            raise TypeError("step_joint must return solvers.game.Transition")
        if transition.complete:
            self._joint_cache[key] = transition
        return transition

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
            raise TypeError("step_chance must return solvers.game.Transition")
        if transition.complete:
            self._chance_cache[key] = transition
        return transition

    def _strategy_from_table(self, key: InfoSetKey, records: Sequence[ActionRecord], *, average: bool) -> dict[ActionId, float]:
        table = self.tables.get(key)
        ids = tuple(record.action_id for record in records)
        if table is None:
            probabilities = uniform(len(ids))
        else:
            values = tuple(max(0.0, (table.strategy_sum if average else table.regrets).get(action_id, 0.0))
                           for action_id in ids)
            total = sum(values)
            probabilities = tuple(value / total for value in values) if total > 0.0 else uniform(len(ids))
        return {action_id: probability for action_id, probability in zip(ids, probabilities)}

    def root_strategies(self, *, average: bool = True) -> tuple[Mapping[ActionId, float], Mapping[ActionId, float]]:
        root = begin_node(self.game)
        if self.game.is_terminal(root) or self._is_chance(root):
            return {}, {}
        rows, cols = _records_for(self.game, root, 1), _records_for(self.game, root, 2)
        return (self._strategy_from_table(infoset_key(self.game, root, 1), rows, average=average),
                self._strategy_from_table(infoset_key(self.game, root, 2), cols, average=average))

    def average_strategy(self) -> Mapping[InfoSetKey, Mapping[ActionId, float]]:
        out: dict[InfoSetKey, Mapping[ActionId, float]] = {}
        for key, table in self.tables.items():
            ids = tuple(sorted(table.strategy_sum))
            total = sum(max(0.0, table.strategy_sum[action_id]) for action_id in ids)
            out[key] = ({action_id: max(0.0, table.strategy_sum[action_id]) / total for action_id in ids}
                        if total > 0.0 else {action_id: 1.0 / len(ids) for action_id in ids})
        return out

    def current_strategy(self) -> Mapping[InfoSetKey, Mapping[ActionId, float]]:
        out: dict[InfoSetKey, Mapping[ActionId, float]] = {}
        for key, table in self.tables.items():
            ids = tuple(sorted(table.regrets))
            total = sum(max(0.0, table.regrets[action_id]) for action_id in ids)
            out[key] = ({action_id: max(0.0, table.regrets[action_id]) / total for action_id in ids}
                        if total > 0.0 else {action_id: 1.0 / len(ids) for action_id in ids})
        return out


ExternalSamplingMCCFRSolver = ExternalSamplingMCCFR
MCCFR = ExternalSamplingMCCFR


def solve_external_sampling_mccfr(game: SimultaneousExtensiveGame, *, iterations: int = 10_000,
                                  seed: int = 0,
                                  limits: SolveLimits | Mapping[str, Any] | Any | None = None) -> MCCFRResult:
    solver = ExternalSamplingMCCFR(game, seed=seed, limits=limits)
    return solver.run(iterations)
