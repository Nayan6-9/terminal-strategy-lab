"""Deterministic, config-driven tactics for a Terminal bot.

This module deliberately contains only bounded procedural rules.  It receives a
live board snapshot, official-path summaries, and public action-frame events;
it does not import an evaluator, a simulator, or a model.
"""
from __future__ import annotations

import math
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Deque, Dict, Mapping, Sequence, Set, Tuple


BOARD_SIZE = 28
HALF_BOARD = BOARD_SIZE // 2
LANES = ("left", "center", "right")
CORNER_CELLS = {
    "left": ((0, 13), (1, 12)),
    "right": ((27, 13), (26, 12)),
}


def finite(value, default=0.0, lower=None, upper=None):
    """Read a hostile config/state number without propagating NaN or infinity."""
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        result = float(default)
    if not math.isfinite(result):
        result = float(default)
    if lower is not None:
        result = max(float(lower), result)
    if upper is not None:
        result = min(float(upper), result)
    return result


def rotate(point):
    return BOARD_SIZE - 1 - int(point[0]), BOARD_SIZE - 1 - int(point[1])


def canonical(point, player):
    """Put an action-frame point in the spawning player's lower-board frame."""
    point = int(point[0]), int(point[1])
    return point if int(player) == 1 else rotate(point)


def lane_of(point):
    x = int(point[0])
    if x <= 9:
        return "left"
    if x >= 18:
        return "right"
    return "center"


def launch_identity(point):
    """Canonical, exact mobile launch identity used by routes and waves.

    A route's exit lane is not a launch identity: two legal edge cells can
    share an exit lane while having materially different paths.  Action-frame
    spawn points are canonicalized before reaching this helper, so an exact
    ``(x, y)`` tuple is stable for both the runtime route query and feedback.
    """
    return int(point[0]), int(point[1])


def own_arena(point):
    x, y = int(point[0]), int(point[1])
    return 0 <= y < HALF_BOARD and 13 - y <= x <= 14 + y


def mobile_edge(point):
    x, y = int(point[0]), int(point[1])
    return own_arena((x, y)) and (x + y == 13 or x - y == 14)


@dataclass(frozen=True)
class UnitSpec:
    shorthand: str
    sp_cost: float
    mp_cost: float
    upgrade_sp: float
    upgrade_mp: float
    health: float
    attack_range: float
    damage_mobile: float
    damage_structure: float
    shield_range: float
    shield_per_unit: float
    upgrade_range: float
    upgrade_damage_mobile: float
    upgrade_health: float

    @classmethod
    def from_raw(cls, raw):
        raw = raw if isinstance(raw, Mapping) else {}
        upgrade = raw.get("upgrade", {})
        upgrade = upgrade if isinstance(upgrade, Mapping) else {}
        sp = finite(raw.get("cost1"), 0.0, lower=0.0)
        mp = finite(raw.get("cost2"), 0.0, lower=0.0)
        return cls(
            str(raw.get("shorthand", "") or ""), sp, mp,
            finite(upgrade.get("cost1"), 0.0, lower=0.0),
            finite(upgrade.get("cost2"), 0.0, lower=0.0),
            finite(raw.get("startHealth"), 0.0, lower=0.0),
            finite(raw.get("attackRange"), 0.0, lower=0.0),
            finite(raw.get("attackDamageWalker"), 0.0, lower=0.0),
            finite(raw.get("attackDamageTower"), 0.0, lower=0.0),
            finite(raw.get("shieldRange"), 0.0, lower=0.0),
            finite(raw.get("shieldPerUnit"), 0.0, lower=0.0),
            finite(upgrade.get("attackRange", raw.get("attackRange")), 0.0, lower=0.0),
            finite(upgrade.get("attackDamageWalker", raw.get("attackDamageWalker")),
                   0.0, lower=0.0),
            finite(upgrade.get("startHealth", raw.get("startHealth")), 0.0, lower=0.0),
        )


