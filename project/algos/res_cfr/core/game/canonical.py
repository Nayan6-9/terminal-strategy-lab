"""Pure canonical wire formats and actor-relative feature projection."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from .constants import mirror_xy, other_player, rotate_xy
from .model import (
    ACTION_VERSION,
    FEATURE_STATE_VERSION,
    PUBLIC_STATE_VERSION,
    FullAction,
    HistoryEvent,
    PlayerState,
    PublicState,
    StructureState,
    freeze_value,
    thaw_value,
)


def canonical_json_bytes(value: Any) -> bytes:
    """Encode a JSON-compatible value deterministically and reject NaN/Infinity."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False).encode("utf-8")


def _player_wire(player: PlayerState) -> dict[str, Any]:
    return {"v": player.version, "hp": player.hp, "sp": player.sp, "mp": player.mp}


def _structure_wire(structure: StructureState) -> dict[str, Any]:
    return {
        "v": structure.version,
        "creation_id": structure.creation_id,
        "engine_uid": structure.engine_uid,
        "player": structure.player,
        "type": structure.unit_type,
        "xy": [structure.xy[0], structure.xy[1]],
        "hp": structure.hp,
        "upgraded": structure.upgraded,
        "age": structure.age,
        "removal_turn": structure.removal_turn,
        "paid_sp": structure.paid_sp,
    }


def _history_wire(event: HistoryEvent) -> dict[str, Any]:
    return {
        "v": event.version,
        "turn": event.turn,
        "kind": event.kind,
        "player": event.player,
        "payload": thaw_value(event.payload),
    }


def public_state_wire(state: PublicState) -> dict[str, Any]:
    """Neutral absolute wire representation used for node/state hashing."""
    return {
        "schema": "hybrid_clean.public_state",
        "v": state.version,
        "turn": state.turn,
        "players": {"1": _player_wire(state.p1), "2": _player_wire(state.p2)},
        "structures": [_structure_wire(item) for item in state.structures],
        "history_limit": state.history_limit,
        "history": [_history_wire(item) for item in state.history],
        "next_uid": state.next_uid,
        "identity_complete": state.identity_complete,
    }


def canonical_public_state(state: PublicState) -> bytes:
    return canonical_json_bytes(public_state_wire(state))


def state_hash(state: PublicState) -> str:
    return hashlib.sha256(canonical_public_state(state)).hexdigest()


def _local_xy(xy: tuple[int, int], actor: int, mirror: bool) -> tuple[int, int]:
    value = xy if actor == 1 else rotate_xy(xy)
    return mirror_xy(value) if mirror else value


def _canonical_history(event: HistoryEvent, actor: int, mirror: bool) -> dict[str, Any]:
    """Rotate the structured history shapes emitted by this package.

    Unknown payload fields are left as public scalar data.  This avoids making
    a guessed interpretation of opaque history while correctly transforming
    the coordinate/player fields we write ourselves.
    """
    def visit(value: Any, key: str | None = None) -> Any:
        if isinstance(value, dict):
            out: dict[str, Any] = {}
            for child_key, child in value.items():
                out[str(child_key)] = visit(child, str(child_key))
            return out
        if isinstance(value, list):
            if key in {"xy", "spawn", "location", "from", "to"} and len(value) == 2:
                try:
                    xy = _local_xy((int(value[0]), int(value[1])), actor, mirror)
                    return [xy[0], xy[1]]
                except (TypeError, ValueError):
                    pass
            return [visit(item) for item in value]
        if key == "player":
            try:
                player = int(value)
                return 1 if player == actor else 2 if player == other_player(actor) else value
            except (TypeError, ValueError):
                return value
        return value

    raw_payload = thaw_value(event.payload)
    payload = visit(raw_payload)
    if event.kind == "joint_action_resolved" and isinstance(raw_payload, dict):
        # The public post-reveal record is written in absolute P1/P2 order;
        # actor features must not inherit that arbitrary engine stream order.
        source_self = "p1" if actor == 1 else "p2"
        source_enemy = "p2" if actor == 1 else "p1"
        action_payload: dict[str, Any] = {}
        if f"{source_self}_action_hash" in raw_payload:
            action_payload["self_action_hash"] = raw_payload[f"{source_self}_action_hash"]
        if f"{source_enemy}_action_hash" in raw_payload:
            action_payload["enemy_action_hash"] = raw_payload[f"{source_enemy}_action_hash"]
        raw_summary = raw_payload.get("summary", {})
        if isinstance(raw_summary, dict):
            summary: dict[str, Any] = {}
            for raw_key, raw_value in raw_summary.items():
                if raw_key.startswith("p1_"):
                    local_key = ("self_" if actor == 1 else "enemy_") + raw_key[3:]
                elif raw_key.startswith("p2_"):
                    local_key = ("self_" if actor == 2 else "enemy_") + raw_key[3:]
                else:
                    local_key = str(raw_key)
                # UID lists have global engine identities.  Public feature
                # history needs their visible cardinality, not P1-first ids.
                if local_key.endswith("survivors") and isinstance(raw_value, list):
                    summary[local_key] = len(raw_value)
                else:
                    summary[local_key] = visit(raw_value, str(raw_key))
            action_payload["summary"] = summary
        accepted = raw_payload.get("accepted", [])
        if isinstance(accepted, list):
            normalized = []
            for raw_op in accepted:
                if not isinstance(raw_op, dict):
                    continue
                # Raw UIDs encode global P1-before-P2 allocation and are not
                # valid actor features.  The action content/order remains.
                stripped = {key: value for key, value in raw_op.items() if key not in {"uid", "replaces_uid"}}
                normalized.append(visit(stripped))
            normalized.sort(key=lambda item: (
                item.get("player", 0) if isinstance(item, dict) else 0,
                item.get("stream", "") if isinstance(item, dict) else "",
                item.get("order", 0) if isinstance(item, dict) else 0,
            ))
            action_payload["accepted"] = normalized
        payload = action_payload
    return {
        "v": event.version,
        "turn": event.turn,
        "kind": event.kind,
        "player": None if event.player is None else (1 if event.player == actor else 2),
        "payload": payload,
    }


