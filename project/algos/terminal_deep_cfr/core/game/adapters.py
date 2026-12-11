"""Conversion at the mechanics boundary.

Adapters accept the three shapes that exist in this repository without making
their hidden/current-action fields part of :class:`PublicState`:

* neutral replay/public records (`players`, `structures`, ``pNUnits``);
* the simulator's ``State`` objects;
* live-shaped ``GameState`` objects viewed from a supplied actor.

They are deliberately tolerant about dictionary keys but deterministic about
the resulting immutable state/action objects.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import math
from typing import Any, Iterable, Mapping, Optional, Sequence

from .constants import UNIT_NAMES, other_player, rotate_xy
from .model import (
    ACTION_VERSION,
    PUBLIC_STATE_VERSION,
    FullAction,
    HistoryEvent,
    MobileDeploy,
    PlayerState,
    PublicState,
    StationaryOp,
    StructureState,
)


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _number(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return result if math.isfinite(result) else default


def _integer(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _schema_version(value: Any, *, supported: int, field_name: str) -> int:
    """Accept exactly one known wire version; never coerce a future schema.

    Boundary adapters may be forgiving about legacy record *shape*, but a
    stated schema version is an explicit compatibility claim.  Turning ``2``
    (or a fractional/bool version) into v1 would make canonical hashes look
    valid while silently discarding unknown semantics.
    """
    if isinstance(value, bool):
        raise ValueError(f"{field_name} must be integer schema version {supported}")
    if isinstance(value, float) and (not math.isfinite(value) or not value.is_integer()):
        raise ValueError(f"{field_name} must be integer schema version {supported}")
    try:
        parsed = int(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{field_name} must be schema version {supported}") from exc
    if parsed != supported:
        raise ValueError(f"unsupported {field_name} {parsed}; supported version is {supported}")
    return parsed


def _xy(value: Any) -> Optional[tuple[int, int]]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)) or len(value) < 2:
        return None
    try:
        return int(value[0]), int(value[1])
    except (TypeError, ValueError, OverflowError):
        return None


def _unit_type(value: Any) -> Optional[int]:
    if isinstance(value, str):
        result = UNIT_NAMES.get(value.strip().lower())
        if result is not None:
            return result
        result = UNIT_NAMES.get(value.strip().upper())
        if result is not None:
            return result
    result = _integer(value, -1)
    return result if 0 <= result <= 5 else None


def _engine_uid(value: Any, fallback: int) -> int:
    try:
        result = int(str(value))
        return result if result >= 0 else fallback
    except (TypeError, ValueError, OverflowError):
        return fallback


def _optional_engine_uid(value: Any) -> int | None:
    """Parse a replay-only engine id without inventing one on malformed data."""
    try:
        result = int(str(value))
    except (TypeError, ValueError, OverflowError):
        return None
    return result if result > 0 else None


@dataclass(frozen=True, slots=True)
class ReplayJointMetadata:
    """Trusted spawn ids from one replay action-frame-0.

    Engine ids are assigned by the server, not selected by a player.  They are
    deliberately outside :class:`FullAction` and its canonical action hash: a
    search/cache keyed by player actions must never let trace provenance alter
    a simulated successor.  The replay-only resolver accepts this object
    explicitly to recreate a captured frame's target-order ids.
    """

    p1_stationary_uids: tuple[int | None, ...] = ()
    p2_stationary_uids: tuple[int | None, ...] = ()
    p1_mobile_uids: tuple[int | None, ...] = ()
    p2_mobile_uids: tuple[int | None, ...] = ()
    ambiguous_removal_order: bool = False
    version: int = 1

    def __post_init__(self) -> None:
        def clean(values: Sequence[int | None]) -> tuple[int | None, ...]:
            return tuple(None if value is None else _optional_engine_uid(value) for value in values)

        object.__setattr__(self, "p1_stationary_uids", clean(self.p1_stationary_uids))
        object.__setattr__(self, "p2_stationary_uids", clean(self.p2_stationary_uids))
        object.__setattr__(self, "p1_mobile_uids", clean(self.p1_mobile_uids))
        object.__setattr__(self, "p2_mobile_uids", clean(self.p2_mobile_uids))
        object.__setattr__(self, "ambiguous_removal_order", bool(self.ambiguous_removal_order))
        object.__setattr__(self, "version", _schema_version(
            self.version, supported=PUBLIC_STATE_VERSION, field_name="replay metadata version",
        ))


def _player_from_any(value: Any) -> PlayerState:
    mapping = _mapping(value)
    if mapping:
        return PlayerState(_number(mapping.get("hp")), _number(mapping.get("sp")), _number(mapping.get("mp")),
                           version=_schema_version(
                               mapping.get("v", mapping.get("version", PUBLIC_STATE_VERSION)),
                               supported=PUBLIC_STATE_VERSION, field_name="player version",
                           ))
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        return PlayerState(_number(value[0] if len(value) > 0 else 0),
                           _number(value[1] if len(value) > 1 else 0),
                           _number(value[2] if len(value) > 2 else 0))
    return PlayerState(0.0, 0.0, 0.0)


def _paid_sp(unit_type: int, upgraded: bool, cfg: Any) -> float:
    if cfg is None:
        return 0.0
    try:
        from .mechanics import config_adapter
        rules = config_adapter(cfg)
        return rules.total_paid_sp(unit_type, upgraded)
    except Exception:
        return 0.0


def _history_from_any(history: Any) -> tuple[HistoryEvent, ...]:
    if not isinstance(history, Sequence) or isinstance(history, (str, bytes)):
        return ()
    out: list[HistoryEvent] = []
    for index, value in enumerate(history):
        if isinstance(value, HistoryEvent):
            out.append(value)
            continue
        mapping = _mapping(value)
        if not mapping:
            continue
        player = mapping.get("player")
        player = _integer(player, 0) if player is not None else None
        if player not in (1, 2):
            player = None
        out.append(HistoryEvent(
            turn=_integer(mapping.get("turn"), 0),
            kind=str(mapping.get("kind", "public")),
            player=player,
            payload=mapping.get("payload", {key: item for key, item in mapping.items()
                                               if key not in {"turn", "kind", "player", "version", "v"}}),
            version=_schema_version(
                mapping.get("version", mapping.get("v", PUBLIC_STATE_VERSION)),
                supported=PUBLIC_STATE_VERSION, field_name="history version",
            ),
        ))
    return tuple(out)


def public_state_from_record(
    record: Any,
    *,
    turn: Optional[int] = None,
    cfg: Any = None,
    history: Any = (),
    history_limit: Optional[int] = None,
) -> PublicState:
    """Convert a neutral replay/extractor public-state record to ``PublicState``.

    ``record`` can be the top-level ML compact state (`{"public_state": ...}`),
    the extractor's direct state mapping, or a replay frame with ``p1Units``.
    """
    if isinstance(record, PublicState):
        return record
    mapping = _mapping(record)
    if "public_state" in mapping:
        inner = _mapping(mapping.get("public_state"))
        return public_state_from_record(
            inner, turn=turn, cfg=cfg,
            history=history if history else mapping.get("history", ()), history_limit=history_limit,
        )
    if "p1Stats" in mapping or "p2Stats" in mapping:
        return public_state_from_replay_frame(
            mapping, turn=turn, cfg=cfg,
            history=history if history else mapping.get("history", ()), history_limit=history_limit,
        )

    players_raw = _mapping(mapping.get("players"))
    has_p1 = (1 in players_raw or "1" in players_raw or "p1" in mapping or "p1Stats" in mapping)
    has_p2 = (2 in players_raw or "2" in players_raw or "p2" in mapping or "p2Stats" in mapping)
    p1 = _player_from_any(players_raw.get(1, players_raw.get("1", mapping.get("p1", mapping.get("p1Stats", {})))))
    p2 = _player_from_any(players_raw.get(2, players_raw.get("2", mapping.get("p2", mapping.get("p2Stats", {})))))
    structures: list[StructureState] = []
    used_uids: set[int] = set()
    next_fallback = 1
    identity_complete = bool(mapping.get("identity_complete", True)) and has_p1 and has_p2
    raw_structures = mapping.get("structures", mapping.get("stationary", ()))
    if isinstance(raw_structures, Sequence) and not isinstance(raw_structures, (str, bytes)):
        for ordinal, value in enumerate(raw_structures):
            item = _mapping(value)
            xy = _xy(item.get("xy", item.get("location")))
            unit_type = _unit_type(item.get("type", item.get("unit_type", item.get("type_idx"))))
            player = _integer(item.get("player", item.get("owner")), 0)
            if xy is None or unit_type not in (0, 1, 2) or player not in (1, 2):
                # Do not silently turn a truncated board into an exact one.
                # Feature callers can still inspect the surviving records, but
                # mechanics resolution must refuse an incomplete import.
                identity_complete = False
                continue
            raw_id = item.get("creation_id", item.get("uid", item.get("id", f"import:{ordinal}")))
            declared_uid = _optional_engine_uid(item.get("engine_uid", raw_id))
            if declared_uid is None or declared_uid in used_uids:
                identity_complete = False
            uid = declared_uid if declared_uid is not None else next_fallback
            while uid in used_uids:
                uid += 1
            used_uids.add(uid)
            next_fallback = max(next_fallback, uid + 1)
            upgraded = bool(item.get("upgraded", item.get("upgrade", False)))
            structures.append(StructureState(
                creation_id=str(raw_id), player=player, unit_type=unit_type, xy=xy,
                hp=_number(item.get("hp", item.get("health"))), upgraded=upgraded,
                age=max(0, _integer(item.get("age", item.get("born_age", 0)), 0)),
                removal_turn=(None if item.get("removal_turn") is None and not item.get("pending_removal", False)
                              else _integer(item.get("removal_turn"), _integer(mapping.get("turn"), 0))),
                paid_sp=_number(item.get("paid_sp", item.get("total_paid_sp", _paid_sp(unit_type, upgraded, cfg)))),
                engine_uid=uid,
                version=_schema_version(
                    item.get("v", item.get("version", PUBLIC_STATE_VERSION)),
                    supported=PUBLIC_STATE_VERSION, field_name="structure version",
                ),
            ))
    elif raw_structures is not None:
        identity_complete = False
    actual_turn = _integer(turn if turn is not None else mapping.get("turn", mapping.get("turn_number", 0)), 0)
    resolved_history_limit = _integer(mapping.get("history_limit", 4) if history_limit is None else history_limit, 4)
    next_uid = max([1, *(item.engine_uid + 1 for item in structures if item.engine_uid is not None),
                    _integer(mapping.get("next_uid"), 1)])
    # A record without numeric server ids is useful for features, but must not
    # be treated as exact combat input.  Numeric replay/sim ids are complete.
    return PublicState(
        turn=actual_turn, p1=p1, p2=p2, structures=tuple(structures),
        history=_history_from_any(history if history else mapping.get("history", ())),
        history_limit=max(0, resolved_history_limit), next_uid=next_uid, identity_complete=identity_complete,
        version=_schema_version(
            mapping.get("version", mapping.get("v", PUBLIC_STATE_VERSION)),
            supported=PUBLIC_STATE_VERSION, field_name="public state version",
        ),
    )


def _replay_removal_turn(
    player: int,
    xy: tuple[int, int],
    *,
    inferred_turn: int,
    frame: Mapping[str, Any],
    prior_state: PublicState | None,
    removal_starts: Optional[Mapping[Any, int]],
) -> int:
    """Keep a carried RM marker's original turn instead of restarting delay."""
    if removal_starts:
        for key in ((player, xy), xy, (player, xy[0], xy[1]), (xy[0], xy[1])):
            if key in removal_starts:
                return max(0, _integer(removal_starts[key], inferred_turn))
    if prior_state is not None:
        for structure in prior_state.structures:
            if structure.player == player and structure.xy == xy and structure.removal_turn is not None:
                return structure.removal_turn
    return max(0, inferred_turn)


