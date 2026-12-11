"""Deterministic external-sampling MCCFR over the public H3 tree.

At each simultaneous node the non-traverser action is sampled exactly once and
held fixed while every traverser action is expanded.  This is equivalent to a
P1 move followed by an unobserving P2 infoset, without ever exposing P1's
pending action in P2's key.  Transitions are queried lazily; no normal-form
payoff matrix is built.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import inspect
import random
from typing import Any, Mapping, Sequence

from .types import (
    ActionId,
    DeadlineExceeded,
    IncompleteGameError,
    InfoSetKey,
    SolveLimits,
    Transition,
    canonical_bytes,
    check_call_budget,
    check_deadline,
    finite,
    stable_digest,
)


@dataclass(frozen=True)
class _ActionRecord:
    action_id: ActionId
    action: Any


@dataclass
class _InfoTable:
    regrets: dict[ActionId, float] = field(default_factory=dict)
    strategy_sum: dict[ActionId, float] = field(default_factory=dict)
    visits: int = 0
    average_weight: float = 0.0
    average_visits: int = 0


@dataclass(frozen=True)
class MCCFRResult:
    average_strategy: Mapping[InfoSetKey, Mapping[ActionId, float]]
    average_weights: Mapping[InfoSetKey, float]
    average_visits: Mapping[InfoSetKey, int]
    current_strategy: Mapping[InfoSetKey, Mapping[ActionId, float]]
    root_p1_strategy: Mapping[ActionId, float]
    root_p2_strategy: Mapping[ActionId, float]
    iterations: int
    simulator_calls: int
    complete: bool
    termination: str
    seed: int


def _action_id(action: Any) -> ActionId:
    declared = getattr(action, "action_id", None)
    if isinstance(declared, bytes) and declared:
        return declared
    if isinstance(declared, str) and declared:
        try:
            return bytes.fromhex(declared)
        except ValueError:
            pass
    return stable_digest(action)


def _records(game: Any, node_id: Any, player: int) -> tuple[_ActionRecord, ...]:
    records = tuple(_ActionRecord(_action_id(action), action) for action in game.actions(node_id, player))
    records = tuple(sorted(records, key=lambda item: item.action_id))
    if len(records) != len({record.action_id for record in records}):
        raise IncompleteGameError("support contains duplicate stable action IDs")
    return records


def _begin(game: Any) -> Any:
    method = game.begin
    try:
        signature = inspect.signature(method)
        try:
            signature.bind()
        except TypeError:
            return method(getattr(game, "state", None))
    except (TypeError, ValueError):
        pass
    return method()


def _infoset(game: Any, node_id: Any, player: int) -> InfoSetKey:
    provider = getattr(game, "infoset_key", None)
    if callable(provider):
        key = provider(node_id, player)
        if not isinstance(key, InfoSetKey):
            raise TypeError("infoset_key must return res_mccfr_true.types.InfoSetKey")
        return key
    public = hashlib_sha256(_stable_public(game.public_key(node_id)))
    support = hashlib_sha256(_stable_public(game.support_version(node_id, player)))
    return InfoSetKey(public, int(player), support)


def _stable_public(value: Any) -> bytes:
    return value if isinstance(value, bytes) else canonical_bytes(value)


def hashlib_sha256(value: bytes) -> bytes:
    import hashlib
    return hashlib.sha256(value).digest()


def _uniform(count: int) -> tuple[float, ...]:
    if count <= 0:
        raise IncompleteGameError("empty action support")
    return (1.0 / count,) * count


def sampling_correction(own_reach: float, sampling_reach: float) -> float:
    """Unbiased average-policy realization weight at a sampled infoset.

    ``sampling_reach`` contains sampled opponent/chance prefixes, while
    ``own_reach`` is the acting player's behavioral reach.  Their ratio removes
    the sampled-prefix probability from the accumulator expectation.
    """

    own = finite(own_reach, "own reach")
    sampled = finite(sampling_reach, "sampling reach")
    if own < 0.0 or sampled <= 0.0:
        raise IncompleteGameError("invalid sampled realization reach")
    return finite(own / sampled, "sampling correction")


class ExternalSamplingMCCFR:
    """Alternating-traverser, atomic-iteration external-sampling MCCFR."""

    def __init__(self, game: Any, *, limits: SolveLimits | None = None, seed: int | None = None) -> None:
        self.game = game
        base = limits or SolveLimits()
        if seed is not None:
            base = SolveLimits(
                max_iterations=base.max_iterations,
                max_simulator_calls=base.max_simulator_calls,
                deadline=base.deadline,
                seed=int(seed),
                should_stop=base.should_stop,
                clock=base.clock,
            )
        self.limits = base
        self.rng = random.Random(int(base.seed))
        self.tables: dict[InfoSetKey, _InfoTable] = {}
        self.iterations = 0
        self.simulator_calls = 0
        self.last_trace: tuple[Mapping[str, Any], ...] = ()
        self._transition_cache: dict[tuple[bytes, ActionId, ActionId], Transition] = {}
        self._chance_cache: dict[tuple[bytes, ActionId], Transition] = {}
        self._iteration_strategy: dict[InfoSetKey, tuple[tuple[ActionId, ...], tuple[float, ...]]] = {}
        self._pending_regret: dict[InfoSetKey, dict[ActionId, float]] = {}
        self._pending_average: dict[InfoSetKey, dict[ActionId, float]] = {}
        self._pending_average_weight: dict[InfoSetKey, float] = {}
        self._pending_average_visits: dict[InfoSetKey, int] = {}
        self._pending_visits: dict[InfoSetKey, int] = {}
        self._trace: list[Mapping[str, Any]] = []

    def _table(self, key: InfoSetKey, records: Sequence[_ActionRecord]) -> _InfoTable:
        table = self.tables.setdefault(key, _InfoTable())
        for record in records:
            table.regrets.setdefault(record.action_id, 0.0)
            table.strategy_sum.setdefault(record.action_id, 0.0)
        return table

    def _strategy(self, key: InfoSetKey, records: Sequence[_ActionRecord]) -> tuple[float, ...]:
        ids = tuple(record.action_id for record in records)
        cached = self._iteration_strategy.get(key)
        if cached is not None:
            if cached[0] != ids:
                raise IncompleteGameError("one infoset exposed different supports in one iteration")
            return cached[1]
        table = self._table(key, records)
        positives = tuple(max(0.0, finite(table.regrets[action_id], "regret")) for action_id in ids)
        total = sum(positives)
        strategy = tuple(value / total for value in positives) if total > 0.0 else _uniform(len(ids))
        self._iteration_strategy[key] = (ids, strategy)
        return strategy

    def _sample_index(self, probabilities: Sequence[float]) -> int:
        if not probabilities:
            raise IncompleteGameError("cannot sample an empty distribution")
        target = self.rng.random()
        cumulative = 0.0
        for index, probability in enumerate(probabilities):
            value = finite(probability, "sample probability")
            if value < 0.0:
                raise ValueError("sample probability is negative")
            cumulative += value
            if target < cumulative:
                return index
        if abs(cumulative - 1.0) > 1.0e-9:
            raise ValueError("sample distribution does not sum to one")
        return len(probabilities) - 1

    def _add_regret(self, key: InfoSetKey, records: Sequence[_ActionRecord], deltas: Sequence[float]) -> None:
        pending = self._pending_regret.setdefault(key, {})
        for record, delta in zip(records, deltas):
            pending[record.action_id] = pending.get(record.action_id, 0.0) + finite(delta, "sampled regret")
        self._pending_visits[key] = self._pending_visits.get(key, 0) + 1

    def _add_average(
        self,
        key: InfoSetKey,
        records: Sequence[_ActionRecord],
        strategy: Sequence[float],
        own_reach: float,
        sampling_reach: float,
    ) -> None:
        correction = sampling_correction(own_reach, sampling_reach)
        pending = self._pending_average.setdefault(key, {})
        for record, probability in zip(records, strategy):
            pending[record.action_id] = pending.get(record.action_id, 0.0) + correction * finite(
                probability, "strategy probability",
            )
        self._pending_average_weight[key] = self._pending_average_weight.get(key, 0.0) + correction
        self._pending_average_visits[key] = self._pending_average_visits.get(key, 0) + 1
        self._pending_visits[key] = self._pending_visits.get(key, 0) + 1
        self._trace.append({
            "event": "average",
            "player": key.player,
            "own_reach": own_reach,
            "sampling_reach": sampling_reach,
            "correction": correction,
        })

    def _commit(self) -> None:
        for key, changes in self._pending_regret.items():
            table = self.tables[key]
            for action_id, delta in changes.items():
                table.regrets[action_id] = table.regrets.get(action_id, 0.0) + delta
        for key, changes in self._pending_average.items():
            table = self.tables[key]
            for action_id, delta in changes.items():
                table.strategy_sum[action_id] = table.strategy_sum.get(action_id, 0.0) + delta
        for key, weight in self._pending_average_weight.items():
            self.tables[key].average_weight += finite(weight, "average accumulation weight")
        for key, visits in self._pending_average_visits.items():
            self.tables[key].average_visits += visits
        for key, visits in self._pending_visits.items():
            self.tables[key].visits += visits

    def iterate(self, traverser: int | None = None) -> int:
        if traverser is None:
            traverser = 1 if self.iterations % 2 == 0 else 2
        if traverser not in (1, 2):
            raise ValueError("traverser must be player 1 or 2")
        check_deadline(self.limits)
        self._iteration_strategy = {}
        self._pending_regret = {}
        self._pending_average = {}
        self._pending_average_weight = {}
        self._pending_average_visits = {}
        self._pending_visits = {}
        self._trace = []
        try:
            self._traverse(_begin(self.game), traverser, 1.0, 1.0, 1.0)
        except BaseException:
            # A partial traversal must not contaminate regrets or the average.
            self._pending_regret = {}
            self._pending_average = {}
            self._pending_average_weight = {}
            self._pending_average_visits = {}
            self._pending_visits = {}
            self._trace = []
            raise
        self._commit()
        self.iterations += 1
        self.last_trace = tuple(self._trace)
        return traverser

    def _traverse(
        self,
        node_id: Any,
        traverser: int,
        reach_p1: float,
        reach_p2: float,
        sampling_reach: float,
    ) -> float:
        check_deadline(self.limits)
        if self.game.is_terminal(node_id):
            value = finite(self.game.terminal_utility(node_id), "terminal utility")
            return value if traverser == 1 else -value
        if self._is_chance(node_id):
            return self._sample_chance(node_id, traverser, reach_p1, reach_p2, sampling_reach)

        rows, cols = _records(self.game, node_id, 1), _records(self.game, node_id, 2)
        if not rows or not cols:
            raise IncompleteGameError("simultaneous node has an empty support")
        key1, key2 = _infoset(self.game, node_id, 1), _infoset(self.game, node_id, 2)
        sigma1, sigma2 = self._strategy(key1, rows), self._strategy(key2, cols)

        if traverser == 1:
            # P2 is sampled once.  P1 rows are all evaluated against this same
            # hidden column, preserving the simultaneous information structure.
            self._add_average(key2, cols, sigma2, reach_p2, sampling_reach)
            column = self._sample_index(sigma2)
            selected = cols[column]
            values = tuple(self._child_value(
                node_id, row, selected, traverser,
                reach_p1 * sigma1[index],
                reach_p2 * sigma2[column],
                sampling_reach * sigma2[column],
            ) for index, row in enumerate(rows))
            node_value = sum(probability * value for probability, value in zip(sigma1, values))
            self._add_regret(key1, rows, tuple(value - node_value for value in values))
            return finite(node_value, "sampled node value")

        self._add_average(key1, rows, sigma1, reach_p1, sampling_reach)
        row_index = self._sample_index(sigma1)
        selected = rows[row_index]
        values = tuple(self._child_value(
            node_id, selected, column, traverser,
            reach_p1 * sigma1[row_index],
            reach_p2 * sigma2[index],
            sampling_reach * sigma1[row_index],
        ) for index, column in enumerate(cols))
        node_value = sum(probability * value for probability, value in zip(sigma2, values))
        self._add_regret(key2, cols, tuple(value - node_value for value in values))
        return finite(node_value, "sampled node value")

    def _child_value(
        self,
        node_id: Any,
        first: _ActionRecord,
        second: _ActionRecord,
        traverser: int,
        reach_p1: float,
        reach_p2: float,
        sampling_reach: float,
    ) -> float:
        transition = self._joint_transition(node_id, first, second)
        if not transition.complete:
            raise IncompleteGameError("MCCFR encountered an incomplete joint transition")
        if transition.is_terminal:
            value = finite(transition.utility, "transition utility")
            return value if traverser == 1 else -value
        if transition.next_node is None:
            raise IncompleteGameError("complete nonterminal transition lacks a child")
        return self._traverse(transition.next_node, traverser, reach_p1, reach_p2, sampling_reach)

    def _joint_transition(self, node_id: Any, first: _ActionRecord, second: _ActionRecord) -> Transition:
        key = (stable_digest(node_id), first.action_id, second.action_id)
        cached = self._transition_cache.get(key)
        if cached is not None:
            return cached
        check_call_budget(self.limits, self.simulator_calls)
        try:
            result = self.game.step_joint(node_id, first.action, second.action)
        finally:
            self.simulator_calls += 1
        check_deadline(self.limits)
        if not isinstance(result, Transition):
            raise TypeError("step_joint must return res_mccfr_true.types.Transition")
        if result.complete:
            self._transition_cache[key] = result
        return result

    def _is_chance(self, node_id: Any) -> bool:
        predicate = getattr(self.game, "is_chance", None)
        return bool(predicate(node_id)) if callable(predicate) else False

    def _sample_chance(
        self,
        node_id: Any,
        traverser: int,
        reach_p1: float,
        reach_p2: float,
        sampling_reach: float,
    ) -> float:
        outcomes_fn = getattr(self.game, "chance_outcomes", None)
        if not callable(outcomes_fn):
            raise IncompleteGameError("chance node lacks outcomes")
        outcomes = tuple(outcomes_fn(node_id))
        if not outcomes:
            raise IncompleteGameError("chance node has no outcomes")
        probabilities = tuple(finite(probability, "chance probability") for _, probability in outcomes)
        if any(probability < 0.0 for probability in probabilities) or abs(sum(probabilities) - 1.0) > 1.0e-10:
            raise ValueError("invalid chance distribution")
        index = self._sample_index(probabilities)
        action, probability = outcomes[index][0], probabilities[index]
        record = _ActionRecord(_action_id(action), action)
        key = (stable_digest(node_id), record.action_id)
        transition = self._chance_cache.get(key)
        if transition is None:
            check_call_budget(self.limits, self.simulator_calls)
            try:
                transition = self.game.step_chance(node_id, action)
            finally:
                self.simulator_calls += 1
            check_deadline(self.limits)
            if not isinstance(transition, Transition):
                raise TypeError("step_chance must return res_mccfr_true.types.Transition")
            if transition.complete:
                self._chance_cache[key] = transition
        if not transition.complete:
            raise IncompleteGameError("incomplete sampled chance transition")
        if transition.is_terminal:
            value = finite(transition.utility, "chance terminal utility")
            return value if traverser == 1 else -value
        if transition.next_node is None:
            raise IncompleteGameError("chance transition lacks child")
        return self._traverse(
            transition.next_node, traverser, reach_p1, reach_p2,
            sampling_reach * probability,
        )

    @staticmethod
    def _normalized(values: Mapping[ActionId, float], ids: Sequence[ActionId]) -> Mapping[ActionId, float]:
        nonnegative = tuple(max(0.0, finite(values.get(action_id, 0.0))) for action_id in ids)
        total = sum(nonnegative)
        probabilities = tuple(value / total for value in nonnegative) if total > 0.0 else _uniform(len(ids))
        return {action_id: probability for action_id, probability in zip(ids, probabilities)}

    def average_strategy(self) -> Mapping[InfoSetKey, Mapping[ActionId, float]]:
        result = {}
        for key, table in sorted(self.tables.items(), key=lambda item: item[0]):
            ids = tuple(sorted(table.strategy_sum))
            mass = sum(max(0.0, finite(table.strategy_sum.get(action_id, 0.0))) for action_id in ids)
            if table.average_weight <= 0.0 or table.average_visits <= 0 or mass <= 0.0:
                continue
            result[key] = self._normalized(table.strategy_sum, ids)
        return result

    def average_weights(self) -> Mapping[InfoSetKey, float]:
        return {
            key: finite(table.average_weight, "average accumulation weight")
            for key, table in sorted(self.tables.items(), key=lambda item: item[0])
        }

    def average_visits(self) -> Mapping[InfoSetKey, int]:
        return {
            key: max(0, int(table.average_visits))
            for key, table in sorted(self.tables.items(), key=lambda item: item[0])
        }

    def current_strategy(self) -> Mapping[InfoSetKey, Mapping[ActionId, float]]:
        return {
            key: self._normalized(table.regrets, tuple(sorted(table.regrets)))
            for key, table in sorted(self.tables.items(), key=lambda item: item[0])
        }

    def root_strategies(self, *, average: bool = True) -> tuple[Mapping[ActionId, float], Mapping[ActionId, float]]:
        root = _begin(self.game)
        if self.game.is_terminal(root) or self._is_chance(root):
            return {}, {}
        result = []
        for player in (1, 2):
            records = _records(self.game, root, player)
            key = _infoset(self.game, root, player)
            table = self.tables.get(key)
            source = {} if table is None else (table.strategy_sum if average else table.regrets)
            if average and (
                table is None or table.average_weight <= 0.0 or table.average_visits <= 0
                or sum(max(0.0, finite(value)) for value in source.values()) <= 0.0
            ):
                result.append({})
            else:
                result.append(self._normalized(source, tuple(record.action_id for record in records)))
        return result[0], result[1]

    def run(self, iterations: int | None = None) -> MCCFRResult:
        target = max(0, int(self.limits.max_iterations if iterations is None else iterations))
        complete, termination = True, "completed"
        while self.iterations < target:
            if self.limits.stopped():
                complete, termination = False, "deadline"
                break
            try:
                self.iterate()
            except DeadlineExceeded:
                complete, termination = False, "deadline-or-call-budget"
                break
        if self.iterations != target:
            complete = False
        root1, root2 = self.root_strategies(average=True)
        return MCCFRResult(
            average_strategy=self.average_strategy(),
            average_weights=self.average_weights(),
            average_visits=self.average_visits(),
            current_strategy=self.current_strategy(),
            root_p1_strategy=root1,
            root_p2_strategy=root2,
            iterations=self.iterations,
            simulator_calls=self.simulator_calls,
            complete=complete,
            termination=termination,
            seed=int(self.limits.seed),
        )


__all__ = ["ExternalSamplingMCCFR", "MCCFRResult", "sampling_correction"]
