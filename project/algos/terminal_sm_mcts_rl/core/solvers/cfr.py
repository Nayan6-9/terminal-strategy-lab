"""Full-tree CFR variants over frozen simultaneous public-state trees.

This is intentionally a restricted-tree solver, not a call into a root/full-game
CFR implementation.  It owns the simultaneous serialization itself so P2's
single information set aggregates all hidden P1 actions exactly once per public
node and iteration.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
import math
from typing import Any, Mapping, Sequence

from .actions import ActionRecord, action_records, canonical_object_bytes, resolve_action_id
from .common import (ActionId, DeadlineExceeded, IncompleteGameError, NodeId, SolveLimits,
                     SolverResult, check_budget, check_deadline, coerce_limits, finite_float)
from .game import (InfoSetKey, SimultaneousExtensiveGame, Transition, begin_node, call_step_joint,
                   infoset_key)
from .matrix import select_action, uniform
from .oracle import RecursiveMatrixNashOracle


@dataclass
class _InfoTable:
    regrets: dict[ActionId, float] = field(default_factory=dict)
    strategy_sum: dict[ActionId, float] = field(default_factory=dict)
    # Last global DCFR post-update discount applied to this infoset.
    last_discount: int = 0


@dataclass(frozen=True)
class FullTreeCFRResult:
    average_strategy: Mapping[InfoSetKey, Mapping[ActionId, float]]
    current_strategy: Mapping[InfoSetKey, Mapping[ActionId, float]]
    root_p1_strategy: Mapping[ActionId, float]
    root_p2_strategy: Mapping[ActionId, float]
    value: float | None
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


class FullTreeCFR:
    """Synchronous full-tree RM/RM+/CFR+/LCFR/lazy-DCFR for frozen trees.

    Regret and average deltas are accumulated during an iteration and committed
    together at the end.  This is important for a shared P2 infoset: updating it
    while visiting every hidden P1 branch is an action-observation bug.
    """

    _PLUS = {"rm+", "rm_plus", "cfr+", "cfr_plus"}
    _KNOWN = {"rm", "regret_matching", "rm+", "rm_plus", "cfr+", "cfr_plus",
              "lcfr", "linear_cfr", "dcfr", "lazy_dcfr"}

    def __init__(self, game: SimultaneousExtensiveGame, *, variant: str = "cfr+",
                 limits: SolveLimits | Mapping[str, Any] | Any | None = None,
                 linear_averaging: bool = True,
                 dcfr: tuple[float, float, float] | None = None,
                 initial_simulator_calls: int = 0,
                 preloaded_joint_transitions: Mapping[tuple[bytes, ActionId, ActionId], Transition] | None = None) -> None:
        self.game = game
        self.variant = str(variant).lower().replace(" ", "")
        if self.variant == "lazy_dcfr":
            self.variant = "dcfr"
        if self.variant not in self._KNOWN:
            raise ValueError(f"unsupported CFR variant {variant!r}")
        bound = coerce_limits(limits)
        if dcfr is not None:
            if len(dcfr) != 3:
                raise ValueError("dcfr must be (alpha, beta, gamma)")
            bound = replace(bound, dcfr_alpha=float(dcfr[0]), dcfr_beta=float(dcfr[1]),
                            dcfr_gamma=float(dcfr[2]))
        self.limits = bound
        self.linear_averaging = bool(linear_averaging)
        self.tables: dict[InfoSetKey, _InfoTable] = {}
        self.iterations = 0
        self.simulator_calls = max(0, int(initial_simulator_calls))
        self._joint_cache: dict[tuple[bytes, ActionId, ActionId], Transition] = dict(
            preloaded_joint_transitions or {})
        self._chance_cache: dict[tuple[bytes, ActionId], Transition] = {}
        self._iteration_strategy: dict[InfoSetKey, tuple[tuple[ActionId, ...], tuple[float, ...]]] = {}
        self._pending_regret: dict[InfoSetKey, dict[ActionId, float]] = {}
        self._pending_average: dict[InfoSetKey, dict[ActionId, float]] = {}
        self._touched: set[InfoSetKey] = set()
        self._last_value: float | None = None

    @property
    def regrets(self) -> Mapping[InfoSetKey, Mapping[ActionId, float]]:
        return {key: dict(table.regrets) for key, table in self.tables.items()}

    @property
    def strategy_sums(self) -> Mapping[InfoSetKey, Mapping[ActionId, float]]:
        return {key: dict(table.strategy_sum) for key, table in self.tables.items()}

    def iterate(self) -> float:
        """Run one atomic iteration; deadline errors leave no pending updates."""

        target_t = self.iterations + 1
        self._iteration_strategy = {}
        self._pending_regret = {}
        self._pending_average = {}
        self._touched = set()
        try:
            value = self._traverse(begin_node(self.game), 1.0, 1.0, 1.0, target_t)
        except Exception:
            self._pending_regret = {}
            self._pending_average = {}
            raise
        self._commit(target_t)
        self.iterations = target_t
        self._last_value = value
        return value

    def run(self, iterations: int | None = None) -> FullTreeCFRResult:
        target = int(self.limits.max_iterations if iterations is None else iterations)
        target = max(0, target)
        complete = True
        termination = "completed"
        while self.iterations < target:
            if self.limits.stopped():
                complete = False
                termination = "deadline"
                break
            try:
                self.iterate()
            except DeadlineExceeded:
                complete = False
                termination = "deadline"
                break
        if complete and self.iterations != target:
            complete = False
            termination = "iteration-budget"
        if complete:
            self._flush_dcfr(self.iterations)
        root_p1, root_p2 = self.root_strategies(average=True)
        value: float | None = None
        if complete and self.iterations > 0:
            try:
                value = self.evaluate_average_profile()
            except DeadlineExceeded:
                complete = False
                termination = "deadline-during-evaluation"
                value = None
        return FullTreeCFRResult(
            average_strategy=self.average_strategy(),
            current_strategy=self.current_strategy(),
            root_p1_strategy=root_p1,
            root_p2_strategy=root_p2,
            value=value,
            iterations=self.iterations,
            simulator_calls=self.simulator_calls,
            complete=complete,
            termination=termination,
        )

    def _traverse(self, node_id: NodeId, reach_p1: float, reach_p2: float,
                  reach_chance: float, t: int) -> float:
        self._check()
        if self.game.is_terminal(node_id):
            return finite_float(self.game.terminal_utility(node_id), name="terminal utility")
        if self._is_chance(node_id):
            return self._traverse_chance(node_id, reach_p1, reach_p2, reach_chance, t)

        p1_records = _records_for(self.game, node_id, 1)
        p2_records = _records_for(self.game, node_id, 2)
        if not p1_records or not p2_records:
            raise IncompleteGameError("frozen simultaneous node has an empty support")
        key_p1 = infoset_key(self.game, node_id, 1)
        # The construction below intentionally knows no P1 action until after
        # P2's strategy has been fetched from this one public key.
        key_p2 = infoset_key(self.game, node_id, 2)
        sigma_p1 = self._strategy(key_p1, p1_records, t)
        sigma_p2 = self._strategy(key_p2, p2_records, t)

        cells: list[list[float]] = []
        for p1_index, first in enumerate(p1_records):
            row: list[float] = []
            for p2_index, second in enumerate(p2_records):
                transition = self._joint_transition(node_id, first, second)
                if not transition.complete:
                    raise IncompleteGameError("frozen tree contains an incomplete joint cell")
                if transition.is_terminal:
                    child_value = finite_float(transition.utility, name="terminal utility")
                else:
                    if transition.next_node is None:
                        raise IncompleteGameError("nonterminal transition lacks a next node")
                    child_value = self._traverse(
                        transition.next_node,
                        reach_p1 * sigma_p1[p1_index],
                        reach_p2 * sigma_p2[p2_index],
                        reach_chance,
                        t,
                    )
                row.append(child_value)
            cells.append(row)

        p1_values = tuple(sum(cells[row][column] * sigma_p2[column]
                              for column in range(len(p2_records)))
                          for row in range(len(p1_records)))
        node_value = sum(sigma_p1[row] * p1_values[row] for row in range(len(p1_records)))
        p1_cf = reach_p2 * reach_chance
        self._add_regrets(key_p1, p1_records,
                          (p1_cf * (p1_values[index] - node_value)
                           for index in range(len(p1_records))))
        self._add_average(key_p1, p1_records, sigma_p1, reach_p1, t)

        # A P2 information set contains the branches created by every hidden
        # P1 action.  Aggregate its counterfactual action values *before* one
        # regret/average update.  Updating inside the row loop leaks the action.
        p2_values = tuple(
            sum(reach_p1 * sigma_p1[row] * reach_chance * (-cells[row][column])
                for row in range(len(p1_records)))
            for column in range(len(p2_records))
        )
        p2_node_value = sum(sigma_p2[index] * p2_values[index] for index in range(len(p2_records)))
        self._add_regrets(key_p2, p2_records,
                          (p2_values[index] - p2_node_value for index in range(len(p2_records))))
        # Deliberately once per public node; do not multiply it by rows.
        self._add_average(key_p2, p2_records, sigma_p2, reach_p2, t)
        return node_value

    def _is_chance(self, node_id: NodeId) -> bool:
        predicate = getattr(self.game, "is_chance", None)
        return bool(predicate(node_id)) if callable(predicate) else False

    def _traverse_chance(self, node_id: NodeId, reach_p1: float, reach_p2: float,
                         reach_chance: float, t: int) -> float:
        outcomes_fn = getattr(self.game, "chance_outcomes", None)
        if not callable(outcomes_fn):
            raise IncompleteGameError("chance node lacks chance_outcomes")
        total_probability = 0.0
        value = 0.0
        for action, probability in tuple(outcomes_fn(node_id)):
            probability = finite_float(probability, name="chance probability")
            if probability < 0.0:
                raise ValueError("chance probability cannot be negative")
            total_probability += probability
            transition = self._chance_transition(node_id, action)
            if not transition.complete:
                raise IncompleteGameError("frozen tree contains an incomplete chance cell")
            if transition.is_terminal:
                child_value = finite_float(transition.utility, name="terminal utility")
            else:
                if transition.next_node is None:
                    raise IncompleteGameError("nonterminal chance transition lacks a next node")
                child_value = self._traverse(transition.next_node, reach_p1, reach_p2,
                                             reach_chance * probability, t)
            value += probability * child_value
        if abs(total_probability - 1.0) > 1.0e-10:
            raise ValueError("chance probabilities must sum to one")
        return value

    def _check(self) -> None:
        check_deadline(self.limits)

    def _joint_transition(self, node_id: NodeId, first: ActionRecord,
                          second: ActionRecord) -> Transition:
        cache_key = (canonical_object_bytes(node_id), first.action_id, second.action_id)
        cached = self._joint_cache.get(cache_key)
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
            self._joint_cache[cache_key] = transition
        return transition

    def _chance_transition(self, node_id: NodeId, action: Any) -> Transition:
        record = action_records((action,))[0]
        cache_key = (canonical_object_bytes(node_id), record.action_id)
        cached = self._chance_cache.get(cache_key)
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
            self._chance_cache[cache_key] = transition
        return transition

    def _table(self, key: InfoSetKey, records: Sequence[ActionRecord], t: int) -> _InfoTable:
        table = self.tables.setdefault(key, _InfoTable())
        if self.variant == "dcfr":
            # Make this sparse table exactly represent eager post-update
            # discounts through t-1 before reading its iteration-t strategy.
            self._apply_missed_discount(table, table.last_discount + 1, t - 1)
            table.last_discount = max(table.last_discount, t - 1)
        for record in records:
            table.regrets.setdefault(record.action_id, 0.0)
            table.strategy_sum.setdefault(record.action_id, 0.0)
        self._touched.add(key)
        return table

    def _strategy(self, key: InfoSetKey, records: Sequence[ActionRecord], t: int) -> tuple[float, ...]:
        ids = tuple(record.action_id for record in records)
        existing = self._iteration_strategy.get(key)
        if existing is not None:
            if existing[0] != ids:
                raise IncompleteGameError("one infoset exposed different action supports in one iteration")
            return existing[1]
        table = self._table(key, records, t)
        positives = tuple(max(0.0, table.regrets[action_id]) for action_id in ids)
        total = sum(positives)
        strategy = tuple(value / total for value in positives) if total > 0.0 else uniform(len(ids))
        self._iteration_strategy[key] = (ids, strategy)
        return strategy

    def _add_regrets(self, key: InfoSetKey, records: Sequence[ActionRecord], deltas: Any) -> None:
        pending = self._pending_regret.setdefault(key, {})
        weight = float(self.iterations + 1) if self.variant in {"lcfr", "linear_cfr"} else 1.0
        for record, delta in zip(records, deltas):
            pending[record.action_id] = pending.get(record.action_id, 0.0) + weight * finite_float(
                delta, name="counterfactual regret")

    def _add_average(self, key: InfoSetKey, records: Sequence[ActionRecord], strategy: Sequence[float],
                     own_reach: float, t: int) -> None:
        pending = self._pending_average.setdefault(key, {})
        if self.variant == "dcfr":
            weight = 1.0
        elif self.linear_averaging:
            weight = float(max(0, t - int(self.limits.average_delay)))
        else:
            weight = 1.0
        if weight <= 0.0:
            return
        for record, probability in zip(records, strategy):
            contribution = weight * own_reach * finite_float(probability, name="strategy probability")
            pending[record.action_id] = pending.get(record.action_id, 0.0) + contribution

    def _commit(self, t: int) -> None:
        all_keys = self._touched | set(self._pending_regret) | set(self._pending_average)
        for key in all_keys:
            table = self.tables[key]
            for action_id, delta in self._pending_regret.get(key, {}).items():
                updated = table.regrets.get(action_id, 0.0) + delta
                table.regrets[action_id] = max(0.0, updated) if self.variant in self._PLUS else updated
            for action_id, delta in self._pending_average.get(key, {}).items():
                table.strategy_sum[action_id] = table.strategy_sum.get(action_id, 0.0) + delta
            if self.variant == "dcfr":
                # Reference-compatible post-update DCFR: an iteration's new
                # values receive its factor, as they would under an eager sweep.
                self._apply_missed_discount(table, t, t)
                table.last_discount = t

    def _discount_factor(self, exponent: float, start: int, end: int) -> float:
        if end < start:
            return 1.0
        product = 1.0
        for step in range(max(1, start), end + 1):
            power = float(step) ** exponent
            product *= power / (power + 1.0)
        return product

    def _apply_missed_discount(self, table: _InfoTable, start: int, end: int) -> None:
        if end < start:
            return
        positive = self._discount_factor(float(self.limits.dcfr_alpha), start, end)
        negative = self._discount_factor(float(self.limits.dcfr_beta), start, end)
        average = self._average_discount_factor(start, end)
        for action_id, regret in tuple(table.regrets.items()):
            table.regrets[action_id] = regret * (positive if regret > 0.0 else negative)
        for action_id, total in tuple(table.strategy_sum.items()):
            table.strategy_sum[action_id] = total * average

    def _average_discount_factor(self, start: int, end: int) -> float:
        """Product of ``(k / (k + 1)) ** gamma`` for DCFR strategy sums."""

        if end < start:
            return 1.0
        gamma = float(self.limits.dcfr_gamma)
        product = 1.0
        for step in range(max(1, start), end + 1):
            product *= (float(step) / float(step + 1)) ** gamma
        return product

    def _flush_dcfr(self, t: int) -> None:
        if self.variant != "dcfr":
            return
        for table in self.tables.values():
            self._apply_missed_discount(table, table.last_discount + 1, t)
            table.last_discount = max(table.last_discount, t)

    def _strategy_from_table(self, key: InfoSetKey, records: Sequence[ActionRecord], *,
                             average: bool) -> dict[ActionId, float]:
        table = self.tables.get(key)
        ids = tuple(record.action_id for record in records)
        if table is None:
            return {action_id: probability for action_id, probability in zip(ids, uniform(len(ids)))}
        if average:
            totals = tuple(max(0.0, table.strategy_sum.get(action_id, 0.0)) for action_id in ids)
            sum_total = sum(totals)
            probabilities = (tuple(value / sum_total for value in totals)
                             if sum_total > 0.0 else uniform(len(ids)))
        else:
            positives = tuple(max(0.0, table.regrets.get(action_id, 0.0)) for action_id in ids)
            total = sum(positives)
            probabilities = (tuple(value / total for value in positives)
                             if total > 0.0 else uniform(len(ids)))
        return {action_id: probability for action_id, probability in zip(ids, probabilities)}

    def root_strategies(self, *, average: bool = True) -> tuple[Mapping[ActionId, float], Mapping[ActionId, float]]:
        root = begin_node(self.game)
        if self.game.is_terminal(root) or self._is_chance(root):
            return {}, {}
        one, two = _records_for(self.game, root, 1), _records_for(self.game, root, 2)
        return (self._strategy_from_table(infoset_key(self.game, root, 1), one, average=average),
                self._strategy_from_table(infoset_key(self.game, root, 2), two, average=average))

    def average_strategy(self) -> Mapping[InfoSetKey, Mapping[ActionId, float]]:
        out: dict[InfoSetKey, Mapping[ActionId, float]] = {}
        # Existing action IDs remain in an infoset's table even if a later
        # growing support removes them; the caller receives their stable mass.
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

    def evaluate_average_profile(self) -> float:
        """Evaluate the final behavioral average without changing regrets."""

        return self._evaluate(begin_node(self.game))

    def _evaluate(self, node_id: NodeId) -> float:
        self._check()
        if self.game.is_terminal(node_id):
            return finite_float(self.game.terminal_utility(node_id), name="terminal utility")
        if self._is_chance(node_id):
            outcomes_fn = getattr(self.game, "chance_outcomes", None)
            if not callable(outcomes_fn):
                raise IncompleteGameError("chance node lacks chance_outcomes")
            return sum(finite_float(probability, name="chance probability") * self._evaluate_transition(
                self._chance_transition(node_id, action))
                       for action, probability in tuple(outcomes_fn(node_id)))
        first, second = _records_for(self.game, node_id, 1), _records_for(self.game, node_id, 2)
        p1 = self._strategy_from_table(infoset_key(self.game, node_id, 1), first, average=True)
        p2 = self._strategy_from_table(infoset_key(self.game, node_id, 2), second, average=True)
        value = 0.0
        for row in first:
            for column in second:
                value += p1[row.action_id] * p2[column.action_id] * self._evaluate_transition(
                    self._joint_transition(node_id, row, column))
        return value

    def _evaluate_transition(self, transition: Transition) -> float:
        if not transition.complete:
            raise IncompleteGameError("cannot evaluate an incomplete transition")
        if transition.is_terminal:
            return finite_float(transition.utility, name="terminal utility")
        if transition.next_node is None:
            raise IncompleteGameError("nonterminal transition lacks a next node")
        return self._evaluate(transition.next_node)


class FullTreeCFRPlus(FullTreeCFR):
    def __init__(self, game: SimultaneousExtensiveGame, **kwargs: Any) -> None:
        kwargs.setdefault("variant", "cfr+")
        super().__init__(game, **kwargs)


CFRPlus = FullTreeCFRPlus


class LCFR(FullTreeCFR):
    def __init__(self, game: SimultaneousExtensiveGame, **kwargs: Any) -> None:
        kwargs.setdefault("variant", "lcfr")
        super().__init__(game, **kwargs)


class LazyDCFR(FullTreeCFR):
    """DCFR with per-infoset lazy catch-up, equivalent to eager post-discount."""

    def __init__(self, game: SimultaneousExtensiveGame, *, alpha: float = 1.5,
                 beta: float = 0.0, gamma: float = 2.0, **kwargs: Any) -> None:
        limits = coerce_limits(kwargs.pop("limits", None))
        kwargs["limits"] = replace(limits, dcfr_alpha=float(alpha), dcfr_beta=float(beta),
                                   dcfr_gamma=float(gamma))
        kwargs.setdefault("variant", "dcfr")
        super().__init__(game, **kwargs)


def _root_records(game: SimultaneousExtensiveGame) -> tuple[tuple[ActionRecord, ...], tuple[ActionRecord, ...]]:
    root = begin_node(game)
    if game.is_terminal(root):
        return (), ()
    return _records_for(game, root, 1), _records_for(game, root, 2)


def _safe_result(game: SimultaneousExtensiveGame, limits: SolveLimits, *, reason: str,
                 simulator_calls: int = 0) -> SolverResult:
    rows, cols = _root_records(game)
    if not rows:
        root = begin_node(game)
        value = finite_float(game.terminal_utility(root), name="terminal utility") if game.is_terminal(root) else None
        return SolverResult({}, {}, value, 0, simulator_calls, False, None,
                            {"fallback": True, "reason": reason}, reason)
    try:
        safe = resolve_action_id(limits.safe_action, rows) if limits.safe_action is not None else rows[0].action_id
    except KeyError:
        safe = rows[0].action_id
    p1 = {record.action_id: 1.0 if record.action_id == safe else 0.0 for record in rows}
    p2 = {record.action_id: probability for record, probability in zip(cols, uniform(len(cols)))}
    return SolverResult(
        p1_strategy=p1, p2_strategy=p2, value=None, iterations=0,
        simulator_calls=simulator_calls, complete=False, selected_action=safe,
        diagnostics={"fallback": True, "reason": reason, "root_support_complete": False},
        termination=reason,
    )


def solve_restricted_game(game: SimultaneousExtensiveGame,
                          limits: SolveLimits | Mapping[str, Any] | Any | None = None,
                          *, initial_simulator_calls: int = 0,
                          preloaded_joint_transitions: Mapping[tuple[bytes, ActionId, ActionId], Transition] | None = None) -> SolverResult:
    """Contract entry point: solve a complete frozen tree or return safe root action.

    Set ``limits.method`` to ``"exact"``, ``"oracle"``, or ``"d2"`` for the
    exhaustive recursive matrix oracle; normal operation uses full-tree CFR+.
    """

    bound = coerce_limits(limits)
    initial_calls = max(0, int(initial_simulator_calls))
    if bound.stopped():
        return _safe_result(game, bound, reason="deadline-before-restricted-solve",
                            simulator_calls=initial_calls)
    if (bound.max_simulator_calls is not None
            and initial_calls > int(bound.max_simulator_calls)):
        return _safe_result(game, bound, reason="simulator-call-budget-before-restricted-solve",
                            simulator_calls=initial_calls)
    if int(bound.max_iterations) <= 0 and str(bound.method).lower() not in {"exact", "oracle", "d2", "exact-d2"}:
        return _safe_result(game, bound, reason="zero-iteration-budget", simulator_calls=initial_calls)
    method = str(bound.method).lower()
    solver_calls = initial_calls
    try:
        if method in {"exact", "oracle", "d2", "exact-d2"}:
            oracle = RecursiveMatrixNashOracle(
                game, limits=bound, initial_simulator_calls=initial_calls,
                preloaded_joint_transitions=preloaded_joint_transitions,
            )
            exact = oracle.solve(depth=bound.target_depth)
            solver_calls = oracle.simulator_calls
            selected = select_action(exact.p1_strategy, seed=bound.seed, selection=bound.selection)
            return SolverResult(
                p1_strategy=exact.p1_strategy, p2_strategy=exact.p2_strategy,
                value=exact.value, iterations=0, simulator_calls=oracle.simulator_calls,
                complete=True, selected_action=selected,
                diagnostics={"nash_gap": exact.nash_gap, "lower_bound": exact.lower_bound,
                             "upper_bound": exact.upper_bound, "method": "exact-d2",
                             "root_support_complete": True},
                termination="completed",
            )
        trainer = FullTreeCFR(
            game, variant=bound.variant, limits=bound,
            initial_simulator_calls=initial_calls,
            preloaded_joint_transitions=preloaded_joint_transitions,
        )
        result = trainer.run(bound.max_iterations)
        solver_calls = trainer.simulator_calls
        if not result.complete:
            return _safe_result(game, bound, reason=result.termination,
                                simulator_calls=trainer.simulator_calls)
        selected = select_action(result.root_p1_strategy, seed=bound.seed, selection=bound.selection)
        return SolverResult(
            p1_strategy=result.root_p1_strategy, p2_strategy=result.root_p2_strategy,
            value=result.value, iterations=result.iterations,
            simulator_calls=result.simulator_calls, complete=True, selected_action=selected,
            diagnostics={"infosets": len(trainer.tables), "variant": trainer.variant,
                         "current_strategy": trainer.current_strategy(),
                         "root_support_complete": True},
            termination="completed",
        )
    except Exception as exc:
        # Preserve all calls already made before failure; callers need this to
        # make a subsequent deadline decision safely.
        if "oracle" in locals():
            solver_calls = oracle.simulator_calls
        if "trainer" in locals():
            solver_calls = trainer.simulator_calls
        return _safe_result(game, bound, reason=type(exc).__name__, simulator_calls=solver_calls)


# Explicit alternate spelling for callers that want to signal frozen-tree use.
solve_frozen_tree_cfr_plus = solve_restricted_game
