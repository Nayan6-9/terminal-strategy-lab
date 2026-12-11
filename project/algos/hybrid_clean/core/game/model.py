"""Versioned immutable public mechanics objects.

The model intentionally contains only information available before a
simultaneous deploy.  In particular, ``PublicState`` has no current-turn
mobile list and no pending action field.  Current actions only meet inside
``step_joint`` after both players have committed.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any, Iterable, Iterator, Mapping, Optional, Sequence

from .constants import MOBILE_TYPES, STRUCTURE_TYPES, other_player


PUBLIC_STATE_VERSION = 1
ACTION_VERSION = 1
TRANSITION_VERSION = 1
FEATURE_STATE_VERSION = 1


def _finite_float(value: Any, field_name: str) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{field_name} must be a finite number") from exc
    if not math.isfinite(result):
        raise ValueError(f"{field_name} must be finite")
    # JSON distinguishes -0.0 enough to perturb content hashes even though it
    # has no game meaning.  Normalise it at every public boundary.
    return 0.0 if result == 0.0 else result


def _integral_int(value: Any, field_name: str) -> int:
    """Coerce one exact integral value without Python's lossy ``int`` truncation.

    The public model is a serialization boundary, so ``int(1.9)`` and
    ``int(True)`` are both surprising and must not become valid commands or
    coordinates.  Integral numeric values (including ``1.0``) remain
    accepted for compatibility with decoded replay data.
    """
    if isinstance(value, bool):
        raise ValueError(f"{field_name} must be an integer, not a boolean")
    try:
        result = int(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{field_name} must be an integer") from exc
    # Strings are an established boundary convenience: ``int`` already
    # rejects non-integral spellings such as ``\"1.5\"``.  For actual numeric
    # values, require equality to prevent truncating fractional Decimal,
    # Fraction, float, or third-party scalar values.
    if not isinstance(value, str):
        try:
            exact = value == result
            if not exact:
                raise ValueError(f"{field_name} must be an integer")
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError(f"{field_name} must be an integer") from exc
    return result


def _positive_int(value: Any, field_name: str, *, minimum: int = 0) -> int:
    result = _integral_int(value, field_name)
    if result < minimum:
        raise ValueError(f"{field_name} must be >= {minimum}")
    return result


def _xy(value: Any, field_name: str) -> tuple[int, int]:
    """Validate and normalize one two-dimensional integral coordinate."""
    if isinstance(value, (str, bytes, bytearray)):
        raise ValueError(f"{field_name} must contain two integers")
    try:
        coordinates = tuple(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} must contain two integers") from exc
    if len(coordinates) != 2:
        raise ValueError(f"{field_name} must contain exactly two integers")
    return (
        _integral_int(coordinates[0], f"{field_name}[0]"),
        _integral_int(coordinates[1], f"{field_name}[1]"),
    )


def _version(value: Any, field_name: str) -> int:
    """Accept only the current public wire version.

    Versions are schema contracts, not minimum supported revisions.  Treating
    a newer object as if it were v1 would silently discard semantics.
    """
    result = _positive_int(value, field_name, minimum=1)
    if result != 1:
        raise ValueError(f"unsupported {field_name}: expected version 1, got {result}")
    return result


def _map_key(value: Any) -> str:
    """Canonicalize the scalar mapping keys historically accepted at this boundary."""
    if isinstance(value, str):
        return str(value)
    if value is None or isinstance(value, bool):
        return str(value)
    if isinstance(value, int):
        return str(int(value))
    if isinstance(value, float):
        return str(_finite_float(value, "mapping key"))
    raise ValueError("mapping keys must be canonical scalar values")


def _freeze_entries(entries: Iterable[Any]) -> tuple[tuple[str, Any], ...]:
    """Deep-freeze ``FrozenMap`` entries and make their string keys unambiguous."""
    try:
        raw_entries = tuple(entries)
    except TypeError as exc:
        raise ValueError("FrozenMap entries must be key/value pairs") from exc
    frozen: list[tuple[str, Any]] = []
    keys: set[str] = set()
    for index, entry in enumerate(raw_entries):
        if isinstance(entry, (str, bytes, bytearray)):
            raise ValueError(f"FrozenMap entry {index} must be a key/value pair")
        try:
            pair = tuple(entry)
        except TypeError as exc:
            raise ValueError(f"FrozenMap entry {index} must be a key/value pair") from exc
        if len(pair) != 2:
            raise ValueError(f"FrozenMap entry {index} must be a key/value pair")
        key = _map_key(pair[0])
        if key in keys:
            raise ValueError(f"mapping keys collide after stringification: {key!r}")
        keys.add(key)
        frozen.append((key, freeze_value(pair[1])))
    return tuple(sorted(frozen, key=lambda item: item[0]))


@dataclass(frozen=True, slots=True)
class FrozenMap(Mapping[str, Any]):
    """Hashable immutable mapping used inside public frozen value trees."""

    entries: tuple[tuple[str, Any], ...]

    def __post_init__(self) -> None:
        # Direct ``FrozenMap`` construction is public too; do not permit a
        # mutable list/dict to bypass ``freeze_value`` through this constructor.
        object.__setattr__(self, "entries", _freeze_entries(self.entries))

    def __iter__(self) -> Iterator[str]:
        return (key for key, _value in self.entries)

    def __len__(self) -> int:
        return len(self.entries)

    def __getitem__(self, key: str) -> Any:
        for candidate, value in self.entries:
            if candidate == key:
                return value
        raise KeyError(key)


def freeze_value(value: Any) -> Any:
    """Turn JSON-like data into an immutable, deterministic value tree."""
    if isinstance(value, FrozenMap):
        return value
    if isinstance(value, Mapping):
        return FrozenMap(value.items())
    if isinstance(value, (tuple, list)):
        return tuple(freeze_value(item) for item in value)
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, str):
        return str(value)
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        return _finite_float(value, "history value")
    raise ValueError(f"history value has unsupported noncanonical type {type(value).__name__}")


def thaw_value(value: Any) -> Any:
    """Return a JSON-ready copy of :func:`freeze_value` output."""
    if isinstance(value, FrozenMap):
        return {key: thaw_value(item) for key, item in value.entries}
    if isinstance(value, tuple):
        return [thaw_value(item) for item in value]
    return value


@dataclass(frozen=True, slots=True)
class PlayerState:
    """Public resources for one absolute player."""

    hp: float
    sp: float
    mp: float
    version: int = PUBLIC_STATE_VERSION

    def __post_init__(self) -> None:
        object.__setattr__(self, "hp", _finite_float(self.hp, "hp"))
        object.__setattr__(self, "sp", _finite_float(self.sp, "sp"))
        object.__setattr__(self, "mp", _finite_float(self.mp, "mp"))
        object.__setattr__(self, "version", _version(self.version, "player version"))


@dataclass(frozen=True, slots=True)
class StructureState:
    """A persistent stationary unit with a stable creation identity.

    ``creation_id`` never changes across an upgrade.  ``engine_uid`` is the
    numeric identity handed to the action-phase core, where it affects target
    and insertion tie-breaks.  They are separate so replay/live adapters can
    retain their engine id while mechanics retains a stable logical id.
    """

    creation_id: str
    player: int
    unit_type: int
    xy: tuple[int, int]
    hp: float
    upgraded: bool = False
    age: int = 0
    removal_turn: Optional[int] = None
    paid_sp: float = 0.0
    engine_uid: Optional[int] = None
    version: int = PUBLIC_STATE_VERSION

    def __post_init__(self) -> None:
        player = _positive_int(self.player, "structure player", minimum=1)
        if player not in (1, 2):
            raise ValueError("structure player must be 1 or 2")
        unit_type = _positive_int(self.unit_type, "structure unit_type", minimum=0)
        if unit_type not in STRUCTURE_TYPES:
            raise ValueError(f"structure unit_type must be one of {STRUCTURE_TYPES}, got {unit_type}")
        xy = _xy(self.xy, "structure xy")
        removal_turn = self.removal_turn
        if removal_turn is not None:
            removal_turn = _positive_int(removal_turn, "removal_turn", minimum=0)
        uid = self.engine_uid
        if uid is not None:
            uid = _positive_int(uid, "engine_uid", minimum=0)
        object.__setattr__(self, "creation_id", str(self.creation_id))
        object.__setattr__(self, "player", player)
        object.__setattr__(self, "unit_type", unit_type)
        object.__setattr__(self, "xy", xy)
        object.__setattr__(self, "hp", _finite_float(self.hp, "structure hp"))
        object.__setattr__(self, "upgraded", bool(self.upgraded))
        object.__setattr__(self, "age", _positive_int(self.age, "age", minimum=0))
        object.__setattr__(self, "removal_turn", removal_turn)
        object.__setattr__(self, "paid_sp", _finite_float(self.paid_sp, "paid_sp"))
        object.__setattr__(self, "engine_uid", uid)
        object.__setattr__(self, "version", _version(self.version, "structure version"))

    @property
    def uid(self) -> str:
        """Compatibility alias for replay/sim callers."""
        return self.creation_id

    @property
    def id(self) -> str:
        return self.creation_id

    @property
    def type_idx(self) -> int:
        return self.unit_type

    @property
    def pending_removal(self) -> bool:
        return self.removal_turn is not None


@dataclass(frozen=True, slots=True)
class HistoryEvent:
    """Bounded public information from a completed earlier turn."""

    turn: int
    kind: str
    player: Optional[int] = None
    payload: Any = field(default_factory=tuple)
    version: int = PUBLIC_STATE_VERSION

    def __post_init__(self) -> None:
        player = self.player
        if player is not None:
            player = _positive_int(player, "history player", minimum=1)
            if player not in (1, 2):
                raise ValueError("history player must be 1, 2, or None")
        object.__setattr__(self, "turn", _positive_int(self.turn, "history turn", minimum=0))
        object.__setattr__(self, "kind", str(self.kind))
        object.__setattr__(self, "player", player)
        object.__setattr__(self, "payload", freeze_value(self.payload))
        object.__setattr__(self, "version", _version(self.version, "history version"))

    def payload_dict(self) -> Any:
        return thaw_value(self.payload)


def _structure_order_key(structure: StructureState) -> tuple[int, int, str, int, int]:
    # Engine IDs are the meaningful tie-break when present.  The remaining
    # fields make imported nonnumeric/live records stable without affecting a
    # normal replay or sim state.
    uid = structure.engine_uid
    return (0 if uid is not None else 1, uid if uid is not None else 0,
            structure.creation_id, structure.xy[1], structure.xy[0])


@dataclass(frozen=True, slots=True)
class PublicState:
    """A neutral absolute pre-deploy state, deliberately free of hidden actions."""

    turn: int
    p1: PlayerState
    p2: PlayerState
    structures: tuple[StructureState, ...] = ()
    history: tuple[HistoryEvent, ...] = ()
    history_limit: int = 4
    next_uid: int = 1
    identity_complete: bool = True
    version: int = PUBLIC_STATE_VERSION

    def __post_init__(self) -> None:
        structures = tuple(self.structures)
        if not all(isinstance(item, StructureState) for item in structures):
            raise TypeError("structures must contain StructureState values")
        structures = tuple(sorted(structures, key=_structure_order_key))
        ids = [item.creation_id for item in structures]
        if len(ids) != len(set(ids)):
            raise ValueError("structure creation_id values must be unique")
        engine_uids = [item.engine_uid for item in structures if item.engine_uid is not None]
        if len(engine_uids) != len(set(engine_uids)):
            raise ValueError("non-null structure engine_uid values must be unique")
        cells = [item.xy for item in structures]
        if len(cells) != len(set(cells)):
            raise ValueError("only one stationary structure may occupy each cell")
        history = tuple(self.history)
        if not all(isinstance(item, HistoryEvent) for item in history):
            raise TypeError("history must contain HistoryEvent values")
        limit = _positive_int(self.history_limit, "history_limit", minimum=0)
        if limit:
            history = history[-limit:]
        else:
            history = ()
        object.__setattr__(self, "turn", _positive_int(self.turn, "turn", minimum=0))
        if not isinstance(self.p1, PlayerState) or not isinstance(self.p2, PlayerState):
            raise TypeError("p1 and p2 must be PlayerState values")
        object.__setattr__(self, "structures", structures)
        object.__setattr__(self, "history", history)
        object.__setattr__(self, "history_limit", limit)
        supplied_next_uid = _positive_int(self.next_uid, "next_uid", minimum=1)
        object.__setattr__(self, "next_uid", max(supplied_next_uid, max(engine_uids, default=0) + 1))
        # Exact action-phase target ties require the engine's global ids.  Do
        # not let a live-shaped adapter's synthetic id accidentally masquerade
        # as replay-faithful provenance.
        object.__setattr__(self, "identity_complete", bool(self.identity_complete) and len(engine_uids) == len(structures))
        object.__setattr__(self, "version", _version(self.version, "state version"))

    def player(self, player: int) -> PlayerState:
        if player == 1:
            return self.p1
        if player == 2:
            return self.p2
        raise ValueError("player must be 1 or 2")

    def enemy(self, player: int) -> PlayerState:
        return self.player(other_player(player))

    @property
    def players(self) -> Mapping[int, PlayerState]:
        # Fresh mapping prevents callers from mutating state internals.
        return {1: self.p1, 2: self.p2}

    def canonical_bytes(self) -> bytes:
        from .canonical import canonical_public_state
        return canonical_public_state(self)

    def stable_hash(self) -> str:
        from .canonical import state_hash
        return state_hash(self)


@dataclass(frozen=True, slots=True)
class StationaryOp:
    """One ordered build, upgrade, or removal command in a player's action."""

    kind: str
    xy: tuple[int, int]
    unit_type: Optional[int] = None
    order: Optional[int] = None
    version: int = ACTION_VERSION

    def __post_init__(self) -> None:
        kind = str(self.kind).lower()
        aliases = {"upg": "upgrade", "rm": "remove"}
        kind = aliases.get(kind, kind)
        if kind not in {"build", "upgrade", "remove"}:
            raise ValueError(f"unknown stationary action kind {self.kind!r}")
        xy = _xy(self.xy, "stationary xy")
        unit_type = self.unit_type
        if kind == "build":
            if unit_type is None:
                raise ValueError("build requires a unit_type")
            unit_type = _positive_int(unit_type, "build unit_type", minimum=0)
            if unit_type not in STRUCTURE_TYPES:
                raise ValueError("build unit_type must be a stationary type")
        elif unit_type is not None:
            raise ValueError(f"{kind} must not specify a unit_type")
        order = self.order
        if order is not None:
            order = _positive_int(order, "stationary order", minimum=0)
        object.__setattr__(self, "kind", kind)
        object.__setattr__(self, "xy", xy)
        object.__setattr__(self, "unit_type", unit_type)
        object.__setattr__(self, "order", order)
        object.__setattr__(self, "version", _version(self.version, "stationary version"))


