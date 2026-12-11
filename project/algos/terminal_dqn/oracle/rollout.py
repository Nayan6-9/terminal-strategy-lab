"""Finite legal action abstraction and exact-mechanics DQN rollout collection.

An action is a fully resolved ``Candidate`` plan: ordered stationary operations plus
mobile deploys, greedily accepted against the current public board and live config.
The candidate compiler yields at most ``dqn.max_legal_actions`` distinct resolved
plans; duplicate/no-op plans collapse by their applied-operation signature.  Thus
the support is finite and legal at every state, but is state-dependent.  ``Q(s,a)``
receives state features and resolved-action features, never a candidate ordinal.

Rollouts commit a complete action from both players, run the copied compiled-core
action-phase bridge, then apply config-derived next-deploy economy.  This is the
source of DQN transitions and rewards.  It is intentionally separate from replay
WDL pretraining.
"""
from __future__ import annotations

import hashlib
import math
import random
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .adapter import (Board, MSpec, Prepared, SSpec, DF, EF, FF, PI, EI, SI,
                      read_board, resolve_my_plan)
from .dqn import ACTION_DIM, STATE_DIM, DoubleDQNPolicy, Transition, _finite
from .enumerator import Candidate, enumerate_candidates
from .opponent_model import predict_defense
from .safety import finite_number, mobile_cap

try:
    from compiled_core import simulate_action_phase_rs
    from state import Mobile, Player, State, Structure
    from pathfinder import target_edge_for_spawn
except ImportError:  # package-relative fallback for offline tools that import oracle as a package
    from ..simlib.compiled_core import simulate_action_phase_rs
    from ..simlib.state import Mobile, Player, State, Structure
    from ..simlib.pathfinder import target_edge_for_spawn


ARENA = 28


def _bounded_int(value: object, default: int, low: int, high: int) -> int:
    try:
        out = int(value)
    except (TypeError, ValueError, OverflowError):
        out = default
    return max(low, min(high, out))


def _round01(value: object) -> float:
    """Positive Java-style one-decimal rounding for public resource restoration."""
    number = max(0.0, _finite(value))
    return math.floor(number * 10.0 + 0.5) / 10.0


def _scale(value: object, fallback: float = 1.0) -> float:
    return max(float(fallback), _finite(value, fallback))


def _mirror_xy(x: int, y: int) -> Tuple[int, int]:
    return ARENA - 1 - int(x), ARENA - 1 - int(y)


@dataclass
class LegalAction:
    candidate: Candidate
    prepared: Prepared
    state_features: List[float]
    action_features: List[float]
    key: str


def board_from_state(state: State, cfg, player: int) -> Board:
    """Actor-canonical Board: every player is represented as bottom-side player 1."""
    player = 1 if int(player) == 1 else 2
    mine, opp, occupied = [], [], set()
    hint = 0
    for raw in state.structures:
        x, y = int(raw.xy[0]), int(raw.xy[1])
        if player == 2:
            x, y = _mirror_xy(x, y)
        spec = SSpec(x, y, int(raw.type_idx), bool(raw.upgraded),
                     finite_number(raw.hp, 0.0, lower=0.0),
                     1 if int(raw.player) == player else 2,
                     getattr(raw, "turn_start_removal", None) is not None, hint)
        hint += 1
        occupied.add((x, y))
        (mine if spec.pl == 1 else opp).append(spec)
    own = state.p1 if player == 1 else state.p2
    enemy = state.p2 if player == 1 else state.p1
    return Board(cfg=cfg, turn=int(state.turn),
                 my_hp=finite_number(own.hp, 0.0), opp_hp=finite_number(enemy.hp, 0.0),
                 my_sp=finite_number(own.sp, 0.0, lower=0.0),
                 my_mp=finite_number(own.mp, 0.0, lower=0.0),
                 opp_sp=finite_number(enemy.sp, 0.0, lower=0.0),
                 opp_mp=finite_number(enemy.mp, 0.0, lower=0.0),
                 my_structs=mine, opp_structs=opp, occupied=occupied)


