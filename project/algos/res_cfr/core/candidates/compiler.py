"""Deterministic symmetric FullAction candidate compiler.

This is deliberately a compiler rather than a policy that mutates a board: every
template is greedily resolved against public resources, occupancy, legal territory,
and a route-preservation guard before it becomes a ``FullAction``.  The resulting
actions can therefore be replayed by both the live adapter and a mechanics worker.
"""
from __future__ import annotations

from dataclasses import dataclass
import time
from typing import Any, Iterable, Mapping

from .mechanics import (
    MOBILE_CAP,
    ConfigView,
    PublicStructure,
    actor_xy,
    count,
    enemy_turret_damage,
    has_open_route,
    local_xy,
    own_territory,
    player_resources,
    shortest_path,
    spawn_tiles,
    structures_of,
    unit_id,
)
from .model import CandidateSet, FullAction, MobileOp, StationaryOp, UNIT_IDS, as_full_action


ROOT_WIDTH = 12
EPSILON = 1.0e-9

WALL = UNIT_IDS["FF"]
SUPPORT = UNIT_IDS["EF"]
TURRET = UNIT_IDS["DF"]
SCOUT = UNIT_IDS["PI"]
DEMOLISHER = UNIT_IDS["EI"]
INTERCEPTOR = UNIT_IDS["SI"]


def _rethrow_terminal_interrupt(exc: BaseException) -> None:
    """A watchdog is not an ordinary malformed-extension condition."""
    if getattr(exc, "_terminal_deadline", False) or isinstance(exc, (KeyboardInterrupt, SystemExit)):
        raise exc


# These are geometry only. Every spend, range, damage and count is read from ConfigView.
# Exactly one packet is offered by the safe action each turn.  This keeps defense
# incremental: on the next public state the compiler advances to the next packet
# instead of spending an entire fortress before an attack can enter a width-3 support.
_INCREMENTAL_DEFENSE_PACKETS_LOCAL = (
    (("build", WALL, 3, 11), ("build", TURRET, 3, 10)),
    (("build", WALL, 24, 11), ("build", TURRET, 24, 10)),
    (("build", WALL, 0, 13), ("build", WALL, 1, 12)),
    (("build", WALL, 27, 13), ("build", WALL, 26, 12)),
)

_HARD_FORTRESS_LOCAL = (
    # Persistent symmetric wall funnel.
    ("build", WALL, 0, 13), ("build", WALL, 27, 13),
    ("build", WALL, 1, 12), ("build", WALL, 26, 12),
    ("build", WALL, 6, 11), ("build", WALL, 7, 10),
    ("build", WALL, 8, 9), ("build", WALL, 9, 8),
    ("build", WALL, 10, 7), ("build", WALL, 11, 6),
    ("build", WALL, 12, 5), ("build", WALL, 15, 5),
    ("build", WALL, 16, 6), ("build", WALL, 17, 7),
    ("build", WALL, 18, 8), ("build", WALL, 19, 9),
    ("build", WALL, 20, 10), ("build", WALL, 21, 11),
    # Both kill zones complete before one flank's extras.
    ("build", TURRET, 3, 10), ("build", TURRET, 4, 9),
    ("build", TURRET, 6, 8), ("build", TURRET, 24, 10),
    ("build", TURRET, 23, 9), ("build", TURRET, 21, 8),
    ("build", TURRET, 13, 6), ("build", TURRET, 14, 6),
    ("build", SUPPORT, 10, 5), ("build", SUPPORT, 17, 5),
    # Damage-only/range-trading upgrades remain deliberately legal candidates.
    ("upgrade", None, 3, 10), ("upgrade", None, 4, 9),
    ("upgrade", None, 6, 8), ("upgrade", None, 24, 10),
    ("upgrade", None, 23, 9), ("upgrade", None, 21, 8),
    ("upgrade", None, 13, 6), ("upgrade", None, 14, 6),
    ("upgrade", None, 10, 5), ("upgrade", None, 17, 5),
)

_REPAIR_LEFT_LOCAL = (
    ("build", WALL, 3, 12), ("build", WALL, 4, 11),
    ("build", TURRET, 4, 10), ("build", TURRET, 6, 9),
    ("upgrade", None, 4, 10), ("upgrade", None, 6, 9),
)

