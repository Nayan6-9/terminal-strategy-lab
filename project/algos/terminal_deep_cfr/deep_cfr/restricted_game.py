"""Multi-turn simultaneous restricted game backed by the exact mechanics core.

This is a *depth-limited restricted game*, not a full-game GTO claim.  At each
public pre-deploy state both players receive the deterministic, legality-checked
compiler support.  The immutable joint resolver then commits both hidden actions
simultaneously.  A horizon leaf is scored only by cfg-normalized public HP; an
unresolved engine terminal is explicitly incomplete rather than guessed.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Sequence, Tuple

from core.candidates import generate_candidates
from core.game.arena import NodeArena
from core.game.model import FullAction, MobileDeploy, PublicState, StationaryOp
from core.game.policy import NoGuessTerminalPolicy
from core.solvers.game import Transition

from .contracts import ContractError
from .features import action_matrix, state_features


@dataclass(frozen=True)
class RestrictedNode:
    """A state identity plus depth; equal boards at different depths differ."""

    arena_node_id: str
    depth: int


def _candidate_to_exact(action: Any) -> FullAction:
    stationary = []
    mobile = []
    for ordinal, operation in enumerate(tuple(getattr(action, "stationary", ()))):
        kind = str(getattr(operation, "kind", "")).lower()
        xy = getattr(operation, "xy", None)
        if xy is None:
            xy = (getattr(operation, "x", None), getattr(operation, "y", None))
        try:
            xy = (int(xy[0]), int(xy[1]))
        except (TypeError, ValueError, IndexError):
            raise ContractError("candidate stationary operation lacks coordinates")
        raw_unit = getattr(operation, "unit_type", getattr(operation, "unit", None))
        if kind == "build":
            try:
                stationary.append(StationaryOp("build", xy, int(raw_unit), order=ordinal))
            except (TypeError, ValueError):
                raise ContractError("candidate build operation lacks stationary type")
        elif kind in ("upgrade", "remove"):
            stationary.append(StationaryOp(kind, xy, order=ordinal))
        else:
            raise ContractError("candidate has unknown stationary operation %r" % kind)
    for ordinal, operation in enumerate(tuple(getattr(action, "mobile", ()))):
        xy = getattr(operation, "xy", None)
        if xy is None:
            xy = (getattr(operation, "x", None), getattr(operation, "y", None))
        try:
            xy = (int(xy[0]), int(xy[1]))
            unit = int(getattr(operation, "unit_type", getattr(operation, "unit", None)))
            count = int(getattr(operation, "count", 0))
        except (TypeError, ValueError, IndexError):
            raise ContractError("candidate mobile operation is malformed")
        mobile.append(MobileDeploy(unit, xy, count, order=ordinal))
    return FullAction(tuple(stationary), tuple(mobile))


class ExactRestrictedGame(object):
    """Exact multi-turn simultaneous game with a documented finite horizon.

    ``horizon`` counts resolved joint deploy/action phases.  The terminal leaf
    reward is ``(p1.hp - p2.hp) / cfg.resources.startingHP``.  It is a narrow,
    deterministic payoff definition for this restricted game, not a heuristic
    description of the real competition's full terminal/tiebreak utility.
    """

    def __init__(self, state: PublicState, cfg: Any, horizon: int, width: int,
                 max_frames: int = 200, turn_cap: int = None) -> None:
        if not isinstance(state, PublicState):
            raise TypeError("ExactRestrictedGame requires immutable PublicState")
        if type(horizon) is not int or horizon < 1:
            raise ValueError("horizon must be a positive integer")
        if type(width) is not int or width < 1:
            raise ValueError("width must be a positive integer")
        if type(max_frames) is not int or max_frames < 1:
            raise ValueError("max_frames must be a positive integer")
        self.cfg = cfg
        self.horizon = horizon
        self.width = width
        self.max_frames = max_frames
        self.turn_cap = turn_cap
        self._arena, root = NodeArena().with_begin(state)
        self._root = RestrictedNode(root, 0)
        self._supports = {}
        self._terminal = {}

    def begin(self, state: Any = None) -> RestrictedNode:
        if state is not None:
            raise ValueError("restricted game root is immutable")
        return self._root

    def _state(self, node: RestrictedNode) -> PublicState:
        return self._arena.state(node.arena_node_id)

    def is_terminal(self, node: RestrictedNode) -> bool:
        return node in self._terminal or node.depth >= self.horizon

    def terminal_utility(self, node: RestrictedNode) -> float:
        if node in self._terminal:
            return self._terminal[node]
        if node.depth < self.horizon:
            raise ValueError("node is not terminal")
        state = self._state(node)
        try:
            from core.game.mechanics import config_adapter
            hp_scale = max(1.0, float(config_adapter(self.cfg).starting_hp))
        except Exception as exc:
            raise ContractError("cfg cannot normalize restricted leaf utility: %s" % type(exc).__name__)
        return max(-1.0, min(1.0, (float(state.p1.hp) - float(state.p2.hp)) / hp_scale))

    def public_key(self, node: RestrictedNode) -> Any:
        return {"state": self._state(node).stable_hash(), "depth": node.depth}

    def support_version(self, node: RestrictedNode, player: int) -> Any:
        support = self._support(node, player)
        return {
            "depth": node.depth,
            "player": player,
            "candidate_hashes": [action.stable_hash(player) for action in support],
        }

    def _support(self, node: RestrictedNode, player: int) -> Tuple[FullAction, ...]:
        key = (node, player)
        known = self._supports.get(key)
        if known is not None:
            return known
        compiled = generate_candidates(self._state(node), player, self.cfg, self.width)
        converted = tuple(_candidate_to_exact(action) for action in compiled.actions)
        if not converted:
            raise ContractError("candidate compiler returned empty support")
        hashes = [action.stable_hash(player) for action in converted]
        if len(hashes) != len(set(hashes)):
            raise ContractError("candidate compiler conversion created duplicate actions")
        self._supports[key] = converted
        return converted

    def actions(self, node: RestrictedNode, player: int) -> Sequence[FullAction]:
        if player not in (1, 2):
            raise ValueError("players are 1 and 2")
        if self.is_terminal(node):
            return ()
        return self._support(node, player)

    def action_records(self, node: RestrictedNode, player: int) -> Sequence[Any]:
        # The common solver helper will canonicalize these immutable actions.
        return self.actions(node, player)

    def step_joint(self, node: RestrictedNode, action_p1: FullAction, action_p2: FullAction,
                   _cfg: Any = None) -> Transition:
        if self.is_terminal(node):
            return Transition(complete=False, metadata={"reason": "stepped-terminal-node"})
        self._arena, raw = self._arena.step_joint(
            node.arena_node_id, action_p1, action_p2, self.cfg,
            max_frames=self.max_frames, terminal_policy=NoGuessTerminalPolicy(), turn_cap=self.turn_cap,
        )
        metadata = {
            "backend": raw.backend,
            "terminal_reason": raw.terminal_reason,
            "action_phase_complete": raw.action_phase_complete,
            "depth": node.depth,
        }
        if not raw.complete:
            return Transition(complete=False, metadata=metadata)
        if raw.terminal_utility_p1 is not None:
            # Terminal children need action provenance in their identity: two
            # joint actions can end from one parent with different utilities.
            child = RestrictedNode(
                "terminal:%s:%s:%s" % (node.arena_node_id, raw.p1_action_hash, raw.p2_action_hash),
                node.depth + 1,
            )
            self._terminal[child] = float(raw.terminal_utility_p1)
            return Transition(next_node=child, complete=True, metadata=metadata)
        if raw.node_id is None:
            # Exact mechanics deliberately refuses an unresolved terminal.
            return Transition(complete=False, metadata=metadata)
        child = RestrictedNode(raw.node_id, node.depth + 1)
        return Transition(next_node=child, complete=True, metadata=metadata)

    def deep_cfr_features(self, node: RestrictedNode, player: int,
                          actions: Sequence[FullAction]) -> Tuple[list[float], list[list[float]], list[str]]:
        state = self._state(node)
        return (
            state_features(state, player, self.cfg),
            action_matrix(actions, player, self.cfg),
            [action.stable_hash(player) for action in actions],
        )

    def restricted_game_metadata(self, node: RestrictedNode) -> Dict[str, Any]:
        return {
            "kind": "depth_limited_simultaneous_restricted_game",
            "horizon": self.horizon,
            "depth": node.depth,
            "candidate_width": self.width,
            "leaf_utility": "cfg_normalized_hp_difference",
            "public_state_sha256": self._state(node).stable_hash(),
        }