def _state_features(board: Board, recent_breaches: Sequence[Tuple[int, int]], horizon: int) -> List[float]:
    """37 config-derived, actor-canonical state features; no opponent-private state is read."""
    cfg = board.cfg
    hp_scale = _scale(getattr(cfg, "starting_hp", 0.0), 1.0)
    sp_scale = max(1.0, _scale(getattr(cfg, "sp_per_round", 0.0)) * max(1, horizon))
    mp_scale = max(1.0, _scale(getattr(getattr(cfg, "cfg", None), "mp_cap", 0.0), 1.0))
    out = [min(1.0, max(0.0, board.turn / float(max(1, horizon)))),
           _finite(board.my_hp) / hp_scale, _finite(board.opp_hp) / hp_scale,
           _finite(board.my_sp, 0.0) / sp_scale, _finite(board.my_mp, 0.0) / mp_scale,
           _finite(board.opp_sp, 0.0) / sp_scale, _finite(board.opp_mp, 0.0) / mp_scale]
    for structures in (board.my_structs, board.opp_structs):
        for unit in (FF, EF, DF):
            out.append(sum(1 for item in structures if item.t == unit and not item.up) / 32.0)
            out.append(sum(1 for item in structures if item.t == unit and item.up) / 32.0)
    for structures in (board.my_structs, board.opp_structs):
        for unit in (FF, EF, DF):
            full = max(1.0, _finite(cfg.full_hp(unit, False), 1.0))
            out.append(sum(max(0.0, _finite(item.hp)) / full for item in structures if item.t == unit) / 32.0)
    for structures in (board.my_structs, board.opp_structs):
        out.append(sum(1 for item in structures if item.x < 14) / 32.0)
        out.append(sum(1 for item in structures if item.x >= 14) / 32.0)
    out.extend([sum(1 for x, _y in recent_breaches if x < 14) / 12.0,
                sum(1 for x, _y in recent_breaches if x >= 14) / 12.0])
    turret = cfg.stat(DF, False)
    scout = cfg.stat(PI, False)
    demo = cfg.stat(EI, False)
    interceptor = cfg.stat(SI, False)
    support = cfg.stat(EF, False)
    out.extend([_finite(turret.dmg_mobile) / hp_scale, _finite(turret.attack_range) / ARENA,
                _finite(scout.cost_mp) / mp_scale, _finite(demo.cost_mp) / mp_scale,
                _finite(interceptor.cost_mp) / mp_scale, _finite(support.shield_per_unit) / hp_scale])
    if len(out) != STATE_DIM:
        raise AssertionError("state feature ABI changed")
    return [_finite(value) for value in out]


def _action_features(board: Board, prepared: Prepared, horizon: int) -> List[float]:
    cfg = board.cfg
    sp_scale = max(1.0, _scale(getattr(cfg, "sp_per_round", 0.0)) * max(1, horizon))
    mp_scale = max(1.0, _scale(getattr(getattr(cfg, "cfg", None), "mp_cap", 0.0), 1.0))
    build = [0, 0, 0]
    deploy = [0, 0, 0]
    upgrades = 0
    removals = 0
    for kind, unit, _x, _y, count in prepared.ops:
        count = max(0, int(count))
        if kind == "build" and unit in (FF, EF, DF):
            build[int(unit)] += count
        elif kind == "upg":
            upgrades += count
        elif kind == "rm":
            removals += count
        elif kind == "deploy" and unit in (PI, EI, SI):
            deploy[int(unit) - PI] += count
    out = [build[0] / 32.0, build[1] / 32.0, build[2] / 32.0,
           upgrades / 32.0, removals / 32.0,
           deploy[0] / 64.0, deploy[1] / 64.0, deploy[2] / 64.0,
           max(0.0, board.my_sp - prepared.sp_left) / sp_scale,
           max(0.0, board.my_mp - prepared.mp_left) / mp_scale,
           len(prepared.structs) / 64.0, prepared.n_mobiles / 128.0]
    if len(out) != ACTION_DIM:
        raise AssertionError("action feature ABI changed")
    return [_finite(value) for value in out]


def _action_key(prepared: Prepared) -> str:
    text = repr(tuple(prepared.sig)).encode("utf-8")
    return hashlib.sha256(text).hexdigest()