@dataclass(frozen=True, slots=True)
class MobileDeploy:
    """One ordered packet of identical mobile deployments at one edge tile."""

    unit_type: int
    xy: tuple[int, int]
    count: int
    order: Optional[int] = None
    version: int = ACTION_VERSION

    def __post_init__(self) -> None:
        unit_type = _positive_int(self.unit_type, "mobile unit_type", minimum=0)
        if unit_type not in MOBILE_TYPES:
            raise ValueError("mobile unit_type must be a mobile type")
        xy = _xy(self.xy, "mobile xy")
        order = self.order
        if order is not None:
            order = _positive_int(order, "mobile order", minimum=0)
        object.__setattr__(self, "unit_type", unit_type)
        object.__setattr__(self, "xy", xy)
        object.__setattr__(self, "count", _positive_int(self.count, "mobile count", minimum=0))
        object.__setattr__(self, "order", order)
        object.__setattr__(self, "version", _version(self.version, "mobile version"))


@dataclass(frozen=True, slots=True, init=False)
class FullAction:
    """A complete player's hidden deploy, with separate engine-ordered streams.

    Engine/replay order is stationary P1, stationary P2, mobile P1, mobile P2.
    Within each stream these tuples retain caller order (or explicit ``order``
    values).  This is intentionally not a set: changing order changes creation
    ids and can change combat target ties.
    """

    stationary: tuple[StationaryOp, ...] = ()
    mobile: tuple[MobileDeploy, ...] = ()
    version: int = ACTION_VERSION

    def __init__(
        self,
        stationary: Iterable[StationaryOp] = (),
        mobile: Iterable[MobileDeploy] = (),
        version: int = ACTION_VERSION,
        *,
        stationary_ops: Iterable[StationaryOp] | None = None,
        mobile_packets: Iterable[MobileDeploy] | None = None,
    ) -> None:
        """Accept both concise and replay-schema field names.

        The aliases make the immutable core convenient at the boundary with
        extractor records without storing duplicate streams internally.
        """
        if stationary_ops is not None:
            if tuple(stationary):
                raise TypeError("pass stationary or stationary_ops, not both")
            stationary = stationary_ops
        if mobile_packets is not None:
            if tuple(mobile):
                raise TypeError("pass mobile or mobile_packets, not both")
            mobile = mobile_packets
        object.__setattr__(self, "stationary", tuple(stationary))
        object.__setattr__(self, "mobile", tuple(mobile))
        object.__setattr__(self, "version", version)
        self.__post_init__()

    def __post_init__(self) -> None:
        stationary = tuple(self.stationary)
        mobile = tuple(self.mobile)
        if not all(isinstance(item, StationaryOp) for item in stationary):
            raise TypeError("stationary must contain StationaryOp values")
        if not all(isinstance(item, MobileDeploy) for item in mobile):
            raise TypeError("mobile must contain MobileDeploy values")
        object.__setattr__(self, "stationary", stationary)
        object.__setattr__(self, "mobile", mobile)
        object.__setattr__(self, "version", _version(self.version, "action version"))

    @classmethod
    def hold(cls) -> "FullAction":
        return cls()

    @property
    def stationary_ops(self) -> tuple[StationaryOp, ...]:
        return self.stationary

    @property
    def mobile_packets(self) -> tuple[MobileDeploy, ...]:
        return self.mobile

    def ordered_stationary(self) -> tuple[StationaryOp, ...]:
        return tuple(item for _index, item in sorted(enumerate(self.stationary), key=lambda pair: (
            pair[1].order if pair[1].order is not None else pair[0], pair[0]
        )))

    def ordered_mobile(self) -> tuple[MobileDeploy, ...]:
        return tuple(item for _index, item in sorted(enumerate(self.mobile), key=lambda pair: (
            pair[1].order if pair[1].order is not None else pair[0], pair[0]
        )))

    def canonical_bytes(self, player: int = 1) -> bytes:
        from .canonical import canonical_action
        return canonical_action(self, player)

    def stable_hash(self, player: int = 1) -> str:
        from .canonical import action_hash
        return action_hash(self, player)