_REPAIR_RIGHT_LOCAL = (
    ("build", WALL, 24, 12), ("build", WALL, 23, 11),
    ("build", TURRET, 23, 10), ("build", TURRET, 21, 9),
    ("upgrade", None, 23, 10), ("upgrade", None, 21, 9),
)


def _expired(deadline: Any) -> bool:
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


def _local_template(template: Iterable[tuple[Any, ...]], player: int,
                    board_size: int) -> tuple[tuple[Any, ...], ...]:
    result = []
    for intent in template:
        kind, unit, x, y = intent
        ax, ay = actor_xy(int(x), int(y), player, board_size)
        result.append((str(kind), unit, ax, ay))
    return tuple(result)


def _public_occupancy(structures: Iterable[PublicStructure]) -> set[tuple[int, int]]:
    # Pending removal remains a blocker through the current deploy/action phase.
    return {(structure.x, structure.y) for structure in structures}


def _incremental_defense_intent(
    player: int,
    cfg: ConfigView,
    structures: tuple[PublicStructure, ...],
) -> tuple[tuple[Any, ...], ...]:
    """Return the first unfinished, actor-canonical two-piece defense packet."""
    occupied = _public_occupancy(structures)
    for packet in _INCREMENTAL_DEFENSE_PACKETS_LOCAL:
        absolute = _local_template(packet, player, cfg.board_size)
        if any((int(intent[2]), int(intent[3])) not in occupied for intent in absolute):
            return absolute
    # Once the four cheap packets exist, ordinary repair/upgrade variants may
    # expand wider supports.  Holding is the safe complete action at width three.
    return ()


def _rank_lanes(state: Any, player: int, cfg: ConfigView,
                structures: tuple[PublicStructure, ...]) -> tuple[tuple[int, int], ...]:
    blocked = _public_occupancy(structures)
    enemy = tuple(s for s in structures if s.player != int(player))
    ranked = []
    for spawn in spawn_tiles(player, cfg.board_size):
        path = shortest_path(spawn, player, blocked, cfg.board_size)
        if path is None:
            continue
        lx, ly = local_xy(spawn[0], spawn[1], player, cfg.board_size)
        ranked.append((enemy_turret_damage(path, enemy, cfg), len(path), ly, lx, spawn))
    ranked.sort()
    if not ranked:
        return ()
    # Preserve diversity by choosing one best lane on each local side first, then global best.
    selected = []
    seen_sides = set()
    half = cfg.board_size // 2
    for item in ranked:
        side = 0 if item[3] < half else 1
        if side not in seen_sides:
            selected.append(item[-1])
            seen_sides.add(side)
        if len(selected) >= 2:
            break
    for item in ranked:
        if item[-1] not in selected:
            selected.append(item[-1])
        if len(selected) >= 3:
            break
    return tuple(selected)


def _upgrade_intent(player: int, cfg: ConfigView,
                    structures: tuple[PublicStructure, ...]) -> tuple[tuple[Any, ...], ...]:
    targets = []
    for structure in structures:
        if structure.player != int(player) or structure.pending_removal or structure.upgraded:
            continue
        spec = cfg.unit(structure.unit)
        if spec.stationary and spec.upgrade_meaningful():
            lx, ly = local_xy(structure.x, structure.y, player, cfg.board_size)
            targets.append((ly, lx, structure.x, structure.y))
    targets.sort()
    if targets:
        return tuple(("upgrade", None, x, y) for _ly, _lx, x, y in targets[:4])
    # No legacy turret exists yet: make a build+upgrade candidate so the damage-upgrade
    # branch is reachable on a fresh board too.
    x, y = actor_xy(13, 9, player, cfg.board_size)
    return (("build", TURRET, x, y), ("upgrade", None, x, y))