def public_state_from_replay_frame(
    frame: Mapping[str, Any],
    *,
    turn: Optional[int] = None,
    cfg: Any = None,
    history: Any = (),
    history_limit: Optional[int] = None,
    prior_state: PublicState | None = None,
    removal_starts: Optional[Mapping[Any, int]] = None,
) -> PublicState:
    """Convert one neutral deploy replay frame, including UP/RM marker slots."""
    info = frame.get("turnInfo", ())
    inferred_turn = _integer(info[1], 0) if isinstance(info, Sequence) and len(info) > 1 else 0
    actual_turn = inferred_turn if turn is None else _integer(turn, inferred_turn)
    prior_is_consecutive = prior_state is not None and actual_turn == prior_state.turn + 1
    previous_by_cell = ({(item.player, item.xy): item for item in prior_state.structures}
                        if prior_is_consecutive and prior_state is not None else {})
    structures: list[dict[str, Any]] = []
    used_uids: set[int] = set()
    fallback = 1
    # A UID change at one cell can mean either an upgrade or a remove/rebuild.
    # With a skipped snapshot we cannot maintain the promised stable logical
    # id/age, so retain the readable board but fail closed for exact mechanics.
    replay_identity_complete = prior_state is None or prior_is_consecutive
    if not isinstance(frame.get("p1Stats"), Sequence) or isinstance(frame.get("p1Stats"), (str, bytes)):
        replay_identity_complete = False
    if not isinstance(frame.get("p2Stats"), Sequence) or isinstance(frame.get("p2Stats"), (str, bytes)):
        replay_identity_complete = False
    for player in (1, 2):
        raw_units = frame.get(f"p{player}Units", ())
        if not isinstance(raw_units, Sequence) or isinstance(raw_units, (str, bytes)):
            replay_identity_complete = False
        groups = list(raw_units) if isinstance(raw_units, Sequence) and not isinstance(raw_units, (str, bytes)) else []
        groups += [[] for _ in range(max(0, 8 - len(groups)))]
        upgrades = groups[7] if len(groups) > 7 and isinstance(groups[7], Sequence) else ()
        removals = groups[6] if len(groups) > 6 and isinstance(groups[6], Sequence) else ()
        upgrade_ids = {str(item[3]) for item in upgrades if isinstance(item, Sequence) and len(item) > 3}
        upgrade_xy = {_xy(item) for item in upgrades if _xy(item) is not None}
        removal_xy = {_xy(item) for item in removals if _xy(item) is not None}
        for unit_type in (0, 1, 2):
            entries = groups[unit_type] if isinstance(groups[unit_type], Sequence) else ()
            for ordinal, item in enumerate(entries):
                if not isinstance(item, Sequence) or isinstance(item, (str, bytes)):
                    replay_identity_complete = False
                    continue
                xy = _xy(item)
                if xy is None:
                    replay_identity_complete = False
                    continue
                if len(item) <= 3 or _optional_engine_uid(item[3]) is None:
                    replay_identity_complete = False
                raw_uid = str(item[3]) if len(item) > 3 else f"replay:{player}:{unit_type}:{ordinal}:{xy}"
                uid = _engine_uid(raw_uid, fallback)
                while uid in used_uids:
                    replay_identity_complete = False
                    uid += 1
                used_uids.add(uid)
                fallback = max(fallback, uid + 1)
                upgraded = raw_uid in upgrade_ids or xy in upgrade_xy
                prior = previous_by_cell.get((player, xy))
                preserves_identity = prior is not None and prior.unit_type == unit_type
                age_delta = max(0, actual_turn - prior_state.turn) if prior_state is not None else 0
                structures.append({
                    "xy": xy, "type": unit_type, "player": player,
                    "hp": _number(item[2] if len(item) > 2 else 0.0), "uid": raw_uid,
                    "engine_uid": uid, "upgraded": upgraded,
                    "creation_id": prior.creation_id if preserves_identity else raw_uid,
                    "age": prior.age + age_delta if preserves_identity else 0,
                    "paid_sp": (prior.paid_sp if preserves_identity and prior.upgraded == upgraded
                                else _paid_sp(unit_type, upgraded, cfg)),
                    "removal_turn": (
                        None if xy not in removal_xy else _replay_removal_turn(
                            player, xy, inferred_turn=actual_turn, frame=frame,
                            prior_state=prior_state if prior_is_consecutive else None,
                            removal_starts=removal_starts,
                        )
                    ),
                })
    data = {
        "turn": actual_turn,
        "players": {1: frame.get("p1Stats", ()), 2: frame.get("p2Stats", ())},
        "structures": structures,
        "identity_complete": replay_identity_complete,
    }
    return public_state_from_record(data, cfg=cfg, history=history, history_limit=history_limit)