@dataclass(frozen=True, slots=True)
class ActionPhaseSummary:
    """Versioned, immutable subset of the compiled-core action summary."""

    frames: int
    p1_hp_delta: float
    p2_hp_delta: float
    p1_breaches: int
    p2_breaches: int
    p1_sp_gained: float
    p2_sp_gained: float
    p1_survivors: tuple[str, ...] = ()
    p2_survivors: tuple[str, ...] = ()
    p1_hp_end: float = 0.0
    p2_hp_end: float = 0.0
    p1_sp_end: float = 0.0
    p2_sp_end: float = 0.0
    p1_mp_end: float = 0.0
    p2_mp_end: float = 0.0
    version: int = TRANSITION_VERSION

    def __post_init__(self) -> None:
        object.__setattr__(self, "frames", _positive_int(self.frames, "frames", minimum=0))
        for name in (
            "p1_hp_delta", "p2_hp_delta", "p1_sp_gained", "p2_sp_gained",
            "p1_hp_end", "p2_hp_end", "p1_sp_end", "p2_sp_end", "p1_mp_end", "p2_mp_end",
        ):
            object.__setattr__(self, name, _finite_float(getattr(self, name), name))
        object.__setattr__(self, "p1_breaches", _positive_int(self.p1_breaches, "p1_breaches", minimum=0))
        object.__setattr__(self, "p2_breaches", _positive_int(self.p2_breaches, "p2_breaches", minimum=0))
        object.__setattr__(self, "p1_survivors", tuple(str(item) for item in self.p1_survivors))
        object.__setattr__(self, "p2_survivors", tuple(str(item) for item in self.p2_survivors))
        object.__setattr__(self, "version", _version(self.version, "summary version"))

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "ActionPhaseSummary":
        return cls(
            frames=value.get("frames", 0),
            p1_hp_delta=value.get("p1_hp_delta", 0.0), p2_hp_delta=value.get("p2_hp_delta", 0.0),
            p1_breaches=value.get("p1_breaches", 0), p2_breaches=value.get("p2_breaches", 0),
            p1_sp_gained=value.get("p1_sp_gained", 0.0), p2_sp_gained=value.get("p2_sp_gained", 0.0),
            p1_survivors=tuple(value.get("p1_survivors", ()) or ()),
            p2_survivors=tuple(value.get("p2_survivors", ()) or ()),
            p1_hp_end=value.get("p1_hp_end", 0.0), p2_hp_end=value.get("p2_hp_end", 0.0),
            p1_sp_end=value.get("p1_sp_end", 0.0), p2_sp_end=value.get("p2_sp_end", 0.0),
            p1_mp_end=value.get("p1_mp_end", 0.0), p2_mp_end=value.get("p2_mp_end", 0.0),
            version=value.get("v", value.get("version", TRANSITION_VERSION)),
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "frames": self.frames,
            "p1_hp_delta": self.p1_hp_delta, "p2_hp_delta": self.p2_hp_delta,
            "p1_breaches": self.p1_breaches, "p2_breaches": self.p2_breaches,
            "p1_sp_gained": self.p1_sp_gained, "p2_sp_gained": self.p2_sp_gained,
            "p1_survivors": list(self.p1_survivors), "p2_survivors": list(self.p2_survivors),
            "p1_hp_end": self.p1_hp_end, "p2_hp_end": self.p2_hp_end,
            "p1_sp_end": self.p1_sp_end, "p2_sp_end": self.p2_sp_end,
            "p1_mp_end": self.p1_mp_end, "p2_mp_end": self.p2_mp_end,
        }


