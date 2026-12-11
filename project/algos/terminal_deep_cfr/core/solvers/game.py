"""Frozen public-state trees and the explicit simultaneous-game boundary.

A deploy is never represented as a P2 node whose identity includes P1's
pending action.  Internally a solver may enumerate P1 then P2, but both P2
histories deliberately map to one ``InfoSetKey(public state, P2, support)``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import inspect
from typing import Any, Callable, Hashable, Mapping, Protocol, Sequence, runtime_checkable

from .actions import ActionRecord, action_records, canonical_object_bytes, resolve_action_id
from .common import ActionId, IncompleteGameError, NodeId, finite_float


@dataclass(frozen=True)
class InfoSetKey:
    """Stable behavioral information-set identity.

    ``public_state`` and ``support_version`` are canonical bytes.  There is no
    field for a hidden P1 action by design.
    """

    public_state: bytes
    player: int
    support_version: bytes


@dataclass(frozen=True)
class Transition:
    """One complete joint-action resolution or an explicitly incomplete cell."""

    next_node: NodeId | None = None
    utility: float | None = None
    complete: bool = True
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.utility is not None:
            object.__setattr__(self, "utility", finite_float(self.utility, name="terminal utility"))
        if self.complete and self.next_node is None and self.utility is None:
            raise ValueError("a complete transition needs next_node or terminal utility")
        if self.next_node is not None and self.utility is not None:
            raise ValueError("a transition cannot be terminal and nonterminal")

    @property
    def is_terminal(self) -> bool:
        return self.utility is not None


@runtime_checkable
class SimultaneousExtensiveGame(Protocol):
    """The solver's restricted-game protocol.

    ``actions(node, 2)`` is called on the original public node, before any P1
    action is passed to ``step_joint``.  Implementations that expose a P1-child
    API instead cannot safely satisfy this protocol.
    """

    def begin(self, state: Any | None = None) -> NodeId: ...
    def is_terminal(self, node_id: NodeId) -> bool: ...
    def terminal_utility(self, node_id: NodeId) -> float: ...
    def public_key(self, node_id: NodeId) -> Any: ...
    def support_version(self, node_id: NodeId, player: int) -> Any: ...
    def actions(self, node_id: NodeId, player: int) -> Sequence[Any]: ...
    def step_joint(self, node_id: NodeId, action_p1: Any, action_p2: Any,
                   cfg: Any | None = None) -> Transition: ...


def call_step_joint(game: SimultaneousExtensiveGame, node_id: NodeId, action_p1: Any,
                    action_p2: Any, cfg: Any | None = None) -> Transition:
    """Call either contract-shaped (four-argument) or minimal test game APIs.

    Inspecting bindability avoids catching an implementation's own TypeError and
    accidentally invoking a simulator twice.  Production games receive the
    contract's ``cfg`` argument; compact frozen/test games may omit it.
    """

    method = game.step_joint
    try:
        signature = inspect.signature(method)
        try:
            signature.bind(node_id, action_p1, action_p2, cfg)
        except TypeError:
            return method(node_id, action_p1, action_p2)
    except (TypeError, ValueError):
        # Builtins/callables without an inspectable signature follow contract.
        pass
    return method(node_id, action_p1, action_p2, cfg)


def begin_node(game: SimultaneousExtensiveGame, state: Any | None = None) -> NodeId:
    """Start a game supporting either ``begin()`` or contract ``begin(state)``."""

    method = game.begin
    supplied = state
    if supplied is None:
        supplied = getattr(game, "state", getattr(game, "root_state", None))
    try:
        signature = inspect.signature(method)
        try:
            signature.bind()
        except TypeError:
            return method(supplied)
    except (TypeError, ValueError):
        pass
    return method()


def infoset_key(game: SimultaneousExtensiveGame, node_id: NodeId, player: int,
                *, pending_p1_action: Any | None = None) -> InfoSetKey:
    """Build a public behavioral key; ``pending_p1_action`` is intentionally ignored."""

    del pending_p1_action
    if player not in (1, 2):
        raise ValueError("players are numbered 1 and 2")
    public = game.public_key(node_id)
    version = game.support_version(node_id, player)
    return InfoSetKey(canonical_object_bytes(public), player, canonical_object_bytes(version))


def p2_infoset_key(game: SimultaneousExtensiveGame, node_id: NodeId,
                   pending_p1_action: Any | None = None) -> InfoSetKey:
    """Convenience spelling used by hidden-action invariance tests/callers."""

    return infoset_key(game, node_id, 2, pending_p1_action=pending_p1_action)


def _normalize_transition(outcome: Any) -> Transition:
    if isinstance(outcome, Transition):
        return outcome
    if outcome is None:
        return Transition(complete=False)
    if isinstance(outcome, Mapping):
        return Transition(
            next_node=outcome.get("next_node", outcome.get("node")),
            utility=outcome.get("utility", outcome.get("value")),
            complete=bool(outcome.get("complete", True)),
            metadata=outcome.get("metadata", {}),
        )
    if isinstance(outcome, (int, float)):
        return Transition(utility=float(outcome))
    return Transition(next_node=outcome)


@dataclass(frozen=True)
class FrozenJointNode:
    node_id: NodeId
    public_state: Any
    support_version_value: Any
    p1_records: tuple[ActionRecord, ...]
    p2_records: tuple[ActionRecord, ...]
    transitions: Mapping[tuple[ActionId, ActionId], Transition]


@dataclass(frozen=True)
class FrozenChanceNode:
    node_id: NodeId
    public_state: Any
    outcomes: tuple[tuple[ActionRecord, float, Transition], ...]


class FrozenPublicTree:
    """In-memory finite public-state tree for exact and sampled restricted solves.

    ``add_joint`` accepts raw actions and raw-action-pair keys, but stores every
    support in action-hash order.  Pair semantics therefore survive arbitrary
    input permutations and Python hash randomization.
    """

    def __init__(self, root: NodeId | None = None) -> None:
        self.root = root
        self._terminals: dict[NodeId, float] = {}
        self._joint: dict[NodeId, FrozenJointNode] = {}
        self._chance: dict[NodeId, FrozenChanceNode] = {}

    def add_terminal(self, node_id: NodeId, utility: float) -> None:
        self._assert_new(node_id)
        self._terminals[node_id] = finite_float(utility, name="terminal utility")
        if self.root is None:
            self.root = node_id

    def add_joint(self, node_id: NodeId, p1_actions: Sequence[Any], p2_actions: Sequence[Any],
                  outcomes: Mapping[Any, Any] | Callable[[Any, Any], Any], *,
                  public_state: Any | None = None, support_version: Any = 0) -> None:
        self._assert_new(node_id)
        raw_p1 = tuple(p1_actions)
        raw_p2 = tuple(p2_actions)
        p1_records = action_records(raw_p1)
        p2_records = action_records(raw_p2)
        if not p1_records or not p2_records:
            raise ValueError("every simultaneous node needs a nonempty action support")
        if len(p1_records) != len(raw_p1) or len(p2_records) != len(raw_p2):
            raise ValueError("frozen supports cannot contain duplicate canonical actions")

        cells: dict[tuple[ActionId, ActionId], Transition] = {}
        for first in p1_records:
            for second in p2_records:
                outcome = self._lookup_outcome(outcomes, first, second)
                cells[(first.action_id, second.action_id)] = _normalize_transition(outcome)
        self._joint[node_id] = FrozenJointNode(
            node_id=node_id,
            public_state=node_id if public_state is None else public_state,
            support_version_value=support_version,
            p1_records=p1_records,
            p2_records=p2_records,
            transitions=cells,
        )
        if self.root is None:
            self.root = node_id

    def add_chance(self, node_id: NodeId, outcomes: Sequence[tuple[Any, float, Any]], *,
                   public_state: Any | None = None) -> None:
        """Add an optional explicit chance node for MCCFR/full-tree callers."""

        self._assert_new(node_id)
        raw = tuple(outcomes)
        records = action_records(tuple(item[0] for item in raw))
        if len(records) != len(raw) or not records:
            raise ValueError("chance outcomes need unique nonempty actions")
        raw_by_id = {action_records((item[0],))[0].action_id: item for item in raw}
        frozen: list[tuple[ActionRecord, float, Transition]] = []
        total = 0.0
        for record in records:
            _, probability, outcome = raw_by_id[record.action_id]
            probability = finite_float(probability, name="chance probability")
            if probability < 0.0:
                raise ValueError("chance probabilities cannot be negative")
            total += probability
            frozen.append((record, probability, _normalize_transition(outcome)))
        if abs(total - 1.0) > 1.0e-10:
            raise ValueError("chance probabilities must sum to one")
        self._chance[node_id] = FrozenChanceNode(
            node_id=node_id,
            public_state=node_id if public_state is None else public_state,
            outcomes=tuple(frozen),
        )
        if self.root is None:
            self.root = node_id

    def _assert_new(self, node_id: NodeId) -> None:
        if node_id in self._terminals or node_id in self._joint or node_id in self._chance:
            raise ValueError(f"duplicate frozen node {node_id!r}")

    @staticmethod
    def _lookup_outcome(outcomes: Mapping[Any, Any] | Callable[[Any, Any], Any],
                        first: ActionRecord, second: ActionRecord) -> Any:
        if callable(outcomes):
            return outcomes(first.action, second.action)
        for key in ((first.action, second.action), (first.action_id, second.action_id)):
            try:
                if key in outcomes:
                    return outcomes[key]
            except TypeError:
                # Unhashable raw actions can still be supplied through hash-ID keys.
                continue
        return None

    def begin(self, state: Any | None = None) -> NodeId:
        del state
        if self.root is None:
            raise ValueError("frozen tree has no root")
        return self.root

    def is_terminal(self, node_id: NodeId) -> bool:
        return node_id in self._terminals

    def terminal_utility(self, node_id: NodeId) -> float:
        try:
            return self._terminals[node_id]
        except KeyError as exc:
            raise ValueError(f"node {node_id!r} is not terminal") from exc

    def is_chance(self, node_id: NodeId) -> bool:
        return node_id in self._chance

    def chance_outcomes(self, node_id: NodeId) -> tuple[tuple[Any, float], ...]:
        try:
            return tuple((record.action, probability)
                         for record, probability, _ in self._chance[node_id].outcomes)
        except KeyError as exc:
            raise ValueError(f"node {node_id!r} is not a chance node") from exc

    def step_chance(self, node_id: NodeId, action: Any) -> Transition:
        try:
            node = self._chance[node_id]
        except KeyError as exc:
            raise ValueError(f"node {node_id!r} is not a chance node") from exc
        action_id = resolve_action_id(action, tuple(record for record, _, _ in node.outcomes))
        for record, _, transition in node.outcomes:
            if record.action_id == action_id:
                return transition
        raise AssertionError("resolved chance action disappeared")

    def public_key(self, node_id: NodeId) -> Any:
        if node_id in self._joint:
            return self._joint[node_id].public_state
        if node_id in self._chance:
            return self._chance[node_id].public_state
        if node_id in self._terminals:
            return ("terminal", node_id)
        raise KeyError(node_id)

    def support_version(self, node_id: NodeId, player: int) -> Any:
        if player not in (1, 2):
            raise ValueError("players are numbered 1 and 2")
        try:
            version = self._joint[node_id].support_version_value
        except KeyError as exc:
            raise ValueError(f"node {node_id!r} has no simultaneous support") from exc
        if isinstance(version, Mapping):
            return version.get(player, version.get(str(player), 0))
        if isinstance(version, tuple) and len(version) == 2:
            return version[player - 1]
        return version

    def actions(self, node_id: NodeId, player: int) -> tuple[Any, ...]:
        if player not in (1, 2):
            raise ValueError("players are numbered 1 and 2")
        try:
            node = self._joint[node_id]
        except KeyError as exc:
            raise ValueError(f"node {node_id!r} is not a simultaneous node") from exc
        records = node.p1_records if player == 1 else node.p2_records
        return tuple(record.action for record in records)

    def action_records(self, node_id: NodeId, player: int) -> tuple[ActionRecord, ...]:
        node = self._joint[node_id]
        return node.p1_records if player == 1 else node.p2_records

    def action_id(self, node_id: NodeId, player: int, action: Any) -> ActionId:
        return resolve_action_id(action, self.action_records(node_id, player))

    def step_joint(self, node_id: NodeId, action_p1: Any, action_p2: Any,
                   cfg: Any | None = None) -> Transition:
        del cfg
        try:
            node = self._joint[node_id]
        except KeyError as exc:
            raise ValueError(f"node {node_id!r} is not a simultaneous node") from exc
        first = resolve_action_id(action_p1, node.p1_records)
        second = resolve_action_id(action_p2, node.p2_records)
        return node.transitions[(first, second)]

    def root_support_complete(self) -> bool:
        """Whether every *root* joint cell is present (not whether descendants are)."""

        root = self.begin()
        if root not in self._joint:
            return False
        return all(transition.complete for transition in self._joint[root].transitions.values())

    def require_complete_transition(self, transition: Transition) -> Transition:
        if not transition.complete:
            raise IncompleteGameError("frozen tree contains an incomplete transition")
        return transition


# Short aliases make the public construction vocabulary intuitive.
FrozenTree = FrozenPublicTree
FrozenPublicStateTree = FrozenPublicTree
