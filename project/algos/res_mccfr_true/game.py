"""On-demand H3 public-state restricted extensive game.

The tree advances through three genuine joint deploy/action/restore transitions.
Every child is a new public state containing resources, persistent structures,
pending removals, and bounded public action/breach history.  No normal-form
payoff matrix or macro-row selector is constructed.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import math
from typing import Any, Callable, Mapping, Sequence

try:
    from algos.res_cfr.core.game import PublicState, config_adapter, resolve_joint
    from algos.res_cfr.core.game.model import (
        FullAction as MechanicsFullAction,
        MobileDeploy as MechanicsMobileDeploy,
        StationaryOp as MechanicsStationaryOp,
    )
except ImportError:  # built submission layout
    from core.game import PublicState, config_adapter, resolve_joint  # type: ignore[no-redef]
    from core.game.model import (  # type: ignore[no-redef]
        FullAction as MechanicsFullAction,
        MobileDeploy as MechanicsMobileDeploy,
        StationaryOp as MechanicsStationaryOp,
    )

from .actions import (
    ActionChoice,
    ActionSupport,
    CompleteActionGenerator,
    FullAction as CandidateFullAction,
    MobileOp as CandidateMobileOp,
    StationaryOp as CandidateStationaryOp,
)
from .types import IncompleteGameError, InfoSetKey, Transition, canonical_bytes, finite
from .util import deadline_expired


HORIZON = 3


def _exact_integer(value: Any, field_name: str) -> int:
    """Accept only exact integral candidate fields at the mechanics boundary."""

    if isinstance(value, bool):
        raise TypeError(f"{field_name} must be an integer, not a boolean")
    try:
        result = int(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise TypeError(f"{field_name} must be an integer") from exc
    try:
        exact = value == result
    except Exception as exc:
        raise TypeError(f"{field_name} must be an integer") from exc
    if not bool(exact):
        raise TypeError(f"{field_name} must be an integer")
    return result


def candidate_action_to_mechanics(action: CandidateFullAction) -> MechanicsFullAction:
    """Convert the candidate action schema into the exact game schema.

    The two packages intentionally use different immutable action models.  The
    mechanics record uses ``unit_type`` only for builds, while candidate
    upgrade/remove operations carry the unit observed by the compiler.  This
    explicit fail-closed adapter also fixes each stream's replay order.
    """

    if not isinstance(action, CandidateFullAction):
        raise TypeError("candidate action must be candidates.model.FullAction")

    stationary: list[MechanicsStationaryOp] = []
    for order, operation in enumerate(action.stationary):
        if not isinstance(operation, CandidateStationaryOp):
            raise TypeError("candidate stationary stream contains an invalid operation")
        kind = str(operation.kind)
        if kind not in {"build", "upgrade", "remove"}:
            raise ValueError(f"unsupported candidate stationary kind {kind!r}")
        xy = (
            _exact_integer(operation.x, f"stationary[{order}].x"),
            _exact_integer(operation.y, f"stationary[{order}].y"),
        )
        unit_type = None
        if kind == "build":
            unit_type = _exact_integer(operation.unit, f"stationary[{order}].unit")
            if unit_type not in (0, 1, 2):
                raise ValueError("candidate build unit must be stationary")
        stationary.append(MechanicsStationaryOp(kind, xy, unit_type, order=order))

    mobile: list[MechanicsMobileDeploy] = []
    for order, operation in enumerate(action.mobile):
        if not isinstance(operation, CandidateMobileOp):
            raise TypeError("candidate mobile stream contains an invalid operation")
        unit_type = _exact_integer(operation.unit, f"mobile[{order}].unit")
        if unit_type not in (3, 4, 5):
            raise ValueError("candidate mobile unit must be mobile")
        count = _exact_integer(operation.count, f"mobile[{order}].count")
        if count <= 0:
            raise ValueError("candidate mobile count must be positive")
        xy = (
            _exact_integer(operation.x, f"mobile[{order}].x"),
            _exact_integer(operation.y, f"mobile[{order}].y"),
        )
        mobile.append(MechanicsMobileDeploy(unit_type, xy, count, order=order))

    return MechanicsFullAction(tuple(stationary), tuple(mobile))


def _expected_resolver_operations(
    action_p1: MechanicsFullAction,
    action_p2: MechanicsFullAction,
) -> tuple[tuple[Any, ...], ...]:
    expected: list[tuple[Any, ...]] = []
    for player, action in ((1, action_p1), (2, action_p2)):
        for order, operation in enumerate(action.ordered_stationary()):
            expected.append((
                player,
                "stationary",
                order,
                operation.kind,
                operation.unit_type,
                operation.xy,
                None,
            ))
    for player, action in ((1, action_p1), (2, action_p2)):
        for order, operation in enumerate(action.ordered_mobile()):
            expected.append((
                player,
                "mobile",
                order,
                "deploy",
                operation.unit_type,
                operation.xy,
                operation.count,
            ))
    return tuple(expected)


def _accepted_resolver_operation(value: Any) -> tuple[Any, ...]:
    if not isinstance(value, Mapping):
        raise TypeError("accepted operation must be a mapping")
    player = _exact_integer(value.get("player"), "accepted.player")
    if player not in (1, 2):
        raise ValueError("accepted player must be 1 or 2")
    stream = value.get("stream")
    if stream not in {"stationary", "mobile"}:
        raise ValueError("accepted stream must be stationary or mobile")
    order = _exact_integer(value.get("order"), "accepted.order")
    raw_xy = value.get("xy")
    if isinstance(raw_xy, (str, bytes, bytearray)):
        raise TypeError("accepted xy must contain two integers")
    try:
        xy_values = tuple(raw_xy)
    except (TypeError, ValueError) as exc:
        raise TypeError("accepted xy must contain two integers") from exc
    if len(xy_values) != 2:
        raise ValueError("accepted xy must contain two integers")
    xy = (
        _exact_integer(xy_values[0], "accepted.xy[0]"),
        _exact_integer(xy_values[1], "accepted.xy[1]"),
    )

    if stream == "stationary":
        kind = value.get("kind")
        if kind not in {"build", "upgrade", "remove"}:
            raise ValueError("accepted stationary kind is invalid")
        if "count" in value or "requested" in value or "unit" in value or "unit_type" in value:
            raise ValueError("accepted stationary operation has unexpected semantic fields")
        if kind == "build":
            if "type" not in value:
                raise ValueError("accepted build has no unit type")
            unit_type = _exact_integer(value.get("type"), "accepted.type")
        else:
            if "type" in value:
                raise ValueError("accepted upgrade/remove must omit unit type")
            unit_type = None
        return player, stream, order, kind, unit_type, xy, None

    if value.get("kind", "deploy") != "deploy":
        raise ValueError("accepted mobile kind is invalid")
    if "unit" in value or "unit_type" in value:
        raise ValueError("accepted mobile operation has unexpected unit fields")
    if "type" not in value or "count" not in value or "requested" not in value:
        raise ValueError("accepted mobile operation is missing type/count/requested")
    unit_type = _exact_integer(value.get("type"), "accepted.type")
    count = _exact_integer(value.get("count"), "accepted.count")
    requested = _exact_integer(value.get("requested"), "accepted.requested")
    if count <= 0 or requested != count:
        raise ValueError("accepted mobile count differs from requested count")
    return player, stream, order, "deploy", unit_type, xy, count


def _resolver_operation_integrity_error(
    resolved: Any,
    action_p1: MechanicsFullAction,
    action_p2: MechanicsFullAction,
) -> str | None:
    diagnostics_method = getattr(resolved, "diagnostics_dict", None)
    try:
        diagnostics = diagnostics_method() if callable(diagnostics_method) else getattr(
            resolved, "diagnostics", None,
        )
    except Exception:
        return "diagnostics-unreadable"
    if not isinstance(diagnostics, Mapping):
        return "diagnostics-missing"
    accepted, rejected = diagnostics.get("accepted"), diagnostics.get("rejected")
    if not isinstance(accepted, (tuple, list)) or not isinstance(rejected, (tuple, list)):
        return "diagnostics-streams-missing"
    if rejected:
        return "rejected-operations"
    try:
        actual = tuple(_accepted_resolver_operation(operation) for operation in accepted)
    except (TypeError, ValueError, OverflowError):
        return "accepted-operation-schema"
    if actual != _expected_resolver_operations(action_p1, action_p2):
        return "accepted-operation-mismatch"
    return None


@dataclass(frozen=True)
class _Node:
    node_id: str
    state: PublicState
    depth: int


def _material(state: PublicState, player: int, rules: Any) -> float:
    value = max(0.0, finite(state.player(player).sp, "SP"))
    for structure in state.structures:
        if int(structure.player) != player:
            continue
        paid = finite(rules.total_paid_sp(structure.unit_type, structure.upgraded), "paid SP")
        full_hp = finite(rules.full_hp(structure.unit_type, structure.upgraded), "full HP")
        if paid < 0.0 or full_hp <= 0.0:
            continue
        fraction = max(0.0, min(1.0, finite(structure.hp, "structure HP") / full_hp))
        if structure.removal_turn is not None:
            fraction *= max(0.0, min(1.0, finite(rules.stat(
                structure.unit_type, structure.upgraded,
            ).refund_pct, "refund percentage")))
        value += paid * fraction
    return value


def leaf_utility(state: PublicState, cfg: Any) -> float:
    """Finite, antisymmetric, config-scaled H3 leaf evaluation.

    This is a restricted-horizon value, not a full-game payoff claim.  HP,
    surviving/refundable stationary capital, and MP are normalized only with
    values read from the supplied config and symmetric state maxima.  Swapping
    the actors negates the result exactly (up to floating arithmetic).
    """

    rules = config_adapter(cfg)
    p1, p2 = state.p1, state.p2
    hp_scale = max(1.0, finite(rules.starting_hp, "starting HP"), abs(p1.hp), abs(p2.hp))
    hp_term = (finite(p1.hp) - finite(p2.hp)) / hp_scale

    capital1, capital2 = _material(state, 1, rules), _material(state, 2, rules)
    capital_scale = max(1.0, finite(rules.starting_sp, "starting SP"), abs(capital1), abs(capital2))
    capital_term = (capital1 - capital2) / capital_scale

    configured_mp_scale = max(
        1.0,
        finite(rules.starting_mp, "starting MP"),
        finite(getattr(rules, "mp_cap", 0.0), "MP cap"),
    )
    mp_scale = max(configured_mp_scale, abs(p1.mp), abs(p2.mp))
    mp_term = (finite(p1.mp) - finite(p2.mp)) / mp_scale

    # Equal component weights state only the restricted value convention.  All
    # dimensional scales and material conversion are supplied by cfg.
    result = math.tanh((hp_term + capital_term + mp_term) / 3.0)
    if not math.isfinite(result):
        raise ValueError("non-finite H3 leaf value")
    return float(result)


def _state_bytes(state: Any) -> bytes:
    method = getattr(state, "canonical_bytes", None)
    if not callable(method):
        return canonical_bytes(state)
    return bytes(method())


def _observation(before: PublicState, after: PublicState, resolved: Any) -> Mapping[str, Any]:
    before_ids = {item.creation_id for item in before.structures}
    after_ids = {item.creation_id for item in after.structures}
    summary = getattr(resolved, "summary", None)
    summary_dict = summary.as_dict() if summary is not None and hasattr(summary, "as_dict") else {}
    tail = after.history[-1] if after.history else None
    tail_payload = tail.payload_dict() if tail is not None and hasattr(tail, "payload_dict") else None
    return {
        "turn": int(after.turn),
        "resources": {
            "p1": [after.p1.hp, after.p1.sp, after.p1.mp],
            "p2": [after.p2.hp, after.p2.sp, after.p2.mp],
        },
        "removed_creation_ids": sorted(before_ids - after_ids),
        "new_creation_ids": sorted(after_ids - before_ids),
        "pending_removals": sorted(
            item.creation_id for item in after.structures if item.removal_turn is not None
        ),
        "action_phase": summary_dict,
        "public_history_tail": {
            "turn": getattr(tail, "turn", None),
            "kind": getattr(tail, "kind", None),
            "player": getattr(tail, "player", None),
            "payload": tail_payload,
        } if tail is not None else None,
    }


class RestrictedPublicGame:
    """A simultaneous hidden-action H3 game resolved one sampled cell at a time."""

    def __init__(
        self,
        state: PublicState,
        cfg: Any,
        *,
        generator: CompleteActionGenerator | None = None,
        horizon: int = HORIZON,
        deadline: Any = None,
        max_frames: int = 200,
        resolver: Callable[..., Any] = resolve_joint,
    ) -> None:
        if not isinstance(state, PublicState):
            raise TypeError("RestrictedPublicGame requires core.game.PublicState")
        if int(horizon) < HORIZON:
            raise ValueError("true restricted game requires at least three public transitions")
        self.state = state
        self.cfg = cfg
        self.generator = generator or CompleteActionGenerator()
        self.horizon = int(horizon)
        self.deadline = deadline
        self.max_frames = max(1, int(max_frames))
        self.resolver = resolver
        self._nodes: dict[str, _Node] = {}
        self._supports: dict[tuple[str, int], ActionSupport] = {}
        self._transition_cache: dict[tuple[str, bytes, bytes], Transition] = {}
        self.transitions_by_depth: dict[int, int] = {depth: 0 for depth in range(self.horizon)}
        self.observations: list[Mapping[str, Any]] = []
        self.support_failure: str | None = None
        self._root = self._register(state, 0)

    def _register(self, state: PublicState, depth: int) -> str:
        digest = hashlib.sha256(_state_bytes(state)).hexdigest()
        node_id = f"res-mccfr-h{self.horizon}:{int(depth)}:{digest}"
        previous = self._nodes.get(node_id)
        if previous is None:
            self._nodes[node_id] = _Node(node_id, state, int(depth))
        elif previous.state != state or previous.depth != int(depth):
            raise ValueError("public-state hash collision")
        return node_id

    def begin(self, state: Any | None = None) -> str:
        del state
        return self._root

    def node(self, node_id: str) -> _Node:
        try:
            return self._nodes[node_id]
        except KeyError as exc:
            raise ValueError("unknown restricted-game node") from exc

    def is_terminal(self, node_id: str) -> bool:
        del node_id
        return False

    def terminal_utility(self, node_id: str) -> float:
        raise ValueError(f"nonterminal public node has no utility: {node_id}")

    def _support(self, node_id: str, player: int) -> ActionSupport:
        player = int(player)
        if player not in (1, 2):
            raise ValueError("players are 1 and 2")
        key = (node_id, player)
        cached = self._supports.get(key)
        if cached is not None:
            return cached
        if self.support_failure is not None:
            raise IncompleteGameError(self.support_failure)
        if deadline_expired(self.deadline):
            self.support_failure = "deadline-before-action-support"
            raise IncompleteGameError(self.support_failure)
        node = self.node(node_id)
        support = self.generator.generate(node.state, player, self.cfg, deadline=self.deadline)
        if not support.complete or not support.actions:
            self.support_failure = ";".join(support.diagnostics) or "incomplete-action-support"
            raise IncompleteGameError(self.support_failure)
        self._supports[key] = support
        return support

    def actions(self, node_id: str, player: int) -> Sequence[ActionChoice]:
        return self._support(node_id, player).actions

    def public_key(self, node_id: str) -> bytes:
        return _state_bytes(self.node(node_id).state)

    def support_version(self, node_id: str, player: int) -> bytes:
        support = self._support(node_id, player)
        return canonical_bytes({
            "schema": "res-mccfr-support-v1",
            "abstraction": support.abstraction_hash,
            "depth": self.node(node_id).depth,
            "actions": [choice.action_id for choice in support.actions],
        })

    def infoset_key(self, node_id: str, player: int, pending_p1_action: Any = None) -> InfoSetKey:
        del pending_p1_action
        return InfoSetKey(
            hashlib.sha256(self.public_key(node_id)).digest(),
            int(player),
            hashlib.sha256(self.support_version(node_id, player)).digest(),
        )

    def p2_infoset_key(self, node_id: str, pending_p1_action: Any = None) -> InfoSetKey:
        return self.infoset_key(node_id, 2, pending_p1_action)

    def root_choices(self, player: int = 1) -> tuple[ActionChoice, ...]:
        return tuple(self.actions(self._root, player))

    def step_joint(
        self,
        node_id: str,
        action_p1: ActionChoice,
        action_p2: ActionChoice,
        cfg: Any | None = None,
    ) -> Transition:
        del cfg
        node = self.node(node_id)
        cache_key = (node_id, action_p1.action_id, action_p2.action_id)
        cached = self._transition_cache.get(cache_key)
        if cached is not None:
            return cached
        if deadline_expired(self.deadline):
            return Transition(complete=False, metadata={"reason": "deadline-before-transition"})
        support1 = {choice.action_id: choice for choice in self.actions(node_id, 1)}
        support2 = {choice.action_id: choice for choice in self.actions(node_id, 2)}
        if action_p1.action_id not in support1 or action_p2.action_id not in support2:
            return Transition(complete=False, metadata={"reason": "action-outside-public-support"})
        if not bool(node.state.identity_complete):
            return Transition(complete=False, metadata={"reason": "identity-unavailable"})

        try:
            mechanics_p1 = candidate_action_to_mechanics(support1[action_p1.action_id].action)
            mechanics_p2 = candidate_action_to_mechanics(support2[action_p2.action_id].action)
        except BaseException as exc:
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            return Transition(complete=False, metadata={
                "reason": "candidate-action-conversion-error:" + type(exc).__name__,
            })

        self.transitions_by_depth[node.depth] = self.transitions_by_depth.get(node.depth, 0) + 1
        try:
            resolved = self.resolver(
                node.state,
                mechanics_p1,
                mechanics_p2,
                self.cfg,
                max_frames=self.max_frames,
            )
        except BaseException as exc:
            if (
                isinstance(exc, (KeyboardInterrupt, SystemExit))
                or bool(getattr(exc, "_terminal_deadline", False))
                or exc.__class__.__name__ == "DeadlineExceeded"
            ):
                raise
            return Transition(complete=False, metadata={"reason": "resolver-error:" + type(exc).__name__})
        if deadline_expired(self.deadline):
            return Transition(complete=False, metadata={"reason": "deadline-after-transition"})
        operation_error = _resolver_operation_integrity_error(resolved, mechanics_p1, mechanics_p2)
        if operation_error is not None:
            return Transition(complete=False, metadata={
                "reason": "resolver-operation-integrity:" + operation_error,
                "backend": getattr(resolved, "backend", "unknown"),
            })
        if not bool(getattr(resolved, "complete", False)) or not bool(getattr(resolved, "action_phase_complete", False)):
            return Transition(complete=False, metadata={
                "reason": getattr(resolved, "terminal_reason", None) or "incomplete-action-phase",
                "backend": getattr(resolved, "backend", "unknown"),
            })
        terminal = getattr(resolved, "terminal_utility_p1", None)
        if terminal is not None:
            result = Transition(utility=finite(terminal, "terminal utility"), metadata={
                "depth": node.depth + 1,
                "terminal": True,
                "backend": getattr(resolved, "backend", "unknown"),
            })
            self._transition_cache[cache_key] = result
            return result
        next_state = getattr(resolved, "next_state", None)
        if not isinstance(next_state, PublicState):
            return Transition(complete=False, metadata={"reason": "missing-next-public-state"})

        observation = _observation(node.state, next_state, resolved)
        self.observations.append(observation)
        if node.depth + 1 >= self.horizon:
            result = Transition(utility=leaf_utility(next_state, self.cfg), metadata={
                "depth": self.horizon,
                "terminal": False,
                "leaf": "config-scaled-public-state-v1",
                "observation": observation,
                "backend": getattr(resolved, "backend", "unknown"),
            })
        else:
            result = Transition(next_node=self._register(next_state, node.depth + 1), metadata={
                "depth": node.depth + 1,
                "terminal": False,
                "observation": observation,
                "backend": getattr(resolved, "backend", "unknown"),
            })
        self._transition_cache[cache_key] = result
        return result

    def nodes_for_infoset(self, key: InfoSetKey) -> tuple[_Node, ...]:
        matches = []
        for node in self._nodes.values():
            try:
                if self.infoset_key(node.node_id, key.player) == key:
                    matches.append(node)
            except IncompleteGameError:
                continue
        return tuple(sorted(matches, key=lambda item: item.node_id))


__all__ = ["HORIZON", "RestrictedPublicGame", "candidate_action_to_mechanics", "leaf_utility"]