def _history_breach_locations(state: Any, player: int, board_size: int) -> tuple[tuple[int, int], ...]:
    """Extract only already-public own-side breach coordinates, defensively."""
    history = getattr(state, "history", ())
    if isinstance(state, Mapping):
        history = state.get("history", history)
    try:
        entries = tuple(history)
    except TypeError:
        return ()
    result = set()
    for entry in entries:
        kind = str(getattr(entry, "kind", entry.get("kind", "") if isinstance(entry, dict) else "")).lower()
        if kind and "breach" not in kind:
            continue
        payload = entry
        if hasattr(entry, "payload_dict"):
            try:
                payload = entry.payload_dict()
            except Exception as exc:
                _rethrow_terminal_interrupt(exc)
                payload = entry
        elif hasattr(entry, "payload"):
            payload = getattr(entry, "payload")
        if isinstance(payload, dict):
            payload = payload.get("xy", payload.get("location", payload.get("loc", payload)))
        try:
            x, y = int(payload[0]), int(payload[1])
        except (TypeError, ValueError, KeyError, IndexError):
            continue
        if own_territory(x, y, player, board_size):
            result.add((x, y))
    return tuple(sorted(result, key=lambda xy: local_xy(xy[0], xy[1], player, board_size)[::-1]))


def _reactive_repair_intent(state: Any, player: int, cfg: ConfigView) -> tuple[tuple[Any, ...], ...]:
    """Create a short path-sealing repair around observed own-side breach lanes."""
    half = cfg.board_size // 2
    intents: list[tuple[Any, ...]] = []
    for absolute in _history_breach_locations(state, player, cfg.board_size)[:2]:
        lx, ly = local_xy(absolute[0], absolute[1], player, cfg.board_size)
        # Repair at/behind the leaked row, clipped to an actually valid diamond row.
        y = min(half - 1, max(6, ly))
        width = y + 1
        left, right = half - width, half + width - 1
        x = min(right, max(left, lx))
        for dx in (0, -1, 1):
            px = min(right, max(left, x + dx))
            ax, ay = actor_xy(px, y, player, cfg.board_size)
            intents.append(("build", TURRET, ax, ay))
            intents.append(("upgrade", None, ax, ay))
        wall_y = min(half - 1, y + 1)
        wall_width = wall_y + 1
        wall_x = min(half + wall_width - 1, max(half - wall_width, x))
        ax, ay = actor_xy(wall_x, wall_y, player, cfg.board_size)
        intents.append(("build", WALL, ax, ay))
    return tuple(intents)


def _actor_mapping_value(value: Any, player: int) -> Any:
    """Read a player-indexed public action mapping without guessing its schema."""
    if not isinstance(value, Mapping):
        return None
    for key in (player, str(player), "p%d" % player, "player%d" % player, player - 1):
        if key in value:
            return value[key]
    return None


def _candidate_hard_source(state: Any, player: int) -> tuple[Any, int] | None:
    """Return a public hard action plus the absolute player that authored it.

    The plural/callable interfaces are preferred because a neutral search state may
    carry separate current hard-policy plans for P1 and P2.  A singleton is kept as
    a compatibility bridge for the legacy P1 policy and is mirrored before building
    P2's column support.  That avoids treating a P1-only pending action as hidden
    column information.
    """
    for name in ("hard_policy_action_for", "current_hard_action_for", "hard_action_for"):
        fn = state.get(name) if isinstance(state, Mapping) else getattr(state, name, None)
        if not callable(fn):
            continue
        try:
            value = fn(player)
        except Exception as exc:
            _rethrow_terminal_interrupt(exc)
            continue
        if value is not None:
            return value, player
    for name in ("hard_policy_actions", "current_hard_actions", "hard_actions"):
        values = state.get(name) if isinstance(state, Mapping) else getattr(state, name, None)
        value = _actor_mapping_value(values, player)
        if value is not None:
            return value, player
    for name in ("hard_policy_action", "current_hard_action", "hard_action"):
        value = state.get(name) if isinstance(state, Mapping) else getattr(state, name, None)
        if value is None:
            continue
        if callable(value):
            try:
                value = value()
            except Exception as exc:
                _rethrow_terminal_interrupt(exc)
                continue
        if value is None:
            continue
        declared_player = value.get("player", value.get("actor", 1)) if isinstance(value, Mapping) \
            else getattr(value, "player", getattr(value, "actor", 1))
        try:
            source_player = int(declared_player)
        except (TypeError, ValueError, OverflowError):
            source_player = 1
        return value, source_player if source_player in (1, 2) else 1
    return None


