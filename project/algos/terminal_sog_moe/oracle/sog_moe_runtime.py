"""Terminal bridge for the research-only SoG/MoE public-tree solver.

The root support is the existing legality-preserving ``Prepared`` action stream
and opponent mobile macro support.  Every root pair is resolved by the action
phase simulator.  Descendants use a deliberately small, fully specified
continuation abstraction (bank, turret upgrade, one scout packet) and are
therefore a *depth-limited restricted game*, not a claim of full-game GTO.

No value here comes from a replay WDL label.  Search targets are emitted only
by :func:`search_target` after the complete public tree and CFR solve finish.
"""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence, Tuple

from .adapter import (DF, PI, _affordable_pair, _upgrade_costs, build_state)
from .precompute import state_hash
from .safety import bounded_count, finite_number
from .sog_moe import (CheckpointPolicyValue, CounterfactualRegretSolver,
                      GateUsage, JointTransition, PublicTreeBuilder,
                      RestrictedAction, SearchLimits, SearchResult,
                      SearchTarget, SoGError, target_from_result)

try:
    from compiled_core import simulate_action_phase_rs
    from pathfinder import target_edge_for_spawn
    from state import Mobile, Player
except ImportError:
    from ..simlib.compiled_core import simulate_action_phase_rs
    from ..simlib.pathfinder import target_edge_for_spawn
    from ..simlib.state import Mobile, Player


@dataclass(frozen=True)
class RuntimeDecision:
    index: int
    complete: bool
    reason: str
    result: Optional[SearchResult]
    target: Optional[SearchTarget]
    gate_usage: Mapping[str, Any]
    model_status: str


@dataclass(frozen=True)
class _RootState:
    board: Any
    preps: Tuple[Any, ...]
    candidates: Tuple[Any, ...]
    enemy_structs: Tuple[Any, ...]
    samples: Tuple[Any, ...]
    cfg: Any
    valuefn: Any
    max_frames: int
    max_mobiles: int


@dataclass(frozen=True)
class _PostState:
    state: Any
    summary: Any
    cfg: Any
    valuefn: Any
    max_frames: int
    max_mobiles: int


def _ratio(value: Any, scale: Any) -> float:
    denominator = max(1.0, finite_number(scale, 1.0, lower=0.0))
    return finite_number(value, 0.0, lower=-4.0 * denominator,
                         upper=4.0 * denominator) / denominator


def _normalizers(cfg: Any, turn: int, max_mobiles: int) -> Tuple[float, float, float, float]:
    rules = getattr(cfg, "cfg", None)
    hp = max(1.0, finite_number(getattr(cfg, "starting_hp", 0.0), 1.0, lower=0.0))
    starting_sp = finite_number(getattr(rules, "starting_sp", 0.0), 0.0, lower=0.0)
    sp_income = finite_number(getattr(cfg, "sp_per_round", 0.0), 0.0, lower=0.0)
    sp = max(1.0, starting_sp + sp_income * float(max(0, int(turn)) + 1))
    mp = max(1.0, finite_number(getattr(rules, "mp_cap", 0.0), 1.0, lower=0.0))
    mobiles = max(1.0, float(max(1, int(max_mobiles))))
    return hp, sp, mp, mobiles


def _features(state: Any, cfg: Any, max_mobiles: int) -> Tuple[float, ...]:
    """Twelve bounded, config-normalized public values for feature ABI v2."""

    structures = tuple(getattr(state, "structures", ()))
    mobiles = tuple(getattr(state, "mobiles", ()))
    turn = int(getattr(state, "turn", 0))
    hp_scale, sp_scale, mp_scale, mobile_scale = _normalizers(cfg, turn, max_mobiles)
    def count(player: int, unit: Optional[int] = None) -> float:
        return float(sum(1 for item in structures if getattr(item, "player", None) == player and
                         (unit is None or getattr(item, "type_idx", None) == unit)))
    return (
        _ratio(turn, turn + 10.0), _ratio(state.p1.hp, hp_scale), _ratio(state.p2.hp, hp_scale),
        _ratio(state.p1.sp, sp_scale), _ratio(state.p2.sp, sp_scale),
        _ratio(state.p1.mp, mp_scale), _ratio(state.p2.mp, mp_scale),
        _ratio(count(1), 210.0), _ratio(count(2), 210.0),
        _ratio(count(1, DF), 210.0), _ratio(count(2, DF), 210.0),
        _ratio(len(mobiles), mobile_scale),
    )