@dataclass(frozen=True, slots=True)
class Transition:
    """Result of a committed joint action.

    ``next_state`` exists only when the action phase completed and the game did
    not resolve terminally.  ``terminal_utility_p1`` is exact only when a
    terminal policy says so; an unverified equal-HP cap tie remains explicitly
    unresolved rather than being silently converted to a draw.
    """

    next_state: Optional[PublicState]
    summary: Optional[ActionPhaseSummary]
    terminal_utility_p1: Optional[float]
    terminal_reason: Optional[str]
    complete: bool
    action_phase_complete: bool
    backend: str
    p1_action_hash: str
    p2_action_hash: str
    diagnostics: Any = field(default_factory=tuple)
    node_id: Optional[str] = None
    version: int = TRANSITION_VERSION

    def __post_init__(self) -> None:
        if self.next_state is not None and not isinstance(self.next_state, PublicState):
            raise TypeError("next_state must be a PublicState or None")
        if self.summary is not None and not isinstance(self.summary, ActionPhaseSummary):
            raise TypeError("summary must be an ActionPhaseSummary or None")
        utility = self.terminal_utility_p1
        if utility is not None:
            utility = _finite_float(utility, "terminal_utility_p1")
        object.__setattr__(self, "terminal_utility_p1", utility)
        object.__setattr__(self, "terminal_reason", None if self.terminal_reason is None else str(self.terminal_reason))
        object.__setattr__(self, "complete", bool(self.complete))
        object.__setattr__(self, "action_phase_complete", bool(self.action_phase_complete))
        object.__setattr__(self, "backend", str(self.backend))
        object.__setattr__(self, "p1_action_hash", str(self.p1_action_hash))
        object.__setattr__(self, "p2_action_hash", str(self.p2_action_hash))
        object.__setattr__(self, "diagnostics", freeze_value(self.diagnostics))
        object.__setattr__(self, "node_id", None if self.node_id is None else str(self.node_id))
        object.__setattr__(self, "version", _version(self.version, "transition version"))

    @property
    def state(self) -> Optional[PublicState]:
        return self.next_state

    @property
    def terminal_utility(self) -> Optional[float]:
        return self.terminal_utility_p1

    def utility_for(self, player: int) -> Optional[float]:
        if self.terminal_utility_p1 is None:
            return None
        return self.terminal_utility_p1 if player == 1 else -self.terminal_utility_p1

    def diagnostics_dict(self) -> Any:
        return thaw_value(self.diagnostics)
