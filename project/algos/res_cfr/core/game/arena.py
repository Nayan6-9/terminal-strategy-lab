"""Persistent deterministic node arena for mechanics search consumers."""
from __future__ import annotations

from dataclasses import dataclass, replace
import hashlib
from typing import Any, Mapping, Optional

from .canonical import canonical_public_state
from .mechanics import resolve_joint
from .model import FullAction, PublicState, Transition
from .policy import TerminalPolicy


NodeId = str


def _node_id(state: PublicState) -> NodeId:
    return hashlib.sha256(b"hybrid_clean.node.v1\0" + canonical_public_state(state)).hexdigest()


@dataclass(frozen=True, slots=True)
class ArenaNode:
    """A public state paired with its canonical, domain-separated node id."""

    id: NodeId
    state: PublicState

    def __post_init__(self) -> None:
        if not isinstance(self.state, PublicState):
            raise TypeError("ArenaNode.state must be a PublicState")
        expected_id = _node_id(self.state)
        if self.id != expected_id:
            raise ValueError("ArenaNode.id must match the canonical id of state")
        # Retain the canonical string, rather than (for example) a str
        # subclass supplied at an integration boundary.
        object.__setattr__(self, "id", expected_id)


@dataclass(frozen=True, slots=True)
class ArenaEdge:
    """One immutable provenance edge into a content-addressed node."""

    parent: NodeId
    p1_action_hash: str | None
    p2_action_hash: str | None
    child: NodeId

    def __post_init__(self) -> None:
        if not isinstance(self.parent, str) or not isinstance(self.child, str):
            raise TypeError("ArenaEdge parent and child must be NodeId strings")
        if not self.parent or not self.child:
            raise ValueError("ArenaEdge parent and child must be non-empty NodeIds")
        for field_name, value in (
            ("p1_action_hash", self.p1_action_hash),
            ("p2_action_hash", self.p2_action_hash),
        ):
            if value is not None and not isinstance(value, str):
                raise TypeError(f"ArenaEdge.{field_name} must be a string or None")


def _edge_order_key(edge: ArenaEdge) -> tuple[str, int, str, int, str, str]:
    """Total ordering that remains valid for optional provenance hashes."""
    return (
        edge.parent,
        0 if edge.p1_action_hash is None else 1, edge.p1_action_hash or "",
        0 if edge.p2_action_hash is None else 1, edge.p2_action_hash or "",
        edge.child,
    )