def _board_features(board: Any, cfg: Any, max_mobiles: int) -> Tuple[float, ...]:
    """Normalized root features with no pending simultaneous action."""

    structures = tuple(board.my_structs) + tuple(board.opp_structs)
    turn = int(board.turn)
    hp_scale, sp_scale, mp_scale, _mobile_scale = _normalizers(cfg, turn, max_mobiles)
    def count(player: int, unit: Optional[int] = None) -> float:
        return float(sum(1 for item in structures if getattr(item, "pl", None) == player and
                         (unit is None or getattr(item, "t", None) == unit)))
    return (
        _ratio(turn, turn + 10.0), _ratio(board.my_hp, hp_scale), _ratio(board.opp_hp, hp_scale),
        _ratio(board.my_sp, sp_scale), _ratio(board.opp_sp, sp_scale),
        _ratio(board.my_mp, mp_scale), _ratio(board.opp_mp, mp_scale),
        _ratio(count(1), 210.0), _ratio(count(2), 210.0),
        _ratio(count(1, DF), 210.0), _ratio(count(2, DF), 210.0), 0.0,
    )


def _action_features(label: str) -> Tuple[float, ...]:
    """Eight semantic action indicators; they are model features, never legality."""

    lowered = str(label).lower()
    tokens = ("hold", "fortress", "reactive", "cannon", "scout", "demo", "intercept", "upgrade")
    return tuple(1.0 if token in lowered else 0.0 for token in tokens)


def _root_actions(root: _RootState, player: int, cap: int) -> Tuple[RestrictedAction, ...]:
    if player == 1:
        values = root.candidates[:cap]
        return tuple(RestrictedAction(str(candidate.label), {"index": index},
                                      _action_features(candidate.label), "p1:%d:%s" % (index, candidate.label))
                     for index, candidate in enumerate(values))
    values = root.samples[:cap]
    return tuple(RestrictedAction(str(sample.label), {"index": index},
                                  _action_features(sample.label), "p2:%d:%s" % (index, sample.label))
                 for index, sample in enumerate(values))


def _continuation_actions(player: int) -> Tuple[RestrictedAction, ...]:
    del player
    # Each label maps to a real config-priced operation in _apply_continuation.
    return (
        RestrictedAction("continue-bank", {"mode": "bank"}, _action_features("hold"), "continue:bank"),
        RestrictedAction("continue-upgrade-turret", {"mode": "upgrade"},
                         _action_features("upgrade"), "continue:upgrade"),
        RestrictedAction("continue-scout", {"mode": "scout"}, _action_features("scout"), "continue:scout"),
    )


def _action_index(action: RestrictedAction) -> int:
    payload = action.payload if isinstance(action.payload, Mapping) else {}
    try:
        return int(payload.get("index", -1))
    except (TypeError, ValueError, OverflowError):
        return -1


def _advance_economy(state: Any, cfg: Any) -> Any:
    nxt = state.clone()
    prior_turn = int(nxt.turn)
    nxt.turn = prior_turn + 1
    nxt.p1 = Player(nxt.p1.hp, nxt.p1.sp + cfg.sp_per_round,
                    cfg.project_mp(nxt.p1.mp, prior_turn, 1))
    nxt.p2 = Player(nxt.p2.hp, nxt.p2.sp + cfg.sp_per_round,
                    cfg.project_mp(nxt.p2.mp, prior_turn, 1))
    for structure in nxt.structures:
        if hasattr(structure, "shielded_already"):
            structure.shielded_already.clear()
    return nxt


def _apply_continuation(state: Any, player: int, mode: str, cfg: Any, max_mobiles: int) -> None:
    """Apply one legal restricted action using only config costs/stats.

    The operation sequence is fixed by the action label.  Failed affordability or
    no legal target turns that action into its legal bank component; it never
    invents an unpriced stat or mutates the opponent's information set.
    """

    resources = state.p1 if player == 1 else state.p2
    if mode == "upgrade":
        for structure in state.structures:
            if structure.player != player or structure.type_idx != DF or structure.upgraded or \
                    structure.turn_start_removal is not None:
                continue
            base, upgraded = cfg.stat(DF, False), cfg.stat(DF, True)
            if not getattr(base, "upgrade", None):
                continue
            cost_sp, cost_mp = _upgrade_costs(base)
            if _affordable_pair(resources.sp, resources.mp, cost_sp, cost_mp, 1) <= 0:
                return
            resources.sp -= cost_sp
            resources.mp -= cost_mp
            structure.upgraded = True
            structure.hp += upgraded.health - base.health
            return
    elif mode == "scout":
        if sum(1 for mobile in state.mobiles if mobile.player == player) >= max_mobiles:
            return
        spawn = (13, 0) if player == 1 else (14, 27)
        stats = cfg.stat(PI, False)
        cost_sp = finite_number(stats.cost_sp, 0.0, lower=0.0)
        cost_mp = finite_number(stats.cost_mp, 0.0, lower=0.0)
        if _affordable_pair(resources.sp, resources.mp, cost_sp, cost_mp, 1) <= 0:
            return
        resources.sp -= cost_sp
        resources.mp -= cost_mp
        next_uid = 300000 + max([mobile.iuid for mobile in state.mobiles] +
                                [structure.iuid for structure in state.structures] + [0])
        state.mobiles.append(Mobile(
            xy=spawn, type_idx=PI, hp=cfg.full_hp(PI, False), shield=0.0, uid=str(next_uid),
            player=player, spawn_xy=spawn, target_edge=target_edge_for_spawn(*spawn)))