def public_state_from_sim(
    state: Any,
    *,
    cfg: Any = None,
    ages: Optional[Mapping[int, int]] = None,
    removals: Optional[Mapping[int, Optional[int]]] = None,
    paid_sp: Optional[Mapping[int, float]] = None,
    creation_ids: Optional[Mapping[int, str]] = None,
    history: Any = (),
    history_limit: int = 4,
    next_uid: Optional[int] = None,
) -> PublicState:
    """Convert a ``sim.state.State``-shaped object without importing sim eagerly."""
    p1_raw, p2_raw = getattr(state, "p1"), getattr(state, "p2")
    structures: list[StructureState] = []
    ages = ages or {}
    removals = removals or {}
    paid_sp = paid_sp or {}
    creation_ids = creation_ids or {}
    identity_complete = True
    for ordinal, item in enumerate(getattr(state, "structures", ())):
        raw_uid = getattr(item, "uid", None)
        if _optional_engine_uid(raw_uid) is None:
            identity_complete = False
        uid = _engine_uid(raw_uid, ordinal + 1)
        unit_type = _unit_type(getattr(item, "type_idx", None))
        xy = _xy(getattr(item, "xy", None))
        player = _integer(getattr(item, "player", 0), 0)
        if xy is None or unit_type not in (0, 1, 2) or player not in (1, 2):
            identity_complete = False
            continue
        upgraded = bool(getattr(item, "upgraded", False))
        structures.append(StructureState(
            creation_id=creation_ids.get(uid, str(getattr(item, "uid", uid))),
            player=player, unit_type=unit_type, xy=xy, hp=_number(getattr(item, "hp", 0.0)),
            upgraded=upgraded, age=max(0, _integer(ages.get(uid, 0), 0)),
            removal_turn=removals.get(uid, getattr(item, "turn_start_removal", None)),
            paid_sp=_number(paid_sp.get(uid, _paid_sp(unit_type, upgraded, cfg))), engine_uid=uid,
        ))
    inferred_next = max([1, *(item.engine_uid + 1 for item in structures if item.engine_uid is not None)])
    return PublicState(
        turn=_integer(getattr(state, "turn", 0), 0),
        p1=PlayerState(_number(getattr(p1_raw, "hp", 0.0)), _number(getattr(p1_raw, "sp", 0.0)), _number(getattr(p1_raw, "mp", 0.0))),
        p2=PlayerState(_number(getattr(p2_raw, "hp", 0.0)), _number(getattr(p2_raw, "sp", 0.0)), _number(getattr(p2_raw, "mp", 0.0))),
        structures=tuple(structures), history=_history_from_any(history), history_limit=history_limit,
        next_uid=max(inferred_next, _integer(next_uid, inferred_next)), identity_complete=identity_complete,
    )