def legal_actions(board: Board, params, recent_breaches: Sequence[Tuple[int, int]],
                  horizon: int) -> List[LegalAction]:
    """Compile at most config-bounded candidates into distinct legal resolved plans."""
    dqn = getattr(params, "dqn", {})
    cap = _bounded_int(dqn.get("max_legal_actions", 20), 20, 1, 48)
    old_cap = params.enumeration.get("max_candidates", cap)
    params.enumeration["max_candidates"] = cap
    try:
        enemy_structs, _enemy_sp = predict_defense(board, params)
        raw = enumerate_candidates(
            board, params, list(recent_breaches),
            bool(board.cfg.stat(EF, False).shield_per_unit > 0.0
                 or board.cfg.stat(EF, True).shield_per_unit > 0.0), enemy_structs,
            cannon_threshold=1.0e30)
    finally:
        params.enumeration["max_candidates"] = old_cap
    if not raw:
        raw = [Candidate([], [], "hold")]
    state_features = _state_features(board, recent_breaches, horizon)
    result = []
    seen = set()
    for candidate in raw:
        prepared = resolve_my_plan(board, candidate.defense_ops, candidate.offense_ops,
                                   max_mobiles=mobile_cap(params))
        key = _action_key(prepared)
        if key in seen:
            continue
        seen.add(key)
        result.append(LegalAction(candidate, prepared, state_features,
                                  _action_features(board, prepared, horizon), key))
        if len(result) >= cap:
            break
    return result


def initial_state(cfg) -> State:
    state = State(turn=0,
                  p1=Player(hp=cfg.starting_hp, sp=cfg.cfg.starting_sp, mp=cfg.cfg.starting_mp),
                  p2=Player(hp=cfg.starting_hp, sp=cfg.cfg.starting_sp, mp=cfg.cfg.starting_mp),
                  structures=[], mobiles=[])
    state._trusted_core_input = True
    return state


def _actual_xy(player: int, x: int, y: int) -> Tuple[int, int]:
    return (int(x), int(y)) if int(player) == 1 else _mirror_xy(int(x), int(y))


def _clone_structures(state: State) -> List[Structure]:
    return [Structure(xy=tuple(item.xy), type_idx=int(item.type_idx), upgraded=bool(item.upgraded),
                      hp=_finite(item.hp), uid=str(item.uid), player=int(item.player),
                      turn_start_removal=item.turn_start_removal)
            for item in state.structures]


def _next_uid(structures: Sequence[Structure]) -> int:
    values = []
    for item in structures:
        try:
            values.append(int(item.uid))
        except (TypeError, ValueError, OverflowError):
            pass
    return max(values, default=0) + 1


def _stationary_stream(structures: List[Structure], prepared: Prepared, player: int,
                       cfg, current_turn: int, uid_ref: List[int]) -> None:
    """Commit already-resolved stationary operations while retaining original UID order."""
    def at(x, y):
        for item in structures:
            if int(item.player) == int(player) and tuple(item.xy) == (x, y):
                return item
        return None
    for kind, unit, local_x, local_y, _count in prepared.ops:
        if kind not in ("build", "upg", "rm"):
            continue
        x, y = _actual_xy(player, local_x, local_y)
        target = at(x, y)
        if kind == "build":
            structures.append(Structure(xy=(x, y), type_idx=int(unit), upgraded=False,
                                        hp=_finite(cfg.full_hp(int(unit), False)), uid=str(uid_ref[0]),
                                        player=int(player)))
            uid_ref[0] += 1
        elif kind == "upg" and target is not None and not target.upgraded:
            base = cfg.stat(int(target.type_idx), False)
            upgraded = cfg.stat(int(target.type_idx), True)
            target.upgraded = True
            target.hp = _finite(target.hp + _finite(upgraded.health) - _finite(base.health), 0.0)
        elif kind == "rm" and target is not None and target.turn_start_removal is None:
            target.turn_start_removal = int(current_turn)


def _mobile_stream(mobiles: List[Mobile], prepared: Prepared, player: int, cfg,
                   uid_ref: List[int]) -> None:
    for kind, unit, local_x, local_y, count in prepared.ops:
        if kind != "deploy":
            continue
        x, y = _actual_xy(player, local_x, local_y)
        for _ in range(max(0, int(count))):
            mobiles.append(Mobile(xy=(x, y), type_idx=int(unit), hp=_finite(cfg.full_hp(int(unit), False)),
                                  shield=0.0, uid=str(uid_ref[0]), player=int(player), spawn_xy=(x, y),
                                  target_edge=target_edge_for_spawn(x, y)))
            uid_ref[0] += 1