def _action_intents_from_any(action: Any) -> tuple[tuple[tuple[Any, ...], ...], tuple[tuple[Any, ...], ...]] | None:
    """Read a public hard-policy FullAction/Prepared-like value without importing its class."""
    if action is None:
        return None
    stationary_raw = action.get("stationary", action.get("stationary_ops", ())) if isinstance(action, Mapping) \
        else getattr(action, "stationary", getattr(action, "stationary_ops", ()))
    mobile_raw = action.get("mobile", action.get("mobile_packets", ())) if isinstance(action, Mapping) \
        else getattr(action, "mobile", getattr(action, "mobile_packets", ()))
    # Prepared-like actions may expose one ordered flat stream instead.
    if not stationary_raw and not mobile_raw:
        replay = getattr(action, "ops", None)
        if replay is None and isinstance(action, Mapping):
            replay = action.get("ops")
        if replay is not None:
            stationary_raw, mobile_raw = [], []
            for operation in replay:
                try:
                    kind = str(operation[0]).lower()
                    unit, x, y = operation[1], int(operation[2]), int(operation[3])
                    amount = int(operation[4]) if len(operation) > 4 else 1
                except (TypeError, ValueError, IndexError):
                    continue
                if kind == "deploy":
                    mobile_raw.append((unit, x, y, amount))
                else:
                    stationary_raw.append((kind, unit, x, y))
    try:
        stationary_iter = tuple(stationary_raw)
        mobile_iter = tuple(mobile_raw)
    except TypeError:
        return None
    stationary: list[tuple[Any, ...]] = []
    mobile: list[tuple[Any, ...]] = []
    for operation in stationary_iter:
        if isinstance(operation, (tuple, list)):
            try:
                kind, unit, x, y = operation[:4]
            except (TypeError, ValueError):
                continue
        else:
            kind = getattr(operation, "kind", None)
            unit = getattr(operation, "unit", getattr(operation, "unit_type", None))
            xy = getattr(operation, "xy", None)
            x = getattr(operation, "x", xy[0] if xy is not None else None)
            y = getattr(operation, "y", xy[1] if xy is not None else None)
        kind = {"upg": "upgrade", "rm": "remove"}.get(str(kind).lower(), str(kind).lower())
        try:
            x, y = int(x), int(y)
        except (TypeError, ValueError, OverflowError):
            continue
        stationary.append((kind, unit_id(unit) if unit is not None else None, x, y))
    for operation in mobile_iter:
        if isinstance(operation, (tuple, list)):
            try:
                unit, x, y, amount = operation[:4]
            except (TypeError, ValueError):
                continue
        else:
            unit = getattr(operation, "unit", getattr(operation, "unit_type", None))
            xy = getattr(operation, "xy", None)
            x = getattr(operation, "x", xy[0] if xy is not None else None)
            y = getattr(operation, "y", xy[1] if xy is not None else None)
            amount = getattr(operation, "count", 1)
        try:
            mobile.append((unit_id(unit), int(x), int(y), int(amount)))
        except (TypeError, ValueError, OverflowError):
            continue
    return tuple(stationary), tuple(mobile)


def _orient_intents(
    intents: tuple[tuple[tuple[Any, ...], ...], tuple[tuple[Any, ...], ...]],
    source_player: int,
    player: int,
    board_size: int,
) -> tuple[tuple[tuple[Any, ...], ...], tuple[tuple[Any, ...], ...]]:
    """Rotate a source action only when it belongs to the other absolute player."""
    stationary, mobile = intents
    if int(source_player) == int(player):
        return stationary, mobile
    return (
        tuple((kind, unit, *actor_xy(x, y, 2, board_size))
              for kind, unit, x, y in stationary),
        tuple((unit, *actor_xy(x, y, 2, board_size), count)
              for unit, x, y, count in mobile),
    )