def public_state_from_live(
    game_state: Any,
    *,
    actor: int = 1,
    cfg: Any = None,
    history: Any = (),
    history_limit: int = 4,
    prior_state: PublicState | None = None,
) -> PublicState:
    """Convert a live ``GameState`` shaped object into neutral absolute space.

    Live gamelib presents its caller as the bottom player.  ``actor=2`` rotates
    that view before assigning it to absolute player 2; this makes the adapter
    usable by either side without exposing a player-relative state internally.

    Starter-kit ``GameUnit`` values do not carry server UID or age.  Supplying
    the preceding public state preserves those identities by absolute cell;
    newly observed UID-less structures are deterministically represented for
    display/features but mark ``identity_complete=False`` so exact combat is
    refused rather than pretending their target-order ids are known.
    """
    if actor not in (1, 2):
        raise ValueError("actor must be 1 or 2")
    raw_cfg = cfg if cfg is not None else getattr(game_state, "config", None)
    unit_map: dict[str, int] = dict(UNIT_NAMES)
    config_mapping = _mapping(raw_cfg)
    info = config_mapping.get("unitInformation", ())
    if isinstance(info, Sequence) and not isinstance(info, (str, bytes)):
        for index, raw in enumerate(info):
            if isinstance(raw, Mapping) and raw.get("shorthand"):
                unit_map[str(raw["shorthand"]).lower()] = index
    local_to_absolute = {0: actor, 1: other_player(actor)}

    p_me = PlayerState(_number(getattr(game_state, "my_health", 0.0)),
                       _live_resource(game_state, 0, "SP"), _live_resource(game_state, 0, "MP"))
    p_enemy = PlayerState(_number(getattr(game_state, "enemy_health", 0.0)),
                          _live_resource(game_state, 1, "SP"), _live_resource(game_state, 1, "MP"))
    players = {actor: p_me, other_player(actor): p_enemy}

    current_turn = _integer(getattr(game_state, "turn_number", 0), 0)
    prior_is_consecutive = prior_state is not None and current_turn == prior_state.turn + 1
    previous_by_cell = ({(item.player, item.xy): item for item in prior_state.structures}
                        if prior_is_consecutive and prior_state is not None else {})
    prior_next_uid = prior_state.next_uid if prior_state is not None else 1
    structures: list[StructureState] = []
    game_map = getattr(game_state, "game_map", ())
    fallback = prior_next_uid
    used: set[int] = set()
    identity_complete = ((prior_state.identity_complete if prior_state is not None else True)
                         and (prior_state is None or prior_is_consecutive))
    try:
        locations = sorted(list(game_map), key=lambda value: (_xy(value) or (10**6, 10**6))[::-1])
    except TypeError:
        locations = ()
    for location in locations:
        xy0 = _xy(location)
        if xy0 is None:
            continue
        try:
            units = game_map[xy0[0], xy0[1]]
        except Exception:
            continue
        for ordinal, unit in enumerate(units or ()):
            if not bool(getattr(unit, "stationary", False)):
                continue
            raw_type = getattr(unit, "unit_type", getattr(unit, "shorthand", ""))
            unit_type = unit_map.get(str(raw_type).lower(), _unit_type(raw_type))
            local_owner = _integer(getattr(unit, "player_index", 0), 0)
            if unit_type not in (0, 1, 2) or local_owner not in (0, 1):
                identity_complete = False
                continue
            absolute_xy = xy0 if actor == 1 else rotate_xy(xy0)
            owner = local_to_absolute[local_owner]
            previous = previous_by_cell.get((owner, absolute_xy))
            upgraded = bool(getattr(unit, "upgraded", False))
            same_logical_structure = previous is not None and previous.unit_type == unit_type
            raw_uid = getattr(unit, "uid", getattr(unit, "id", None))
            parsed_uid = _optional_engine_uid(raw_uid)
            if parsed_uid is not None:
                uid = parsed_uid
            elif (same_logical_structure and previous.engine_uid is not None
                  and previous.upgraded == upgraded):
                uid = previous.engine_uid
            else:
                # Stable synthetic fallback only for inspectable feature state;
                # resolve_joint will fail closed on its identity flag.
                identity_complete = False
                uid = fallback
            while uid in used:
                uid += 1
                identity_complete = False
            used.add(uid)
            fallback = max(fallback, uid + 1)
            turn_delta = max(0, current_turn - prior_state.turn) if prior_state is not None else 0
            structures.append(StructureState(
                # A server UID changes on upgrade; preserve the logical
                # creation identity across a consecutive same-cell upgrade.
                creation_id=(previous.creation_id if same_logical_structure else
                             str(raw_uid) if parsed_uid is not None else f"live:{uid}"),
                player=owner, unit_type=unit_type, xy=absolute_xy,
                hp=_number(getattr(unit, "health", 0.0)), upgraded=upgraded,
                age=(max(0, _integer(getattr(unit, "age", 0), 0)) if hasattr(unit, "age") else
                     previous.age + turn_delta if same_logical_structure else 0),
                removal_turn=(previous.removal_turn if bool(getattr(unit, "pending_removal", False))
                              and same_logical_structure and previous.removal_turn is not None else
                              current_turn if bool(getattr(unit, "pending_removal", False)) else None),
                paid_sp=(previous.paid_sp if same_logical_structure and previous.upgraded == upgraded
                         else _paid_sp(unit_type, upgraded, raw_cfg)),
                engine_uid=uid,
            ))
    return PublicState(
        turn=current_turn, p1=players[1], p2=players[2],
        structures=tuple(structures), history=_history_from_any(history), history_limit=history_limit,
        next_uid=max([prior_next_uid, *(item.engine_uid + 1 for item in structures if item.engine_uid is not None)]),
        identity_complete=identity_complete,
    )