@dataclass(frozen=True)
class PolicyConfig:
    wall: UnitSpec
    support: UnitSpec
    turret: UnitSpec
    scout: UnitSpec
    demolisher: UnitSpec
    interceptor: UnitSpec
    soft_seconds: float
    hard_seconds: float
    budget_seconds: float
    hit_radius: float
    valid: bool

    @classmethod
    def from_raw(cls, raw):
        raw = raw if isinstance(raw, Mapping) else {}
        units = raw.get("unitInformation", ())
        units = units if isinstance(units, (list, tuple)) else ()
        specs = [UnitSpec.from_raw(units[i] if i < len(units) else {}) for i in range(6)]
        timing = raw.get("timingAndReplay", {})
        timing = timing if isinstance(timing, Mapping) else {}
        soft = finite(timing.get("waitTimeBotSoft"), 5000, lower=50.0) / 1000.0
        hard = finite(timing.get("waitTimeBotMax"), 35000, lower=100.0) / 1000.0
        budget = max(0.03, min(2.0, soft * 0.45, hard - 0.75))
        valid = len(units) >= 6 and all(item.shorthand for item in specs)
        first = units[0] if units and isinstance(units[0], Mapping) else {}
        hit_radius = finite(first.get("getHitRadius"), 0.0, lower=0.0)
        return cls(*(specs + [soft, hard, budget, hit_radius, valid]))

    def unit_for_index(self, index):
        return (self.scout, self.demolisher, self.interceptor)[int(index) - 3] \
            if int(index) in (3, 4, 5) else None


@dataclass(frozen=True)
class UnitView:
    unit: str
    owner: int
    x: int
    y: int
    hp: float
    upgraded: bool
    stationary: bool
    attack_range: float
    damage_mobile: float


@dataclass(frozen=True)
class RouteView:
    x: int
    y: int
    lane: str
    path_length: int
    damage_exposure: float
    enemy_turrets: int
    reachable_structures: int

    @property
    def reachable(self):
        return self.path_length > 1

    @property
    def risk(self):
        return self.damage_exposure / max(1, self.path_length)


@dataclass(frozen=True)
class BoardSnapshot:
    turn: int
    my_hp: float
    enemy_hp: float
    my_sp: float
    my_mp: float
    enemy_sp: float
    enemy_mp: float
    units: Tuple[UnitView, ...]
    routes: Tuple[RouteView, ...] = ()

    def own_stationary(self):
        return tuple(item for item in self.units if item.owner == 0 and item.stationary)

    def enemy_stationary(self):
        return tuple(item for item in self.units if item.owner == 1 and item.stationary)


@dataclass(frozen=True)
class WaveOutcome:
    turn: int
    player: int
    unit: str
    launch: Tuple[int, int]
    count: int
    breaches: int

    @property
    def lane(self):
        """Compatibility view for broad defensive placement only.

        Never use this lossy value to select or gate an offensive launch.
        """
        return lane_of(self.launch)


@dataclass
class _PendingWave:
    turn: int
    player: int
    unit: str
    launch: Tuple[int, int]
    ids: Set[str] = field(default_factory=set)
    breaches: Set[str] = field(default_factory=set)


