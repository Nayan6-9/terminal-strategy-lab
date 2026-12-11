"""Exact deploy/action-phase bridge for immutable public mechanics state.

Stationary and mobile commands are resolved greedily using stats read from the
supplied configuration.  After *both* players' complete actions are committed,
the existing compiled-core adapter performs the action phase with its Rust →
bundled shared object → Python fallback ladder.  This module never substitutes
an approximate combat simulator.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import importlib
import json
import math
from pathlib import Path
import struct
import sys
from typing import Any, Iterable, Mapping, Optional, Sequence

from .adapters import ReplayJointMetadata, action_from_record
from .canonical import action_hash
from .constants import MOBILE_TYPES, STRUCTURE_TYPES, home_buildable, other_player, spawn_tiles
from .model import (
    ActionPhaseSummary,
    FullAction,
    HistoryEvent,
    MobileDeploy,
    PlayerState,
    PublicState,
    StationaryOp,
    StructureState,
    Transition,
)
from .policy import NoGuessTerminalPolicy, TerminalPolicy


_ALGO_ROOT = Path(__file__).resolve().parents[2]
_REPO_ROOT = Path(__file__).resolve().parents[4]


def _finite(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return result if math.isfinite(result) else default


def _nonnegative(value: Any, default: float = 0.0) -> float:
    return max(0.0, _finite(value, default))


def _integer(value: Any, default: int = 0, *, minimum: int = 0) -> int:
    try:
        result = int(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return max(minimum, result)


def _normalize_economy_restore_rule(value: Any) -> str:
    """Normalize only documented, caller-authorized restore schedules."""
    normalized = str(value).strip().lower() if value is not None else ""
    if normalized in {"legacy", "turn_interval", "turn-interval"}:
        return "legacy"
    if normalized in {"round_start", "round-start", "gamemain"}:
        return "round_start"
    return "unknown"


def _f32(value: float) -> float:
    return struct.unpack("f", struct.pack("f", float(value)))[0]


def _round01_half_up(value: Any) -> float:
    """``PlayerStats.roundDecimals``: Java float/Math.round at 0.1 precision.

    Java first performs the multiply in ``float`` and calls ``Math.round``;
    pinning the intermediate float is observable at values such as 13.4.  The
    final decimal conversion intentionally removes an irrelevant Python f32
    display residue while preserving the next call's f32 input.
    """
    numeric = _f32(_finite(value))
    scaled = _f32(numeric * _f32(10.0))
    rounded = math.floor(scaled + 0.5)
    result = _f32(_f32(float(rounded)) / _f32(10.0))
    return float(f"{result:.1f}")


def _rethrow_control_flow(exc: BaseException) -> None:
    """Never convert process/deadline control flow into a fake transition.

    The runtime's hard deadline subclasses ``RuntimeError`` and carries the
    ``_terminal_deadline`` marker.  Solver callers can also surface their
    public ``DeadlineExceeded`` control-flow error.  Both must escape this
    mechanics boundary just like ``KeyboardInterrupt`` and ``SystemExit``;
    otherwise the caller may spend the remaining turn budget trying a bogus
    unavailable-action fallback.
    """
    if (isinstance(exc, (KeyboardInterrupt, SystemExit))
            or bool(getattr(exc, "_terminal_deadline", False))
            or exc.__class__.__name__ == "DeadlineExceeded"):
        raise exc


@dataclass(frozen=True, slots=True)
class RuleStats:
    """The subset of config unit data consumed by the existing simulator."""

    speed: float = 0.0
    dmg_mobile: float = 0.0
    dmg_struct: float = 0.0
    attack_range: float = 0.0
    shield_range: float = 0.0
    shield_per_unit: float = 0.0
    shield_bonus_per_y: float = 0.0
    self_destruct_mobile: float = 0.0
    self_destruct_struct: float = 0.0
    self_destruct_range: float = 0.0
    self_destruct_steps: int = 0
    breach_damage: float = 0.0
    metal_for_breach: float = 0.0
    refund_pct: float = 0.0
    turns_to_remove: int = 1
    cost_sp: float = 0.0  # total paid cost when upgraded; used by removal refund
    cost_mp: float = 0.0
    health: float = 0.0
    generates_sp: float = 0.0
    generates_mp: float = 0.0


class ConfigAdapter:
    """Raw-config adapter matching the ``sim.config_sim.SimConfig`` surface.

    It intentionally calculates upgraded ``cost_sp`` as the *actually paid*
    base-plus-upgrade cost.  That is the value the action-phase removal refund
    needs; it fixes the legacy helper's missing-upgrade-key shortcut while
    leaving all combat values supplied by cfg.
    """

    def __init__(self, raw: Mapping[str, Any], *, economy_restore_rule: str | None = None) -> None:
        self.raw = dict(raw)
        resource = raw.get("resources", {}) if isinstance(raw.get("resources", {}), Mapping) else {}
        self._resource = resource
        units = raw.get("unitInformation", ())
        self._units = tuple(item if isinstance(item, Mapping) else {} for item in units) if isinstance(units, Sequence) else ()
        self._cache: dict[tuple[int, bool], RuleStats] = {}
        self._economy_restore_override = (
            _normalize_economy_restore_rule(economy_restore_rule)
            if economy_restore_rule is not None else None
        )
        if self._economy_restore_override == "unknown":
            raise ValueError("economy_restore_rule must be legacy or round_start")

    def _unit(self, unit_type: int) -> Mapping[str, Any]:
        return self._units[unit_type] if 0 <= unit_type < len(self._units) else {}

    @staticmethod
    def _value(raw: Mapping[str, Any], key: str, default: float = 0.0) -> float:
        return _nonnegative(raw.get(key), default)

    def has_upgrade(self, unit_type: int) -> bool:
        return isinstance(self._unit(unit_type).get("upgrade"), Mapping)

    def build_sp_cost(self, unit_type: int) -> float:
        return self._value(self._unit(unit_type), "cost1")

    def build_mp_cost(self, unit_type: int) -> float:
        return self._value(self._unit(unit_type), "cost2")

    def upgrade_sp_cost(self, unit_type: int) -> float:
        unit = self._unit(unit_type)
        upgrade = unit.get("upgrade", {}) if isinstance(unit.get("upgrade", {}), Mapping) else {}
        return self._value(upgrade, "cost1", self.build_sp_cost(unit_type))

    def upgrade_mp_cost(self, unit_type: int) -> float:
        unit = self._unit(unit_type)
        upgrade = unit.get("upgrade", {}) if isinstance(unit.get("upgrade", {}), Mapping) else {}
        return self._value(upgrade, "cost2", self.build_mp_cost(unit_type))

    def total_paid_sp(self, unit_type: int, upgraded: bool) -> float:
        return self.build_sp_cost(unit_type) + (self.upgrade_sp_cost(unit_type) if upgraded else 0.0)

    def total_paid_mp(self, unit_type: int, upgraded: bool) -> float:
        return self.build_mp_cost(unit_type) + (self.upgrade_mp_cost(unit_type) if upgraded else 0.0)

    def stat(self, unit_type: int, upgraded: bool) -> RuleStats:
        key = (int(unit_type), bool(upgraded))
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        base = self._unit(unit_type)
        patch = base.get("upgrade", {}) if upgraded and isinstance(base.get("upgrade", {}), Mapping) else {}

        def value(name: str, default: float = 0.0) -> float:
            return self._value(patch, name, self._value(base, name, default))

        result = RuleStats(
            speed=value("speed"),
            dmg_mobile=value("attackDamageWalker"),
            dmg_struct=value("attackDamageTower"),
            attack_range=value("attackRange"),
            shield_range=value("shieldRange"),
            shield_per_unit=value("shieldPerUnit"),
            shield_bonus_per_y=value("shieldBonusPerY"),
            self_destruct_mobile=value("selfDestructDamageWalker"),
            self_destruct_struct=value("selfDestructDamageTower"),
            self_destruct_range=value("selfDestructRange"),
            self_destruct_steps=_integer(patch.get("selfDestructStepsRequired", base.get("selfDestructStepsRequired", 0)), 0),
            breach_damage=value("playerBreachDamage"),
            metal_for_breach=value("metalForBreach"),
            refund_pct=value("refundPercentage"),
            turns_to_remove=max(1, _integer(patch.get("turnsRequiredToRemove", base.get("turnsRequiredToRemove", 1)), 1)),
            cost_sp=self.total_paid_sp(unit_type, bool(upgraded)),
            cost_mp=self.total_paid_mp(unit_type, bool(upgraded)),
            health=value("startHealth"),
            # Terminal's resource labels are counter-intuitive: resource1 is
            # MP/bits, resource2 is SP/cores.  Upgrade inheritance in
            # ``value`` keeps base resource1 generation on an upgraded EF.
            generates_sp=value("generatesResource2"),
            generates_mp=value("generatesResource1"),
        )
        self._cache[key] = result
        return result

    def full_hp(self, unit_type: int, upgraded: bool) -> float:
        return self.stat(unit_type, upgraded).health

    @property
    def starting_hp(self) -> float:
        return _nonnegative(self._resource.get("startingHP"))

    @property
    def starting_sp(self) -> float:
        return _nonnegative(self._resource.get("startingCores"))

    @property
    def starting_mp(self) -> float:
        return _nonnegative(self._resource.get("startingBits"))

    @property
    def sp_per_round(self) -> float:
        return _nonnegative(self._resource.get("coresPerRound"))

    @property
    def mp_per_round(self) -> float:
        return _nonnegative(self._resource.get("bitsPerRound"))

    @property
    def mp_cap(self) -> float:
        return _nonnegative(self._resource.get("maxBits"))

    @property
    def mp_decay(self) -> float:
        return min(1.0, _nonnegative(self._resource.get("bitDecayPerRound")))

    @property
    def mp_growth_rate(self) -> float:
        return _nonnegative(self._resource.get("bitGrowthRate"))

    @property
    def mp_growth_interval(self) -> int:
        return max(1, _integer(self._resource.get("turnIntervalForBitSchedule"), 1))

    @property
    def round_start_bit_ramp(self) -> int:
        return max(0, _integer(self._resource.get("roundStartBitRamp"), 0))

    @property
    def economy_restore_rule(self) -> str:
        """Select an engine-era restore schedule, never a hard-coded stat.

        The supplied official season-5 config is replay-verified with the
        classic ``turn // interval`` schedule.  The newer Citadel replay
        config uses GameMain's ``roundStartBitRamp`` boundary, which starts a
        bucket one deploy turn earlier.  A config producer should make this
        explicit with ``economyRestoreRule`` (``legacy`` or ``round_start``).
        The two checked-in replay-derived payloads carry distinct provenance
        markers; unknown payloads fail closed instead of silently choosing an
        engine era.  All income amounts and boundaries come from cfg.
        """
        if self._economy_restore_override is not None:
            return self._economy_restore_override
        explicit = self._resource.get("economyRestoreRule", self.raw.get("economyRestoreRule"))
        normalized = _normalize_economy_restore_rule(explicit)
        if normalized != "unknown":
            return normalized
        if self.raw.get("_official"):
            return "legacy"
        if self.raw.get("_source"):
            return "round_start"
        return "unknown"

    def mp_income(self, turn: int) -> float:
        restore_turn = max(0, int(turn))
        if self.economy_restore_rule == "legacy":
            ramps = restore_turn // self.mp_growth_interval
        elif self.economy_restore_rule == "round_start":
            # GameMain.calculateFoodGivenForTurn: the current deploy turn is
            # zero-based, while the ramp comparison uses its one-based round.
            shifted_turn = restore_turn + 1
            start = self.round_start_bit_ramp
            ramps = 0 if shifted_turn < start else ((shifted_turn - start) // self.mp_growth_interval) + 1
        else:
            raise ValueError("economy restore rule is not identified by this config")
        return self.mp_per_round + self.mp_growth_rate * ramps

    def mp_cap_for_turn(self, turn: int) -> float:
        """GameMain's cfg-driven food-cap ramp for this restore boundary."""
        restore_turn = max(0, int(turn))
        start = self.round_start_bit_ramp
        shifted_turn = restore_turn + 1
        if shifted_turn < start:
            return self.mp_cap
        interval = max(1, _integer(self._resource.get("turnIntervalForBitCapSchedule"), self.mp_growth_interval))
        growth = _nonnegative(self._resource.get("bitRampBitCapGrowthRate"))
        ramps = ((shifted_turn - start) // interval) + 1
        return self.mp_cap + growth * ramps

    def project_mp(self, current_mp: float, from_turn: int, turns_ahead: int = 1) -> float:
        mp = _nonnegative(current_mp)
        for step in range(1, max(0, int(turns_ahead)) + 1):
            restore_turn = int(from_turn) + step
            # PlayerStats.spoilFood rounds immediately after decay; then
            # addToFood caps and rounds a second time after income.
            mp = _round01_half_up(_f32(mp) * _f32(1.0 - self.mp_decay))
            mp = _round01_half_up(min(_f32(mp) + _f32(self.mp_income(restore_turn)),
                                     self.mp_cap_for_turn(restore_turn)))
        return mp


class _ExternalConfigAdapter(ConfigAdapter):
    """Narrow bridge for a test/fake cfg that exposes only ``stat`` methods."""

    def __init__(self, source: Any, *, economy_restore_rule: str | None = None) -> None:
        self.source = source
        self.raw = {}
        self._resource = {}
        self._units = ()
        self._cache = {}
        self._economy_restore_override = (
            _normalize_economy_restore_rule(economy_restore_rule)
            if economy_restore_rule is not None else None
        )
        if self._economy_restore_override == "unknown":
            raise ValueError("economy_restore_rule must be legacy or round_start")

    def _base_stat(self, unit_type: int, upgraded: bool) -> Any:
        return self.source.stat(unit_type, upgraded)

    @staticmethod
    def _get(value: Any, name: str) -> float:
        return _nonnegative(getattr(value, name, 0.0))

    def has_upgrade(self, unit_type: int) -> bool:
        return True

    def build_sp_cost(self, unit_type: int) -> float:
        return self._get(self._base_stat(unit_type, False), "cost_sp")

    def build_mp_cost(self, unit_type: int) -> float:
        return self._get(self._base_stat(unit_type, False), "cost_mp")

    def upgrade_sp_cost(self, unit_type: int) -> float:
        base = self._base_stat(unit_type, False)
        method = getattr(base, "upgrade_cost", None)
        if callable(method):
            return _nonnegative(method())
        upgraded = self._base_stat(unit_type, True)
        return max(0.0, self._get(upgraded, "cost_sp") - self._get(base, "cost_sp"))

    def upgrade_mp_cost(self, unit_type: int) -> float:
        return 0.0

    def stat(self, unit_type: int, upgraded: bool) -> RuleStats:
        raw = self._base_stat(unit_type, upgraded)
        return RuleStats(
            speed=self._get(raw, "speed"), dmg_mobile=self._get(raw, "dmg_mobile"),
            dmg_struct=self._get(raw, "dmg_struct"), attack_range=self._get(raw, "attack_range"),
            shield_range=self._get(raw, "shield_range"), shield_per_unit=self._get(raw, "shield_per_unit"),
            shield_bonus_per_y=self._get(raw, "shield_bonus_per_y"),
            self_destruct_mobile=self._get(raw, "self_destruct_mobile"),
            self_destruct_struct=self._get(raw, "self_destruct_struct"),
            self_destruct_range=self._get(raw, "self_destruct_range"),
            self_destruct_steps=_integer(getattr(raw, "self_destruct_steps", 0), 0),
            breach_damage=self._get(raw, "breach_damage"), metal_for_breach=self._get(raw, "metal_for_breach"),
            refund_pct=self._get(raw, "refund_pct"), turns_to_remove=max(1, _integer(getattr(raw, "turns_to_remove", 1), 1)),
            cost_sp=self.total_paid_sp(unit_type, upgraded), cost_mp=self.total_paid_mp(unit_type, upgraded),
            health=_nonnegative(getattr(raw, "health", getattr(raw, "startHealth", 0.0))),
            generates_sp=self._get(raw, "generates_resource2"), generates_mp=self._get(raw, "generates_resource1"),
        )

    @property
    def sp_per_round(self) -> float:
        return _nonnegative(getattr(self.source, "sp_per_round", getattr(getattr(self.source, "cfg", None), "sp_per_round", 0.0)))

    @property
    def mp_per_round(self) -> float:
        return _nonnegative(getattr(self.source, "mp_per_round", getattr(getattr(self.source, "cfg", None), "mp_per_round", 0.0)))

    @property
    def mp_cap(self) -> float:
        return _nonnegative(getattr(self.source, "mp_cap", getattr(getattr(self.source, "cfg", None), "mp_cap", 0.0)))

    @property
    def mp_decay(self) -> float:
        return min(1.0, _nonnegative(getattr(self.source, "mp_decay", getattr(getattr(self.source, "cfg", None), "mp_decay", 0.0))))

    @property
    def mp_growth_rate(self) -> float:
        return _nonnegative(getattr(self.source, "mp_growth_rate", getattr(getattr(self.source, "cfg", None), "mp_growth_rate", 0.0)))

    @property
    def mp_growth_interval(self) -> int:
        return max(1, _integer(getattr(self.source, "mp_growth_interval", getattr(getattr(self.source, "cfg", None), "mp_growth_interval", 1)), 1))

    @property
    def round_start_bit_ramp(self) -> int:
        return max(0, _integer(getattr(self.source, "round_start_bit_ramp", getattr(getattr(self.source, "cfg", None), "round_start_bit_ramp", 0)), 0))

    @property
    def economy_restore_rule(self) -> str:
        # An arbitrary external stat façade cannot establish which historic
        # engine restore boundary it models.  Require that provenance instead
        # of silently choosing the newer schedule.
        if self._economy_restore_override is not None:
            return self._economy_restore_override
        return _normalize_economy_restore_rule(getattr(self.source, "economy_restore_rule", None))

    @property
    def mp_cap_growth_rate(self) -> float:
        return _nonnegative(getattr(
            self.source, "mp_cap_growth_rate",
            getattr(self.source, "bit_ramp_bit_cap_growth_rate", 0.0),
        ))

    @property
    def mp_cap_growth_interval(self) -> int:
        return max(1, _integer(getattr(
            self.source, "mp_cap_growth_interval",
            getattr(self.source, "turn_interval_for_bit_cap_schedule", self.mp_growth_interval),
        ), self.mp_growth_interval))

    def mp_cap_for_turn(self, turn: int) -> float:
        shifted_turn = max(0, int(turn)) + 1
        if shifted_turn < self.round_start_bit_ramp:
            return self.mp_cap
        ramps = ((shifted_turn - self.round_start_bit_ramp) // self.mp_cap_growth_interval) + 1
        return self.mp_cap + self.mp_cap_growth_rate * ramps


def _raw_config(source: Any) -> Mapping[str, Any] | None:
    if isinstance(source, Mapping):
        return source
    if isinstance(source, (str, Path)):
        try:
            loaded = json.loads(Path(source).read_text(encoding="utf-8"))
            return loaded if isinstance(loaded, Mapping) else None
        except (OSError, ValueError, TypeError):
            return None
    raw = getattr(source, "raw", None)
    if isinstance(raw, Mapping):
        return raw
    nested = getattr(source, "cfg", None)
    raw = getattr(nested, "raw", None)
    return raw if isinstance(raw, Mapping) else None


def config_adapter(source: Any, *, economy_restore_rule: str | None = None) -> ConfigAdapter:
    """Adapt cfg with optional explicit engine-era provenance.

    A raw config alone does not encode every historical engine scheduling
    decision.  Replay/live integration can therefore pass
    ``economy_restore_rule`` (or put ``economyRestoreRule`` in cfg) instead of
    relying on a filename or an accidental default.
    """
    if isinstance(source, ConfigAdapter):
        if economy_restore_rule is None:
            return source
        if isinstance(source, _ExternalConfigAdapter):
            return _ExternalConfigAdapter(source.source, economy_restore_rule=economy_restore_rule)
        return ConfigAdapter(source.raw, economy_restore_rule=economy_restore_rule)
    raw = _raw_config(source)
    if raw is not None:
        return ConfigAdapter(raw, economy_restore_rule=economy_restore_rule)
    if hasattr(source, "stat"):
        return _ExternalConfigAdapter(source, economy_restore_rule=economy_restore_rule)
    raise TypeError("cfg must be a config mapping/path or expose stat(type, upgraded)")


@dataclass(frozen=True, slots=True)
class _MobileState:
    unit_type: int
    xy: tuple[int, int]
    hp: float
    player: int
    engine_uid: int


def _replay_uid_hints(
    metadata: ReplayJointMetadata | None,
    action1: FullAction,
    action2: FullAction,
    *,
    existing_uids: set[int],
) -> tuple[tuple[int | None, ...], tuple[int | None, ...], tuple[int | None, ...], tuple[int | None, ...]]:
    """Validate explicit replay provenance before it can affect simulation.

    This is intentionally a separate channel from ``FullAction``.  A normal
    action hash is a player command and always receives the deterministic
    allocator below; only a captured replay can provide this complete,
    globally increasing server-id schedule.
    """
    expected = (
        len(action1.ordered_stationary()), len(action2.ordered_stationary()),
        len(action1.ordered_mobile()), len(action2.ordered_mobile()),
    )
    if metadata is None:
        return (), (), (), ()
    if metadata.ambiguous_removal_order:
        raise ValueError("replay removal order is ambiguous without source command metadata")
    values = (
        tuple(metadata.p1_stationary_uids), tuple(metadata.p2_stationary_uids),
        tuple(metadata.p1_mobile_uids), tuple(metadata.p2_mobile_uids),
    )
    if tuple(len(value) for value in values) != expected:
        raise ValueError("replay UID metadata does not match complete action streams")

    operations: tuple[tuple[Any, ...], ...] = (
        action1.ordered_stationary(), action2.ordered_stationary(),
        action1.ordered_mobile(), action2.ordered_mobile(),
    )
    stream: list[int] = []
    for ops, hints in zip(operations, values):
        for op, hint in zip(ops, hints):
            is_spawn = isinstance(op, MobileDeploy) or (isinstance(op, StationaryOp) and op.kind in {"build", "upgrade"})
            if not is_spawn:
                if hint is not None:
                    raise ValueError("replay UID metadata assigned an id to a non-spawn operation")
                continue
            if hint is None:
                raise ValueError("replay UID metadata omitted a spawned unit id")
            if isinstance(op, MobileDeploy) and op.count != 1:
                raise ValueError("replay UID metadata requires one mobile per replay spawn record")
            stream.append(hint)
    if len(stream) != len(set(stream)):
        raise ValueError("replay UID metadata contains duplicate ids")
    if any(uid in existing_uids for uid in stream):
        raise ValueError("replay UID metadata collides with a live structure")
    if stream and min(stream) <= max(existing_uids, default=0):
        raise ValueError("replay UID metadata is not newer than the live engine-id frontier")
    if stream != sorted(stream):
        raise ValueError("replay UID metadata is not globally increasing in engine stream order")
    return values


def _available(player: list[float], sp_cost: float, mp_cost: float) -> bool:
    return player[1] + 1e-9 >= sp_cost and player[2] + 1e-9 >= mp_cost


def _spend(player: list[float], sp_cost: float, mp_cost: float) -> None:
    # The live/oracle boundary serializes post-deploy resources to four
    # decimals.  Normalising here prevents binary subtraction residue (8.8-8
    # becoming 0.8000000000000007) from perturbing core parity/hash state.
    player[1] = 0.0 if abs(player[1] - sp_cost) < 1e-12 else round(player[1] - sp_cost, 4)
    player[2] = 0.0 if abs(player[2] - mp_cost) < 1e-12 else round(player[2] - mp_cost, 4)


def _fresh_uid(uid_ref: list[int], used: set[int], hint: int | None = None) -> int:
    """Allocate an engine id, optionally consuming validated replay provenance."""
    if hint is not None:
        if hint in used:
            raise ValueError(f"replay engine uid collision: {hint}")
        used.add(hint)
        uid_ref[0] = max(uid_ref[0], hint + 1)
        return hint
    uid = max(1, uid_ref[0])
    while uid in used:
        uid += 1
    used.add(uid)
    uid_ref[0] = uid + 1
    return uid


def _apply_stationary_stream(
    player_id: int,
    action: FullAction,
    turn: int,
    rules: ConfigAdapter,
    players: dict[int, list[float]],
    structures: list[StructureState],
    uid_ref: list[int],
    used_uids: set[int],
    diagnostics: dict[str, list[dict[str, Any]]],
    uid_hints: Sequence[int | None] = (),
) -> list[StructureState]:
    by_xy = {item.xy: item for item in structures}
    result = list(structures)
    for order, op in enumerate(action.ordered_stationary()):
        uid_hint = uid_hints[order] if order < len(uid_hints) else None
        entry = {"player": player_id, "stream": "stationary", "order": order, "kind": op.kind, "xy": list(op.xy)}
        if op.kind == "build":
            unit_type = op.unit_type
            if unit_type is None or not home_buildable(player_id, op.xy):
                diagnostics["rejected"].append({**entry, "reason": "illegal_build_cell"})
                continue
            if op.xy in by_xy:
                diagnostics["rejected"].append({**entry, "reason": "occupied"})
                continue
            sp_cost, mp_cost = rules.build_sp_cost(unit_type), rules.build_mp_cost(unit_type)
            if sp_cost <= 0.0 and mp_cost <= 0.0:
                diagnostics["rejected"].append({**entry, "reason": "zero_cost_unit"})
                continue
            if not _available(players[player_id], sp_cost, mp_cost):
                diagnostics["rejected"].append({**entry, "reason": "unaffordable"})
                continue
            _spend(players[player_id], sp_cost, mp_cost)
            uid = _fresh_uid(uid_ref, used_uids, uid_hint)
            built = StructureState(
                creation_id=str(uid), player=player_id, unit_type=unit_type, xy=op.xy,
                hp=rules.full_hp(unit_type, False), upgraded=False, age=0,
                paid_sp=rules.total_paid_sp(unit_type, False), engine_uid=uid,
            )
            by_xy[op.xy] = built
            result.append(built)
            diagnostics["accepted"].append({**entry, "type": unit_type, "uid": uid})
            continue

        current = by_xy.get(op.xy)
        if current is None or current.player != player_id or not home_buildable(player_id, op.xy):
            diagnostics["rejected"].append({**entry, "reason": "not_own_structure"})
            continue
        if op.kind == "upgrade":
            if current.upgraded or not rules.has_upgrade(current.unit_type):
                diagnostics["rejected"].append({**entry, "reason": "not_upgradeable"})
                continue
            sp_cost, mp_cost = rules.upgrade_sp_cost(current.unit_type), rules.upgrade_mp_cost(current.unit_type)
            if not _available(players[player_id], sp_cost, mp_cost):
                diagnostics["rejected"].append({**entry, "reason": "unaffordable"})
                continue
            _spend(players[player_id], sp_cost, mp_cost)
            hp_delta = rules.full_hp(current.unit_type, True) - rules.full_hp(current.unit_type, False)
            base_paid = current.paid_sp if current.paid_sp > 0.0 else rules.total_paid_sp(current.unit_type, False)
            # Replay action-frame-0 shows an UPGRADE spawn with a fresh engine
            # uid, while the logical creation identity must remain stable.
            # Keep both facts: combat sees the fresh uid; callers retain the
            # same creation_id/age across the upgrade.
            upgraded_uid = _fresh_uid(uid_ref, used_uids, uid_hint)
            changed = replace(current, upgraded=True, hp=_f32(current.hp + hp_delta),
                              paid_sp=base_paid + sp_cost, engine_uid=upgraded_uid)
            by_xy[op.xy] = changed
            result[result.index(current)] = changed
            diagnostics["accepted"].append({**entry, "uid": upgraded_uid, "replaces_uid": current.engine_uid})
            continue
        # Removal is a mark, not a deletion.  Repeated marks retain the first
        # visible mark turn, matching replay reconstruction semantics.
        changed = current if current.removal_turn is not None else replace(current, removal_turn=turn)
        by_xy[op.xy] = changed
        result[result.index(current)] = changed
        diagnostics["accepted"].append({**entry, "uid": current.engine_uid})
    return result


def _apply_mobile_stream(
    player_id: int,
    action: FullAction,
    rules: ConfigAdapter,
    players: dict[int, list[float]],
    structures: Sequence[StructureState],
    uid_ref: list[int],
    used_uids: set[int],
    diagnostics: dict[str, list[dict[str, Any]]],
    uid_hints: Sequence[int | None] = (),
) -> list[_MobileState]:
    occupied = {item.xy for item in structures}
    legal_spawns = spawn_tiles(player_id)
    result: list[_MobileState] = []
    for order, op in enumerate(action.ordered_mobile()):
        uid_hint = uid_hints[order] if order < len(uid_hints) else None
        entry = {"player": player_id, "stream": "mobile", "order": order, "type": op.unit_type,
                 "xy": list(op.xy), "requested": op.count}
        if op.unit_type not in MOBILE_TYPES or op.xy not in legal_spawns or op.xy in occupied:
            diagnostics["rejected"].append({**entry, "reason": "illegal_mobile_spawn"})
            continue
        sp_cost, mp_cost = rules.build_sp_cost(op.unit_type), rules.build_mp_cost(op.unit_type)
        if sp_cost <= 0.0 and mp_cost <= 0.0:
            diagnostics["rejected"].append({**entry, "reason": "zero_cost_unit"})
            continue
        deployed = 0
        for _ in range(op.count):
            if not _available(players[player_id], sp_cost, mp_cost):
                break
            _spend(players[player_id], sp_cost, mp_cost)
            uid = _fresh_uid(uid_ref, used_uids, uid_hint if deployed == 0 else None)
            result.append(_MobileState(op.unit_type, op.xy, rules.full_hp(op.unit_type, False), player_id, uid))
            deployed += 1
        if deployed:
            diagnostics["accepted"].append({**entry, "count": deployed})
        if deployed != op.count:
            diagnostics["rejected"].append({**entry, "reason": "partially_unaffordable", "accepted": deployed})
    return result


def _sim_modules() -> tuple[Any, Any, Any]:
    """Import the existing compiled-core bridge only when a transition runs."""
    # Standalone uploads vendor the exact simulator under ``python-algo/simlib``;
    # source-tree development retains ``<repo>/sim`` as a compatibility fallback.
    # Prefer the package-relative copy so an extracted archive never reaches
    # outside its own root and therefore exercises the bytes that will deploy.
    candidates = (_ALGO_ROOT / "simlib", _REPO_ROOT / "sim")
    selected = next((path for path in candidates if (path / "compiled_core.py").is_file()), None)
    if selected is None:
        raise ModuleNotFoundError("hybrid_clean simulator bridge is not packaged")
    sim_dir = str(selected)
    if sim_dir not in sys.path:
        sys.path.insert(0, sim_dir)
    core = importlib.import_module("compiled_core")
    state_mod = importlib.import_module("state")
    pathfinder = importlib.import_module("pathfinder")
    return core, state_mod, pathfinder


def _to_sim_state(
    state: PublicState,
    structures: Sequence[StructureState],
    mobiles: Sequence[_MobileState],
    players: Mapping[int, Sequence[float]],
) -> Any:
    _core, state_mod, pathfinder = _sim_modules()
    sim_structures = [state_mod.Structure(
        xy=item.xy, type_idx=item.unit_type, upgraded=item.upgraded, hp=item.hp,
        uid=str(item.engine_uid), player=item.player, turn_start_removal=item.removal_turn,
    ) for item in structures]
    sim_mobiles = [state_mod.Mobile(
        xy=item.xy, type_idx=item.unit_type, hp=item.hp, shield=0.0, uid=str(item.engine_uid),
        player=item.player, spawn_xy=item.xy, target_edge=pathfinder.target_edge_for_spawn(*item.xy),
    ) for item in mobiles]
    sim_structures.sort(key=lambda item: item.iuid)
    sim_mobiles.sort(key=lambda item: item.iuid)
    sim_state = state_mod.State(
        turn=state.turn,
        p1=state_mod.Player(hp=players[1][0], sp=players[1][1], mp=players[1][2]),
        p2=state_mod.Player(hp=players[2][0], sp=players[2][1], mp=players[2][2]),
        structures=sim_structures, mobiles=sim_mobiles,
    )
    sim_state._trusted_core_input = True
    return sim_state


def _next_public_state(
    pre_state: PublicState,
    post: Any,
    pre_action_structures: Sequence[StructureState],
    rules: ConfigAdapter,
    next_uid: int,
    history_event: HistoryEvent,
) -> PublicState:
    by_uid = {item.engine_uid: item for item in pre_action_structures if item.engine_uid is not None}
    by_pos = {(item.player, item.xy): item for item in pre_action_structures}
    structures: list[StructureState] = []
    for ordinal, raw in enumerate(getattr(post, "structures", ())):
        try:
            uid = int(getattr(raw, "uid", ordinal + 1))
        except (TypeError, ValueError, OverflowError):
            uid = ordinal + 1
        prior = by_uid.get(uid) or by_pos.get((int(getattr(raw, "player", 0)), tuple(getattr(raw, "xy", ()))) )
        unit_type = int(getattr(raw, "type_idx", prior.unit_type if prior else 0))
        player = int(getattr(raw, "player", prior.player if prior else 1))
        xy = tuple(getattr(raw, "xy", prior.xy if prior else (0, 0)))
        upgraded = bool(getattr(raw, "upgraded", prior.upgraded if prior else False))
        if prior is None:
            prior = StructureState(str(uid), player, unit_type, xy, 0.0, upgraded=upgraded,
                                   paid_sp=rules.total_paid_sp(unit_type, upgraded), engine_uid=uid)
        structures.append(StructureState(
            creation_id=prior.creation_id, player=player, unit_type=unit_type, xy=(int(xy[0]), int(xy[1])),
            hp=_finite(getattr(raw, "hp", 0.0)), upgraded=upgraded, age=prior.age + 1,
            removal_turn=prior.removal_turn, paid_sp=prior.paid_sp, engine_uid=uid,
        ))

    # The action phase has no turn-start income.  Move to the next deploy state
    # only after exact action resolution, using cfg-driven restore economy.
    # A support built this turn is present here and therefore first generates
    # on this next restore; a support removed/destroyed during action is not.
    next_turn = pre_state.turn + 1

    # The compiled action core performs removals that are already due in its
    # current action phase.  A mark made by this turn's deploy becomes due at
    # the following restore, however; replay action0 → next-deploy snapshots
    # prove that the refund/absence is visible there.  Settle only survivors
    # still present after the exact action phase, so no refund is duplicated.
    deferred_refund = {1: 0.0, 2: 0.0}
    retained: list[StructureState] = []
    for item in structures:
        stat = rules.stat(item.unit_type, item.upgraded)
        if item.removal_turn is None or item.removal_turn + stat.turns_to_remove > next_turn:
            retained.append(item)
            continue
        maximum = rules.full_hp(item.unit_type, item.upgraded)
        hp_fraction = max(0.0, item.hp / maximum) if maximum > 0.0 else 0.0
        invested = item.paid_sp if item.paid_sp > 0.0 else stat.cost_sp
        deferred_refund[item.player] = _round01_half_up(
            deferred_refund[item.player] + invested * hp_fraction * stat.refund_pct
        )
    structures = retained

    def restore(player: int, raw_player: Any) -> tuple[float, float]:
        # JAR order at the public deploy boundary is base restore, then the
        # InvestmentSystem's live supports, then removals that become due for
        # the following build phase.  PlayerStats rounds after *each* mutator;
        # keeping those calls separate matters for fractional cfg fuzz cases.
        sp = _round01_half_up(_finite(getattr(raw_player, "sp", 0.0)) + rules.sp_per_round)
        mp = rules.project_mp(_finite(getattr(raw_player, "mp", 0.0)), pre_state.turn, 1)
        for item in structures:
            if item.player != player:
                continue
            stat = rules.stat(item.unit_type, item.upgraded)
            if stat.generates_sp:
                sp = _round01_half_up(sp + stat.generates_sp)
            if stat.generates_mp:
                # InvestmentSystem calls addToFood(float), not the capped
                # overload: a cfg resource generator may legitimately exceed
                # the base-food cap after that capped restore.
                mp = _round01_half_up(mp + stat.generates_mp)
        sp = _round01_half_up(sp + deferred_refund[player])
        return sp, mp

    p1_sp, p1_mp = restore(1, post.p1)
    p2_sp, p2_mp = restore(2, post.p2)
    return PublicState(
        turn=next_turn,
        p1=PlayerState(_finite(getattr(post.p1, "hp", 0.0)), p1_sp, p1_mp),
        p2=PlayerState(_finite(getattr(post.p2, "hp", 0.0)), p2_sp, p2_mp),
        structures=tuple(structures), history=pre_state.history + (history_event,),
        history_limit=pre_state.history_limit, next_uid=next_uid,
    )


def resolve_joint(
    state: PublicState,
    action_p1: FullAction | Mapping[str, Any] | Any,
    action_p2: FullAction | Mapping[str, Any] | Any,
    cfg: Any,
    *,
    max_frames: int = 200,
    terminal_policy: TerminalPolicy | None = None,
    turn_cap: int | None = None,
    terminal_context: Mapping[str, Any] | None = None,
    economy_restore_rule: str | None = None,
    replay_metadata: ReplayJointMetadata | None = None,
) -> Transition:
    """Commit and resolve complete P1/P2 actions symmetrically.

    The only fixed cross-player ordering is the engine protocol: P1 stationary,
    P2 stationary, P1 mobile, P2 mobile.  No candidate/action for either player
    is inspected until this call receives both complete values.
    """
    if not isinstance(state, PublicState):
        raise TypeError("resolve_joint requires PublicState")
    action1 = action_p1 if isinstance(action_p1, FullAction) else action_from_record(action_p1, actor=1)
    action2 = action_p2 if isinstance(action_p2, FullAction) else action_from_record(action_p2, actor=2)
    p1_hash, p2_hash = action_hash(action1, 1), action_hash(action2, 2)
    if not state.identity_complete:
        return Transition(None, None, None, "identity_unavailable", False, False, "unavailable", p1_hash, p2_hash,
                          diagnostics={"error": "exact action resolution requires complete engine structure ids"})
    try:
        rules = config_adapter(cfg, economy_restore_rule=economy_restore_rule)
    except Exception as exc:
        _rethrow_control_flow(exc)
        return Transition(None, None, None, "config_unavailable", False, False, "unavailable", p1_hash, p2_hash,
                          diagnostics={"error": f"config: {type(exc).__name__}: {exc}"})
    if rules.economy_restore_rule not in {"legacy", "round_start"}:
        return Transition(None, None, None, "economy_rule_unavailable", False, False, "unavailable", p1_hash, p2_hash,
                          diagnostics={"error": "cfg must declare economyRestoreRule or replay provenance"})

    players: dict[int, list[float]] = {
        1: [state.p1.hp, state.p1.sp, state.p1.mp],
        2: [state.p2.hp, state.p2.sp, state.p2.mp],
    }
    structures = list(state.structures)
    used_uids = {item.engine_uid for item in structures if item.engine_uid is not None}
    try:
        p1_stationary_uids, p2_stationary_uids, p1_mobile_uids, p2_mobile_uids = _replay_uid_hints(
            replay_metadata, action1, action2, existing_uids=used_uids,
        )
    except ValueError as exc:
        return Transition(None, None, None, "replay_metadata_invalid", False, False, "unavailable", p1_hash, p2_hash,
                          diagnostics={"error": str(exc)})
    uid_ref = [max(state.next_uid, max(used_uids, default=0) + 1)]
    diagnostics: dict[str, list[dict[str, Any]]] = {"accepted": [], "rejected": []}

    # Fixed engine stream order is intentionally visible here.
    structures = _apply_stationary_stream(1, action1, state.turn, rules, players, structures, uid_ref, used_uids,
                                          diagnostics, p1_stationary_uids)
    structures = _apply_stationary_stream(2, action2, state.turn, rules, players, structures, uid_ref, used_uids,
                                          diagnostics, p2_stationary_uids)
    mobiles = _apply_mobile_stream(1, action1, rules, players, structures, uid_ref, used_uids, diagnostics,
                                   p1_mobile_uids)
    mobiles.extend(_apply_mobile_stream(2, action2, rules, players, structures, uid_ref, used_uids, diagnostics,
                                        p2_mobile_uids))

    try:
        sim_state = _to_sim_state(state, structures, mobiles, players)
        core, _state_mod, _pathfinder = _sim_modules()
        # This is the existing three-tier bridge (installed Rust -> bundled
        # abi3 object -> validated Python simulator); safe=True also protects a
        # single core panic by routing that call to the Python fallback.
        post, raw_summary, meta = core.simulate_action_phase_rs(
            sim_state, rules, max_frames=max(1, int(max_frames)), trace=False, safe=True,
        )
    except Exception as exc:
        _rethrow_control_flow(exc)
        return Transition(None, None, None, "action_phase_unavailable", False, False, "unavailable", p1_hash, p2_hash,
                          diagnostics={"accepted": diagnostics["accepted"], "rejected": diagnostics["rejected"],
                                       "error": f"action phase: {type(exc).__name__}: {exc}"})

    summary = ActionPhaseSummary.from_mapping(raw_summary)
    phase_complete = (not getattr(post, "mobiles", ())) or getattr(post.p1, "hp", 0.0) <= 0.0 or getattr(post.p2, "hp", 0.0) <= 0.0
    history_event = HistoryEvent(
        turn=state.turn,
        kind="joint_action_resolved",
        payload={
            "p1_action_hash": p1_hash, "p2_action_hash": p2_hash,
            "summary": summary.as_dict(), "accepted": diagnostics["accepted"],
        },
    )
    candidate = _next_public_state(state, post, structures, rules, uid_ref[0], history_event) if phase_complete else None
    backend = str((meta or {}).get("backend", "unknown")) if isinstance(meta, Mapping) else "unknown"
    if not phase_complete:
        return Transition(None, summary, None, "action_phase_frame_limit", False, False, backend, p1_hash, p2_hash,
                          diagnostics={"accepted": diagnostics["accepted"], "rejected": diagnostics["rejected"],
                                       "max_frames": int(max_frames)})

    policy = terminal_policy or NoGuessTerminalPolicy()
    resolution = policy.resolve(candidate, turn_cap=turn_cap, context=terminal_context)
    if resolution.is_terminal:
        return Transition(None, summary, resolution.utility_p1, resolution.reason, resolution.complete,
                          True, backend, p1_hash, p2_hash,
                          diagnostics={"accepted": diagnostics["accepted"], "rejected": diagnostics["rejected"]})
    return Transition(candidate, summary, None, None, True, True, backend, p1_hash, p2_hash,
                      diagnostics={"accepted": diagnostics["accepted"], "rejected": diagnostics["rejected"]})


def resolve_replay_joint(
    state: PublicState,
    action_p1: FullAction | Mapping[str, Any] | Any,
    action_p2: FullAction | Mapping[str, Any] | Any,
    cfg: Any,
    replay_metadata: ReplayJointMetadata,
    **kwargs: Any,
) -> Transition:
    """Resolve a captured replay turn with explicit server-id provenance.

    This is deliberately separate from the normal search-facing call.  Replay
    ids affect engine target ordering but are not player choices, so they do
    not enter canonical action bytes or normal NodeArena transitions.
    """
    if not isinstance(replay_metadata, ReplayJointMetadata):
        raise TypeError("resolve_replay_joint requires ReplayJointMetadata")
    return resolve_joint(state, action_p1, action_p2, cfg, replay_metadata=replay_metadata, **kwargs)
