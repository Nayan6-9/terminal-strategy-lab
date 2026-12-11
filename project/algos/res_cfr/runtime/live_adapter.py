"""Live gamelib adapter kept separate from the pure candidate/mechanics boundary."""
from __future__ import annotations

from dataclasses import dataclass
import json
import math
from typing import Any, Iterable, Mapping

try:
    from core.candidates.mechanics import finite, unit_id
    from core.candidates.model import FullAction, UNIT_NAMES
except ImportError:
    from ..core.candidates.mechanics import finite, unit_id
    from ..core.candidates.model import FullAction, UNIT_NAMES


@dataclass(frozen=True)
class LivePlayer:
    hp: float
    sp: float
    mp: float


@dataclass(frozen=True)
class LiveStructure:
    x: int
    y: int
    unit: int
    player: int
    upgraded: bool = False
    pending_removal: bool = False
    hp: float = 0.0
    creation_id: str = ""
    age: int = 0
    engine_uid: int | None = None


@dataclass(frozen=True)
class LivePublicState:
    """Minimal public-state duck type until core.game's concrete class arrives."""

    turn: int
    p1: LivePlayer
    p2: LivePlayer
    structures: tuple[LiveStructure, ...]
    history: tuple[Any, ...] = ()
    board_size: int = 28
    identity_complete: bool = True


class ReplayRejected(RuntimeError):
    """A resolved command was not accepted exactly by the live gamelib state."""


def _require_command_acceptance(result: Any, expected: int, description: str) -> None:
    """Validate gamelib's documented count return without guessing success."""
    if isinstance(result, bool):
        accepted = int(result)
    elif isinstance(result, (int, float)) and not isinstance(result, bool):
        try:
            accepted = int(result)
        except (TypeError, ValueError, OverflowError):
            accepted = -1
        if not math.isfinite(float(result)) or float(result) != accepted:
            accepted = -1
    else:
        accepted = -1
    if accepted != int(expected):
        raise ReplayRejected(
            "%s rejected: expected %d accepted command(s), got %r"
            % (description, int(expected), result)
        )


def _read(source: Any, *names: str, default: Any = None) -> Any:
    for name in names:
        if isinstance(source, Mapping) and name in source:
            return source[name]
        try:
            return getattr(source, name)
        except (AttributeError, TypeError):
            continue
    return default


def _rethrow_terminal_interrupt(exc: BaseException) -> None:
    """Never convert the turn watchdog into an ordinary compatibility miss."""
    if getattr(exc, "_terminal_deadline", False) or isinstance(exc, (KeyboardInterrupt, SystemExit)):
        raise exc


def _resource(game_state: Any, resource_name: str, player_index: int) -> float:
    getter = _read(game_state, "get_resource", default=None)
    resource = _read(game_state, resource_name, default=None)
    if callable(getter) and resource is not None:
        try:
            return finite(getter(resource, player_index), 0.0, lower=0.0)
        except Exception as exc:
            _rethrow_terminal_interrupt(exc)
            pass
    all_resources = _read(game_state, "_player_resources", "player_resources", default=())
    try:
        row = all_resources[player_index]
        return finite(row.get(resource_name, 0.0) if isinstance(row, Mapping) else 0.0, 0.0, lower=0.0)
    except (TypeError, KeyError, IndexError):
        return 0.0


def _iter_live_units(game_state: Any) -> Iterable[Any]:
    game_map = _read(game_state, "game_map", default=None)
    if game_map is None:
        return ()
    try:
        for loc in game_map:
            try:
                for unit in game_map[loc[0], loc[1]]:
                    yield unit
            except Exception as exc:
                _rethrow_terminal_interrupt(exc)
                continue
    except TypeError:
        return ()


def _raw_stationary_ids(raw_turn_state: Any, config: Any = None) -> dict[tuple[int, int, int, int], str]:
    """Extract engine-stable stationary UIDs from the raw deploy message when present."""
    try:
        raw = json.loads(raw_turn_state) if isinstance(raw_turn_state, str) else raw_turn_state
    except Exception as exc:
        _rethrow_terminal_interrupt(exc)
        return {}
    if not isinstance(raw, Mapping):
        return {}
    identities: dict[tuple[int, int, int, int], str] = {}
    unit_info = config.get("unitInformation", ()) if isinstance(config, Mapping) else ()
    for player, key in ((1, "p1Units"), (2, "p2Units")):
        unit_groups = raw.get(key, ())
        if not isinstance(unit_groups, (list, tuple)):
            continue
        for raw_index in range(min(3, len(unit_groups))):
            unit = raw_index
            try:
                if isinstance(unit_info, (tuple, list)) and isinstance(unit_info[raw_index], Mapping):
                    unit = unit_id(unit_info[raw_index].get("shorthand", raw_index))
            except (IndexError, TypeError):
                pass
            records = unit_groups[raw_index]
            if not isinstance(records, (list, tuple)):
                continue
            for record in records:
                try:
                    x, y, uid = int(record[0]), int(record[1]), record[3]
                except (TypeError, ValueError, IndexError):
                    continue
                if uid is not None and str(uid):
                    identities[(player, unit, x, y)] = str(uid)
    return identities


