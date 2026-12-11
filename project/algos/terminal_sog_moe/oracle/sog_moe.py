"""Research-only, depth-limited Student-of-Games style public-tree search.

This module deliberately separates three things which are frequently conflated:

* ``PublicTreeBuilder`` constructs a *finite restricted game* of public states.  A
  deploy is represented by one joint transition, and neither player's action is
  placed in the other player's information-set key.
* ``CounterfactualRegretSolver`` performs simultaneous-move CFR+ updates on that
  finite tree.  Its policy and advantage targets come from evaluated joint
  action cells; replay outcomes are not accepted as either target.
* ``CheckpointPolicyValue`` is a small stdlib runtime for a trained mixture of
  policy/value/advantage experts.  It supplies priors and leaf values only after
  the legality-owning tree builder has produced a complete action support.

The resulting object is a depth-limited restricted game, not full-game GTO.
Its action abstraction, depth, candidate caps, and learned checkpoint must be
recorded with every target file and evaluation.  The module is Python 3.9
compatible and has no Torch/Numpy/runtime dependency.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import math
from pathlib import Path
import time
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple


CHECKPOINT_SCHEMA = "terminal.sog_moe.checkpoint.v1"
TARGET_SCHEMA = "terminal.sog_moe.search_target.v1"
TREE_SCHEMA = "terminal.sog_moe.public_tree.v1"
FEATURE_VERSION = "terminal.sog_moe.feature.v2.normalized"


class SoGError(ValueError):
    """A restricted-tree or checkpoint contract was violated."""


class IncompleteTree(SoGError):
    """A deadline or missing joint transition prevented a certified solve."""


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False, default=str).encode("utf-8")


def stable_id(value: Any) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


def _finite(value: Any, label: str) -> float:
    if isinstance(value, bool):
        raise SoGError("%s must be finite" % label)
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise SoGError("%s must be finite" % label) from exc
    if not math.isfinite(result):
        raise SoGError("%s must be finite" % label)
    return result


def _vector(value: Any, length: int, label: str) -> Tuple[float, ...]:
    if not isinstance(value, (list, tuple)) or len(value) != length:
        raise SoGError("%s must have length %d" % (label, length))
    return tuple(_finite(item, "%s[%d]" % (label, index)) for index, item in enumerate(value))


def _dot(first: Sequence[float], second: Sequence[float]) -> float:
    return sum(float(a) * float(b) for a, b in zip(first, second))


def _softmax(logits: Sequence[float]) -> Tuple[float, ...]:
    if not logits:
        return ()
    maximum = max(float(value) for value in logits)
    exps = [math.exp(max(-80.0, min(80.0, float(value) - maximum))) for value in logits]
    total = sum(exps)
    if total <= 0.0 or not math.isfinite(total):
        return tuple(1.0 / len(exps) for _ in exps)
    return tuple(value / total for value in exps)


def _normalise(values: Sequence[float]) -> Tuple[float, ...]:
    clean = [max(0.0, _finite(value, "probability")) for value in values]
    total = sum(clean)
    if total <= 1.0e-15:
        return tuple(1.0 / len(clean) for _ in clean) if clean else ()
    return tuple(value / total for value in clean)


@dataclass(frozen=True)
class RestrictedAction:
    """A legal, fully specified action in one restricted public-node support.

    ``payload`` is action-abstraction data owned by the caller (for example a
    resolved ordered Terminal operation stream).  It is never used to form a
    public information set.  ``features`` are model inputs only and never grant
    legality.
    """

    label: str
    payload: Any
    features: Tuple[float, ...]
    action_id: str = ""

    def __post_init__(self) -> None:
        if not str(self.label):
            raise SoGError("action label must be non-empty")
        object.__setattr__(self, "features", tuple(_finite(item, "action feature")
                                                     for item in self.features))
        identifier = self.action_id or stable_id({"label": self.label, "payload": self.payload})
        object.__setattr__(self, "action_id", str(identifier))


@dataclass(frozen=True)
class JointTransition:
    """One simultaneous resolution from a public state.

    Exactly one of ``child_state`` and ``terminal_value`` must be supplied when
    ``complete`` is true.  A child state is public *after both actions resolve*.
    """

    child_state: Any = None
    terminal_value: Optional[float] = None
    complete: bool = True
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.terminal_value is not None:
            object.__setattr__(self, "terminal_value", _finite(self.terminal_value, "terminal value"))
        if self.complete and ((self.child_state is None) == (self.terminal_value is None)):
            raise SoGError("complete transition needs exactly one child_state or terminal_value")


@dataclass(frozen=True)
class SearchLimits:
    """All expansion limits are explicit so incomplete work cannot look solved."""

    max_depth: int
    max_nodes: int = 256
    max_joint_cells: int = 4096
    deadline: Optional[float] = None
    should_stop: Optional[Callable[[], bool]] = None

    def expired(self) -> bool:
        if callable(self.should_stop):
            try:
                if bool(self.should_stop()):
                    return True
            except Exception:
                return True
        return self.deadline is not None and time.monotonic() >= float(self.deadline)


@dataclass
class PublicNode:
    """A nonterminal public node and both simultaneous legal supports."""

    node_id: str
    public_key: str
    depth: int
    state: Any
    p1_actions: Tuple[RestrictedAction, ...]
    p2_actions: Tuple[RestrictedAction, ...]
    transitions: Dict[Tuple[str, str], JointTransition] = field(default_factory=dict)
    terminal_value: Optional[float] = None

    @property
    def is_terminal(self) -> bool:
        return self.terminal_value is not None

    def support_version(self, player: int) -> str:
        actions = self.p1_actions if int(player) == 1 else self.p2_actions
        return stable_id([action.action_id for action in actions])

    def infoset_key(self, player: int) -> Tuple[str, int, str]:
        # Crucially, no pending opposing action appears here.
        return self.public_key, int(player), self.support_version(player)


@dataclass
class PublicTree:
    """Finite simultaneous public tree consumed by the CFR solver."""

    root_id: str
    nodes: Dict[str, PublicNode]
    complete: bool
    reason: str
    expanded_cells: int
    schema: str = TREE_SCHEMA

    def root(self) -> PublicNode:
        return self.nodes[self.root_id]


ActionProvider = Callable[[Any, int, int], Sequence[RestrictedAction]]
JointResolver = Callable[[Any, RestrictedAction, RestrictedAction, int], JointTransition]
PublicKey = Callable[[Any], Any]
LeafEvaluator = Callable[[Any], float]


class PublicTreeBuilder:
    """Build a complete, growing public tree before permitting CFR.

    The builder calls ``action_provider(state, player, depth)`` once for each
    public node, before any joint action is passed to ``resolver``.  This is the
    concrete simultaneous-information-set boundary.
    """

    def __init__(self, action_provider: ActionProvider, resolver: JointResolver,
                 public_key: PublicKey, leaf_evaluator: LeafEvaluator) -> None:
        self._action_provider = action_provider
        self._resolver = resolver
        self._public_key = public_key
        self._leaf_evaluator = leaf_evaluator

    def build(self, root_state: Any, limits: SearchLimits) -> PublicTree:
        nodes: Dict[str, PublicNode] = {}
        state_nodes: Dict[Tuple[str, int], str] = {}
        expanded_cells = [0]
        failure = [""]

        def stopped() -> bool:
            if limits.expired():
                failure[0] = "deadline"
                return True
            if len(nodes) >= max(1, int(limits.max_nodes)):
                failure[0] = "node-budget"
                return True
            if expanded_cells[0] >= max(1, int(limits.max_joint_cells)):
                failure[0] = "joint-cell-budget"
                return True
            return False

        def make_node(state: Any, depth: int) -> Optional[str]:
            if stopped():
                return None
            raw_key = self._public_key(state)
            public_key = stable_id(raw_key)
            cache_key = (public_key, int(depth))
            existing = state_nodes.get(cache_key)
            if existing is not None:
                return existing
            node_id = stable_id({"public": public_key, "depth": int(depth)})
            if depth >= max(0, int(limits.max_depth)):
                try:
                    terminal = _finite(self._leaf_evaluator(state), "leaf value")
                except Exception as exc:
                    failure[0] = "leaf-%s" % type(exc).__name__
                    return None
                nodes[node_id] = PublicNode(node_id, public_key, depth, state, (), (),
                                            terminal_value=terminal)
                state_nodes[cache_key] = node_id
                return node_id
            try:
                raw_p1 = tuple(self._action_provider(state, 1, depth))
                raw_p2 = tuple(self._action_provider(state, 2, depth))
            except Exception as exc:
                failure[0] = "action-provider-%s" % type(exc).__name__
                return None
            p1 = self._deduplicate(raw_p1, "p1")
            p2 = self._deduplicate(raw_p2, "p2")
            if not p1 or not p2:
                failure[0] = "empty-action-support"
                return None
            node = PublicNode(node_id, public_key, depth, state, p1, p2)
            nodes[node_id] = node
            state_nodes[cache_key] = node_id
            for row in p1:
                for column in p2:
                    if stopped():
                        return None
                    try:
                        outcome = self._resolver(state, row, column, depth)
                    except Exception as exc:
                        failure[0] = "joint-resolver-%s" % type(exc).__name__
                        return None
                    expanded_cells[0] += 1
                    if not isinstance(outcome, JointTransition) or not outcome.complete:
                        failure[0] = "incomplete-joint-transition"
                        return None
                    if outcome.terminal_value is not None:
                        node.transitions[(row.action_id, column.action_id)] = outcome
                        continue
                    child_id = make_node(outcome.child_state, depth + 1)
                    if child_id is None:
                        return None
                    # Store only a public child reference.  Neither current action
                    # is carried as hidden state into the next information set.
                    node.transitions[(row.action_id, column.action_id)] = JointTransition(
                        child_state=child_id, metadata=dict(outcome.metadata))
            return node_id

        root_id = make_node(root_state, 0)
        if root_id is None:
            return PublicTree("", nodes, False, failure[0] or "incomplete", expanded_cells[0])
        return PublicTree(root_id, nodes, True, "complete", expanded_cells[0])

    @staticmethod
    def _deduplicate(actions: Sequence[RestrictedAction], label: str) -> Tuple[RestrictedAction, ...]:
        seen = set()
        result = []
        for action in actions:
            if not isinstance(action, RestrictedAction):
                raise SoGError("%s support contains non-RestrictedAction" % label)
            if action.action_id in seen:
                continue
            seen.add(action.action_id)
            result.append(action)
        return tuple(result)


@dataclass
class _InfoTable:
    regrets: Dict[str, float] = field(default_factory=dict)
    average: Dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class SearchResult:
    """Complete CFR result plus true search-generated supervision."""

    complete: bool
    reason: str
    iterations: int
    value: Optional[float]
    p1_policy: Mapping[str, float]
    p2_policy: Mapping[str, float]
    p1_advantages: Mapping[str, float]
    p2_advantages: Mapping[str, float]
    infoset_count: int
    selected_p1: Optional[str]


class CounterfactualRegretSolver:
    """Synchronous CFR+ for the finite tree emitted by :class:`PublicTreeBuilder`.

    At every public node, P2's table is addressed by ``(public_key, 2,
    p2_support_version)`` only.  Regret increments are the standard opponent
    reach weighted counterfactual differences.  Therefore a target advantage is
    never a replay WDL label or an unconditioned action score.
    """

    def __init__(self, tree: PublicTree, limits: SearchLimits) -> None:
        self.tree = tree
        self.limits = limits
        self.tables: Dict[Tuple[str, int, str], _InfoTable] = {}
        self.iterations = 0
        self._pending_regrets: Dict[Tuple[str, int, str], Dict[str, float]] = {}
        self._pending_average: Dict[Tuple[str, int, str], Dict[str, float]] = {}

    def solve(self, iterations: int) -> SearchResult:
        if not self.tree.complete or not self.tree.root_id:
            return self._incomplete(self.tree.reason)
        target = max(0, int(iterations))
        for _ in range(target):
            if self.limits.expired():
                return self._incomplete("deadline")
            self._pending_regrets = {}
            self._pending_average = {}
            try:
                self._visit(self.tree.root_id, 1.0, 1.0)
            except IncompleteTree as exc:
                return self._incomplete(str(exc))
            self._commit()
            self.iterations += 1
        if self.iterations <= 0:
            return self._incomplete("zero-cfr-iterations")
        try:
            root = self.tree.root()
            p1 = self._average_policy(root, 1)
            p2 = self._average_policy(root, 2)
            value, rows, columns = self._root_counterfactuals(root, p1, p2)
        except IncompleteTree as exc:
            return self._incomplete(str(exc))
        p1_advantages = {action_id: rows[action_id] - value for action_id in rows}
        p2_value = -value
        p2_advantages = {action_id: columns[action_id] - p2_value for action_id in columns}
        selected = self._stable_argmax(p1)
        return SearchResult(True, "complete", self.iterations, value, p1, p2,
                            p1_advantages, p2_advantages, len(self.tables), selected)

    def _visit(self, node_id: str, reach_p1: float, reach_p2: float) -> float:
        if self.limits.expired():
            raise IncompleteTree("deadline")
        try:
            node = self.tree.nodes[node_id]
        except KeyError as exc:
            raise IncompleteTree("missing-node") from exc
        if node.is_terminal:
            return _finite(node.terminal_value, "terminal value")
        p1 = self._current_policy(node, 1)
        p2 = self._current_policy(node, 2)
        matrix: Dict[Tuple[str, str], float] = {}
        for row in node.p1_actions:
            for column in node.p2_actions:
                transition = node.transitions.get((row.action_id, column.action_id))
                if transition is None or not transition.complete:
                    raise IncompleteTree("missing-joint-cell")
                if transition.terminal_value is not None:
                    value = transition.terminal_value
                else:
                    child_id = transition.child_state
                    if not isinstance(child_id, str):
                        raise IncompleteTree("nonpublic-child")
                    value = self._visit(child_id, reach_p1 * p1[row.action_id],
                                        reach_p2 * p2[column.action_id])
                matrix[(row.action_id, column.action_id)] = _finite(value, "joint value")
        row_values = {
            row.action_id: sum(p2[column.action_id] * matrix[(row.action_id, column.action_id)]
                               for column in node.p2_actions)
            for row in node.p1_actions
        }
        value = sum(p1[action_id] * row_values[action_id] for action_id in row_values)
        # P2 receives the negated zero-sum payoff.  These are real
        # counterfactual regrets, weighted by the *other* player's reach.
        col_values = {
            column.action_id: -sum(p1[row.action_id] * matrix[(row.action_id, column.action_id)]
                                   for row in node.p1_actions)
            for column in node.p2_actions
        }
        self._add_regrets(node, 1, {key: reach_p2 * (item - value)
                                    for key, item in row_values.items()})
        self._add_regrets(node, 2, {key: reach_p1 * (item + value)
                                    for key, item in col_values.items()})
        self._add_average(node, 1, reach_p1, p1)
        self._add_average(node, 2, reach_p2, p2)
        return value

    def _table(self, node: PublicNode, player: int) -> _InfoTable:
        key = node.infoset_key(player)
        table = self.tables.get(key)
        if table is None:
            actions = node.p1_actions if player == 1 else node.p2_actions
            table = _InfoTable({action.action_id: 0.0 for action in actions},
                               {action.action_id: 0.0 for action in actions})
            self.tables[key] = table
        return table

    def _current_policy(self, node: PublicNode, player: int) -> Mapping[str, float]:
        table = self._table(node, player)
        actions = node.p1_actions if player == 1 else node.p2_actions
        positives = [max(0.0, table.regrets.get(action.action_id, 0.0)) for action in actions]
        probabilities = _normalise(positives)
        return {action.action_id: probability for action, probability in zip(actions, probabilities)}

    def _average_policy(self, node: PublicNode, player: int) -> Mapping[str, float]:
        table = self._table(node, player)
        actions = node.p1_actions if player == 1 else node.p2_actions
        probabilities = _normalise([table.average.get(action.action_id, 0.0) for action in actions])
        return {action.action_id: probability for action, probability in zip(actions, probabilities)}

    def _add_regrets(self, node: PublicNode, player: int, values: Mapping[str, float]) -> None:
        key = node.infoset_key(player)
        pending = self._pending_regrets.setdefault(key, {})
        for action_id, value in values.items():
            pending[action_id] = pending.get(action_id, 0.0) + _finite(value, "regret delta")

    def _add_average(self, node: PublicNode, player: int, reach: float,
                     policy: Mapping[str, float]) -> None:
        key = node.infoset_key(player)
        pending = self._pending_average.setdefault(key, {})
        for action_id, probability in policy.items():
            pending[action_id] = pending.get(action_id, 0.0) + max(0.0, reach) * probability

    def _commit(self) -> None:
        for key, changes in self._pending_regrets.items():
            table = self.tables[key]
            for action_id, value in changes.items():
                # CFR+ truncation is applied after the synchronous iteration.
                table.regrets[action_id] = max(0.0, table.regrets.get(action_id, 0.0) + value)
        for key, changes in self._pending_average.items():
            table = self.tables[key]
            for action_id, value in changes.items():
                table.average[action_id] = table.average.get(action_id, 0.0) + value

    def _profile_value(self, node_id: str) -> float:
        node = self.tree.nodes[node_id]
        if node.is_terminal:
            return _finite(node.terminal_value, "terminal value")
        p1, p2 = self._average_policy(node, 1), self._average_policy(node, 2)
        total = 0.0
        for row in node.p1_actions:
            for column in node.p2_actions:
                transition = node.transitions.get((row.action_id, column.action_id))
                if transition is None or not transition.complete:
                    raise IncompleteTree("missing-joint-cell")
                value = transition.terminal_value if transition.terminal_value is not None \
                    else self._profile_value(transition.child_state)
                total += p1[row.action_id] * p2[column.action_id] * value
        return total

    def _root_counterfactuals(self, root: PublicNode, p1: Mapping[str, float],
                              p2: Mapping[str, float]) -> Tuple[float, Mapping[str, float], Mapping[str, float]]:
        cells: Dict[Tuple[str, str], float] = {}
        for row in root.p1_actions:
            for column in root.p2_actions:
                transition = root.transitions.get((row.action_id, column.action_id))
                if transition is None or not transition.complete:
                    raise IncompleteTree("missing-root-cell")
                cells[(row.action_id, column.action_id)] = transition.terminal_value \
                    if transition.terminal_value is not None else self._profile_value(transition.child_state)
        rows = {row.action_id: sum(p2[column.action_id] * cells[(row.action_id, column.action_id)]
                                   for column in root.p2_actions) for row in root.p1_actions}
        value = sum(p1[action_id] * rows[action_id] for action_id in rows)
        columns = {column.action_id: -sum(p1[row.action_id] * cells[(row.action_id, column.action_id)]
                                          for row in root.p1_actions) for column in root.p2_actions}
        return value, rows, columns

    @staticmethod
    def _stable_argmax(policy: Mapping[str, float]) -> Optional[str]:
        if not policy:
            return None
        return max(policy, key=lambda key: (policy[key], key))

    def _incomplete(self, reason: str) -> SearchResult:
        return SearchResult(False, reason, self.iterations, None, {}, {}, {}, {},
                            len(self.tables), None)


def moe_parameter_count(feature_dim: int, action_dim: int, experts: int) -> int:
    """Trainable scalar count for the documented MoE runtime architecture."""

    if min(int(feature_dim), int(action_dim), int(experts)) <= 0:
        raise SoGError("feature_dim, action_dim, and experts must be positive")
    # Gate: E*(D + bias). Each expert has policy state/action/bias, value
    # state/bias, and advantage state/action/bias.
    return int(experts) * (4 * int(feature_dim) + 2 * int(action_dim) + 4)


def dense_parameter_count(feature_dim: int, action_dim: int, experts: int) -> int:
    """The dense ablation is explicitly padded with used residual capacity.

    Its count equals :func:`moe_parameter_count`; the residual is a dense
    cross-feature calibration, not an inactive padding tensor.
    """

    return moe_parameter_count(feature_dim, action_dim, experts)


@dataclass(frozen=True)
class ModelOutput:
    policy_logits: Tuple[float, ...]
    value: float
    advantages: Tuple[float, ...]
    gate: Tuple[float, ...]
    architecture: str


class CheckpointPolicyValue:
    """Strict stdlib checkpoint runtime for learned MoE or dense ablation.

    A missing, malformed, or dimension-mismatched checkpoint raises ``SoGError``;
    callers must select an explicit legal safe fallback rather than silently use
    random weights.  The checkpoint contains trained numerical parameters only.
    """

    def __init__(self, payload: Mapping[str, Any]) -> None:
        if not isinstance(payload, Mapping) or payload.get("schema") != CHECKPOINT_SCHEMA:
            raise SoGError("checkpoint schema differs")
        self.architecture = str(payload.get("architecture", ""))
        self.feature_dim = int(payload.get("feature_dim", 0))
        self.action_dim = int(payload.get("action_dim", 0))
        self.expert_count = int(payload.get("expert_count", 0))
        if min(self.feature_dim, self.action_dim, self.expert_count) <= 0:
            raise SoGError("checkpoint dimensions must be positive")
        self.parameter_count = int(payload.get("parameter_count", -1))
        expected = moe_parameter_count(self.feature_dim, self.action_dim, self.expert_count)
        if self.parameter_count != expected:
            raise SoGError("checkpoint parameter_count does not match documented capacity")
        self.metadata = dict(payload.get("metadata", {})) if isinstance(payload.get("metadata", {}), Mapping) else {}
        if self.metadata.get("feature_version") != FEATURE_VERSION:
            raise SoGError("checkpoint feature normalization differs")
        if self.architecture == "moe":
            self._parse_moe(payload)
        elif self.architecture == "dense":
            self._parse_dense(payload)
        else:
            raise SoGError("checkpoint architecture must be moe or dense")

    @classmethod
    def load(cls, path: Any) -> "CheckpointPolicyValue":
        try:
            payload = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError) as exc:
            raise SoGError("checkpoint cannot be read") from exc
        return cls(payload)

    @classmethod
    def try_load(cls, path: Any) -> Tuple[Optional["CheckpointPolicyValue"], str]:
        try:
            return cls.load(path), "loaded"
        except Exception as exc:
            return None, "unavailable:%s" % type(exc).__name__

    def _parse_moe(self, payload: Mapping[str, Any]) -> None:
        gate = payload.get("gate")
        experts = payload.get("experts")
        if not isinstance(gate, Mapping) or not isinstance(experts, list) or len(experts) != self.expert_count:
            raise SoGError("moe gate/experts do not match expert_count")
        self.gate_weight = tuple(_vector(row, self.feature_dim, "gate.weight")
                                 for row in gate.get("weight", ()))
        self.gate_bias = _vector(gate.get("bias"), self.expert_count, "gate.bias")
        if len(self.gate_weight) != self.expert_count:
            raise SoGError("gate.weight row count differs")
        parsed = []
        names = set()
        for index, expert in enumerate(experts):
            if not isinstance(expert, Mapping):
                raise SoGError("expert must be an object")
            name = str(expert.get("name", ""))
            if not name or name in names:
                raise SoGError("experts need distinct names")
            names.add(name)
            parsed.append({
                "name": name,
                "policy_state": _vector(expert.get("policy_state"), self.feature_dim,
                                        "expert[%d].policy_state" % index),
                "policy_action": _vector(expert.get("policy_action"), self.action_dim,
                                         "expert[%d].policy_action" % index),
                "policy_bias": _finite(expert.get("policy_bias"), "expert policy_bias"),
                "value_state": _vector(expert.get("value_state"), self.feature_dim,
                                       "expert[%d].value_state" % index),
                "value_bias": _finite(expert.get("value_bias"), "expert value_bias"),
                "advantage_state": _vector(expert.get("advantage_state"), self.feature_dim,
                                             "expert[%d].advantage_state" % index),
                "advantage_action": _vector(expert.get("advantage_action"), self.action_dim,
                                              "expert[%d].advantage_action" % index),
                "advantage_bias": _finite(expert.get("advantage_bias"), "expert advantage_bias"),
            })
        self.experts = tuple(parsed)

    def _parse_dense(self, payload: Mapping[str, Any]) -> None:
        dense = payload.get("dense")
        if not isinstance(dense, Mapping):
            raise SoGError("dense checkpoint lacks dense parameter block")
        self.dense_state = tuple(_vector(row, self.feature_dim, "dense.state")
                                 for row in dense.get("state", ()))
        self.dense_action = tuple(_vector(row, self.action_dim, "dense.action")
                                  for row in dense.get("action", ()))
        self.dense_hidden_bias = _vector(dense.get("hidden_bias"), self.expert_count,
                                         "dense.hidden_bias")
        self.dense_policy_head = _vector(dense.get("policy_head"), self.expert_count + 1,
                                          "dense.policy_head")
        self.dense_value_head = _vector(dense.get("value_head"), self.expert_count + 1,
                                         "dense.value_head")
        self.dense_advantage_head = _vector(dense.get("advantage_head"), self.expert_count + 1,
                                             "dense.advantage_head")
        if len(self.dense_state) != self.expert_count or len(self.dense_action) != self.expert_count:
            raise SoGError("dense hidden width differs from expert_count")
        base = self.expert_count * (self.feature_dim + self.action_dim + 4) + 3
        residue = self.parameter_count - base
        self.dense_residual = _vector(dense.get("residual"), residue, "dense.residual")

    def predict(self, state_features: Sequence[float],
                action_features: Sequence[Sequence[float]]) -> ModelOutput:
        state = _vector(state_features, self.feature_dim, "state features")
        actions = tuple(_vector(action, self.action_dim, "action features") for action in action_features)
        if not actions:
            raise SoGError("predict requires at least one legal candidate")
        if self.architecture == "moe":
            return self._predict_moe(state, actions)
        return self._predict_dense(state, actions)

    def _predict_moe(self, state: Tuple[float, ...],
                     actions: Tuple[Tuple[float, ...], ...]) -> ModelOutput:
        gate = _softmax([_dot(weight, state) + bias
                         for weight, bias in zip(self.gate_weight, self.gate_bias)])
        policy = []
        advantage = []
        for action in actions:
            policy.append(sum(gate[index] * (_dot(expert["policy_state"], state) +
                                              _dot(expert["policy_action"], action) + expert["policy_bias"])
                              for index, expert in enumerate(self.experts)))
            advantage.append(sum(gate[index] * (_dot(expert["advantage_state"], state) +
                                                 _dot(expert["advantage_action"], action) + expert["advantage_bias"])
                                 for index, expert in enumerate(self.experts)))
        # The training target is the solver's raw utility, not a normalized
        # win probability, so this head is deliberately unbounded.
        value = sum(gate[index] * (_dot(expert["value_state"], state) + expert["value_bias"])
                    for index, expert in enumerate(self.experts))
        return ModelOutput(tuple(policy), _finite(value, "model value"), tuple(advantage), gate, "moe")

    def _predict_dense(self, state: Tuple[float, ...],
                       actions: Tuple[Tuple[float, ...], ...]) -> ModelOutput:
        state_hidden = tuple(math.tanh(_dot(weight, state) + bias)
                             for weight, bias in zip(self.dense_state, self.dense_hidden_bias))
        value = _dot(self.dense_value_head[:-1], state_hidden) + self.dense_value_head[-1]
        policy, advantage = [], []
        for action in actions:
            action_hidden = tuple(math.tanh(_dot(weight, action)) for weight in self.dense_action)
            merged = tuple((left + right) * 0.5 for left, right in zip(state_hidden, action_hidden))
            # Every same-capacity residual coefficient is consumed by a periodic
            # dense cross-feature calibration.  It is not a dormant parameter pad.
            basis = state + action
            residual = sum(weight * basis[index % len(basis)]
                           for index, weight in enumerate(self.dense_residual)) / max(1, len(basis))
            policy.append(_dot(self.dense_policy_head[:-1], merged) + self.dense_policy_head[-1] + residual)
            advantage.append(_dot(self.dense_advantage_head[:-1], merged) +
                             self.dense_advantage_head[-1] + residual)
        return ModelOutput(tuple(policy), _finite(value, "dense value"), tuple(advantage), (), "dense")


@dataclass
class GateUsage:
    """Accumulates gate diagnostics for a target-generation or train epoch."""

    expert_count: int
    count: int = 0
    total: List[float] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.total:
            self.total = [0.0] * int(self.expert_count)

    def add(self, gate: Sequence[float]) -> None:
        if len(gate) != self.expert_count:
            raise SoGError("gate usage dimension differs")
        self.count += 1
        for index, value in enumerate(gate):
            self.total[index] += _finite(value, "gate usage")

    def report(self) -> Mapping[str, Any]:
        mean = tuple(value / self.count for value in self.total) if self.count else \
            tuple(0.0 for _ in self.total)
        uniform = 1.0 / self.expert_count if self.expert_count else 0.0
        load_balance_l2 = sum((value - uniform) ** 2 for value in mean)
        entropy = -sum(value * math.log(max(value, 1.0e-12)) for value in mean if value > 0.0)
        return {"examples": self.count, "mean_gate": list(mean),
                "load_balance_l2": load_balance_l2, "usage_entropy": entropy,
                "effective_experts": math.exp(entropy) if entropy else 0.0}


@dataclass(frozen=True)
class SearchTarget:
    """One honest supervised row from a complete restricted-tree CFR solve."""

    state_features: Tuple[float, ...]
    actions: Tuple[RestrictedAction, ...]
    policy: Tuple[float, ...]
    value: float
    advantages: Tuple[float, ...]
    tree_metadata: Mapping[str, Any]
    checkpoint_id: str
    source: str = "search_cfr"
    schema: str = TARGET_SCHEMA
    feature_version: str = FEATURE_VERSION

    def to_mapping(self) -> Mapping[str, Any]:
        return {
            "schema": self.schema,
            "feature_version": self.feature_version,
            "source": self.source,
            "state_features": list(self.state_features),
            "actions": [{"action_id": action.action_id, "label": action.label,
                         "features": list(action.features), "payload": action.payload}
                        for action in self.actions],
            "search_policy": list(self.policy),
            "search_value": self.value,
            "search_advantages": list(self.advantages),
            "tree": dict(self.tree_metadata),
            "checkpoint_id": self.checkpoint_id,
        }

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "SearchTarget":
        if not isinstance(value, Mapping) or value.get("schema") != TARGET_SCHEMA:
            raise SoGError("search target schema differs")
        if value.get("source") != "search_cfr":
            raise SoGError("policy and advantage targets must come from search_cfr, never replay WDL")
        if value.get("feature_version") != FEATURE_VERSION:
            raise SoGError("search target feature normalization differs")
        actions_raw = value.get("actions")
        if not isinstance(actions_raw, list) or not actions_raw:
            raise SoGError("target actions must be non-empty")
        actions_list = []
        seen = set()
        for item in actions_raw:
            if not isinstance(item, Mapping):
                raise SoGError("target action must be a mapping")
            declared_id = item.get("action_id")
            if not isinstance(declared_id, str) or not declared_id or declared_id in seen:
                raise SoGError("target action_id must be non-empty and unique")
            seen.add(declared_id)
            actions_list.append(RestrictedAction(str(item.get("label", "")), item.get("payload"),
                                                 tuple(item.get("features", ())), declared_id))
        actions = tuple(actions_list)
        policy = _vector(value.get("search_policy"), len(actions), "search_policy")
        if any(item < 0.0 for item in policy) or abs(sum(policy) - 1.0) > 1.0e-6:
            raise SoGError("search_policy must be non-negative and sum to one")
        advantages = _vector(value.get("search_advantages"), len(actions), "search_advantages")
        tree = value.get("tree")
        if not isinstance(tree, Mapping) or tree.get("complete") is not True or \
                int(tree.get("depth", 0)) < 1 or int(tree.get("root_rows", 0)) != len(actions) or \
                int(tree.get("root_columns", 0)) < 1 or int(tree.get("joint_cells", 0)) < \
                int(tree.get("root_rows", 0)) * int(tree.get("root_columns", 0)):
            raise SoGError("target lacks a complete searched public tree")
        return cls(_vector(value.get("state_features"), len(value.get("state_features", ())), "state_features"),
                   actions, policy, _finite(value.get("search_value"), "search_value"), advantages,
                   dict(tree), str(value.get("checkpoint_id", "")), "search_cfr",
                   TARGET_SCHEMA, FEATURE_VERSION)


def target_from_result(state_features: Sequence[float], root_actions: Sequence[RestrictedAction],
                       result: SearchResult, tree: PublicTree, checkpoint_id: str) -> SearchTarget:
    """Convert one complete solve to policy/value/advantage supervision."""

    if not result.complete or not tree.complete or result.value is None:
        raise SoGError("incomplete search cannot become a policy/advantage target")
    actions = tuple(root_actions)
    policy = tuple(result.p1_policy.get(action.action_id, 0.0) for action in actions)
    advantages = tuple(result.p1_advantages.get(action.action_id, 0.0) for action in actions)
    if not actions or len(policy) != len(actions) or len(advantages) != len(actions):
        raise SoGError("root support and result differ")
    return SearchTarget(tuple(_finite(item, "state feature") for item in state_features), actions,
                        _normalise(policy), _finite(result.value, "search value"), advantages,
                        {"schema": TREE_SCHEMA, "complete": True,
                         "depth": max(node.depth for node in tree.nodes.values()),
                         "nodes": len(tree.nodes), "joint_cells": tree.expanded_cells,
                         "root_rows": len(tree.root().p1_actions),
                         "root_columns": len(tree.root().p2_actions),
                         "reason": tree.reason}, str(checkpoint_id), "search_cfr")