@dataclass
class PublicBook:
    """Small, reset-per-game ledger made only from public action frames."""
    own: Dict[Tuple[str, Tuple[int, int]], Deque[WaveOutcome]] = field(default_factory=dict)
    enemy: Deque[WaveOutcome] = field(default_factory=lambda: deque(maxlen=16))
    # Defender-side exact corner/edge coordinate plus the observed attacker
    # type.  ``unknown`` is retained rather than guessed when a malformed
    # frame lacks the corresponding spawn event.
    incoming_breaches: Deque[Tuple[int, Tuple[int, int], str]] = field(
        default_factory=lambda: deque(maxlen=24))
    _pending: Dict[Tuple[int, int, str, Tuple[int, int]], _PendingWave] = field(default_factory=dict)
    _unit_lookup: Dict[Tuple[int, str], Tuple[int, int, str, Tuple[int, int]]] = field(default_factory=dict)
    _seen_breaches: Set[Tuple[int, str]] = field(default_factory=set)

    def observe_board(self, snapshot):
        self._finalize_before(snapshot.turn)

    def _finalize_before(self, turn):
        for key in [key for key in self._pending if key[0] < int(turn)]:
            pending = self._pending.pop(key)
            result = WaveOutcome(pending.turn, pending.player, pending.unit, pending.launch,
                                 len(pending.ids), len(pending.breaches))
            if pending.player == 1:
                self.own.setdefault((pending.unit, pending.launch), deque(maxlen=5)).append(result)
            else:
                self.enemy.append(result)
            for uid in pending.ids:
                self._unit_lookup.pop((pending.turn, uid), None)
        self._seen_breaches = {item for item in self._seen_breaches if item[0] >= int(turn) - 1}

    def observe_action_frame(self, frame, cfg):
        if not isinstance(frame, Mapping):
            return
        info = frame.get("turnInfo", ())
        if not isinstance(info, Sequence) or len(info) < 2:
            return
        try:
            turn = int(info[1])
        except (TypeError, ValueError, OverflowError):
            return
        self._finalize_before(turn)
        events = frame.get("events", {})
        events = events if isinstance(events, Mapping) else {}
        for event in events.get("spawn", ()):
            if not isinstance(event, Sequence) or len(event) < 4:
                continue
            try:
                xy, kind, uid, player = event[:4]
                player, kind = int(player), int(kind)
                spec = cfg.unit_for_index(kind)
                point = canonical(xy, player)
            except (TypeError, ValueError, IndexError, OverflowError):
                continue
            if spec is None or player not in (1, 2):
                continue
            launch = launch_identity(point)
            key = (turn, player, spec.shorthand, launch)
            wave = self._pending.setdefault(key, _PendingWave(turn, player, spec.shorthand, launch))
            uid = str(uid)
            wave.ids.add(uid)
            self._unit_lookup[(turn, uid)] = key
        for event in events.get("breach", ()):
            if not isinstance(event, Sequence) or len(event) < 5:
                continue
            try:
                xy, _value, _unused, uid, player = event[:5]
                player, uid = int(player), str(uid)
            except (TypeError, ValueError, IndexError, OverflowError):
                continue
            if (turn, uid) in self._seen_breaches:
                continue
            self._seen_breaches.add((turn, uid))
            key = self._unit_lookup.get((turn, uid))
            if key:
                self._pending[key].breaches.add(uid)
            if player == 2:
                try:
                    point = launch_identity(xy)
                except (TypeError, ValueError, IndexError):
                    continue
                attacker = key[2] if key else "unknown"
                self.incoming_breaches.append((turn, point, attacker))

    def failure_streak(self, unit, launch):
        streak = 0
        for item in reversed(self.own.get((unit, launch_identity(launch)), ())):
            if item.count <= 0 or item.breaches:
                break
            streak += 1
        return streak

    def success_rate(self, unit, launch):
        sent = breached = 0
        for item in self.own.get((unit, launch_identity(launch)), ()):
            sent += item.count
            breached += item.breaches
        return (float(breached) / sent) if sent else None

    def breach_pressure(self, turn, lane):
        cells = CORNER_CELLS.get(str(lane), ())
        return sum(1 for seen_turn, point, _attacker in self.incoming_breaches
                   if point in cells and int(turn) - seen_turn <= 8)

    def corner_pressure_types(self, turn, side):
        """The unresolved exact-corner breach types retained for auditability."""
        cells = CORNER_CELLS.get(str(side), ())
        return tuple(attacker for seen_turn, point, attacker in self.incoming_breaches
                     if point in cells and int(turn) - seen_turn <= 8)

    def large_enemy_wave(self, turn, threshold):
        candidates = [item for item in self.enemy
                      if int(turn) - item.turn <= 3 and item.count >= threshold]
        return max(candidates, key=lambda item: (item.count, item.turn, item.lane)) if candidates else None


@dataclass(frozen=True)
class PlanAction:
    kind: str
    unit: str
    x: int
    y: int
    count: int = 1


@dataclass(frozen=True)
class ToolReport:
    name: str
    label: str
    reasons: Tuple[str, ...]


@dataclass(frozen=True)
class Decision:
    label: str
    reasons: Tuple[str, ...]
    actions: Tuple[PlanAction, ...]
    tool_trace: Tuple[ToolReport, ...] = ()

    def telemetry(self):
        actions = ",".join("%s:%s@%s,%s*%s" %
                           (item.kind, item.unit, item.x, item.y, item.count)
                           for item in self.actions) or "hold"
        return "policy=%s tools=%s actions=%s" % (
            self.label, ",".join(item.label for item in self.tool_trace), actions)