def _restore_economy(post: State, cfg) -> State:
    """Move exact action output to the next public deploy state using config income/generation."""
    def restore(raw_player: Player, player_index: int) -> Player:
        sp = _round01(_finite(raw_player.sp, 0.0) + _finite(cfg.sp_per_round, 0.0))
        mp = _finite(cfg.project_mp(_finite(raw_player.mp, 0.0), int(post.turn), 1), 0.0)
        for structure in post.structures:
            if int(structure.player) != player_index:
                continue
            stat = cfg.stat(int(structure.type_idx), bool(structure.upgraded))
            sp = _round01(sp + _finite(getattr(stat, "generates_resource2", 0.0), 0.0))
            mp = _round01(mp + _finite(getattr(stat, "generates_resource1", 0.0), 0.0))
        return Player(hp=_finite(raw_player.hp), sp=sp, mp=mp)
    # Existing removal markers are preserved.  The copied simulator resolves a marker when its
    # config-specified delay matures during the next action phase, exactly as the live path does.
    next_state = State(turn=int(post.turn) + 1, p1=restore(post.p1, 1), p2=restore(post.p2, 2),
                       structures=post.structures, mobiles=[])
    next_state._trusted_core_input = True
    return next_state


def resolve_joint(state: State, p1: LegalAction, p2: LegalAction, cfg) -> Tuple[State, Dict[str, object]]:
    """Exact action-phase joint transition for two complete legal candidate actions."""
    structures = _clone_structures(state)
    mobiles: List[Mobile] = []
    uid_ref = [_next_uid(structures)]
    # The real protocol streams P1 stationary then P2 stationary, followed by P1/P2 mobiles.
    # Keeping existing UIDs and this stream order preserves engine target-order semantics across turns.
    _stationary_stream(structures, p1.prepared, 1, cfg, int(state.turn), uid_ref)
    _stationary_stream(structures, p2.prepared, 2, cfg, int(state.turn), uid_ref)
    _mobile_stream(mobiles, p1.prepared, 1, cfg, uid_ref)
    _mobile_stream(mobiles, p2.prepared, 2, cfg, uid_ref)
    joint = State(turn=int(state.turn),
                  p1=Player(hp=_finite(state.p1.hp), sp=_finite(p1.prepared.sp_left, 0.0),
                            mp=_finite(p1.prepared.mp_left, 0.0)),
                  p2=Player(hp=_finite(state.p2.hp), sp=_finite(p2.prepared.sp_left, 0.0),
                            mp=_finite(p2.prepared.mp_left, 0.0)),
                  structures=structures, mobiles=mobiles)
    joint._trusted_core_input = True
    post, summary, meta = simulate_action_phase_rs(joint, cfg, max_frames=200, safe=True)
    return _restore_economy(post, cfg), {"summary": dict(summary), "backend": dict(meta or {}).get("backend", "unknown")}


def _terminal(state: State, horizon: int) -> Tuple[bool, float]:
    if state.p1.hp <= 0.0 or state.p2.hp <= 0.0:
        if state.p1.hp > state.p2.hp:
            return True, 1.0
        if state.p2.hp > state.p1.hp:
            return True, -1.0
        return True, 0.0
    if int(state.turn) >= int(horizon):
        # The engine's timing tiebreak is a server-side measurement.  Self-play has no equivalent
        # wall-clock signal, so equal-HP caps are explicitly draws rather than fabricated labels.
        if state.p1.hp > state.p2.hp:
            return True, 1.0
        if state.p2.hp > state.p1.hp:
            return True, -1.0
        return True, 0.0
    return False, 0.0


def _reward(before: State, after: State, terminal_value: float, done: bool, reward_clip: float) -> float:
    hp_scale = max(1.0, _finite(getattr(before, "p1").hp, 1.0), _finite(getattr(before, "p2").hp, 1.0))
    dealt = _finite(before.p2.hp) - _finite(after.p2.hp)
    taken = _finite(before.p1.hp) - _finite(after.p1.hp)
    reward = (dealt - taken) / hp_scale
    if done:
        reward += terminal_value
    clip = max(0.01, _finite(reward_clip, 2.0))
    return max(-clip, min(clip, reward))