@dataclass(frozen=True, slots=True)
class NodeArena:
    """An immutable, content-addressed node store.

    Every insertion returns a new arena.  Nodes are sorted by content id, so
    independent insertion orders produce equal arena values.  A repeated state
    is interned and does not allocate a second mutable node.
    """

    nodes: tuple[ArenaNode, ...] = ()
    edges: tuple[ArenaEdge, ...] = ()

    def __post_init__(self) -> None:
        """Freeze and validate the complete content-addressed graph.

        Direct construction is useful for persistence adapters, so it receives
        the same guarantees as ``with_state``: ordered immutable tuples, one
        canonical node per id, and only edges whose endpoints are present.
        """
        nodes = tuple(self.nodes)
        edges = tuple(self.edges)
        if not all(isinstance(node, ArenaNode) for node in nodes):
            raise TypeError("nodes must contain ArenaNode values")
        if not all(isinstance(edge, ArenaEdge) for edge in edges):
            raise TypeError("edges must contain ArenaEdge values")

        node_ids = tuple(node.id for node in nodes)
        if len(node_ids) != len(set(node_ids)):
            raise ValueError("ArenaNode ids must be unique")
        canonical_nodes = tuple(sorted(nodes, key=lambda node: node.id))

        if len(edges) != len(set(edges)):
            raise ValueError("ArenaEdge values must be unique")
        known_ids = set(node_ids)
        for edge in edges:
            if edge.parent not in known_ids:
                raise ValueError(f"ArenaEdge parent is not in arena: {edge.parent}")
            if edge.child not in known_ids:
                raise ValueError(f"ArenaEdge child is not in arena: {edge.child}")
        canonical_edges = tuple(sorted(edges, key=_edge_order_key))

        object.__setattr__(self, "nodes", canonical_nodes)
        object.__setattr__(self, "edges", canonical_edges)

    def lookup(self, node_id: NodeId) -> ArenaNode:
        for node in self.nodes:
            if node.id == node_id:
                return node
        raise KeyError(f"unknown NodeId {node_id}")

    def state(self, node_id: NodeId) -> PublicState:
        return self.lookup(node_id).state

    def with_state(
        self,
        state: PublicState,
        *,
        parent: NodeId | None = None,
        via_p1_hash: str | None = None,
        via_p2_hash: str | None = None,
    ) -> tuple["NodeArena", NodeId]:
        if not isinstance(state, PublicState):
            raise TypeError("state must be a PublicState")
        node_id = _node_id(state)
        if parent is None:
            if via_p1_hash is not None or via_p2_hash is not None:
                raise ValueError("action provenance requires a parent NodeId")
        else:
            # Validate provenance before considering whether the state has
            # already been interned.  Otherwise a malformed parent is silently
            # accepted whenever its child happens to be known.
            self.lookup(parent)
        edge = (ArenaEdge(parent, via_p1_hash, via_p2_hash, node_id)
                if parent is not None else None)
        try:
            self.lookup(node_id)
            if edge is None or edge in self.edges:
                return self, node_id
            return NodeArena(self.nodes, tuple(sorted(self.edges + (edge,), key=_edge_order_key))), node_id
        except KeyError:
            node = ArenaNode(node_id, state)
            nodes = tuple(sorted(self.nodes + (node,), key=lambda item: item.id))
            edges = self.edges if edge is None else tuple(sorted(self.edges + (edge,), key=_edge_order_key))
            return NodeArena(nodes, edges), node_id

    def with_begin(self, state: PublicState) -> tuple["NodeArena", NodeId]:
        return self.with_state(state)

    def step_joint(
        self,
        node_id: NodeId,
        action_p1: FullAction | Mapping[str, Any] | Any,
        action_p2: FullAction | Mapping[str, Any] | Any,
        cfg: Any,
        *,
        max_frames: int = 200,
        terminal_policy: TerminalPolicy | None = None,
        turn_cap: int | None = None,
        terminal_context: Mapping[str, Any] | None = None,
    ) -> tuple["NodeArena", Transition]:
        source = self.state(node_id)
        transition = resolve_joint(
            source, action_p1, action_p2, cfg, max_frames=max_frames,
            terminal_policy=terminal_policy, turn_cap=turn_cap, terminal_context=terminal_context,
        )
        if transition.next_state is None:
            return self, transition
        successor, child_id = self.with_state(
            transition.next_state, parent=node_id,
            via_p1_hash=transition.p1_action_hash, via_p2_hash=transition.p2_action_hash,
        )
        return successor, replace(transition, node_id=child_id)


# Compatibility façade for the worker contract's module-level mechanics API.
# The object itself is persistent; only this convenience binding is rebound.
_DEFAULT_ARENA = NodeArena()


def reset_default_arena() -> None:
    global _DEFAULT_ARENA
    _DEFAULT_ARENA = NodeArena()


def default_arena() -> NodeArena:
    return _DEFAULT_ARENA


def begin(state: PublicState) -> NodeId:
    global _DEFAULT_ARENA
    _DEFAULT_ARENA, node_id = _DEFAULT_ARENA.with_begin(state)
    return node_id


def step_joint(
    node_id: NodeId,
    action_p1: FullAction | Mapping[str, Any] | Any,
    action_p2: FullAction | Mapping[str, Any] | Any,
    cfg: Any,
    *,
    max_frames: int = 200,
    terminal_policy: TerminalPolicy | None = None,
    turn_cap: int | None = None,
    terminal_context: Mapping[str, Any] | None = None,
) -> Transition:
    global _DEFAULT_ARENA
    _DEFAULT_ARENA, transition = _DEFAULT_ARENA.step_joint(
        node_id, action_p1, action_p2, cfg, max_frames=max_frames,
        terminal_policy=terminal_policy, turn_cap=turn_cap, terminal_context=terminal_context,
    )
    return transition