class Planner:
    """Config-priced, bounded legality ledger; engine validation remains final."""
    def __init__(self, snapshot, cfg, maximum_actions=16):
        self.cfg = cfg
        self.sp = finite(snapshot.my_sp, 0.0, lower=0.0)
        self.mp = finite(snapshot.my_mp, 0.0, lower=0.0)
        self.cells = {(item.x, item.y): item.unit for item in snapshot.own_stationary()}
        self.upgraded = {(item.x, item.y): bool(item.upgraded) for item in snapshot.own_stationary()}
        self.actions = []
        self.maximum_actions = int(maximum_actions)

    def _room(self):
        return len(self.actions) < self.maximum_actions

    def build(self, spec, point):
        x, y = int(point[0]), int(point[1])
        if (not self._room() or not spec.shorthand or spec.sp_cost <= 0.0 or not own_arena((x, y))
                or (x, y) in self.cells or self.sp + 1e-9 < spec.sp_cost):
            return False
        self.sp -= spec.sp_cost
        self.cells[(x, y)] = spec.shorthand
        self.upgraded[(x, y)] = False
        self.actions.append(PlanAction("build", spec.shorthand, x, y))
        return True

    def upgrade(self, spec, point):
        x, y = int(point[0]), int(point[1])
        if (not self._room() or self.cells.get((x, y)) != spec.shorthand
                or self.upgraded.get((x, y), False)
                or (spec.upgrade_sp <= 0.0 and spec.upgrade_mp <= 0.0)
                or self.sp + 1e-9 < spec.upgrade_sp or self.mp + 1e-9 < spec.upgrade_mp):
            return False
        self.sp -= spec.upgrade_sp
        self.mp -= spec.upgrade_mp
        self.upgraded[(x, y)] = True
        self.actions.append(PlanAction("upgrade", "", x, y))
        return True

    def deploy(self, spec, point, wanted):
        x, y = int(point[0]), int(point[1])
        if (not self._room() or not spec.shorthand or spec.mp_cost <= 0.0
                or not mobile_edge((x, y)) or (x, y) in self.cells or int(wanted) <= 0):
            return 0
        count = min(int(wanted), 24, int((self.mp + 1e-9) // spec.mp_cost))
        if count <= 0:
            return 0
        self.mp -= count * spec.mp_cost
        self.actions.append(PlanAction("deploy", spec.shorthand, x, y, count))
        return count


@dataclass(frozen=True)
class CornerStatus:
    side: str
    walls: int
    coverage: int
    dps: float


def _distance(a, b):
    return math.hypot(int(a[0]) - int(b[0]), int(a[1]) - int(b[1]))


def corner_status(snapshot, cfg, side, cells=None, upgraded=None):
    cells = cells if cells is not None else {(item.x, item.y): item.unit for item in snapshot.own_stationary()}
    upgraded = upgraded if upgraded is not None else {(item.x, item.y): item.upgraded for item in snapshot.own_stationary()}
    targets = CORNER_CELLS[side]
    walls = coverage = 0
    dps = 0.0
    for point, unit in cells.items():
        if unit == cfg.wall.shorthand and point in targets:
            walls += 1
        if unit != cfg.turret.shorthand:
            continue
        is_upgraded = bool(upgraded.get(point, False))
        attack_range = cfg.turret.upgrade_range if is_upgraded else cfg.turret.attack_range
        damage = cfg.turret.upgrade_damage_mobile if is_upgraded else cfg.turret.damage_mobile
        if min(_distance(point, target) for target in targets) <= attack_range + 1e-9:
            coverage += 1
            dps += damage
    return CornerStatus(side, walls, coverage, dps)


def _corner_turret_cells(side):
    right = ((24, 12), (25, 11), (23, 11), (24, 10), (26, 10))
    return right if side == "right" else tuple((27 - x, y) for x, y in right)


def _corner_wall_cells(side):
    return CORNER_CELLS[side]


def _center_turret_cells():
    return ((13, 11), (14, 11), (11, 10), (16, 10))


class TacticTools:
    """Audited deterministic tool API used by both runtime controllers."""
    def __init__(self, cfg):
        self.cfg = cfg

    def opening(self, snapshot, planner):
        """Choose a deterministic sparse opening from the live public state.

        The profiles deliberately differ in geometry and in the resource they
        preserve.  This is not a random opening selector and it never replays
        a single coordinate script regardless of the board/configuration.
        """
        if snapshot.turn > 2:
            return ToolReport("opening", "opening-skipped", ("late-turn",))
        before = len(planner.actions)
        turret_cost = max(self.cfg.turret.sp_cost, 1.0)
        # Configuration range, current board pressure/resources, and available
        # SP select materially different programs.  Each keeps all known
        # launch cells open and lets engine legality remain the final check.
        if planner.sp < 2.0 * turret_cost:
            profile = "bootstrap-center"
            turrets, walls = ((13, 11), (14, 11)), ()
        elif snapshot.enemy_mp > snapshot.my_mp:
            profile = "mobile-threat-corners"
            turrets, walls = ((3, 12), (24, 12), (11, 10)), ((0, 13), (27, 13))
        elif snapshot.enemy_sp > snapshot.my_sp:
            profile = "structure-threat-corners"
            turrets, walls = ((3, 12), (24, 12)), ((1, 12), (26, 12), (0, 13), (27, 13))
        elif self.cfg.turret.attack_range >= 4.0:
            profile = "wide-range-center"
            turrets, walls = ((11, 10), (16, 10), (3, 12), (24, 12)), ()
        else:
            profile = "short-range-paired-corners"
            turrets, walls = ((2, 11), (25, 11), (13, 11), (14, 11)), ((0, 13), (27, 13))
        for point in turrets:
            planner.build(self.cfg.turret, point)
        for point in walls:
            planner.build(self.cfg.wall, point)
        return ToolReport("opening", "opening-" + profile,
                          ("actions=%d" % (len(planner.actions) - before),
                           "central-launch-open", "profile=" + profile))

    def lane_analysis(self, snapshot, book):
        routes = [item for item in snapshot.routes if item.reachable]
        if not routes:
            return ToolReport("lane_analysis", "no-reachable-route", ("routes=0",)), None
        baseline = min(item.damage_exposure for item in routes)
        # This allowance is configured in unit HP rather than a fixed damage
        # value. It admits only paths close to the current best path.
        allowance = max(self.cfg.scout.health, self.cfg.turret.damage_mobile)
        eligible = []
        for route in routes:
            launch = launch_identity((route.x, route.y))
            failure = book.failure_streak(self.cfg.scout.shorthand, launch)
            control = book.success_rate(self.cfg.scout.shorthand, launch)
            low_damage = route.damage_exposure <= baseline + allowance + 1e-9
            # A first probe must itself be survivable under the live stats;
            # later pressure can also be justified by a realized breach.
            direct_control = route.damage_exposure <= max(self.cfg.scout.health,
                                                           self.cfg.turret.damage_mobile) * 2.0
            credible = (control is not None and control > 0.0) or direct_control
            if low_damage and credible and failure < 2:
                # The complete scalar key prevents a tied RouteView from ever
                # reaching tuple comparison (a first-turn live crash).
                eligible.append((route.damage_exposure, failure, route.path_length,
                                 launch[1], launch[0], route))
        selected = min(eligible, key=lambda item: item[:-1])[-1] if eligible else None
        reason = "base=%.1f eligible=%d" % (baseline, len(eligible))
        return ToolReport("lane_analysis", "low-damage-route" if selected else "attack-gated", (reason,)), selected

    def repair(self, snapshot, book, planner):
        scores = []
        for side in ("left", "right"):
            status = corner_status(snapshot, self.cfg, side, planner.cells, planner.upgraded)
            # On equal pressure, repair the materially weaker geometry first;
            # a remaining exact tie alternates deterministically by turn so a
            # symmetric state cannot silently freeze on the right corner.
            tie = 1 if ((snapshot.turn + (1 if snapshot.enemy_mp > snapshot.my_mp else 0)) % 2 == 0
                        and side == "left") else 0
            scores.append((book.breach_pressure(snapshot.turn, side), -status.coverage,
                           -status.walls, -status.dps, tie, side))
        wave = book.large_enemy_wave(snapshot.turn, self._large_wave_threshold())
        if wave and wave.lane in ("left", "right"):
            status = corner_status(snapshot, self.cfg, wave.lane, planner.cells, planner.upgraded)
            scores.append((1, -status.coverage, -status.walls, -status.dps, 0, wave.lane))
        pressure, _coverage, _walls, _dps, _tie, side = max(scores)
        status = corner_status(snapshot, self.cfg, side, planner.cells, planner.upgraded)
        needs_repair = pressure > 0 or status.coverage < 2 or status.walls < 2
        if not needs_repair:
            return ToolReport("repair", "corner-stable", ("side=%s" % side,))
        start = len(planner.actions)
        # Repair is bounded and restores damage coverage before wall health.
        for point in _corner_turret_cells(side):
            status = corner_status(snapshot, self.cfg, side, planner.cells, planner.upgraded)
            if status.coverage >= 3 or len(planner.actions) - start >= 5:
                break
            planner.build(self.cfg.turret, point)
        for point in _corner_turret_cells(side):
            if len(planner.actions) - start >= 6:
                break
            if planner.cells.get(point) != self.cfg.turret.shorthand:
                continue
            # A turret upgrade is valid only when its live upgrade range still
            # covers the protected corner and supplies more mobile damage.
            # A range-reducing upgrade is useful only if it continues to
            # defend *both* cells that constitute the exact scoring corner.
            covers = all(_distance(point, target) <= self.cfg.turret.upgrade_range + 1e-9
                         for target in CORNER_CELLS[side])
            useful = self.cfg.turret.upgrade_damage_mobile > self.cfg.turret.damage_mobile
            if covers and useful:
                planner.upgrade(self.cfg.turret, point)
        for point in _corner_wall_cells(side):
            if len(planner.actions) - start >= 6:
                break
            planner.build(self.cfg.wall, point)
        return ToolReport("repair", "corner-%s-repair" % side,
                          ("pressure=%d" % pressure, "actions=%d" % (len(planner.actions) - start)))

    def wave_response(self, snapshot, book, planner):
        wave = book.large_enemy_wave(snapshot.turn, self._large_wave_threshold())
        if wave is None:
            return ToolReport("wave_response", "no-large-wave", ())
        # Interceptors are reserved for observed large mobile waves only.
        points = {"left": (8, 5), "right": (19, 5), "center": (13, 0)}
        count = min(4, int((planner.mp + 1e-9) // max(self.cfg.interceptor.mp_cost, 1.0)))
        sent = planner.deploy(self.cfg.interceptor, points.get(wave.lane, (13, 0)), count)
        return ToolReport("wave_response", "interceptor-screen" if sent else "wave-bank",
                          ("lane=%s" % wave.lane, "observed=%d" % wave.count, "sent=%d" % sent))

    def attack(self, snapshot, book, planner, route):
        if route is None:
            return ToolReport("attack", "attack-held", ("no-credible-route",))
        scout_cost = self.cfg.scout.mp_cost
        if scout_cost <= 0.0:
            return ToolReport("attack", "attack-held", ("scout-cost-invalid",))
        bank_target = self._scout_bank_target()
        affordable = int((planner.mp + 1e-9) // scout_cost)
        if snapshot.turn < 2 or affordable < bank_target:
            return ToolReport("attack", "bank-mp", ("need=%d have=%d" % (bank_target, affordable),))
        # Demolishers fire only on the official route when an actual enemy
        # structure lies in their live range somewhere along that route.
        demo_cost = self.cfg.demolisher.mp_cost
        launch = launch_identity((route.x, route.y))
        demo_failed = book.failure_streak(self.cfg.demolisher.shorthand, launch) >= 2
        demo_safe = route.damage_exposure <= max(self.cfg.demolisher.health,
                                                  self.cfg.turret.damage_mobile)
        if (route.reachable_structures > 0 and demo_cost > 0.0
                and int(planner.mp // demo_cost) >= 2 and demo_safe and not demo_failed):
            sent = planner.deploy(self.cfg.demolisher, (route.x, route.y),
                                  min(6, int(planner.mp // demo_cost)))
            return ToolReport("attack", "reachable-demolishers" if sent else "bank-mp",
                              ("launch=%s" % (launch,), "structures=%d" % route.reachable_structures))
        sent = planner.deploy(self.cfg.scout, (route.x, route.y), min(18, affordable))
        return ToolReport("attack", "scout-control" if sent else "bank-mp",
                          ("launch=%s" % (launch,), "risk=%.2f" % route.risk, "sent=%d" % sent))

    def bank(self, snapshot, book, planner):
        left = corner_status(snapshot, self.cfg, "left", planner.cells, planner.upgraded)
        right = corner_status(snapshot, self.cfg, "right", planner.cells, planner.upgraded)
        if left.coverage < 2 or right.coverage < 2 or left.walls < 2 or right.walls < 2:
            return ToolReport("bank", "sp-reserved-for-corners", ())
        unresolved = tuple(side for side in ("left", "right")
                           if book.breach_pressure(snapshot.turn, side) > 0)
        if unresolved:
            # Supports may not accumulate behind either exact corner while a
            # recent breach remains unresolved; repair gets the available SP.
            types = ",".join(
                "%s:%s" % (side, "/".join(book.corner_pressure_types(snapshot.turn, side)))
                for side in unresolved)
            return ToolReport("bank", "sp-reserved-for-corners",
                              ("unresolved-corners=" + types,))
        # Supports are useful only when their live shield stat is non-zero and
        # they do not substitute for an unresolved corner repair.
        if self.cfg.support.shield_per_unit > 0.0 and self.cfg.support.shield_range > 0.0:
            for point in ((10, 5), (17, 5)):
                if planner.build(self.cfg.support, point):
                    return ToolReport("bank", "productive-support", ("shield-live",))
        for point in _center_turret_cells():
            if planner.build(self.cfg.turret, point):
                return ToolReport("bank", "productive-center-turret", ())
        return ToolReport("bank", "bank-resources", ())

    def _large_wave_threshold(self):
        if self.cfg.interceptor.mp_cost <= 0.0:
            return 999999
        return max(6, int(math.ceil(4.0 * max(self.cfg.demolisher.mp_cost, self.cfg.scout.mp_cost)
                                    / self.cfg.interceptor.mp_cost)))

    def _scout_bank_target(self):
        if self.cfg.scout.mp_cost <= 0.0:
            return 999999
        return max(5, int(math.ceil(3.0 * max(self.cfg.demolisher.mp_cost, self.cfg.interceptor.mp_cost)
                                    / self.cfg.scout.mp_cost)))


class DirectPolicy:
    """Stateful direct entry controller with a fixed, auditable tool sequence."""
    def __init__(self, cfg):
        self.cfg = cfg
        self.book = PublicBook()
        self.tools = TacticTools(cfg)

    def observe_action_frame(self, frame):
        self.book.observe_action_frame(frame, self.cfg)

    def decide(self, snapshot, deadline=None):
        if deadline is not None and time.monotonic() >= deadline:
            return Decision("deadline-hold", ("deadline",), ())
        if not self.cfg.valid:
            return Decision("safe-hold", ("invalid-config",), ())
        self.book.observe_board(snapshot)
        planner = Planner(snapshot, self.cfg)
        trace = [self.tools.opening(snapshot, planner)]
        trace.append(self.tools.repair(snapshot, self.book, planner))
        trace.append(self.tools.wave_response(snapshot, self.book, planner))
        lane_report, route = self.tools.lane_analysis(snapshot, self.book)
        trace.append(lane_report)
        trace.append(self.tools.attack(snapshot, self.book, planner, route))
        trace.append(self.tools.bank(snapshot, self.book, planner))
        labels = tuple(item.label for item in trace if item.label not in ("opening-skipped", "corner-stable", "no-large-wave"))
        reasons = tuple(reason for item in trace for reason in item.reasons)
        return Decision("+".join(labels) or "bank-resources", reasons, tuple(planner.actions), tuple(trace))


def choose_policy(snapshot, cfg, book=None, deadline=None):
    """Stateless test helper; runtime callers should retain a ``DirectPolicy``."""
    policy = DirectPolicy(cfg)
    if book is not None:
        policy.book = book
    return policy.decide(snapshot, deadline)