def _live_unit_id(value: Any, config: Any) -> int:
    """Map an engine positional unit index through config when one is exposed."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            index = int(value)
        except (TypeError, ValueError, OverflowError):
            index = -1
        entries = config.get("unitInformation", ()) if isinstance(config, Mapping) else ()
        if isinstance(entries, (tuple, list)) and 0 <= index < len(entries):
            entry = entries[index]
            if isinstance(entry, Mapping):
                mapped = unit_id(entry.get("shorthand", index))
                if mapped >= 0:
                    return mapped
    return unit_id(value)


def _history_records(history: Iterable[Any], turn: int) -> tuple[Any, ...]:
    """Preserve live public evidence in the core HistoryEvent wire shape.

    Current action-frame capture already emits mappings.  The coordinate-pair
    bridge keeps histories created by an older running instance from disappearing
    when ``core.game.adapters`` rejects opaque tuples.
    """
    try:
        entries = tuple(history)
    except TypeError:
        return ()
    records: list[Any] = []
    for entry in entries:
        if isinstance(entry, Mapping) or hasattr(entry, "payload_dict"):
            records.append(entry)
            continue
        try:
            if not isinstance(entry, (tuple, list)) or len(entry) != 2:
                raise TypeError
            x, y = int(entry[0]), int(entry[1])
        except (TypeError, ValueError, IndexError):
            # Unknown history is still public data, but only core-compatible
            # records can cross the exact mechanics boundary.
            continue
        records.append({
            "turn": max(0, int(turn) - 1),
            "kind": "breach",
            "player": None,
            "payload": {"xy": [x, y]},
        })
    return tuple(records)


def public_state_from_live(game_state: Any, history: Iterable[Any] = (), *, raw_turn_state: Any = None,
                           previous_ages: Mapping[str, int] | None = None) -> LivePublicState:
    """Read only publicly visible structures/resources from gamelib's actor-relative view."""
    structures = []
    config = _read(game_state, "config", default=None)
    identities = _raw_stationary_ids(raw_turn_state, config)
    previous_ages = previous_ages or {}
    for unit in _iter_live_units(game_state):
        if not bool(_read(unit, "stationary", default=False)):
            continue
        try:
            x, y = int(_read(unit, "x")), int(_read(unit, "y"))
        except (TypeError, ValueError, OverflowError):
            continue
        kind = _live_unit_id(_read(unit, "unit_type", "type_idx", "unit", default=-1), config)
        if kind not in (0, 1, 2):
            continue
        raw_index = _read(unit, "player_index", default=None)
        try:
            if raw_index is not None:
                player = int(raw_index)
                player = player + 1 if player in (0, 1) else player
            else:
                # Clean/public objects often expose absolute player=1/2 rather
                # than gamelib's zero-based player_index.
                player = int(_read(unit, "player", "owner", default=-1))
                if player == 0:
                    player = 1
        except (TypeError, ValueError, OverflowError):
            player = -1
        if player not in (1, 2):
            continue
        raw_uid = identities.get((player, kind, x, y), "")
        try:
            engine_uid = int(raw_uid) if raw_uid else None
        except (TypeError, ValueError, OverflowError):
            engine_uid = None
        structures.append(LiveStructure(
            x, y, kind, player,
            bool(_read(unit, "upgraded", "up", default=False)),
            bool(_read(unit, "pending_removal", "rm", default=False)),
            finite(_read(unit, "health", "hp", default=0.0), 0.0, lower=0.0),
            ("live:%d:%s" % (player, raw_uid)) if raw_uid else "",
            max(0, int(previous_ages.get("live:%d:%s" % (player, raw_uid), -1)) + 1) if raw_uid else 0,
            engine_uid,
        ))
    p1 = LivePlayer(
        finite(_read(game_state, "my_health", "p1_hp", default=0.0), 0.0),
        _resource(game_state, "SP", 0), _resource(game_state, "MP", 0),
    )
    p2 = LivePlayer(
        finite(_read(game_state, "enemy_health", "p2_hp", default=0.0), 0.0),
        _resource(game_state, "SP", 1), _resource(game_state, "MP", 1),
    )
    turn = int(finite(_read(game_state, "turn_number", "turn", default=0), 0.0, lower=0.0))
    return LivePublicState(
        turn,
        p1, p2,
        tuple(sorted(structures, key=lambda s: (s.player, s.y, s.x, s.unit, s.creation_id, s.upgraded))),
        # The exact simulator uses engine UID insertion/target ties.  A stable
        # text identity alone is useful for candidate history, but is not enough
        # to certify a live matrix if it cannot be replayed as that numeric tie.
        _history_records(history, turn), 28,
        all(bool(structure.creation_id) and structure.engine_uid is not None for structure in structures),
    )


