"""Exact joint-transition bridge and explicit action abstraction.

``ExactJointModel`` delegates every expanded edge to the vendored
``core.game.NodeArena.step_joint`` / ``resolve_joint`` mechanics path.  It
never scores an imagined joint matrix.  The only action abstraction is the
deterministic, public-only finite support compiled by ``core.candidates``;
each candidate is converted once into the immutable exact ``FullAction``
command stream before search.
"""
from __future__ import annotations

import hashlib
import json
import math
from typing import Any, Dict, Iterable, Mapping, Optional, Sequence, Tuple

try:  # Upload entrypoint puts the algorithm root on sys.path.
    from core.game import (
        FullAction, JavaEngineTimingTiebreakPolicy, MobileDeploy, NodeArena,
        NoGuessTerminalPolicy, PlayerState, PublicState, StationaryOp,
        StructureState, state_hash,
    )
    from core.candidates import generate_candidates
except ImportError:  # Package-style tests import algos.terminal_sm_mcts_rl.
    from ..game import (
        FullAction, JavaEngineTimingTiebreakPolicy, MobileDeploy, NodeArena,
        NoGuessTerminalPolicy, PlayerState, PublicState, StationaryOp,
        StructureState, state_hash,
    )
    from ..candidates import generate_candidates

from .mcts import JointOutcome, action_key