class TerminalSoGMoE:
    """A checkpoint-consuming restricted public-tree search runtime.

    This runtime is intentionally research-only until a trained checkpoint passes
    field evaluation.  It fails closed to the caller's supplied safe index on a
    missing checkpoint, incomplete tree, deadline, or invalid transition.
    """

    def __init__(self, params: Any, checkpoint_path: Optional[Any] = None) -> None:
        self.params = params
        raw = getattr(params, "raw", {}) if params is not None else {}
        self.config = dict(raw.get("sog_moe", {})) if isinstance(raw, Mapping) else {}
        requested = checkpoint_path or os.environ.get("TERMINAL_SOG_MOE_CHECKPOINT") or \
            self.config.get("checkpoint_path", "")
        self.model, self.model_status = CheckpointPolicyValue.try_load(requested) if requested else \
            (None, "unavailable:no-checkpoint")

    def choose(self, preps: Sequence[Any], candidates: Sequence[Any], board: Any,
               enemy_structs: Sequence[Any], samples: Sequence[Any], valuefn: Any, cfg: Any,
               should_stop: Any, safe_index: int = 0) -> RuntimeDecision:
        safe_index = max(0, min(int(safe_index), max(0, len(preps) - 1)))
        if self.model is None:
            return RuntimeDecision(safe_index, False, "checkpoint-" + self.model_status, None, None, {},
                                   self.model_status)
        if self.model.feature_dim != 12 or self.model.action_dim != 8:
            return RuntimeDecision(safe_index, False, "checkpoint-feature-schema", None, None, {},
                                   self.model_status)
        cap = max(1, bounded_count(self.config.get("root_actions", 6), 12))
        column_cap = max(1, bounded_count(self.config.get("root_columns", 4), 12))
        max_depth = max(1, bounded_count(self.config.get("max_depth", 2), 3))
        iterations = max(1, bounded_count(self.config.get("cfr_iterations", 12), 512))
        max_frames = max(1, bounded_count(self.config.get("max_frames", 160), 400))
        max_mobiles = max(1, bounded_count(self.config.get("max_mobiles_per_player", 160), 4096))
        root = _RootState(board, tuple(preps), tuple(candidates), tuple(enemy_structs), tuple(samples), cfg,
                          valuefn, max_frames, max_mobiles)
        usage = GateUsage(self.model.expert_count)
        limits = SearchLimits(max_depth=max_depth,
                              max_nodes=max(1, bounded_count(self.config.get("max_nodes", 160), 512)),
                              max_joint_cells=max(1, bounded_count(self.config.get("max_joint_cells", 800), 4096)),
                              should_stop=should_stop)

        def provider(state: Any, player: int, depth: int) -> Sequence[RestrictedAction]:
            if isinstance(state, _RootState):
                return _root_actions(state, player, cap if player == 1 else column_cap)
            return _continuation_actions(player)

        def public_key(state: Any) -> Any:
            if isinstance(state, _RootState):
                # The root key contains the actual public board only; current row
                # and column actions are deliberately excluded.
                return ("root", state.board.turn, state.board.my_hp, state.board.opp_hp,
                        state.board.my_sp, state.board.opp_sp, state.board.my_mp, state.board.opp_mp,
                        tuple((item.x, item.y, item.t, item.up, item.hp, item.pl)
                              for item in state.board.my_structs + state.board.opp_structs))
            return ("post", state_hash(state.state))

        def leaf(state: Any) -> float:
            if not isinstance(state, _PostState):
                raise SoGError("unexpected leaf state")
            baseline = valuefn.score(state.state, state.summary, 0)
            output = self.model.predict(_features(state.state, state.cfg, state.max_mobiles),
                                        [_action_features("hold")])
            if output.gate:
                usage.add(output.gate)
            weight = finite_number(self.config.get("leaf_value_scale", 1.0), 1.0,
                                   lower=0.0, upper=1.0)
            # Both terms are absolute utilities on the same raw search scale.
            # This is a convex fallback/learned blend, never an incompatible
            # bounded residual added to an already-complete baseline score.
            return (1.0 - weight) * float(baseline) + weight * output.value

        def resolve(state: Any, row: RestrictedAction, column: RestrictedAction,
                    depth: int) -> JointTransition:
            if isinstance(state, _RootState):
                ri, ci = _action_index(row), _action_index(column)
                if not (0 <= ri < len(state.preps) and 0 <= ci < len(state.samples)):
                    return JointTransition(complete=False)
                sample = state.samples[ci]
                start = build_state(state.board.turn, state.preps[ri], state.board.my_hp,
                                    state.board.opp_hp, state.enemy_structs, sample.mobiles,
                                    sample.sp_left, sample.mp_left)
                post, summary, _trace = simulate_action_phase_rs(start, state.cfg,
                                                                   max_frames=state.max_frames, safe=True)
                if post.p1.hp <= 0.0 or post.p2.hp <= 0.0:
                    return JointTransition(terminal_value=state.valuefn.score(post, summary, state.preps[ri].n_mobiles))
                return JointTransition(child_state=_PostState(post, summary, state.cfg, state.valuefn,
                                                               state.max_frames, state.max_mobiles))
            if not isinstance(state, _PostState):
                return JointTransition(complete=False)
            nxt = _advance_economy(state.state, state.cfg)
            _apply_continuation(nxt, 1, str(row.payload.get("mode", "bank")), state.cfg, state.max_mobiles)
            _apply_continuation(nxt, 2, str(column.payload.get("mode", "bank")), state.cfg, state.max_mobiles)
            post, summary, _trace = simulate_action_phase_rs(nxt, state.cfg, max_frames=state.max_frames, safe=True)
            if post.p1.hp <= 0.0 or post.p2.hp <= 0.0:
                return JointTransition(terminal_value=state.valuefn.score(post, summary, 0))
            return JointTransition(child_state=_PostState(post, summary, state.cfg, state.valuefn,
                                                           state.max_frames, state.max_mobiles))

        try:
            tree = PublicTreeBuilder(provider, resolve, public_key, leaf).build(root, limits)
            if not tree.complete:
                return RuntimeDecision(safe_index, False, "tree-" + tree.reason, None, None,
                                       usage.report(), self.model_status)
            solver = CounterfactualRegretSolver(tree, limits)
            root_node = tree.root()
            root_features = _board_features(board, cfg, max_mobiles)
            model_output = self.model.predict(root_features,
                                              [action.features for action in root_node.p1_actions])
            if model_output.gate:
                usage.add(model_output.gate)
            # Trainable gate + policy experts influence the actual controller by
            # seeding legal-root CFR regrets; they never alter support membership.
            prior_weight = finite_number(self.config.get("policy_prior_weight", 0.25), 0.25,
                                          lower=0.0, upper=1000000.0)
            policy = _normalise_exp(model_output.policy_logits)
            table = solver._table(root_node, 1)
            for action, probability in zip(root_node.p1_actions, policy):
                table.regrets[action.action_id] = prior_weight * probability
            result = solver.solve(iterations)
            if not result.complete or result.selected_p1 is None:
                return RuntimeDecision(safe_index, False, "solve-" + result.reason, result, None,
                                       usage.report(), self.model_status)
            selected = next((index for index, action in enumerate(root_node.p1_actions)
                             if action.action_id == result.selected_p1), safe_index)
            target = target_from_result(root_features,
                                        root_node.p1_actions, result, tree,
                                        str(self.config.get("checkpoint_id", "runtime")))
            return RuntimeDecision(selected, True, "complete", result, target, usage.report(), self.model_status)
        except Exception as exc:
            return RuntimeDecision(safe_index, False, "error-%s" % type(exc).__name__, None, None,
                                   usage.report(), self.model_status)


def _normalise_exp(logits: Sequence[float]) -> Tuple[float, ...]:
    # Local form avoids exposing private model helpers as runtime API.
    if not logits:
        return ()
    maximum = max(logits)
    values = [pow(2.718281828459045, max(-80.0, min(80.0, value - maximum))) for value in logits]
    total = sum(values)
    return tuple(value / total for value in values) if total else tuple(1.0 / len(values) for _ in values)
