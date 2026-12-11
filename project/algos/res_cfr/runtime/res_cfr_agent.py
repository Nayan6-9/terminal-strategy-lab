"""Restricted extensive-form simultaneous CFR+ runtime.

This module deliberately builds a small *public* H2 game.  It is not a
full-game equilibrium claim and it does not use a neural policy.  Each node
contains one complete action support for each absolute player; a joint action
is resolved by the validated action-phase core, which exposes the next public
deploy state (including between-turn resources and removals).
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import math
import time
from typing import Any, Mapping, Sequence

if __package__ and __package__.startswith("algos.res_cfr"):
    from ..core.candidates import CandidateSet, FullAction as CandidateAction, generate_candidates
    from ..core.game import (
        FullAction as CoreAction,
        MobileDeploy,
        PlayerState,
        PublicState,
        StationaryOp,
        config_adapter,
        public_state_from_record,
        resolve_joint,
    )
    from ..core.solvers import IncompleteGameError, SolveLimits, Transition as SolverTransition
    from ..core.solvers import action_records, p2_infoset_key, solve_restricted_game
else:  # The upload entrypoint puts algos/res_cfr on sys.path and imports runtime.*.
    from core.candidates import CandidateSet, FullAction as CandidateAction, generate_candidates
    from core.game import (
        FullAction as CoreAction,
        MobileDeploy,
        PlayerState,
        PublicState,
        StationaryOp,
        config_adapter,
        public_state_from_record,
        resolve_joint,
    )
    from core.solvers import IncompleteGameError, SolveLimits, Transition as SolverTransition
    from core.solvers import action_records, p2_infoset_key, solve_restricted_game


HORIZON = 2
ROOT_WIDTH = 3
CHILD_WIDTH = 3
MAX_FRAMES = 200
MAX_ITERATIONS = 16


def h2_simulator_call_bound(root_width: int, child_width: int) -> int:
    """Exact worst-case calls for a fully expanded deterministic H2 support.

    There are ``root_width ** 2`` root joint cells.  Every distinct root cell
    may expose one child public state with ``child_width ** 2`` joint cells, so
    a 3x3 support at both levels costs at most ``9 + 9*9 == 90`` simulations.
    Solver iterations reuse the complete transition cache.
    """
    root = max(1, int(root_width))
    child = max(1, int(child_width))
    return root * root * (1 + child * child)


MAX_H2_SIMULATOR_CALLS = h2_simulator_call_bound(ROOT_WIDTH, CHILD_WIDTH)


def _deadline_expired(deadline: Any) -> bool:
    """Treat an unreadable deadline as expired: a speculative solve must fail closed."""
    if deadline is None:
        return False
    try:
        expired = getattr(deadline, "expired", None)
        if callable(expired):
            return bool(expired())
        if callable(deadline):
            return bool(deadline())
        return time.monotonic() >= float(deadline)
    except (TypeError, ValueError, OverflowError):
        return True


def _support_problem(candidates: CandidateSet) -> str | None:
    """Reject interrupted or unavailable supports instead of silently shrinking a game."""
    for source, message in candidates.diagnostics:
        text = (str(source) + ":" + str(message)).lower()
        if "deadline" in text:
            return "candidate-deadline"
        if "unavailable" in text or "incomplete" in text:
            return "candidate-unavailable"
    return None


def _candidate_to_core(action: CandidateAction) -> CoreAction:
    """Preserve ordered, already-resolved commands while crossing the core boundary."""
    stationary = tuple(
        StationaryOp(
            operation.kind,
            (int(operation.x), int(operation.y)),
            int(operation.unit) if operation.kind == "build" else None,
            order=index,
        )
        for index, operation in enumerate(action.stationary)
    )
    mobile = tuple(
        MobileDeploy(int(operation.unit), (int(operation.x), int(operation.y)), int(operation.count), order=index)
        for index, operation in enumerate(action.mobile)
    )
    return CoreAction(stationary, mobile)


def _normalise_config(cfg: Any) -> Any:
    """Keep all game numbers in cfg while arranging the six engine protocol slots."""
    if not isinstance(cfg, Mapping):
        return cfg
    entries = cfg.get("unitInformation", ())
    if not isinstance(entries, (tuple, list)):
        return cfg
    expected = ("FF", "EF", "DF", "PI", "EI", "SI")
    by_name = {
        str(entry.get("shorthand", "")).upper(): entry
        for entry in entries if isinstance(entry, Mapping)
    }
    if any(name not in by_name for name in expected):
        return cfg
    ordered = tuple(by_name[name] for name in expected)
    resources = cfg.get("resources", {})
    resources = resources if isinstance(resources, Mapping) else {}
    has_provenance = bool(
        cfg.get("economyRestoreRule") or resources.get("economyRestoreRule")
        or cfg.get("_official") or cfg.get("_source")
    )
    if tuple(entries[:len(expected)]) == ordered and has_provenance:
        return cfg
    normalised = dict(cfg)
    if tuple(entries[:len(expected)]) != ordered:
        normalised["unitInformation"] = list(ordered) + list(entries[len(expected):])
    if not has_provenance:
        normalised_resources = dict(resources)
        # This is an explicit compatibility rule, never a statistic.  An official
        # or replay-provenanced config above always wins.
        normalised_resources["economyRestoreRule"] = "legacy"
        normalised["resources"] = normalised_resources
    return normalised


def coerce_public_state(state: Any, cfg: Any) -> PublicState:
    """Convert the live neutral view only when exact engine identities are available."""
    if isinstance(state, PublicState):
        return state
    if getattr(state, "identity_complete", True) is False:
        raise ValueError("live state lacks complete engine identities")
    players: dict[str, dict[str, float]] = {}
    for player, key in ((1, "p1"), (2, "p2")):
        value = getattr(state, key, None)
        if value is None:
            raise ValueError("live state lacks player resources")
        players[str(player)] = {
            "hp": float(getattr(value, "hp")),
            "sp": float(getattr(value, "sp")),
            "mp": float(getattr(value, "mp")),
        }
    records = []
    for structure in tuple(getattr(state, "structures", ())):
        creation_id = getattr(structure, "creation_id", getattr(structure, "uid", None))
        engine_uid = getattr(structure, "engine_uid", None)
        if creation_id is None or not str(creation_id) or engine_uid is None:
            raise ValueError("live structure lacks replay-faithful identity")
        unit = getattr(structure, "unit", None)
        if unit is None:
            unit = getattr(structure, "unit_type", None)
        hp = getattr(structure, "hp", None)
        if hp is None:
            hp = getattr(structure, "health", 0.0)
        x, y = getattr(structure, "x", None), getattr(structure, "y", None)
        if x is None or y is None:
            xy = getattr(structure, "xy", None)
            if xy is None or len(xy) != 2:
                raise ValueError("live structure lacks coordinates")
            x, y = xy
        pending = getattr(structure, "pending_removal", None)
        if pending is None:
            pending = getattr(structure, "removal_turn", None) is not None
        records.append({
            "creation_id": str(creation_id), "engine_uid": int(engine_uid),
            "player": int(getattr(structure, "player")),
            "unit_type": int(unit),
            "xy": [int(x), int(y)],
            "hp": float(hp),
            "upgraded": bool(getattr(structure, "upgraded", False)),
            "age": int(getattr(structure, "age", 0)),
            "pending_removal": bool(pending),
        })
    return public_state_from_record({
        "turn": int(getattr(state, "turn")), "players": players,
        "structures": records, "history": tuple(getattr(state, "history", ())),
    }, cfg=cfg)


@dataclass(frozen=True)
class _Node:
    node_id: str
    state: PublicState
    depth: int


@dataclass(frozen=True)
class RESCFRDecision:
    """Deployment record based on a complete average-strategy solve or safe action."""

    action: CandidateAction
    used_res_cfr: bool
    reason: str
    solver_result: Any | None
    root_average_strategy: Mapping[bytes, float]
    simulator_calls: int
    infoset_count: int
    root_label_probabilities: tuple[tuple[str, float], ...] = ()


class RestrictedH2Game:
    """On-demand H2 public game consumed by ``FullTreeCFR``.

    The solver serializes traversal P1 then P2.  This object never exposes a
    P1-child node to P2: ``actions(node, 2)`` starts from the same public node
    and ``p2_infoset_key`` therefore ignores every pending P1 action.
    """

    def __init__(
        self,
        state: PublicState,
        cfg: Any,
        *,
        root_width: int = ROOT_WIDTH,
        child_width: int = CHILD_WIDTH,
        deadline: Any = None,
        max_frames: int = MAX_FRAMES,
    ) -> None:
        # Test runners and package entrypoints can import this copied tree via
        # either ``algos.res_cfr`` or a top-level ``core`` path.  Re-serialize a
        # compatible public value at this boundary rather than mixing class
        # identities from two module names inside the mechanics resolver.
        if not isinstance(state, PublicState):
            state = coerce_public_state(state, cfg)
        if not isinstance(state, PublicState):
            raise TypeError("RestrictedH2Game requires core.game.PublicState")
        self.state = state
        self.cfg = cfg
        self.root_width = max(3, int(root_width))
        self.child_width = max(3, int(child_width))
        self.deadline = deadline
        self.max_frames = max(1, int(max_frames))
        self._nodes: dict[str, _Node] = {}
        self._supports: dict[tuple[str, int], CandidateSet] = {}
        self.support_failure: str | None = None
        self.transitions_by_depth: dict[int, int] = {0: 0, 1: 0}
        self.complete_transition_cells = 0
        self.incomplete_transition_cells = 0
        self._rules = config_adapter(cfg)
        self._root = self._register(state, 0)

    def _register(self, state: PublicState, depth: int) -> str:
        node_id = "res-cfr-h2:%d:%s" % (int(depth), state.stable_hash())
        prior = self._nodes.get(node_id)
        if prior is None:
            self._nodes[node_id] = _Node(node_id, state, depth)
        elif prior.state != state or prior.depth != depth:
            raise ValueError("public-state hash collision")
        return node_id

    def begin(self, state: Any | None = None) -> str:
        del state
        return self._root

    def is_terminal(self, node_id: str) -> bool:
        del node_id
        return False

    def terminal_utility(self, node_id: str) -> float:
        raise ValueError("H2 leaves are emitted by complete joint transitions")

    def _node(self, node_id: str) -> _Node:
        try:
            return self._nodes[node_id]
        except KeyError as exc:
            raise ValueError("unknown H2 node") from exc

    def _support(self, node_id: str, player: int) -> CandidateSet:
        key = (node_id, int(player))
        cached = self._supports.get(key)
        if cached is not None:
            return cached
        if self.support_failure is not None:
            raise IncompleteGameError(self.support_failure)
        if _deadline_expired(self.deadline):
            self.support_failure = "deadline-before-candidate-support"
            raise IncompleteGameError(self.support_failure)
        node = self._node(node_id)
        width = self.root_width if node.depth == 0 else self.child_width
        candidates = generate_candidates(node.state, player, self.cfg, width=width, deadline=self.deadline)
        problem = _support_problem(candidates)
        if problem is not None or not candidates.actions or len(candidates.actions) > width:
            self.support_failure = problem or "invalid-candidate-support"
            raise IncompleteGameError(self.support_failure)
        self._supports[key] = candidates
        return candidates

    @property
    def safe_action(self) -> CandidateAction:
        try:
            return self._support(self._root, 1).safe_action
        except IncompleteGameError:
            return CandidateAction()

    def actions(self, node_id: str, player: int) -> Sequence[CandidateAction]:
        if player not in (1, 2):
            raise ValueError("players are numbered 1 and 2")
        return self._support(node_id, player).actions

    def public_key(self, node_id: str) -> bytes:
        return self._node(node_id).state.canonical_bytes()

    def support_version(self, node_id: str, player: int) -> tuple[str, int, tuple[bytes, ...]]:
        support = self._support(node_id, player)
        # This is player-local support metadata.  In particular it has no pending
        # action field, so P2 receives the same infoset for every hidden P1 row.
        return (
            "res-cfr-h2-v1",
            self._node(node_id).depth,
            tuple(action.canonical_bytes(player) for action in support.actions),
        )

    def root_actions(self) -> tuple[CandidateAction, ...]:
        return tuple(self._support(self._root, 1).actions)

    def root_action_for_id(self, action_id: bytes | None) -> CandidateAction | None:
        if action_id is None:
            return None
        for record in action_records(self.root_actions()):
            if record.action_id == action_id:
                return record.action
        return None

    def p2_key_for_pending(self, action: CandidateAction | None) -> Any:
        return p2_infoset_key(self, self._root, action)

    def _leaf_utility(self, state: PublicState) -> float:
        """Finite antisymmetric H2 evaluation using config-derived scales only.

        Remaining SP and surviving stationary material share one capital term.
        A full-health build therefore converts cfg-priced SP into the same amount
        of installed value instead of being intrinsically dominated at the leaf.
        Damage reduces installed value by the cfg-derived health fraction.
        """
        hp_scale = max(1.0, float(self._rules.starting_hp), state.p1.hp, state.p2.hp)
        capital = {1: max(0.0, float(state.p1.sp)), 2: max(0.0, float(state.p2.sp))}
        for structure in state.structures:
            paid = float(self._rules.total_paid_sp(structure.unit_type, structure.upgraded))
            full_hp = float(self._rules.full_hp(structure.unit_type, structure.upgraded))
            if not math.isfinite(paid) or not math.isfinite(full_hp) or paid < 0.0 or full_hp <= 0.0:
                continue
            surviving_fraction = max(0.0, min(1.0, float(structure.hp) / full_hp))
            capital[structure.player] += paid * surviving_fraction
        capital_scale = max(1.0, float(self._rules.starting_sp), capital[1], capital[2])
        mp_scale = max(
            1.0, float(self._rules.starting_mp),
            abs(float(state.p1.mp)), abs(float(state.p2.mp)),
        )
        utility = (
            0.82 * (state.p1.hp - state.p2.hp) / hp_scale
            + 0.13 * (capital[1] - capital[2]) / capital_scale
            + 0.05 * (state.p1.mp - state.p2.mp) / mp_scale
        )
        if not math.isfinite(utility):
            raise ValueError("non-finite H2 leaf utility")
        return float(utility)

    def step_joint(
        self,
        node_id: str,
        action_p1: CandidateAction,
        action_p2: CandidateAction,
        cfg: Any | None = None,
    ) -> SolverTransition:
        del cfg
        node = self._node(node_id)
        if _deadline_expired(self.deadline):
            self.incomplete_transition_cells += 1
            return SolverTransition(complete=False, metadata={"reason": "deadline-before-transition"})
        # Membership is checked before a simulator call.  A caller cannot smuggle
        # a hidden action or a noncanonical command into a public-game cell.
        if action_p1 not in self.actions(node_id, 1) or action_p2 not in self.actions(node_id, 2):
            self.incomplete_transition_cells += 1
            return SolverTransition(complete=False, metadata={"reason": "action-outside-support"})
        self.transitions_by_depth[node.depth] = self.transitions_by_depth.get(node.depth, 0) + 1
        resolved = resolve_joint(
            node.state,
            _candidate_to_core(action_p1),
            _candidate_to_core(action_p2),
            self.cfg,
            max_frames=self.max_frames,
        )
        if not resolved.complete or not resolved.action_phase_complete:
            self.incomplete_transition_cells += 1
            return SolverTransition(
                complete=False,
                metadata={"reason": resolved.terminal_reason or "incomplete-action-phase", "backend": resolved.backend},
            )
        if resolved.terminal_utility_p1 is not None:
            self.complete_transition_cells += 1
            return SolverTransition(
                utility=float(resolved.terminal_utility_p1),
                metadata={"horizon_depth": node.depth + 1, "backend": resolved.backend, "terminal": True},
            )
        if resolved.next_state is None:
            self.incomplete_transition_cells += 1
            return SolverTransition(complete=False, metadata={"reason": "missing-next-public-state"})
        if node.depth + 1 >= HORIZON:
            self.complete_transition_cells += 1
            return SolverTransition(
                utility=self._leaf_utility(resolved.next_state),
                metadata={"horizon_depth": HORIZON, "backend": resolved.backend, "terminal": False},
            )
        child = self._register(resolved.next_state, node.depth + 1)
        self.complete_transition_cells += 1
        return SolverTransition(
            next_node=child,
            metadata={"horizon_depth": node.depth + 1, "backend": resolved.backend, "terminal": False},
        )


class RESCFRRuntime:
    """Fail-closed deployment wrapper for a bounded, average-strategy H2 solve."""

    def __init__(
        self,
        *,
        root_width: int = ROOT_WIDTH,
        child_width: int = CHILD_WIDTH,
        max_iterations: int = MAX_ITERATIONS,
        max_frames: int = MAX_FRAMES,
    ) -> None:
        self.root_width = max(3, int(root_width))
        self.child_width = max(3, int(child_width))
        self.max_iterations = max(1, min(64, int(max_iterations)))
        self.max_frames = max(1, int(max_frames))

    def _fallback(self, safe: CandidateAction, reason: str, *, result: Any = None, game: RestrictedH2Game | None = None) -> RESCFRDecision:
        return RESCFRDecision(
            action=safe, used_res_cfr=False, reason=reason, solver_result=result,
            root_average_strategy={}, simulator_calls=0 if result is None else int(getattr(result, "simulator_calls", 0)),
            infoset_count=0 if game is None else len(game._nodes),
            root_label_probabilities=(),
        )

    @staticmethod
    def _seed(state: PublicState, seed: int) -> int:
        digest = hashlib.sha256(state.canonical_bytes()).digest()
        return int.from_bytes(digest[:8], "big") ^ int(seed)

    def plan(self, state: Any, cfg: Any, *, deadline: Any = None, seed: int = 0) -> RESCFRDecision:
        """Return a seeded sample from the CFR+ average policy only after a complete solve."""
        # Candidate compilation owns the legal safe action.  If even that fails,
        # an empty full action is the only non-speculative deployment.
        normalised_cfg = _normalise_config(cfg)
        provisional = generate_candidates(state, 1, normalised_cfg, width=self.root_width, deadline=deadline)
        safe = provisional.safe_action if provisional.actions else CandidateAction()
        if _deadline_expired(deadline):
            return self._fallback(safe, "deadline-before-h2-build")
        if _support_problem(provisional) is not None:
            return self._fallback(safe, "root-candidate-support-incomplete")
        try:
            core_state = coerce_public_state(state, normalised_cfg)
            game = RestrictedH2Game(
                core_state, normalised_cfg, root_width=self.root_width,
                child_width=self.child_width, deadline=deadline, max_frames=self.max_frames,
            )
            safe = game.safe_action
            if game.support_failure is not None:
                return self._fallback(safe, game.support_failure, game=game)
            max_calls = h2_simulator_call_bound(self.root_width, self.child_width)
            limits = SolveLimits(
                max_iterations=self.max_iterations,
                max_simulator_calls=max_calls,
                safe_action=safe,
                target_depth=HORIZON,
                seed=self._seed(core_state, seed),
                selection="sample",
                variant="cfr+",
                method="cfr+",
                cfg=normalised_cfg,
                should_stop=lambda: _deadline_expired(deadline),
            )
            result = solve_restricted_game(game, limits)
        except (KeyboardInterrupt, SystemExit):
            raise
        except Exception as exc:
            return self._fallback(safe, "h2-build-error:" + type(exc).__name__)
        selected = game.root_action_for_id(result.selected_action) if result.complete else None
        if selected is None:
            return self._fallback(safe, "h2-" + str(getattr(result, "termination", "incomplete")), result=result, game=game)
        root_records = action_records(game.root_actions())
        label_probabilities = tuple(
            (record.action.label or "unlabelled", float(result.p1_strategy.get(record.action_id, 0.0)))
            for record in root_records
        )
        return RESCFRDecision(
            action=selected,
            used_res_cfr=True,
            reason="complete-h2-cfr-plus-average-strategy",
            solver_result=result,
            root_average_strategy=dict(result.p1_strategy),
            simulator_calls=int(result.simulator_calls),
            infoset_count=len(game._nodes),
            root_label_probabilities=label_probabilities,
        )


__all__ = [
    "CHILD_WIDTH", "HORIZON", "MAX_FRAMES", "MAX_H2_SIMULATOR_CALLS", "MAX_ITERATIONS", "ROOT_WIDTH",
    "RESCFRDecision", "RESCFRRuntime", "RestrictedH2Game", "coerce_public_state",
    "h2_simulator_call_bound",
]
