"""Deadline-safe growing-root scaffolding for restricted search-CFR.

The builder deliberately stages candidate additions and root cells off to the
side.  Only a fully evaluated Cartesian root support becomes a FrozenPublicTree
that a solver may consume.  Thus a missing cell can never silently look like a
zero payoff or replace the safe action.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping, Sequence

from .actions import ActionRecord, ActionRegistry, canonical_object_bytes
from .cfr import solve_restricted_game
from .common import ActionId, DeadlineExceeded, SolveLimits, SolverResult, check_budget, check_deadline, coerce_limits
from .game import FrozenPublicTree, Transition
from .matrix import uniform


@dataclass(frozen=True)
class RootBuild:
    tree: FrozenPublicTree | None
    p1_actions: tuple[ActionId, ...]
    p2_actions: tuple[ActionId, ...]
    safe_action: ActionId
    simulator_calls: int
    complete: bool
    reason: str
    roles: Mapping[ActionId, frozenset[str]]


def _as_transition(value: Any) -> Transition:
    if isinstance(value, Transition):
        return value
    if value is None:
        return Transition(complete=False)
    if isinstance(value, Mapping):
        return Transition(next_node=value.get("next_node", value.get("node")),
                          utility=value.get("utility", value.get("value")),
                          complete=bool(value.get("complete", True)),
                          metadata=value.get("metadata", {}))
    if isinstance(value, (int, float)):
        return Transition(utility=float(value))
    return Transition(next_node=value)


class GrowingTreeSearch:
    """Stage an anytime root expansion and solve only after it is complete.

    ``safe_action`` is installed at construction, before candidate generation.
    Roles such as ``hold`` and ``hard_policy`` union on canonical duplicates so
    they cannot accidentally create multiple mechanically identical rows.
    """

    def __init__(self, safe_action: Any, *, root_id: Any = "root", public_state: Any | None = None,
                 support_version: Any = 0, p1_actions: Iterable[Any] = (),
                 p2_actions: Iterable[Any] = ()) -> None:
        self.root_id = root_id
        self.public_state = root_id if public_state is None else public_state
        self.support_version = support_version
        self._p1_registry = ActionRegistry()
        self._p2_registry = ActionRegistry()
        self._roles: dict[ActionId, set[str]] = {}
        self._cells: dict[tuple[ActionId, ActionId], Transition] = {}
        self._published: FrozenPublicTree | None = None
        self._published_support: tuple[tuple[ActionId, ...], tuple[ActionId, ...]] | None = None
        self._published_calls = 0
        self._published_joint_cache: dict[tuple[bytes, ActionId, ActionId], Transition] = {}
        self._safe_record = self.add_root_action(safe_action, player=1, roles=("safe",))
        for action in p1_actions:
            self.add_root_action(action, player=1)
        for action in p2_actions:
            self.add_root_action(action, player=2)

    def add_root_action(self, action: Any, *, player: int, roles: Iterable[str] = ()) -> ActionRecord:
        if player not in (1, 2):
            raise ValueError("players are numbered 1 and 2")
        registry = self._p1_registry if player == 1 else self._p2_registry
        record = registry.add(action)
        if player == 1:
            role_set = self._roles.setdefault(record.action_id, set())
            role_set.update(str(role) for role in roles)
        self._published = None
        self._published_support = None
        self._published_calls = 0
        self._published_joint_cache = {}
        return record

    def add_candidates(self, *, p1_actions: Iterable[Any] = (), p2_actions: Iterable[Any] = (),
                       p1_roles: Mapping[Any, Iterable[str]] | None = None) -> None:
        for action in p1_actions:
            roles = () if p1_roles is None else p1_roles.get(action, ())
            self.add_root_action(action, player=1, roles=roles)
        for action in p2_actions:
            self.add_root_action(action, player=2)

    @property
    def p1_records(self) -> tuple[ActionRecord, ...]:
        return self._p1_registry.records()

    @property
    def p2_records(self) -> tuple[ActionRecord, ...]:
        return self._p2_registry.records()

    @property
    def safe_action_id(self) -> ActionId:
        return self._safe_record.action_id

    @property
    def roles(self) -> Mapping[ActionId, frozenset[str]]:
        return {action_id: frozenset(values) for action_id, values in self._roles.items()}

    def build_root(self, evaluator: Callable[[Any, Any], Any],
                   limits: SolveLimits | Mapping[str, Any] | Any | None = None) -> RootBuild:
        """Evaluate every staged root cell, publishing only an all-complete tree."""

        bound = coerce_limits(limits)
        rows, cols = self.p1_records, self.p2_records
        if not rows or not cols:
            return self._build_result(None, 0, False, "empty-root-support")
        staged: dict[tuple[ActionId, ActionId], Transition] = {}
        calls = 0
        try:
            for row in rows:
                for col in cols:
                    check_budget(bound, calls)
                    try:
                        outcome = evaluator(row.action, col.action)
                    finally:
                        calls += 1
                    # Check only time/cancellation after the call.  A final
                    # allowed simulator call may complete the final required cell.
                    check_deadline(bound)
                    transition = _as_transition(outcome)
                    if not transition.complete:
                        return self._build_result(None, calls, False, "incomplete-root-cell")
                    staged[(row.action_id, col.action_id)] = transition
        except DeadlineExceeded as exc:
            return self._build_result(None, calls, False, str(exc))
        except Exception as exc:
            return self._build_result(None, calls, False, type(exc).__name__)

        # The complete staged snapshot becomes immutable solver input in one
        # operation; no partial dictionary is ever attached to self._published.
        tree = FrozenPublicTree(self.root_id)
        tree.add_joint(self.root_id, tuple(record.action for record in rows),
                       tuple(record.action for record in cols), staged,
                       public_state=self.public_state, support_version=self.support_version)
        self._published = tree
        self._published_support = (tuple(record.action_id for record in rows),
                                   tuple(record.action_id for record in cols))
        self._published_calls = calls
        root_key = canonical_object_bytes(self.root_id)
        self._published_joint_cache = {
            (root_key, row_id, col_id): transition
            for (row_id, col_id), transition in staged.items()
        }
        return self._build_result(tree, calls, True, "completed")

    expand_root = build_root
    freeze_root = build_root

    def publish_complete_tree(self, tree: FrozenPublicTree) -> bool:
        """Publish a caller-built deeper tree only if its frozen root matches.

        Descendant completeness is still checked by ``solve_restricted_game``;
        a failed descendant cannot yield a non-safe root policy.
        """

        try:
            root = tree.begin()
            rows = tree.action_records(root, 1)
            cols = tree.action_records(root, 2)
        except Exception:
            return False
        expected = (tuple(record.action_id for record in self.p1_records),
                    tuple(record.action_id for record in self.p2_records))
        actual = (tuple(record.action_id for record in rows), tuple(record.action_id for record in cols))
        if actual != expected or not tree.root_support_complete():
            return False
        self._published = tree
        self._published_support = actual
        self._published_calls = 0
        root_key = canonical_object_bytes(root)
        self._published_joint_cache = {
            (root_key, row.action_id, col.action_id): tree.step_joint(root, row.action, col.action)
            for row in rows for col in cols
        }
        return True

    def solve(self, limits: SolveLimits | Mapping[str, Any] | Any | None = None) -> SolverResult:
        bound = coerce_limits(limits)
        if self._published is None:
            return self._safe_result(bound, "root-support-not-complete")
        # A candidate addition after publication invalidates the snapshot.
        current = (tuple(record.action_id for record in self.p1_records),
                   tuple(record.action_id for record in self.p2_records))
        if self._published_support != current:
            return self._safe_result(bound, "root-support-changed-after-freeze")
        if (bound.max_simulator_calls is not None
                and self._published_calls > int(bound.max_simulator_calls)):
            return self._safe_result(bound, "simulator-call-budget-before-search-solve",
                                     simulator_calls=self._published_calls)
        result = solve_restricted_game(
            self._published, bound,
            initial_simulator_calls=self._published_calls,
            preloaded_joint_transitions=self._published_joint_cache,
        )
        if not result.complete:
            return self._safe_result(bound, result.termination, simulator_calls=result.simulator_calls)
        return result

    def build_and_solve(self, evaluator: Callable[[Any, Any], Any],
                        limits: SolveLimits | Mapping[str, Any] | Any | None = None) -> SolverResult:
        build = self.build_root(evaluator, limits)
        if not build.complete:
            return self._safe_result(coerce_limits(limits), build.reason, simulator_calls=build.simulator_calls)
        return self.solve(limits)

    def _build_result(self, tree: FrozenPublicTree | None, calls: int, complete: bool, reason: str) -> RootBuild:
        return RootBuild(
            tree=tree,
            p1_actions=tuple(record.action_id for record in self.p1_records),
            p2_actions=tuple(record.action_id for record in self.p2_records),
            safe_action=self.safe_action_id,
            simulator_calls=calls,
            complete=complete,
            reason=reason,
            roles=self.roles,
        )

    def _safe_result(self, limits: SolveLimits, reason: str, *, simulator_calls: int = 0) -> SolverResult:
        rows, cols = self.p1_records, self.p2_records
        p1 = {record.action_id: 1.0 if record.action_id == self.safe_action_id else 0.0 for record in rows}
        p2 = {record.action_id: probability for record, probability in zip(cols, uniform(len(cols)))}
        return SolverResult(
            p1_strategy=p1, p2_strategy=p2, value=None, iterations=0,
            simulator_calls=simulator_calls, complete=False,
            selected_action=self.safe_action_id,
            diagnostics={"fallback": True, "reason": reason,
                         "root_support_complete": False, "roles": self.roles},
            termination=reason,
        )


DeadlineSafeGrowingTree = GrowingTreeSearch
SearchCFR = GrowingTreeSearch