def adapt_for_mechanics(public_state: LivePublicState, provider: Any) -> Any:
    """Let a later core.game module opt into its concrete PublicState without coupling now."""
    if provider is None:
        return public_state
    # ``public_state_from_live`` is commonly a *source* adapter that expects a
    # gamelib GameState, not this already-neutral LivePublicState.  Calling it
    # optimistically can erase resources/identity.  Only an explicitly named
    # public-state bridge may replace the value here; the core.game compatibility
    # conversion is performed later by _MechanicsCaller.coerce_state.
    for name in ("coerce_public_state", "adapt_public_state", "from_public_state"):
        fn = _read(provider, name, default=None)
        if callable(fn):
            try:
                return fn(public_state)
            except Exception as exc:
                _rethrow_terminal_interrupt(exc)
                # A bad optional bridge must only disable the matrix feature, not live fallback.
                return public_state
    return public_state


def _shorthand_map(config: Any) -> dict[int, str]:
    units = config.get("unitInformation", ()) if isinstance(config, Mapping) else ()
    mapping = {}
    if isinstance(units, (list, tuple)):
        for index, unit in enumerate(units):
            if isinstance(unit, Mapping):
                shorthand = unit.get("shorthand")
                if shorthand:
                    canonical = unit_id(shorthand)
                    if canonical in range(len(UNIT_NAMES)):
                        mapping[canonical] = str(shorthand)
    for index, shorthand in enumerate(UNIT_NAMES):
        mapping.setdefault(index, shorthand)
    return mapping


def replay_full_action(game_state: Any, action: FullAction, config: Any) -> None:
    """Replay a resolved stream and stop at the first rejected live command.

    Gamelib mutation is not transactional.  The caller therefore marks replay as
    started before entering here and, on ``ReplayRejected``, submits the one existing
    stream without appending a second fallback action.
    """
    shorthand = _shorthand_map(config)
    for index, operation in enumerate(action.stationary):
        description = "stationary[%d]:%s@%d,%d" % (
            index, operation.kind, operation.x, operation.y,
        )
        try:
            if operation.kind == "build":
                result = game_state.attempt_spawn(
                    shorthand[int(operation.unit)], [operation.x, operation.y],
                )
            elif operation.kind == "upgrade":
                result = game_state.attempt_upgrade([operation.x, operation.y])
            elif operation.kind == "remove":
                result = game_state.attempt_remove([operation.x, operation.y])
            else:
                raise ReplayRejected(description + " has unsupported operation kind")
            _require_command_acceptance(result, 1, description)
        except ReplayRejected:
            raise
        except Exception as exc:
            _rethrow_terminal_interrupt(exc)
            raise ReplayRejected(description + " raised " + type(exc).__name__) from exc
    for index, operation in enumerate(action.mobile):
        description = "mobile[%d]:%s@%d,%d x%d" % (
            index, operation.unit, operation.x, operation.y, operation.count,
        )
        try:
            if int(operation.count) > 0:
                expected = int(operation.count)
                result = game_state.attempt_spawn(
                    shorthand[int(operation.unit)], [operation.x, operation.y], expected,
                )
                _require_command_acceptance(result, expected, description)
            else:
                raise ReplayRejected(description + " has non-positive resolved count")
        except ReplayRejected:
            raise
        except Exception as exc:
            _rethrow_terminal_interrupt(exc)
            raise ReplayRejected(description + " raised " + type(exc).__name__) from exc
