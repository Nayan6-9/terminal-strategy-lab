"""Small actor-canonical public-state/action features for Deep CFR.

The 40x28x28 + 38 ABI in ``tools/ml2`` remains the reference spatial/export
contract.  This vertical slice intentionally uses this compact 32+24 encoder
so that its exported *strategy* network can be evaluated by the stdlib-only
competition runtime.  It consumes only pre-deploy public state and compiler
legal actions; it neither decodes actions nor carries pending simultaneous
actions in its information set.
"""
from __future__ import annotations

from typing import Any, Iterable, Sequence

from .contracts import ACTION_FEATURE_DIM, STATE_FEATURE_DIM, ContractError, finite_vector


def _number(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return result if result == result and result not in (float("inf"), float("-inf")) else default


def _rules(cfg: Any) -> Any:
    try:
        from core.game.mechanics import config_adapter
        return config_adapter(cfg)
    except Exception as exc:
        raise ContractError("config cannot produce exact feature normalization: %s" % type(exc).__name__)


def _state_player(state: Any, player: int) -> Any:
    return state.p1 if player == 1 else state.p2


def state_features(state: Any, player: int, cfg: Any) -> list[float]:
    """Return 32 deterministic actor-relative features from immutable public state."""
    if player not in (1, 2):
        raise ContractError("player must be 1 or 2")
    rules = _rules(cfg)
    own, enemy = _state_player(state, player), _state_player(state, 3 - player)
    hp_scale = max(1.0, _number(getattr(rules, "starting_hp", 0.0), 1.0))
    sp_scale = max(1.0, _number(getattr(rules, "starting_sp", 0.0), 1.0))
    mp_scale = max(1.0, _number(getattr(rules, "starting_mp", 0.0), 1.0))
    # The game config has no universal max-turn field.  Do not invent one: a
    # bounded time coordinate is derived from the public turn itself instead.
    turn = max(0.0, _number(getattr(state, "turn", 0.0)))
    turn_scale = max(1.0, turn + 1.0)
    counts = [[0.0, 0.0] for _ in range(3)]
    health = [[0.0, 0.0] for _ in range(3)]
    pending = [0.0, 0.0]
    for structure in tuple(getattr(state, "structures", ())):
        owner = 0 if int(getattr(structure, "player", 0)) == player else 1
        unit = int(getattr(structure, "unit_type", -1))
        if unit not in (0, 1, 2):
            continue
        counts[unit][owner] += 1.0
        health[unit][owner] += max(0.0, _number(getattr(structure, "hp", 0.0))) / hp_scale
        if bool(getattr(structure, "pending_removal", False)) or getattr(structure, "removal_turn", None) is not None:
            pending[owner] += 1.0
    history = tuple(getattr(state, "history", ()))
    own_breaches = 0.0
    enemy_breaches = 0.0
    for event in history:
        kind = str(getattr(event, "kind", "")).lower()
        if "breach" not in kind:
            continue
        owner = int(getattr(event, "player", 0) or 0)
        if owner == player:
            own_breaches += 1.0
        elif owner == 3 - player:
            enemy_breaches += 1.0
    values = [
        turn / turn_scale,
        1.0 / turn_scale,
        _number(getattr(own, "hp", 0.0)) / hp_scale,
        _number(getattr(enemy, "hp", 0.0)) / hp_scale,
        _number(getattr(own, "sp", 0.0)) / sp_scale,
        _number(getattr(enemy, "sp", 0.0)) / sp_scale,
        _number(getattr(own, "mp", 0.0)) / mp_scale,
        _number(getattr(enemy, "mp", 0.0)) / mp_scale,
    ]
    total_structures = max(1.0, sum(sum(unit_counts) for unit_counts in counts))
    for unit in range(3):
        unit_total = max(1.0, counts[unit][0] + counts[unit][1])
        values.extend((counts[unit][0] / unit_total, counts[unit][1] / unit_total,
                       health[unit][0], health[unit][1]))
    breach_total = max(1.0, own_breaches + enemy_breaches)
    values.extend((pending[0] / total_structures, pending[1] / total_structures,
                   own_breaches / breach_total, enemy_breaches / breach_total))
    values.extend((1.0 if bool(getattr(state, "identity_complete", False)) else 0.0,
                   _number(getattr(rules, "sp_per_round", 0.0)) / sp_scale,
                   _number(getattr(rules, "mp_per_round", 0.0)) / mp_scale,
                   _number(getattr(rules, "mp_cap", 0.0)) / mp_scale,
                   max(_number(rules.stat(unit, False).turns_to_remove, 0.0) for unit in (0, 1, 2)) / turn_scale,
                   1.0 if player == 1 else -1.0,
                   (counts[2][0] - counts[2][1]) / max(1.0, counts[2][0] + counts[2][1]),
                   (counts[0][0] + counts[1][0] + counts[2][0]) / total_structures))
    return finite_vector(values, STATE_FEATURE_DIM, "state_features")


def action_features(action: Any, player: int, cfg: Any) -> list[float]:
    """Return 24 operation-order-sensitive, actor-canonical candidate features."""
    if player not in (1, 2):
        raise ContractError("player must be 1 or 2")
    rules = _rules(cfg)
    stationary = tuple(getattr(action, "stationary", ()))
    mobile = tuple(getattr(action, "mobile", ()))
    values = [0.0] * ACTION_FEATURE_DIM
    # build FF/EF/DF, upgrade FF/EF/DF, remove FF/EF/DF (the latter two use
    # resolved operations where the target type may be unavailable, so their
    # generic slots are retained as well).
    for op in stationary:
        kind = str(getattr(op, "kind", "")).lower()
        unit = getattr(op, "unit_type", getattr(op, "unit", None))
        try:
            unit = int(unit)
        except (TypeError, ValueError, OverflowError):
            unit = -1
        x, y = getattr(op, "xy", (getattr(op, "x", 0), getattr(op, "y", 0)))
        try:
            x, y = int(x), int(y)
        except (TypeError, ValueError, OverflowError):
            x, y = 0, 0
        if player == 2:
            x, y = 27 - x, 27 - y
        if kind == "build" and unit in (0, 1, 2):
            values[unit] += 1.0
        elif kind == "upgrade":
            values[3] += 1.0
        elif kind == "remove":
            values[4] += 1.0
        values[15] += x / 27.0
        values[16] += y / 27.0
    for op in mobile:
        unit = getattr(op, "unit_type", getattr(op, "unit", None))
        try:
            unit = int(unit)
        except (TypeError, ValueError, OverflowError):
            unit = -1
        count = max(0.0, _number(getattr(op, "count", 0)))
        x, y = getattr(op, "xy", (getattr(op, "x", 0), getattr(op, "y", 0)))
        try:
            x, y = int(x), int(y)
        except (TypeError, ValueError, OverflowError):
            x, y = 0, 0
        if player == 2:
            x, y = 27 - x, 27 - y
        if unit in (3, 4, 5):
            values[5 + unit - 3] += count
        values[17] += x * count / 27.0
        values[18] += y * count / 27.0
        values[19] += count
    values[8] = float(len(stationary))
    values[9] = float(len(mobile))
    values[10] = sum(values[0:3])
    values[11] = values[3]
    values[12] = values[4]
    values[13] = sum(values[5:8])
    values[14] = 1.0 if not stationary and not mobile else 0.0
    values[15] /= max(1.0, float(len(stationary)))
    values[16] /= max(1.0, float(len(stationary)))
    values[17] /= max(1.0, values[19])
    values[18] /= max(1.0, values[19])
    mobile_costs = [rules.build_mp_cost(unit) for unit in (3, 4, 5) if rules.build_mp_cost(unit) > 0.0]
    deploy_scale = max(1.0, rules.mp_cap / min(mobile_costs)) if mobile_costs else 1.0
    values[19] /= deploy_scale
    sp_scale = max(1.0, rules.starting_sp)
    values[20] = rules.build_sp_cost(0) / sp_scale
    values[21] = rules.build_sp_cost(1) / sp_scale
    values[22] = rules.build_sp_cost(2) / sp_scale
    values[23] = 1.0 if player == 1 else -1.0
    return finite_vector(values, ACTION_FEATURE_DIM, "action_features")


def action_matrix(actions: Iterable[Any], player: int, cfg: Any) -> list[list[float]]:
    values = [action_features(action, player, cfg) for action in actions]
    if not values:
        raise ContractError("candidate support must not be empty")
    return values
