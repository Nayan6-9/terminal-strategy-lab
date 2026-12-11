"""A bounded-depth, simultaneous-move MCTS over exact joint transitions.

This is intentionally not a root payoff matrix.  A simulation samples one
hidden action for each player at *every public node*, resolves their complete
joint action through ``model.step_joint``, expands the resulting public state,
and backs the signed outcome through the complete path.  The concurrent action
rule is Exp3: each player maintains a separate adversarial-bandit policy at
each public information state.  Only public state keys are reused.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import math
import random
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple


def _finite(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return result if math.isfinite(result) else default


def _clip_reward(value: float) -> float:
    return max(-1.0, min(1.0, _finite(value)))


def _normalise(values: Sequence[float]) -> Tuple[float, ...]:
    clean = tuple(max(0.0, _finite(value)) for value in values)
    total = sum(clean)
    if total <= 1.0e-15:
        return tuple(1.0 / len(clean) for _ in clean) if clean else ()
    return tuple(value / total for value in clean)


def action_key(action: Any, player: int) -> str:
    """Return a deterministic, actor-aware key without falling back to repr()."""
    for method_name in ("stable_hash", "digest"):
        method = getattr(action, method_name, None)
        if callable(method):
            value = method(player)
            if isinstance(value, str) and value:
                return value
    if isinstance(action, (str, int, float, bool)) or action is None:
        payload = json.dumps(["scalar", action], separators=(",", ":"), ensure_ascii=True)
        return hashlib.sha256(payload.encode("ascii")).hexdigest()
    if isinstance(action, (tuple, list, dict)):
        try:
            payload = json.dumps(action, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        except (TypeError, ValueError):
            payload = ""
        if payload:
            return hashlib.sha256(payload.encode("ascii")).hexdigest()
    raise TypeError("actions must expose stable_hash(player), digest(player), or be JSON scalars")


def public_state_key(state: Any) -> str:
    """Obtain a canonical observable-state key; no heuristic similarity is used."""
    method = getattr(state, "stable_hash", None)
    if callable(method):
        value = method()
        if isinstance(value, str) and value:
            return value
    value = getattr(state, "key", None)
    if isinstance(value, str) and value:
        return hashlib.sha256(("toy-public-v1:\\0" + value).encode("utf-8")).hexdigest()
    if isinstance(state, (str, int, float, bool)) or state is None:
        return hashlib.sha256(json.dumps(state, separators=(",", ":")).encode("ascii")).hexdigest()
    raise TypeError("public state must expose stable_hash() or a deterministic key")


@dataclass
class JointOutcome:
    """One exact resolved joint transition consumed by the search tree."""

    next_state: Optional[Any]
    terminal_value_p1: Optional[float]
    complete: bool
    reason: str = ""


@dataclass
class SearchConfig:
    max_depth: int = 3
    max_simulations: int = 96
    exp3_gamma: float = 0.12
    seed: int = 0
    should_stop: Optional[Callable[[], bool]] = None

    def normalised(self) -> "SearchConfig":
        return SearchConfig(
            max_depth=max(1, int(self.max_depth)),
            max_simulations=max(0, int(self.max_simulations)),
            exp3_gamma=max(0.0, min(1.0, _finite(self.exp3_gamma, 0.12))),
            seed=int(self.seed),
            should_stop=self.should_stop,
        )


@dataclass
class ActionStat:
    action: Any
    key: str
    prior: float
    weight: float
    visits: int = 0
    value_sum: float = 0.0


@dataclass
class JointStat:
    visits: int = 0
    value_sum: float = 0.0
    child_key: Optional[Tuple[str, str]] = None


@dataclass
class PublicNode:
    """Search statistics belonging to exactly one observable public state."""

    context_key: str
    state_key: str
    state: Any
    p1_actions: Dict[str, ActionStat] = field(default_factory=dict)
    p2_actions: Dict[str, ActionStat] = field(default_factory=dict)
    joint: Dict[Tuple[str, str], JointStat] = field(default_factory=dict)
    visits: int = 0
    value_sum: float = 0.0

    def actions_for(self, player: int) -> Dict[str, ActionStat]:
        if int(player) == 1:
            return self.p1_actions
        if int(player) == 2:
            return self.p2_actions
        raise ValueError("players are numbered 1 and 2")


@dataclass
class SearchResult:
    p1_action: Any
    p2_action: Any
    p1_policy: Mapping[str, float]
    p2_policy: Mapping[str, float]
    root_value_p1: float
    simulations: int
    max_depth_reached: int
    tree_reused: bool
    fallback: bool
    reason: str


class SimultaneousMCTS:
    """Persistent, public-state-only transposition table for concurrent MCTS."""

    def __init__(self, model: Any) -> None:
        self.model = model
        self._nodes: Dict[Tuple[str, str], PublicNode] = {}
        self._last_root: Optional[Tuple[str, str]] = None

    def clear(self) -> None:
        self._nodes = {}
        self._last_root = None

    def _context_key(self) -> str:
        method = getattr(self.model, "tree_context_key", None)
        if callable(method):
            value = method()
            if isinstance(value, str) and value:
                return value
        return "sm-mcts-default-context-v1"

    def _safe_action(self, state: Any, player: int, actions: Sequence[Any]) -> Any:
        method = getattr(self.model, "safe_action", None)
        if callable(method):
            value = method(state, player, tuple(actions))
            if value is not None:
                return value
        if not actions:
            raise ValueError("model exposed no legal actions and no safe action")
        return actions[0]

    def _prior(self, state: Any, player: int, actions: Sequence[Any]) -> Tuple[float, ...]:
        method = getattr(self.model, "policy_prior", None)
        if callable(method):
            try:
                candidate = method(state, player, tuple(actions))
                if isinstance(candidate, Mapping):
                    return _normalise([_finite(candidate.get(action_key(action, player), 0.0)) for action in actions])
                if isinstance(candidate, Sequence) and not isinstance(candidate, (str, bytes)):
                    return _normalise([_finite(value) for value in candidate])
            except Exception:
                # A checkpoint is optional guidance.  It may never disable exact search.
                pass
        return _normalise([1.0] * len(actions))

    def _ensure_actions(self, node: PublicNode) -> None:
        for player in (1, 2):
            stats = node.actions_for(player)
            if stats:
                continue
            raw_actions = tuple(self.model.legal_actions(node.state, player))
            if not raw_actions:
                raise ValueError("exact model returned an empty legal action support")
            ordered = sorted(((action_key(action, player), action) for action in raw_actions), key=lambda item: item[0])
            if len({key for key, _action in ordered}) != len(ordered):
                raise ValueError("action abstraction contains duplicate canonical actions")
            priors = self._prior(node.state, player, [action for _key, action in ordered])
            for index, (key, action) in enumerate(ordered):
                prior = priors[index] if index < len(priors) else 0.0
                # Positive prior weights let a checkpoint guide the earliest searches;
                # Exp3 feedback can still correct a poor learned prior.
                stats[key] = ActionStat(action=action, key=key, prior=prior,
                                        weight=max(prior, 1.0e-12))

    @staticmethod
    def _exp3_distribution(stats: Mapping[str, ActionStat], gamma: float) -> Tuple[Tuple[str, ...], Tuple[float, ...]]:
        keys = tuple(sorted(stats))
        if not keys:
            return (), ()
        weights = _normalise([stats[key].weight for key in keys])
        count = float(len(keys))
        probabilities = tuple((1.0 - gamma) * weight + gamma / count for weight in weights)
        return keys, _normalise(probabilities)

    @staticmethod
    def _sample(keys: Sequence[str], probabilities: Sequence[float], rng: random.Random) -> Tuple[str, float]:
        if not keys:
            raise ValueError("cannot select from an empty action support")
        probe = rng.random()
        total = 0.0
        for key, probability in zip(keys, probabilities):
            total += probability
            if probe <= total:
                return key, probability
        return keys[-1], probabilities[-1]

    @staticmethod
    def _update_exp3(stat: ActionStat, probability: float, reward: float, gamma: float, action_count: int) -> None:
        probability = max(1.0e-12, _finite(probability, 1.0e-12))
        # Exp3's reward estimator is defined on [0, 1].  The game remains
        # zero-sum at backup; this affine map is only the bandit update scale.
        estimate = (0.5 * (_clip_reward(reward) + 1.0)) / probability
        scale = gamma / max(1, int(action_count))
        exponent = max(-40.0, min(40.0, scale * estimate))
        stat.weight = max(1.0e-30, min(1.0e30, stat.weight * math.exp(exponent)))

    def _node(self, state: Any, context_key: str) -> Tuple[PublicNode, bool]:
        state_id = public_state_key(state)
        key = (context_key, state_id)
        node = self._nodes.get(key)
        if node is None:
            node = PublicNode(context_key=context_key, state_key=state_id, state=state)
            self._nodes[key] = node
            return node, False
        # A collision in an externally supplied key is unsafe: do not reuse an
        # approximate or different observable state just because its key matched.
        if public_state_key(node.state) != state_id:
            raise ValueError("public-state hash collision or mutated state")
        return node, True

    def _leaf_value(self, state: Any) -> float:
        method = getattr(self.model, "leaf_value", None)
        if not callable(method):
            return 0.0
        return _clip_reward(method(state))

    def _backup(self, nodes: Sequence[PublicNode], edges: Sequence[Tuple[PublicNode, str, str, float, float]],
                value_p1: float, gamma: float) -> None:
        value_p1 = _clip_reward(value_p1)
        for node in nodes:
            node.visits += 1
            node.value_sum += value_p1
        for node, p1_key, p2_key, p1_probability, p2_probability in edges:
            p1_stat = node.p1_actions[p1_key]
            p2_stat = node.p2_actions[p2_key]
            p1_stat.visits += 1
            p1_stat.value_sum += value_p1
            p2_stat.visits += 1
            p2_stat.value_sum -= value_p1
            joint = node.joint.setdefault((p1_key, p2_key), JointStat())
            joint.visits += 1
            joint.value_sum += value_p1
            self._update_exp3(p1_stat, p1_probability, value_p1, gamma, len(node.p1_actions))
            self._update_exp3(p2_stat, p2_probability, -value_p1, gamma, len(node.p2_actions))

    @staticmethod
    def _visit_distribution(stats: Mapping[str, ActionStat], gamma: float) -> Mapping[str, float]:
        keys = tuple(sorted(stats))
        visits = [float(stats[key].visits) for key in keys]
        if sum(visits) > 0.0:
            values = _normalise(visits)
        else:
            _keys, values = SimultaneousMCTS._exp3_distribution(stats, gamma)
        return {key: values[index] for index, key in enumerate(keys)}

    @staticmethod
    def _select_deploy_action(stats: Mapping[str, ActionStat], safe_action: Any, player: int) -> Any:
        if not stats:
            return safe_action
        safe_key = action_key(safe_action, player)
        selected_key = max(sorted(stats), key=lambda key: (stats[key].visits, stats[key].value_sum, key == safe_key, key))
        return stats[selected_key].action

    def search(self, root_state: Any, config: SearchConfig) -> SearchResult:
        settings = config.normalised()
        context_key = self._context_key()
        root, existed = self._node(root_state, context_key)
        self._ensure_actions(root)
        root_key = (context_key, root.state_key)
        # Reuse is permitted only because both the context (config/support/model
        # version) and canonical observable public state matched exactly.
        root_reused = existed
        self._last_root = root_key
        # Preserve the exact model's legal-action ordering for its fallback
        # contract.  The statistics maps are canonical-hash ordered for search,
        # which is deliberately unrelated to the model's declared safe action.
        p1_safe = self._safe_action(root_state, 1, tuple(self.model.legal_actions(root_state, 1)))
        p2_safe = self._safe_action(root_state, 2, tuple(self.model.legal_actions(root_state, 2)))

        def stopped() -> bool:
            if settings.should_stop is None:
                return False
            try:
                return bool(settings.should_stop())
            except Exception:
                return True

        if settings.max_simulations <= 0 or stopped():
            return SearchResult(p1_safe, p2_safe, self._visit_distribution(root.p1_actions, settings.exp3_gamma),
                                self._visit_distribution(root.p2_actions, settings.exp3_gamma), 0.0, 0, 0,
                                root_reused, True, "deadline-before-search")

        rng = random.Random(settings.seed)
        completed = 0
        max_depth_reached = 0
        stopped_early = False
        for _simulation in range(settings.max_simulations):
            if stopped():
                stopped_early = True
                break
            node = root
            path_nodes: List[PublicNode] = [root]
            edges: List[Tuple[PublicNode, str, str, float, float]] = []
            value: Optional[float] = None
            invalid = False
            for depth in range(settings.max_depth):
                if stopped():
                    stopped_early = True
                    invalid = True
                    break
                self._ensure_actions(node)
                p1_keys, p1_probabilities = self._exp3_distribution(node.p1_actions, settings.exp3_gamma)
                p2_keys, p2_probabilities = self._exp3_distribution(node.p2_actions, settings.exp3_gamma)
                p1_key, p1_probability = self._sample(p1_keys, p1_probabilities, rng)
                p2_key, p2_probability = self._sample(p2_keys, p2_probabilities, rng)
                outcome = self.model.step_joint(node.state, node.p1_actions[p1_key].action,
                                                node.p2_actions[p2_key].action)
                if not isinstance(outcome, JointOutcome) or not outcome.complete:
                    invalid = True
                    break
                edges.append((node, p1_key, p2_key, p1_probability, p2_probability))
                max_depth_reached = max(max_depth_reached, depth + 1)
                if outcome.terminal_value_p1 is not None:
                    value = _clip_reward(outcome.terminal_value_p1)
                    break
                if outcome.next_state is None:
                    invalid = True
                    break
                child, child_existed = self._node(outcome.next_state, context_key)
                node.joint.setdefault((p1_key, p2_key), JointStat()).child_key = (context_key, child.state_key)
                path_nodes.append(child)
                node = child
                if not child_existed or depth + 1 >= settings.max_depth:
                    value = self._leaf_value(child.state)
                    break
            if invalid or value is None:
                continue
            self._backup(path_nodes, edges, value, settings.exp3_gamma)
            completed += 1

        fallback = completed == 0
        p1_policy = self._visit_distribution(root.p1_actions, settings.exp3_gamma)
        p2_policy = self._visit_distribution(root.p2_actions, settings.exp3_gamma)
        p1_action = p1_safe if fallback else self._select_deploy_action(root.p1_actions, p1_safe, 1)
        p2_action = p2_safe if fallback else self._select_deploy_action(root.p2_actions, p2_safe, 2)
        value = root.value_sum / float(root.visits) if root.visits else 0.0
        reason = "completed"
        if fallback:
            reason = "no-complete-exact-simulation"
        elif stopped_early:
            reason = "deadline-after-complete-simulations"
        return SearchResult(p1_action, p2_action, p1_policy, p2_policy, value, completed,
                            max_depth_reached, root_reused, fallback, reason)