def epsilon_for_episode(dqn: Dict[str, object], episode: int) -> float:
    start = max(0.0, min(1.0, _finite(dqn.get("epsilon_start", 0.2), 0.2)))
    end = max(0.0, min(start, _finite(dqn.get("epsilon_end", 0.02), 0.02)))
    decay = max(1, _bounded_int(dqn.get("epsilon_decay_episodes", 1000), 1000, 1, 10**9))
    return end + (start - end) * max(0.0, 1.0 - float(max(0, episode)) / float(decay))


def collect_selfplay(policy: DoubleDQNPolicy, cfg, params, episodes: int,
                     seed: int) -> Tuple[List[Transition], Dict[str, object]]:
    """Seeded Q-policy self-play. Exploration is epsilon-greedy only during collection."""
    dqn = getattr(params, "dqn", {})
    horizon = _bounded_int(dqn.get("max_episode_turns", 100), 100, 1, 200)
    reward_clip = _finite(dqn.get("reward_clip", 2.0), 2.0)
    rng = random.Random(int(seed))
    transitions: List[Transition] = []
    backends: Dict[str, int] = {}
    for episode in range(max(1, int(episodes))):
        state = initial_state(cfg)
        p1_breaches: List[Tuple[int, int]] = []
        p2_breaches: List[Tuple[int, int]] = []
        epsilon = epsilon_for_episode(dqn, episode)
        while True:
            p1_board = board_from_state(state, cfg, 1)
            p2_board = board_from_state(state, cfg, 2)
            p1_actions = legal_actions(p1_board, params, p1_breaches, horizon)
            p2_actions = legal_actions(p2_board, params, p2_breaches, horizon)
            if not p1_actions or not p2_actions:
                raise RuntimeError("legal action abstraction unexpectedly empty")
            p1_index, _p1_q = policy.choose(p1_actions[0].state_features,
                                             [a.action_features for a in p1_actions], epsilon, rng)
            p2_index, _p2_q = policy.choose(p2_actions[0].state_features,
                                             [a.action_features for a in p2_actions], epsilon, rng)
            before = state
            state, outcome = resolve_joint(state, p1_actions[p1_index], p2_actions[p2_index], cfg)
            backend = str(outcome.get("backend", "unknown"))
            backends[backend] = backends.get(backend, 0) + 1
            summary = dict(outcome.get("summary", {}))
            p1_breaches = (p1_breaches + [(14, 13)] * int(_finite(summary.get("p2_breaches", 0))))[-12:]
            p2_breaches = (p2_breaches + [(14, 13)] * int(_finite(summary.get("p1_breaches", 0))))[-12:]
            done, terminal_value = _terminal(state, horizon)
            reward = _reward(before, state, terminal_value, done, reward_clip)
            if done:
                p1_next_state, p1_next_actions = [0.0] * STATE_DIM, []
                p2_next_state, p2_next_actions = [0.0] * STATE_DIM, []
            else:
                p1_future = legal_actions(board_from_state(state, cfg, 1), params, p1_breaches, horizon)
                p2_future = legal_actions(board_from_state(state, cfg, 2), params, p2_breaches, horizon)
                p1_next_state = p1_future[0].state_features
                p1_next_actions = [a.action_features for a in p1_future]
                p2_next_state = p2_future[0].state_features
                p2_next_actions = [a.action_features for a in p2_future]
            episode_id = "selfplay-%08d" % episode
            metadata = {"source": "exact_selfplay", "backend": backend, "epsilon": epsilon,
                        "summary": summary, "p1_action": p1_actions[p1_index].candidate.label,
                        "p2_action": p2_actions[p2_index].candidate.label}
            p1_metadata = dict(metadata)
            p1_metadata["perspective"] = 1
            p2_metadata = dict(metadata)
            p2_metadata["perspective"] = 2
            transitions.append(Transition(p1_actions[p1_index].state_features,
                                          p1_actions[p1_index].action_features, reward,
                                          p1_next_state, p1_next_actions, done, episode_id,
                                          int(before.turn), p1_actions[p1_index].key, p1_metadata))
            transitions.append(Transition(p2_actions[p2_index].state_features,
                                          p2_actions[p2_index].action_features, -reward,
                                          p2_next_state, p2_next_actions, done, episode_id,
                                          int(before.turn), p2_actions[p2_index].key, p2_metadata))
            if done:
                break
    return transitions, {"episodes": max(1, int(episodes)), "transitions": len(transitions),
                         "seed": int(seed), "backends": backends, "horizon": horizon}