def _resolve_action(
    state: Any,
    player: int,
    cfg: ConfigView,
    structures: tuple[PublicStructure, ...],
    stationary_intents: Iterable[tuple[Any, ...]],
    mobile_intents: Iterable[tuple[Any, ...]],
    label: str,
) -> FullAction:
    """Apply public legality, affordability and route checks in command order."""
    resources = player_resources(state, player)
    sp, mp = resources.sp, resources.mp
    current = {(s.x, s.y): s for s in structures}
    occupied = set(current)
    realized_stationary: list[StationaryOp] = []

    for intent in stationary_intents:
        try:
            kind, raw_unit, x, y = intent
            kind, unit, x, y = str(kind), int(raw_unit) if raw_unit is not None else -1, int(x), int(y)
        except (TypeError, ValueError, OverflowError):
            continue
        if kind == "build":
            if unit not in cfg.units:
                continue
            spec = cfg.unit(unit)
            if not spec.stationary or not own_territory(x, y, player, cfg.board_size) or (x, y) in occupied:
                continue
            # Zero/negative malformed costs are rejected rather than allowing a free unbounded action.
            if spec.cost_sp <= EPSILON or sp + EPSILON < spec.cost_sp:
                continue
            trial = set(occupied)
            trial.add((x, y))
            if not has_open_route(player, trial, cfg.board_size):
                continue
            sp -= spec.cost_sp
            current[(x, y)] = PublicStructure(x, y, unit, player)
            occupied.add((x, y))
            realized_stationary.append(StationaryOp("build", unit, x, y))
        elif kind == "upgrade":
            existing = current.get((x, y))
            if existing is None or existing.player != int(player) or existing.pending_removal or existing.upgraded:
                continue
            spec = cfg.unit(existing.unit)
            if not spec.stationary or not spec.upgrade_meaningful() or spec.upgrade_sp <= EPSILON:
                continue
            if sp + EPSILON < spec.upgrade_sp or mp + EPSILON < spec.upgrade_mp:
                continue
            sp -= spec.upgrade_sp
            mp -= spec.upgrade_mp
            current[(x, y)] = PublicStructure(x, y, existing.unit, existing.player, True,
                                               existing.pending_removal, existing.hp)
            realized_stationary.append(StationaryOp("upgrade", existing.unit, x, y))
        elif kind == "remove":
            existing = current.get((x, y))
            if existing is None or existing.player != int(player) or existing.pending_removal:
                continue
            current[(x, y)] = PublicStructure(x, y, existing.unit, existing.player, existing.upgraded,
                                               True, existing.hp)
            realized_stationary.append(StationaryOp("remove", existing.unit, x, y))

    realized_mobile: list[MobileOp] = []
    mobile_count = 0
    for intent in mobile_intents:
        try:
            raw_unit, x, y, requested = intent
            unit, x, y = int(raw_unit), int(x), int(y)
        except (TypeError, ValueError, OverflowError):
            continue
        if unit not in cfg.units:
            continue
        spec = cfg.unit(unit)
        room = MOBILE_CAP - mobile_count
        if spec.stationary or room <= 0 or (x, y) not in spawn_tiles(player, cfg.board_size):
            continue
        if (x, y) in occupied or spec.cost_mp <= EPSILON:
            continue
        # A candidate may not knowingly commit mobiles into a sealed route.
        if shortest_path((x, y), player, occupied, cfg.board_size) is None:
            continue
        affordable = int((mp + EPSILON) // spec.cost_mp)
        deployed = min(max(0, count(requested, 0, lower=0, upper=MOBILE_CAP)), room, affordable)
        if deployed <= 0:
            continue
        mp -= deployed * spec.cost_mp
        mobile_count += deployed
        realized_mobile.append(MobileOp(unit, x, y, deployed))

    return as_full_action(realized_stationary, realized_mobile, label=label, board_size=cfg.board_size)


@dataclass
class _Entry:
    action: FullAction
    tags: set[str]
    priority: tuple[int, int]


_TAG_PRIORITY = {
    "hold": 0,
    "safe": 1,
    "attack": 2,
    "hard": 3,
    "turret-upgrade": 4,
    "reachability-repair": 5,
    "lane-attack": 6,
    "mixed-packet": 7,
    "intercept": 8,
}


def generate_candidates(state: Any, player: int, cfg: Any, width: int = ROOT_WIDTH,
                        deadline: Any = None) -> CandidateSet:
    """Compile a deterministic public-information-only root support.

    The first three distinct actions are always hold/bank, one affordable
    incremental defense packet, and a pure-mobile lane attack when public MP and
    a route make one legal.  This action-complete width-3 support is generated by
    the same actor-canonical path for both players.  Wider supports may add the
    current hard-policy action and tactical variants, but no attack receives a
    stationary fortress prefix.
    """
    player = 1 if int(player) != 2 else 2
    requested_width = max(1, count(width, ROOT_WIDTH, lower=1, upper=64))
    diagnostics: list[tuple[str, str]] = []
    try:
        view = ConfigView(cfg)
        structures = structures_of(state)
    except Exception as exc:
        _rethrow_terminal_interrupt(exc)
        # A malformed not-yet-integrated mechanics object must not make a speculative move.
        diagnostics.append(("compiler", "config/state-unavailable:" + type(exc).__name__))
        hold = FullAction(label="hold-bank")
        return CandidateSet((hold,), player, requested_width,
                            (("hold", 0), ("safe", 0), ("hard", 0)), tuple(diagnostics))

    entries: dict[bytes, _Entry] = {}

    def add(action: FullAction, *tags: str, priority: tuple[int, int]) -> None:
        key = action.canonical_bytes(player)
        existing = entries.get(key)
        if existing is None:
            entries[key] = _Entry(action, set(tags), priority)
            return
        existing.tags.update(tags)
        existing.priority = min(existing.priority, priority)

    # Required support comes first and remains available even if the optional expansion hits a deadline.
    hold = FullAction(label="hold-bank", board_size=view.board_size)
    add(hold, "hold", priority=(0, 0))
    safe = _resolve_action(state, player, view, structures,
                           _incremental_defense_intent(player, view, structures), (),
                           "incremental-defense+hold")
    add(safe, "safe", priority=(1, 0))

    hard_source_value = _candidate_hard_source(state, player)
    hard_source = _action_intents_from_any(hard_source_value[0]) if hard_source_value is not None else None

    lanes = () if _expired(deadline) else _rank_lanes(state, player, view, structures)
    resources = player_resources(state, player)

    def full_count(unit: int, fraction: float = 1.0) -> int:
        cost = view.unit(unit).cost_mp
        if cost <= EPSILON:
            return 0
        return max(0, min(MOBILE_CAP, int((resources.mp // cost) * fraction)))

    # Prefer the protocol scout, then fall back to another cfg-affordable mobile
    # type.  The choice is derived from the same public resources/config for both
    # actors; no stationary command is attached to this mandatory attack slot.
    primary_unit = next(
        (unit for unit in (SCOUT, DEMOLISHER, INTERCEPTOR)
         if view.unit(unit).cost_mp > EPSILON and full_count(unit) > 0),
        None,
    )
    if lanes and primary_unit is not None:
        best = lanes[0]
        attack_tags = ["attack", "lane-attack"]
        # In the absence of a separately supplied hard-policy action, the
        # executable mobile attack is the truthful hard-policy-compatible slot.
        if hard_source is None:
            attack_tags.append("hard")
        attack = _resolve_action(
            state, player, view, structures, (),
            ((primary_unit, best[0], best[1], full_count(primary_unit)),),
            "mobile-lane-attack",
        )
        add(attack, *attack_tags, priority=(2, 0))
    else:
        # With no affordable mobile/route, attack truthfully aliases hold.  This
        # preserves a complete support without inventing an illegal deployment.
        unavailable_tags = ["attack"]
        if hard_source is None:
            unavailable_tags.append("hard")
        add(hold, *unavailable_tags, priority=(2, 0))
        if not _expired(deadline):
            diagnostics.append(("compiler", "attack-unavailable"))

    if hard_source is None:
        hard_stationary = _local_template(_HARD_FORTRESS_LOCAL, player, view.board_size)
        hard_mobile = ()
        hard_label = "fortress-variant+hold"
        hard_tags = ("hard-policy-variant",)
    else:
        hard_stationary, hard_mobile = _orient_intents(
            hard_source, hard_source_value[1], player, view.board_size,
        )
        hard_label = "hard-policy-current"
        hard_tags = ("hard",)
        diagnostics.append(("compiler", "current-hard-policy-injected"))
    hard = _resolve_action(state, player, view, structures, hard_stationary, hard_mobile, hard_label)
    add(hard, *hard_tags, priority=(3, 0))

    if _expired(deadline):
        diagnostics.append(("compiler", "deadline-after-required"))
    else:
        upgrade = _resolve_action(state, player, view, structures,
                                  _upgrade_intent(player, view, structures), (), "turret-upgrade+hold")
        add(upgrade, "turret-upgrade", priority=(4, 0))
        left = _resolve_action(state, player, view, structures,
                               _local_template(_REPAIR_LEFT_LOCAL, player, view.board_size), (),
                               "reachability-repair-left+hold")
        right = _resolve_action(state, player, view, structures,
                                _local_template(_REPAIR_RIGHT_LOCAL, player, view.board_size), (),
                                "reachability-repair-right+hold")
        add(left, "reachability-repair", priority=(5, 0))
        add(right, "reachability-repair", priority=(5, 1))
        reactive_intent = _reactive_repair_intent(state, player, view)
        if reactive_intent:
            reactive = _resolve_action(state, player, view, structures, reactive_intent, (),
                                       "reachability-repair-reactive+hold")
            add(reactive, "reachability-repair", priority=(5, 2))

    if lanes:
        best = lanes[0]
        alternate = lanes[1] if len(lanes) > 1 else best

        # Each variant has a complete stationary+mobile action; omitted commands are banked,
        # not filled with fictional zero-cost operations.  In particular, every
        # attack below has an empty stationary prefix.
        variants = (
            ("scout-lane", (), ((SCOUT, best[0], best[1], full_count(SCOUT)),),
             ("lane-attack",), (6, 0)),
            ("scout-alt", (), ((SCOUT, alternate[0], alternate[1], full_count(SCOUT, 0.5)),),
             ("lane-attack",), (6, 1)),
            ("demo-lane", (), ((DEMOLISHER, best[0], best[1], full_count(DEMOLISHER)),),
             ("lane-attack",), (6, 2)),
            ("mixed-lane", (),
             ((DEMOLISHER, best[0], best[1], min(2, full_count(DEMOLISHER))),
              (SCOUT, best[0], best[1], full_count(SCOUT))), ("mixed-packet",), (7, 0)),
            ("mixed-alt", (),
             ((DEMOLISHER, alternate[0], alternate[1], min(2, full_count(DEMOLISHER))),
              (SCOUT, alternate[0], alternate[1], full_count(SCOUT, 0.5))), ("mixed-packet",), (7, 1)),
            ("interceptor-spread", (),
             ((INTERCEPTOR, actor_xy(4, 9, player, view.board_size)[0], actor_xy(4, 9, player, view.board_size)[1], full_count(INTERCEPTOR, 0.5)),
              (INTERCEPTOR, actor_xy(23, 9, player, view.board_size)[0], actor_xy(23, 9, player, view.board_size)[1], full_count(INTERCEPTOR, 0.5))),
             ("intercept",), (8, 0)),
        )
        for label, stationary_local, mobiles, tags, priority in variants:
            if _expired(deadline):
                diagnostics.append(("compiler", "deadline-during-optional"))
                break
            action = _resolve_action(
                state, player, view, structures,
                _local_template(stationary_local, player, view.board_size), mobiles, label,
            )
            add(action, *tags, priority=priority)
    elif not _expired(deadline):
        diagnostics.append(("compiler", "no-path-safe-lane"))

    ordered = sorted(entries.values(), key=lambda entry: (
        entry.priority,
        min(_TAG_PRIORITY.get(tag, 99) for tag in entry.tags),
        entry.action.canonical_bytes(player),
    ))
    required = {id(entry) for entry in ordered if entry.tags & {"hold", "safe", "attack"}}
    cap = max(requested_width, len(required))
    selected = ordered[:cap]
    actions = tuple(entry.action for entry in selected)
    tag_indexes: dict[str, int] = {}
    for index, entry in enumerate(selected):
        for tag in sorted(entry.tags):
            tag_indexes.setdefault(tag, index)

    # Invariant defense: even a future refactor cannot return a support with duplicate bytes.
    seen = set()
    unique_actions = []
    remap: dict[int, int] = {}
    for old, action in enumerate(actions):
        key = action.canonical_bytes(player)
        if key not in seen:
            remap[old] = len(unique_actions)
            seen.add(key)
            unique_actions.append(action)
        else:
            remap[old] = next(i for i, old_action in enumerate(unique_actions)
                              if old_action.canonical_bytes(player) == key)
    tag_indexes = {tag: remap[index] for tag, index in tag_indexes.items() if index in remap}
    diagnostics.append(("compiler", "width=%d/required=%d" % (len(unique_actions), len(required))))
    return CandidateSet(tuple(unique_actions), player, requested_width,
                        tuple(sorted(tag_indexes.items())), tuple(diagnostics))