@dataclass(frozen=True, slots=True)
class FeatureStructureState:
    """Actor-relative immutable stationary unit for a canonical feature state."""

    creation_id: str
    engine_uid: int | None
    owner: int  # 1=self, 2=enemy
    unit_type: int
    xy: tuple[int, int]
    hp: float
    upgraded: bool
    age: int
    removal_turn: int | None
    paid_sp: float
    creation_rank: int = 0

    def wire(self) -> dict[str, Any]:
        return {
            # Raw global engine ids are intentionally not actor features: the
            # engine assigns P1's stream before P2's, while target behaviour
            # only needs ordering within a target owner.  A per-owner rank is
            # rotation-invariant and retains that meaningful ordering.
            "creation_rank": self.creation_rank,
            "owner": self.owner, "type": self.unit_type,
            "xy": [self.xy[0], self.xy[1]], "hp": self.hp,
            "upgraded": self.upgraded, "age": self.age,
            "removal_turn": self.removal_turn, "paid_sp": self.paid_sp,
        }


@dataclass(frozen=True, slots=True)
class FeatureState:
    """Actor-canonical view of public state used at feature/information boundaries."""

    turn: int
    self_player: PlayerState
    enemy_player: PlayerState
    structures: tuple[FeatureStructureState, ...]
    history: tuple[Any, ...]
    mirrored: bool = False
    identity_complete: bool = True
    version: int = FEATURE_STATE_VERSION

    def __post_init__(self) -> None:
        object.__setattr__(self, "structures", tuple(self.structures))
        object.__setattr__(self, "history", tuple(freeze_value(item) for item in self.history))

    def wire(self) -> dict[str, Any]:
        return {
            "schema": "hybrid_clean.feature_state",
            "v": self.version,
            "turn": self.turn,
            "self": _player_wire(self.self_player),
            "enemy": _player_wire(self.enemy_player),
            "structures": [item.wire() for item in self.structures],
            "history": [thaw_value(item) for item in self.history],
            "mirrored": self.mirrored,
            "identity_complete": self.identity_complete,
        }

    def canonical_bytes(self) -> bytes:
        return canonical_json_bytes(self.wire())

    def stable_hash(self) -> str:
        return hashlib.sha256(self.canonical_bytes()).hexdigest()


def canonical_state(state: PublicState, player: int, *, mirror: bool = False) -> FeatureState:
    """Project neutral absolute state into a player-relative, rotation-safe view."""
    if player not in (1, 2):
        raise ValueError("player must be 1 or 2")
    ranks: dict[tuple[int, str], int] = {}
    for owner in (1, 2):
        owned = [item for item in state.structures if item.player == owner]
        owned.sort(key=lambda item: (item.engine_uid is None, item.engine_uid if item.engine_uid is not None else 0,
                                     item.creation_id, item.xy))
        for rank, item in enumerate(owned, 1):
            ranks[(owner, item.creation_id)] = rank
    structures = []
    for item in state.structures:
        structures.append(FeatureStructureState(
            creation_id=item.creation_id,
            engine_uid=item.engine_uid,
            owner=1 if item.player == player else 2,
            unit_type=item.unit_type,
            xy=_local_xy(item.xy, player, mirror),
            hp=item.hp,
            upgraded=item.upgraded,
            age=item.age,
            removal_turn=item.removal_turn,
            paid_sp=item.paid_sp,
            creation_rank=ranks[(item.player, item.creation_id)],
        ))
    # Feature order is actor-local.  The exact simulator still consumes the
    # raw ``PublicState`` ordering/UIDs; canonical features instead use the
    # owner-local rank above so P1-first engine allocation cannot leak in.
    structures.sort(key=lambda item: (item.owner, item.creation_rank))
    return FeatureState(
        turn=state.turn,
        self_player=state.player(player),
        enemy_player=state.enemy(player),
        structures=tuple(structures),
        history=tuple(_canonical_history(item, player, mirror) for item in state.history),
        mirrored=bool(mirror),
        identity_complete=state.identity_complete,
    )