def _finite(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return result if math.isfinite(result) else default


def _config_digest(config: Mapping[str, Any]) -> str:
    """Hash the complete caller config without modifying it."""
    try:
        wire = json.dumps(config, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                          allow_nan=False).encode("utf-8")
    except (TypeError, ValueError):
        # An unreadable config is not an invitation to reuse an old tree.
        wire = b"unserializable-config"
    return hashlib.sha256(wire).hexdigest()


def _normalise_economy_provenance(config: Mapping[str, Any]) -> Dict[str, Any]:
    """Copy config and restore only the verified legacy schedule when stripped.

    The event config exposes unit/economy numbers but not this provenance tag;
    the copied engine/replay contract establishes the legacy restore ordering.
    This never mutates the caller's config and does not invent a unit stat.
    """
    copied = dict(config)
    resources = copied.get("resources")
    declared = copied.get("economyRestoreRule")
    if declared is None and isinstance(resources, Mapping):
        declared = resources.get("economyRestoreRule")
    if declared is None:
        copied["economyRestoreRule"] = "legacy"
    return copied


def _xy_from_operation(operation: Any) -> Tuple[Any, Any]:
    xy = getattr(operation, "xy", None)
    x = getattr(operation, "x", None)
    y = getattr(operation, "y", None)
    if (x is None or y is None) and isinstance(xy, (tuple, list)) and len(xy) == 2:
        x = xy[0] if x is None else x
        y = xy[1] if y is None else y
    return x, y


def _unit_from_operation(operation: Any) -> Any:
    unit = getattr(operation, "unit", None)
    return getattr(operation, "unit_type", None) if unit is None else unit


def core_action_from_candidate(action: Any) -> FullAction:
    """Convert one compiled public action into the exact engine command type.

    No action is altered or completed here.  In particular, command order,
    upgrade/removal semantics, and mobile packet counts remain exact.
    """
    stationary = []
    mobile = []
    for index, operation in enumerate(tuple(getattr(action, "stationary", ()) or ())):
        kind = str(getattr(operation, "kind", "")).lower()
        x, y = _xy_from_operation(operation)
        if x is None or y is None:
            raise ValueError("candidate stationary operation lacks coordinates")
        unit = _unit_from_operation(operation)
        stationary.append(StationaryOp(
            kind=kind,
            xy=(int(x), int(y)),
            unit_type=(int(unit) if kind == "build" and unit is not None else None),
            order=index,
        ))
    for index, operation in enumerate(tuple(getattr(action, "mobile", ()) or ())):
        x, y = _xy_from_operation(operation)
        unit = _unit_from_operation(operation)
        count = getattr(operation, "count", None)
        if None in (x, y, unit, count):
            raise ValueError("candidate mobile operation lacks a complete packet")
        mobile.append(MobileDeploy(int(unit), (int(x), int(y)), int(count), order=index))
    return FullAction(stationary=tuple(stationary), mobile=tuple(mobile))


def core_state_from_live(live_state: Any, config: Mapping[str, Any]) -> PublicState:
    """Convert a public live snapshot without inventing missing engine IDs.

    Exact combat target/insertion ties require numeric server IDs.  Missing IDs
    are represented by ``identity_complete=False`` so the exact resolver fails
    closed and the runtime chooses its already-compiled safe action.
    """
    if isinstance(live_state, PublicState):
        return live_state
    players = []
    for name in ("p1", "p2"):
        source = getattr(live_state, name, None)
        if source is None:
            raise ValueError("live public state has no " + name)
        players.append(PlayerState(
            _finite(getattr(source, "hp", 0.0)),
            max(0.0, _finite(getattr(source, "sp", 0.0))),
            max(0.0, _finite(getattr(source, "mp", 0.0))),
        ))
    structures = []
    used_ids = set()
    identity_complete = bool(getattr(live_state, "identity_complete", False))
    for ordinal, source in enumerate(tuple(getattr(live_state, "structures", ()) or ())):
        try:
            uid = getattr(source, "engine_uid", None)
            if isinstance(uid, bool) or uid is None:
                raise ValueError("missing numeric engine uid")
            uid = int(uid)
            if uid in used_ids:
                raise ValueError("duplicate engine uid")
            used_ids.add(uid)
            player = int(getattr(source, "player"))
            raw_unit = getattr(source, "unit", None)
            unit_type = int(getattr(source, "unit_type", None) if raw_unit is None else raw_unit)
            x, y = int(getattr(source, "x")), int(getattr(source, "y"))
            creation_id = str(getattr(source, "creation_id", "live:%d" % uid))
            if not creation_id:
                creation_id = "live:%d" % uid
            structures.append(StructureState(
                creation_id=creation_id, player=player, unit_type=unit_type, xy=(x, y),
                hp=max(0.0, _finite(getattr(source, "hp", 0.0))),
                upgraded=bool(getattr(source, "upgraded", False)),
                age=max(0, int(getattr(source, "age", 0))), engine_uid=uid,
            ))
        except (AttributeError, TypeError, ValueError, OverflowError):
            identity_complete = False
            continue
    next_uid = max([1] + [int(item.engine_uid) + 1 for item in structures if item.engine_uid is not None])
    return PublicState(
        turn=max(0, int(getattr(live_state, "turn", 0))), p1=players[0], p2=players[1],
        structures=tuple(structures), history=tuple(getattr(live_state, "history", ()) or ()),
        next_uid=next_uid, identity_complete=identity_complete,
    )


class ExactJointModel:
    """The exact dynamics and public candidate abstraction used by SM-MCTS.

    Leaf evaluator: a checkpoint value head when supplied, otherwise the
    bounded public HP differential.  The latter is an explicitly weak fallback
    evaluator, not a claim of a solved full game.
    """

    SUPPORT_VERSION = "terminal-sm-mcts-rl.public-actions.v1"

    def __init__(self, config: Mapping[str, Any], guidance: Optional[Any] = None,
                 width: int = 8, max_frames: int = 200, turn_cap: Optional[int] = 100) -> None:
        if not isinstance(config, Mapping):
            raise ValueError("exact model requires an immutable mapping config")
        self.config = _normalise_economy_provenance(config)
        self.guidance = guidance
        self.width = max(1, int(width))
        self.max_frames = max(1, int(max_frames))
        self.turn_cap = None if turn_cap is None else max(1, int(turn_cap))
        self._config_digest = _config_digest(self.config)
        self._arena = NodeArena()
        self._node_ids: Dict[str, str] = {}
        self._actions: Dict[Tuple[str, int], Tuple[FullAction, ...]] = {}
        self._safe: Dict[Tuple[str, int], FullAction] = {}

    def tree_context_key(self) -> str:
        checkpoint_id = "none"
        if self.guidance is not None:
            checkpoint_id = str(getattr(self.guidance, "checkpoint_id", "in-memory"))
        return "|".join((self.SUPPORT_VERSION, self._config_digest, str(self.width), checkpoint_id))

    def legal_actions(self, state: PublicState, player: int) -> Tuple[FullAction, ...]:
        state_id = state_hash(state)
        cache_key = (state_id, int(player))
        cached = self._actions.get(cache_key)
        if cached is not None:
            return cached
        candidates = generate_candidates(state, int(player), self.config, width=self.width, deadline=None)
        source_actions = tuple(getattr(candidates, "actions", ()) or ())
        exact_actions = tuple(core_action_from_candidate(action) for action in source_actions)
        if not exact_actions:
            exact_actions = (FullAction.hold(),)
        # Candidate compiler already deduplicates; repeat the exact-action check
        # because conversion is a semantic boundary with independently versioned types.
        seen = set()
        unique = []
        for action in exact_actions:
            key = action_key(action, int(player))
            if key not in seen:
                seen.add(key)
                unique.append(action)
        exact_actions = tuple(unique)
        safe_source = getattr(candidates, "safe_action", source_actions[0] if source_actions else None)
        safe = core_action_from_candidate(safe_source) if safe_source is not None else exact_actions[0]
        safe_key = action_key(safe, int(player))
        by_key = {action_key(action, int(player)): action for action in exact_actions}
        self._safe[cache_key] = by_key.get(safe_key, exact_actions[0])
        self._actions[cache_key] = exact_actions
        return exact_actions

    def safe_action(self, state: PublicState, player: int, actions: Sequence[FullAction]) -> FullAction:
        cache_key = (state_hash(state), int(player))
        if cache_key not in self._safe:
            self.legal_actions(state, player)
        return self._safe.get(cache_key, actions[0] if actions else FullAction.hold())

    def policy_prior(self, state: PublicState, player: int, actions: Sequence[FullAction]) -> Mapping[str, float]:
        if self.guidance is None:
            return {}
        method = getattr(self.guidance, "policy_prior", None)
        if not callable(method):
            return {}
        return method(state, int(player), tuple(actions))

    def leaf_value(self, state: PublicState) -> float:
        if self.guidance is not None:
            method = getattr(self.guidance, "value", None)
            if callable(method):
                try:
                    value = _finite(method(state, 1), float("nan"))
                    if math.isfinite(value):
                        return max(-1.0, min(1.0, value))
                except Exception:
                    pass
        scale = max(1.0, abs(_finite(state.p1.hp)), abs(_finite(state.p2.hp)))
        return max(-1.0, min(1.0, (_finite(state.p1.hp) - _finite(state.p2.hp)) / scale))

    def step_joint(self, state: PublicState, action_p1: FullAction, action_p2: FullAction) -> JointOutcome:
        state_id = state_hash(state)
        node_id = self._node_ids.get(state_id)
        if node_id is None:
            self._arena, node_id = self._arena.with_begin(state)
            self._node_ids[state_id] = node_id
        # Future accumulated move times are not observable inside a rollout.
        # NoGuessTerminalPolicy therefore exposes an equal-HP cap as unresolved
        # rather than fabricating a board-value tiebreak.
        self._arena, transition = self._arena.step_joint(
            node_id, action_p1, action_p2, self.config, max_frames=self.max_frames,
            terminal_policy=NoGuessTerminalPolicy(), turn_cap=self.turn_cap,
        )
        if transition.next_state is not None:
            if not transition.node_id:
                return JointOutcome(None, None, False, "exact-successor-node-id-unavailable")
            self._node_ids[state_hash(transition.next_state)] = transition.node_id
            return JointOutcome(transition.next_state, None, bool(transition.complete), transition.backend)
        if transition.terminal_utility_p1 is not None and transition.complete:
            return JointOutcome(None, transition.terminal_utility_p1, True,
                                transition.terminal_reason or transition.backend)
        return JointOutcome(None, None, False, transition.terminal_reason or transition.backend)
