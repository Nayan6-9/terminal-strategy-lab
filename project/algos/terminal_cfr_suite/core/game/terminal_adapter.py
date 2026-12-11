"""Public-state adapter for a depth-limited Terminal restricted game.

This is a finite *restricted* extensive-form game, not a full-game GTO model.
Each public deploy state has one simultaneous node.  Both complete supports are
compiled from that public state independently before either action is passed to
the exact mechanics bridge.  The bridge then exposes the accepted command
streams and action-phase summary through the next state's public history.

The game has no private chance state.  The only sequential implementation
detail is the solver's enumeration of a joint-action cell; P2's infoset is
always keyed from the original public state and support version, never a P1
pending action or candidate label.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any, Callable, Mapping

from ..candidates import CandidateSet, FullAction as CandidateAction, generate_candidates
from ..solvers.actions import ActionRecord, action_records
from ..solvers.game import Transition as SolverTransition
from .adapters import action_from_record
from .arena import NodeArena, NodeId
from .canonical import canonical_public_state, state_hash
from .mechanics import ConfigAdapter, config_adapter
from .model import FullAction, PublicState
from .policy import NoGuessTerminalPolicy, TerminalPolicy


SUPPORT_VERSION = "terminal-cfr-suite.support.v1"
PUBLIC_NODE_VERSION = "terminal-cfr-suite.public.v1"


def candidate_to_game_action(action: CandidateAction, player: int) -> FullAction:
    """Convert a resolved compiler action into the exact mechanics grammar.

    Candidate coordinates are already absolute.  The conversion intentionally
    drops the compiler-only label: labels are neither game actions nor private
    observations and must never create an information-set distinction.
    """
    if int(player) not in (1, 2):
        raise ValueError("player must be 1 or 2")
    return action_from_record(
        {"ops": action.replay_ops()}, actor=int(player), canonical_coordinates=False,
    )


@dataclass(frozen=True)
class SymmetricLeafUtility:
    """Config-derived symmetric leaf equation for a depth-limited game.

    For player ``i``, the public leaf score is::

        hp_weight * HP_i + sp_weight * SP_i + mp_weight * MP_i
        + material_weight * sum_s(paid_SP(s) * HP(s) / max_HP(s))

    The returned utility is ``score(P1) - score(P2)``.  All normalizers and
    unit costs/health are taken from the supplied configuration; no game stat
    is embedded in this evaluator.  It values an abstracted horizon leaf only
    and is not a terminal-game payoff or an equilibrium claim.
    """

    hp_weight: float
    sp_weight: float
    mp_weight: float
    material_weight: float

    @classmethod
    def from_config(cls, cfg: Any) -> "SymmetricLeafUtility":
        rules = config_adapter(cfg)
        raw = getattr(rules, "raw", {})
        resources = raw.get("resources", {}) if isinstance(raw, Mapping) else {}
        if not isinstance(resources, Mapping):
            raise ValueError("leaf utility requires cfg.resources")
        hp_scale = _positive_config(resources, "startingHP")
        sp_scale = max(_positive_config(resources, "startingCores"),
                       _positive_config(resources, "coresPerRound"))
        mp_scale = max(_positive_config(resources, "startingBits"),
                       _positive_config(resources, "bitsPerRound"),
                       _positive_config(resources, "maxBits"))
        return cls(
            hp_weight=1.0 / hp_scale,
            sp_weight=1.0 / sp_scale,
            mp_weight=1.0 / mp_scale,
            material_weight=1.0 / sp_scale,
        )

    def evaluate_p1(self, state: PublicState, rules: ConfigAdapter) -> float:
        def material(player: int) -> float:
            total = 0.0
            for structure in state.structures:
                if structure.player != player:
                    continue
                maximum = float(rules.full_hp(structure.unit_type, structure.upgraded))
                if not math.isfinite(maximum) or maximum <= 0.0:
                    raise ValueError("cfg has nonpositive stationary max health")
                paid = float(structure.paid_sp)
                if paid <= 0.0:
                    paid = float(rules.total_paid_sp(structure.unit_type, structure.upgraded))
                if not math.isfinite(paid) or paid < 0.0:
                    raise ValueError("cfg/state has invalid stationary investment")
                total += paid * min(1.0, max(0.0, float(structure.hp) / maximum))
            return total

        p1 = state.p1
        p2 = state.p2
        score_p1 = (self.hp_weight * p1.hp + self.sp_weight * p1.sp + self.mp_weight * p1.mp
                    + self.material_weight * material(1))
        score_p2 = (self.hp_weight * p2.hp + self.sp_weight * p2.sp + self.mp_weight * p2.mp
                    + self.material_weight * material(2))
        value = float(score_p1 - score_p2)
        if not math.isfinite(value):
            raise ValueError("symmetric leaf utility is nonfinite")
        return value


def _positive_config(values: Mapping[str, Any], name: str) -> float:
    try:
        value = float(values[name])
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ValueError("cfg.resources.%s must be finite and positive" % name) from exc
    if not math.isfinite(value) or value <= 0.0:
        raise ValueError("cfg.resources.%s must be finite and positive" % name)
    return value


@dataclass(frozen=True)
class _Support:
    actions: tuple[FullAction, ...]
    safe_action: FullAction
    version: tuple[Any, ...]


SupportBuilder = Callable[[PublicState, int, Any, int, Any], CandidateSet]


class SimultaneousTerminalGame:
    """Exact-mechanics adapter for a bounded public Terminal game tree.

    ``horizon`` counts fully resolved simultaneous deploy turns.  At its
    boundary, :class:`SymmetricLeafUtility` is consumed.  Earlier engine
    terminal transitions retain their exact documented utility.  An incomplete
    mechanics result is passed through as an incomplete solver transition so
    callers cannot publish a partial strategy.
    """

    def __init__(
        self,
        state: PublicState,
        cfg: Any,
        *,
        horizon: int,
        support_width: int,
        terminal_policy: TerminalPolicy | None = None,
        turn_cap: int | None = None,
        terminal_context: Mapping[str, Any] | None = None,
        candidate_builder: SupportBuilder | None = None,
        candidate_deadline: Any = None,
    ) -> None:
        if not isinstance(state, PublicState):
            raise TypeError("state must be a PublicState")
        if int(horizon) <= 0:
            raise ValueError("horizon must be positive")
        if int(support_width) <= 0:
            raise ValueError("support_width must be positive")
        self.state = state
        self.cfg = cfg
        self.horizon = int(horizon)
        self.support_width = int(support_width)
        self.terminal_policy = terminal_policy or NoGuessTerminalPolicy()
        self.turn_cap = None if turn_cap is None else int(turn_cap)
        self.terminal_context = dict(terminal_context or {})
        self._rules = config_adapter(cfg)
        self.leaf_utility = SymmetricLeafUtility.from_config(cfg)
        self._candidate_builder = candidate_builder or _default_support_builder
        self._candidate_deadline = candidate_deadline
        self._arena = NodeArena()
        self._root_turn = state.turn
        self._support_cache: dict[tuple[str, int], _Support] = {}
        self._terminal_utilities: dict[NodeId, float] = {}

    def begin(self, state: PublicState | None = None) -> NodeId:
        """Register one public root; a different root is deliberately refused."""
        if state is not None and state != self.state:
            raise ValueError("SimultaneousTerminalGame has one immutable root state")
        self._arena, node_id = self._arena.with_begin(self.state)
        return node_id

    def is_terminal(self, node_id: NodeId) -> bool:
        if node_id in self._terminal_utilities:
            return True
        return self._depth(node_id) >= self.horizon

    def terminal_utility(self, node_id: NodeId) -> float:
        if node_id in self._terminal_utilities:
            return self._terminal_utilities[node_id]
        if self._depth(node_id) < self.horizon:
            raise ValueError("terminal_utility requested for nonterminal node")
        return self.leaf_utility.evaluate_p1(self._state(node_id), self._rules)

    def public_key(self, node_id: NodeId) -> tuple[str, bytes, int]:
        state = self._state(node_id)
        return (PUBLIC_NODE_VERSION, canonical_public_state(state), self.horizon - self._depth(node_id))

    def support_version(self, node_id: NodeId, player: int) -> tuple[Any, ...]:
        return self._support(node_id, player).version

    def actions(self, node_id: NodeId, player: int) -> tuple[FullAction, ...]:
        return self._support(node_id, player).actions

    def action_records(self, node_id: NodeId, player: int) -> tuple[ActionRecord, ...]:
        return action_records(self.actions(node_id, player))

    def safe_action(self, node_id: NodeId, player: int) -> FullAction:
        return self._support(node_id, player).safe_action

    def step_joint(
        self,
        node_id: NodeId,
        action_p1: FullAction,
        action_p2: FullAction,
        cfg: Any | None = None,
    ) -> SolverTransition:
        """Resolve exactly one complete hidden action pair through real mechanics."""
        if self.is_terminal(node_id):
            return SolverTransition(complete=False, metadata={"reason": "joint-step-on-terminal"})
        actual_cfg = self.cfg if cfg is None else cfg
        self._arena, raw = self._arena.step_joint(
            node_id, action_p1, action_p2, actual_cfg,
            terminal_policy=self.terminal_policy, turn_cap=self.turn_cap,
            terminal_context=self.terminal_context,
        )
        metadata = {
            "backend": raw.backend,
            "terminal_reason": raw.terminal_reason,
            "action_phase_complete": raw.action_phase_complete,
            "accepted_action_streams_public": bool(raw.next_state is not None),
        }
        if not raw.complete:
            return SolverTransition(complete=False, metadata=metadata)
        if raw.terminal_utility_p1 is not None:
            return SolverTransition(utility=raw.terminal_utility_p1, complete=True, metadata=metadata)
        if raw.next_state is None or raw.node_id is None:
            return SolverTransition(complete=False, metadata={**metadata, "reason": "missing-successor"})
        return SolverTransition(next_node=raw.node_id, complete=True, metadata=metadata)

    def _state(self, node_id: NodeId) -> PublicState:
        return self._arena.state(node_id)

    def _depth(self, node_id: NodeId) -> int:
        return max(0, self._state(node_id).turn - self._root_turn)

    def _support(self, node_id: NodeId, player: int) -> _Support:
        if int(player) not in (1, 2):
            raise ValueError("player must be 1 or 2")
        state = self._state(node_id)
        key = (state_hash(state), int(player))
        cached = self._support_cache.get(key)
        if cached is not None:
            return cached
        try:
            candidates = self._candidate_builder(
                state, int(player), self.cfg, self.support_width, self._candidate_deadline,
            )
            raw_actions = tuple(candidates.actions)
            actions = tuple(candidate_to_game_action(action, int(player)) for action in raw_actions)
            safe_index = raw_actions.index(candidates.safe_action)
            safe = actions[safe_index]
        except Exception:
            # Candidate/compiler unavailability must reduce to a legal no-op,
            # not an invented action.  Mechanics incompleteness still causes a
            # solver fallback before this no-op can be promoted as a policy.
            actions, safe = (FullAction.hold(),), FullAction.hold()
        if not actions:
            actions, safe = (FullAction.hold(),), FullAction.hold()
        records = action_records(actions)
        version = (
            SUPPORT_VERSION, int(player), state_hash(state), self.horizon, self.support_width,
            tuple(record.action_id for record in records),
        )
        support = _Support(actions=actions, safe_action=safe, version=version)
        self._support_cache[key] = support
        return support


def _default_support_builder(
    state: PublicState, player: int, cfg: Any, width: int, deadline: Any,
) -> CandidateSet:
    return generate_candidates(state, player, cfg, width=width, deadline=deadline)


__all__ = [
    "SimultaneousTerminalGame", "SymmetricLeafUtility", "candidate_to_game_action",
]