def _live_resource(game_state: Any, player_index: int, resource_name: str) -> float:
    try:
        resource = getattr(game_state, resource_name)
        return _number(game_state.get_resource(resource, player_index))
    except Exception:
        return 0.0


def action_from_record(
    record: Any,
    *,
    actor: int = 1,
    canonical_coordinates: Optional[bool] = None,
) -> FullAction:
    """Convert replay/ML/live-shaped action records to one absolute ``FullAction``.

    ML ``stationary_ops``/``mobile_packets`` use actor-canonical coordinates,
    so those shapes default to ``canonical_coordinates=True``.  Replay spawn
    events and ``Prepared.ops`` are neutral absolute and default to false.
    """
    if actor not in (1, 2):
        raise ValueError("actor must be 1 or 2")
    if isinstance(record, FullAction):
        return record
    mapping = _mapping(record)
    if "our_action" in mapping:
        return action_from_record(mapping["our_action"], actor=actor, canonical_coordinates=True)
    if "action" in mapping and not ("stationary_ops" in mapping or "mobile_packets" in mapping):
        return action_from_record(mapping["action"], actor=actor, canonical_coordinates=canonical_coordinates)
    if canonical_coordinates is None:
        canonical_coordinates = (mapping.get("schema") == "hybrid_clean.full_action"
                                 or "stationary_ops" in mapping or "mobile_packets" in mapping)

    action_version = _schema_version(
        mapping.get("v", mapping.get("version", ACTION_VERSION)),
        supported=ACTION_VERSION, field_name="action version",
    )

    def source_order(value: Mapping[str, Any], ordinal: int) -> int | None:
        raw = value.get("operation_index", value.get("order"))
        return None if raw is None else _integer(raw, ordinal)

    def child_version(value: Mapping[str, Any]) -> int:
        return _schema_version(
            value.get("v", value.get("version", ACTION_VERSION)),
            supported=ACTION_VERSION, field_name="action operation version",
        )

    def absolute(xy: tuple[int, int]) -> tuple[int, int]:
        return rotate_xy(xy) if canonical_coordinates and actor == 2 else xy

    stationary: list[StationaryOp] = []
    mobile: list[MobileDeploy] = []

    # Oracle ``Prepared.ops`` is the most compact live-resolved shape:
    # (kind, type_or_None, x, y, count).  It is already absolute unless an
    # explicit caller says otherwise.
    raw_ops = mapping.get("ops", ())
    if isinstance(raw_ops, Sequence) and not isinstance(raw_ops, (str, bytes)):
        for ordinal, item in enumerate(raw_ops):
            if not isinstance(item, Sequence) or isinstance(item, (str, bytes)) or len(item) < 4:
                continue
            kind = {"upg": "upgrade", "rm": "remove"}.get(str(item[0]).lower(), str(item[0]).lower())
            unit_type, xy = _unit_type(item[1]), _xy((item[2], item[3]))
            if xy is None:
                continue
            if kind == "build" and unit_type in (0, 1, 2):
                stationary.append(StationaryOp("build", absolute(xy), unit_type))
            elif kind == "upgrade":
                stationary.append(StationaryOp("upgrade", absolute(xy)))
            elif kind == "remove":
                stationary.append(StationaryOp("remove", absolute(xy)))
            elif kind in {"deploy", "spawn"} and unit_type in (3, 4, 5):
                count = _integer(item[4] if len(item) > 4 else 1, 1)
                mobile.append(MobileDeploy(unit_type, absolute(xy), max(0, count)))
    raw_stationary = mapping.get("stationary_ops", mapping.get("stationary", ()))
    if isinstance(raw_stationary, Sequence) and not isinstance(raw_stationary, (str, bytes)):
        for ordinal, item in enumerate(raw_stationary):
            if isinstance(item, Sequence) and not isinstance(item, (str, bytes, Mapping)):
                # Prepared-like (kind, type, x, y, count)
                if len(item) >= 4:
                    kind, unit, x, y = item[0], item[1], item[2], item[3]
                    xy = _xy((x, y))
                    if xy is None:
                        continue
                    kind = {"upg": "upgrade", "rm": "remove"}.get(str(kind).lower(), str(kind).lower())
                    stationary.append(StationaryOp(kind, absolute(xy), _unit_type(unit) if kind == "build" else None,
                                                   order=None))
                continue
            value = _mapping(item)
            kind = str(value.get("kind", value.get("op", ""))).lower()
            aliases = {"wall": "build", "filter": "build", "support": "build", "encryptor": "build",
                       "turret": "build", "destructor": "build", "upg": "upgrade", "rm": "remove"}
            inferred_type = _unit_type(kind)
            kind = aliases.get(kind, kind)
            xy = _xy(value.get("xy", value.get("location")))
            if xy is None or kind not in {"build", "upgrade", "remove"}:
                continue
            unit_type = _unit_type(value.get("type", value.get("unit_type", inferred_type))) if kind == "build" else None
            if kind == "build" and unit_type is None:
                continue
            stationary.append(StationaryOp(kind, absolute(xy), unit_type,
                                           order=source_order(value, ordinal), version=child_version(value)))

    raw_mobile = mapping.get("mobile_packets", mapping.get("mobile", mapping.get("deploy", ())))
    if isinstance(raw_mobile, Sequence) and not isinstance(raw_mobile, (str, bytes)):
        for ordinal, item in enumerate(raw_mobile):
            if isinstance(item, Sequence) and not isinstance(item, (str, bytes, Mapping)):
                if len(item) >= 3 and _xy(item[1]) is not None:
                    # Live scenario form: ("PI", [x, y], count).
                    unit, xy, count = item[0], _xy(item[1]), item[2]
                    unit_type = _unit_type(unit)
                    if xy is not None and unit_type is not None:
                        mobile.append(MobileDeploy(unit_type, absolute(xy), max(0, _integer(count, 0))))
                elif len(item) >= 4:
                    unit, x, y, count = item[0], item[1], item[2], item[3]
                    xy = _xy((x, y)); unit_type = _unit_type(unit)
                    if xy is not None and unit_type is not None:
                        mobile.append(MobileDeploy(unit_type, absolute(xy), max(0, _integer(count, 0))))
                continue
            value = _mapping(item)
            unit_type = _unit_type(value.get("type", value.get("unit", value.get("unit_type"))))
            xy = _xy(value.get("xy", value.get("spawn", value.get("location"))))
            if xy is None or unit_type is None:
                continue
            mobile.append(MobileDeploy(unit_type, absolute(xy), max(0, _integer(value.get("count", 1), 1)),
                                       order=source_order(value, ordinal), version=child_version(value)))

    # Convenient live-plan aliases.
    for type_name, unit_type in (("build", None),):
        values = mapping.get(type_name, ())
        if not isinstance(values, Sequence) or isinstance(values, (str, bytes)):
            continue
        for ordinal, item in enumerate(values):
            if not isinstance(item, Sequence) or len(item) < 2:
                continue
            unit = _unit_type(item[0]); xy = _xy(item[1])
            if unit in (0, 1, 2) and xy is not None:
                stationary.append(StationaryOp("build", absolute(xy), unit))
    for name, kind in (("upgrade", "upgrade"), ("remove", "remove")):
        values = mapping.get(name, ())
        if not isinstance(values, Sequence) or isinstance(values, (str, bytes)):
            continue
        for ordinal, item in enumerate(values):
            xy = _xy(item)
            if xy is not None:
                stationary.append(StationaryOp(kind, absolute(xy)))
    return FullAction(tuple(stationary), tuple(mobile), version=action_version)