def information_set_key(state: PublicState, player: int, *, mirror: bool = False) -> str:
    """Stable public information-set key, intentionally action-free."""
    return canonical_state(state, player, mirror=mirror).stable_hash()


def action_wire(action: FullAction, player: int) -> dict[str, Any]:
    """Pure actor-canonical representation of a complete action."""
    if player not in (1, 2):
        raise ValueError("player must be 1 or 2")

    def local(xy: tuple[int, int]) -> list[int]:
        x, y = _local_xy(xy, player, False)
        return [x, y]

    return {
        "schema": "hybrid_clean.full_action",
        "v": action.version,
        "stationary": [
            {"v": op.version, "kind": op.kind, "xy": local(op.xy),
             "type": op.unit_type}
            for op in action.ordered_stationary()
        ],
        "mobile": [
            {"v": op.version, "type": op.unit_type, "xy": local(op.xy),
             "count": op.count}
            for op in action.ordered_mobile()
        ],
    }


def canonical_action(action: FullAction, player: int) -> bytes:
    return canonical_json_bytes(action_wire(action, player))


def action_hash(action: FullAction, player: int) -> str:
    return hashlib.sha256(canonical_action(action, player)).hexdigest()


def rotate_action(action: FullAction) -> FullAction:
    """Return the same absolute action after a 180-degree player swap."""
    from .model import MobileDeploy, StationaryOp
    return FullAction(
        stationary=tuple(StationaryOp(op.kind, rotate_xy(op.xy), op.unit_type, op.order, op.version)
                         for op in action.stationary),
        mobile=tuple(MobileDeploy(op.unit_type, rotate_xy(op.xy), op.count, op.order, op.version)
                     for op in action.mobile),
        version=action.version,
    )


def rotate_public_state(state: PublicState) -> PublicState:
    """Rotate neutral state 180° and swap absolute players; useful for parity tests."""
    def rotate_payload(value: Any, key: str | None = None) -> Any:
        if isinstance(value, dict):
            return {str(child_key): rotate_payload(child, str(child_key)) for child_key, child in value.items()}
        if isinstance(value, list):
            if key in {"xy", "spawn", "location", "from", "to"} and len(value) == 2:
                try:
                    xy = rotate_xy((int(value[0]), int(value[1])))
                    return [xy[0], xy[1]]
                except (TypeError, ValueError):
                    pass
            return [rotate_payload(child) for child in value]
        if key == "player":
            try:
                player = int(value)
                return other_player(player) if player in (1, 2) else value
            except (TypeError, ValueError):
                return value
        return value

    def rotate_history_payload(event: HistoryEvent) -> Any:
        raw = thaw_value(event.payload)
        rotated = rotate_payload(raw)
        if event.kind != "joint_action_resolved" or not isinstance(raw, dict):
            return rotated
        # This package records completed actions in absolute P1/P2 names.
        # A board rotation must also swap those names, otherwise an actor's
        # self/enemy history feature changes under a symmetric rotation.
        if not isinstance(rotated, dict):
            return rotated
        for left, right in (("p1_action_hash", "p2_action_hash"),):
            if right in raw:
                rotated[left] = raw[right]
            else:
                rotated.pop(left, None)
            if left in raw:
                rotated[right] = raw[left]
            else:
                rotated.pop(right, None)
        summary = raw.get("summary")
        if isinstance(summary, dict):
            swapped: dict[str, Any] = {}
            for key, value in summary.items():
                if key.startswith("p1_"):
                    target = "p2_" + key[3:]
                elif key.startswith("p2_"):
                    target = "p1_" + key[3:]
                else:
                    target = str(key)
                swapped[target] = rotate_payload(value, str(key))
            rotated["summary"] = swapped
        return rotated

    structures = tuple(StructureState(
        creation_id=item.creation_id,
        player=other_player(item.player),
        unit_type=item.unit_type,
        xy=rotate_xy(item.xy),
        hp=item.hp,
        upgraded=item.upgraded,
        age=item.age,
        removal_turn=item.removal_turn,
        paid_sp=item.paid_sp,
        engine_uid=item.engine_uid,
        version=item.version,
    ) for item in state.structures)
    history = tuple(HistoryEvent(
        turn=item.turn, kind=item.kind,
        player=None if item.player is None else other_player(item.player),
        payload=rotate_history_payload(item), version=item.version,
    ) for item in state.history)
    return PublicState(
        turn=state.turn, p1=state.p2, p2=state.p1, structures=structures,
        history=history, history_limit=state.history_limit,
        next_uid=state.next_uid, identity_complete=state.identity_complete, version=state.version,
    )