def joint_actions_from_replay_frame(
    action_frame: Mapping[str, Any],
    *,
    deploy_frame: Mapping[str, Any] | None = None,
    include_metadata: bool = False,
) -> tuple[FullAction, FullAction] | tuple[FullAction, FullAction, ReplayJointMetadata]:
    """Recover both complete absolute deploys from replay action-frame-0.

    Replays expose builds/upgrades/mobiles as ``events.spawn`` records.  RM
    slots expose marks but retain older marks too, so an optional deploy frame
    lets us subtract those earlier public marks.  The helper is purposely a
    conversion boundary: it does not put either output action inside state.

    Set ``include_metadata`` only for replay parity.  The returned
    :class:`ReplayJointMetadata` carries server-assigned spawn ids separately
    from the player actions; pass it explicitly to ``resolve_replay_joint``.
    """
    stationary: dict[int, list[StationaryOp]] = {1: [], 2: []}
    mobile: dict[int, list[MobileDeploy]] = {1: [], 2: []}
    stationary_uids: dict[int, list[int | None]] = {1: [], 2: []}
    mobile_uids: dict[int, list[int | None]] = {1: [], 2: []}
    spawned_stationary_cells: dict[int, set[tuple[int, int]]] = {1: set(), 2: set()}
    explicit_removal_cells: dict[int, set[tuple[int, int]]] = {1: set(), 2: set()}
    events = _mapping(action_frame.get("events"))
    spawns = events.get("spawn", ())
    if isinstance(spawns, Sequence) and not isinstance(spawns, (str, bytes)):
        for global_order, event in enumerate(spawns):
            if not isinstance(event, Sequence) or isinstance(event, (str, bytes)) or len(event) < 4:
                continue
            xy, unit_type, player = _xy(event[0]), _integer(event[1], -1), _integer(event[3], 0)
            uid = _optional_engine_uid(event[2]) if len(event) > 2 else None
            if xy is None or player not in (1, 2) or unit_type not in range(8):
                continue
            if unit_type in (0, 1, 2):
                stationary[player].append(StationaryOp("build", xy, unit_type, order=len(stationary[player])))
                stationary_uids[player].append(uid)
                spawned_stationary_cells[player].add(xy)
            elif unit_type == 7:
                stationary[player].append(StationaryOp("upgrade", xy, order=len(stationary[player])))
                stationary_uids[player].append(uid)
                spawned_stationary_cells[player].add(xy)
            elif unit_type == 6:
                # The action-frame event stream represents a removal command
                # as pseudo-unit type 6 (RM).  Unlike the persistent RM slot,
                # this has exact command order, including build+remove on one
                # tile in the same deploy.  Its listed uid identifies the
                # victim, not a newly spawned engine object.
                stationary[player].append(StationaryOp("remove", xy, order=len(stationary[player])))
                stationary_uids[player].append(None)
                explicit_removal_cells[player].add(xy)
            elif unit_type in (3, 4, 5):
                mobile[player].append(MobileDeploy(unit_type, xy, 1, order=len(mobile[player])))
                mobile_uids[player].append(uid)

    def marker_cells(frame: Mapping[str, Any] | None, player: int) -> set[tuple[int, int]]:
        if not isinstance(frame, Mapping):
            return set()
        groups = frame.get(f"p{player}Units", ())
        if not isinstance(groups, Sequence) or isinstance(groups, (str, bytes)) or len(groups) <= 6:
            return set()
        values = groups[6]
        if not isinstance(values, Sequence) or isinstance(values, (str, bytes)):
            return set()
        return {xy for item in values if (xy := _xy(item)) is not None}

    ambiguous_removal_order = False
    for player in (1, 2):
        current = marker_cells(action_frame, player)
        prior = marker_cells(deploy_frame, player)
        newly_marked = current - prior
        unresolved_removals = newly_marked - explicit_removal_cells[player]
        if unresolved_removals & spawned_stationary_cells[player]:
            # RM markers carry no operation index, unlike spawn events.  A
            # same-cell spawn/upgrade+remove frame cannot be reconstructed
            # without caller command metadata, so parity must fail closed.
            ambiguous_removal_order = True
        for xy in sorted(unresolved_removals, key=lambda cell: (cell[1], cell[0])):
            stationary[player].append(StationaryOp("remove", xy, order=len(stationary[player])))
            stationary_uids[player].append(None)
    actions = (FullAction(tuple(stationary[1]), tuple(mobile[1])),
               FullAction(tuple(stationary[2]), tuple(mobile[2])))
    if not include_metadata:
        return actions
    return (*actions, ReplayJointMetadata(
        p1_stationary_uids=tuple(stationary_uids[1]), p2_stationary_uids=tuple(stationary_uids[2]),
        p1_mobile_uids=tuple(mobile_uids[1]), p2_mobile_uids=tuple(mobile_uids[2]),
        ambiguous_removal_order=ambiguous_removal_order,
    ))
