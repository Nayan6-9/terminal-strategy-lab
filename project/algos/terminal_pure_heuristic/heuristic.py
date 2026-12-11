"""Pure procedural policy primitives for the Terminal competition.

This module deliberately has no simulator, matrix solver, model, checkpoint, or
optimizer dependency.  It consumes only a public deploy snapshot and a bounded
ledger of public action-frame events, then emits legal, ordered build/deploy
intentions.  ``algo_strategy.py`` is the small runtime adapter that applies
those intentions through the official ``gamelib`` API.
"""
from __future__ import annotations

import math
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Deque, Dict, Mapping, Sequence, Set, Tuple


BOARD_SIZE = 28
HALF_BOARD = BOARD_SIZE // 2
RIGHT_CORNER = ((27, 13), (26, 12))
LEFT_CORNER = ((0, 13), (1, 12))


def finite(value, default=0.0, lower=None, upper=None):
    """Return a finite bounded float without trusting a hostile config/state."""
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        number = float(default)
    if not math.isfinite(number):
        number = float(default)
    if lower is not None:
        number = max(float(lower), number)
    if upper is not None:
        number = min(float(upper), number)
    return number


def rotate_point(point):
    """Rotate an absolute board point 180 degrees into the other player's frame."""
    return BOARD_SIZE - 1 - int(point[0]), BOARD_SIZE - 1 - int(point[1])


def canonical_point(point, player):
    """Express ``point`` on ``player``'s bottom-board coordinate system.

    Replay/action-frame players are one-indexed: P1 is already bottom-oriented
    for this process and P2 is rotated.  This gives the controller one symmetric
    lane vocabulary without assuming an opponent identity.
    """
    xy = int(point[0]), int(point[1])
    return xy if int(player) == 1 else rotate_point(xy)


def lane_for_point(point):
    x = int(point[0])
    if x <= 9:
        return "left"
    if x >= 18:
        return "right"
    return "center"


def in_own_arena(point):
    """Terminal's lower diamond, including legal mobile boundary cells."""
    x, y = int(point[0]), int(point[1])
    return 0 <= y < HALF_BOARD and 13 - y <= x <= 14 + y


def is_mobile_edge(point):
    x, y = int(point[0]), int(point[1])
    return in_own_arena(point) and (x + y == 13 or x - y == 14)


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
    upgrade_range: float
    upgrade_damage_mobile: float
    upgrade_health: float

    @classmethod
    def from_raw(cls, raw):
        raw = raw if isinstance(raw, Mapping) else {}
        upgrade = raw.get("upgrade", {})
        upgrade = upgrade if isinstance(upgrade, Mapping) else {}
        sp = finite(raw.get("cost1", 0.0), 0.0, lower=0.0)
        mp = finite(raw.get("cost2", 0.0), 0.0, lower=0.0)
        return cls(
            str(raw.get("shorthand", "") or ""),
            sp,
            mp,
            finite(upgrade.get("cost1", sp), sp, lower=0.0),
            finite(upgrade.get("cost2", mp), mp, lower=0.0),
            finite(raw.get("startHealth", 0.0), 0.0, lower=0.0),
            finite(raw.get("attackRange", 0.0), 0.0, lower=0.0),
            finite(raw.get("attackDamageWalker", 0.0), 0.0, lower=0.0),
            finite(upgrade.get("attackRange", raw.get("attackRange", 0.0)), 0.0, lower=0.0),
            finite(upgrade.get("attackDamageWalker", raw.get("attackDamageWalker", 0.0)),
                   0.0, lower=0.0),
            finite(upgrade.get("startHealth", raw.get("startHealth", 0.0)),
                   0.0, lower=0.0),
        )


@dataclass(frozen=True)
class PolicyConfig:
    wall: UnitSpec
    support: UnitSpec
    turret: UnitSpec
    scout: UnitSpec
    demolisher: UnitSpec
    interceptor: UnitSpec
    turn_budget_s: float
    hard_turn_s: float
    valid: bool

    @classmethod
    def from_raw(cls, raw):
        raw = raw if isinstance(raw, Mapping) else {}
        infos = raw.get("unitInformation", [])
        infos = infos if isinstance(infos, Sequence) else []
        specs = [UnitSpec.from_raw(infos[i] if i < len(infos) else {}) for i in range(6)]
        timing = raw.get("timingAndReplay", {})
        timing = timing if isinstance(timing, Mapping) else {}
        soft = finite(timing.get("waitTimeBotSoft", 5000), 5000, lower=50.0) / 1000.0
        hard = finite(timing.get("waitTimeBotMax", 35000), 35000, lower=50.0) / 1000.0
        # Preserve a full second before the engine's hard boundary and stay well
        # inside its normal soft boundary.  This policy is O(board cells), not a
        # license to use the full watchdog allowance.
        budget = min(3.0, soft * 0.55, max(0.05, hard - 1.0))
        valid = len(infos) >= 6 and all(spec.shorthand for spec in specs)
        return cls(*(specs + [max(0.05, budget), hard, valid]))

    def mobile_name(self, kind):
        return {3: self.scout.shorthand, 4: self.demolisher.shorthand,
                5: self.interceptor.shorthand}.get(int(kind), "")


@dataclass(frozen=True)
class RuleToggles:
    """Explicit evaluation-only switches; defaults are the packaged policy."""
    lane_memory: bool = True
    geometry: bool = True
    corner: bool = True
    screens: bool = True

    @classmethod
    def from_text(cls, text):
        disabled = {item.strip().lower() for item in str(text or "").split(",") if item.strip()}
        return cls("lane_memory" not in disabled,
                   "geometry" not in disabled,
                   "corner" not in disabled,
                   "screens" not in disabled)

    def label(self):
        return "lane=%d,geometry=%d,corner=%d,screen=%d" % (
            int(self.lane_memory), int(self.geometry), int(self.corner), int(self.screens))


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
class BoardSnapshot:
    turn: int
    my_hp: float
    enemy_hp: float
    my_sp: float
    my_mp: float
    enemy_sp: float
    enemy_mp: float
    units: Tuple[UnitView, ...]

    def own_stationary(self):
        return tuple(unit for unit in self.units if unit.owner == 0 and unit.stationary)

    def enemy_stationary(self):
        return tuple(unit for unit in self.units if unit.owner == 1 and unit.stationary)


@dataclass(frozen=True)
class Geometry:
    turret_band: bool
    turret_band_run: int
    turret_band_row: int
    enemy_turrets: int
    enemy_walls: int
    turrets_by_lane: Tuple[int, int, int]


def enemy_geometry(snapshot, cfg):
    """Detect public defense geometry, not an opponent signature.

    A continuous row of eight or more enemy turrets in their front half is a
    current-board kill-box predicate.  It gates only *exact apex* scouts; it is
    intentionally neither a global middle ban nor a player-specific router.
    """
    rows = {}
    turrets_by_lane = {"left": 0, "center": 0, "right": 0}
    turrets = 0
    walls = 0
    for unit in snapshot.enemy_stationary():
        if unit.unit == cfg.wall.shorthand:
            walls += 1
        if unit.unit != cfg.turret.shorthand:
            continue
        turrets += 1
        local_x, local_y = canonical_point((unit.x, unit.y), 2)
        turrets_by_lane[lane_for_point((local_x, local_y))] += 1
        if local_y >= 9:
            rows.setdefault(local_y, []).append(local_x)
    best_run, best_row = 0, -1
    for row, values in rows.items():
        previous = None
        run = 0
        for x in sorted(set(values)):
            run = run + 1 if previous is not None and x == previous + 1 else 1
            previous = x
            if run > best_run:
                best_run, best_row = run, row
    return Geometry(best_run >= 8, best_run, best_row, turrets, walls,
                    (turrets_by_lane["left"], turrets_by_lane["center"],
                     turrets_by_lane["right"]))


@dataclass(frozen=True)
class WaveOutcome:
    turn: int
    unit: str
    lane: str
    count: int
    breaches: int


@dataclass
class _PendingWave:
    turn: int
    player: int
    unit: str
    lane: str
    ids: Set[str] = field(default_factory=set)
    breaches: Set[str] = field(default_factory=set)


@dataclass
class PolicyMemory:
    """Bounded public within-game memory; it is deterministic and non-learning.

    Each deque is capped, is reset in ``on_game_start``, and is populated solely
    from observed board/action frames.  There is no replay database, parameter
    update, reward fitting, or cross-game persistence.
    """
    own_history: Dict[Tuple[str, str], Deque[WaveOutcome]] = field(default_factory=dict)
    enemy_history: Deque[WaveOutcome] = field(default_factory=lambda: deque(maxlen=12))
    geometry_history: Deque[Geometry] = field(default_factory=lambda: deque(maxlen=6))
    right_corner_hits: Deque[int] = field(default_factory=lambda: deque(maxlen=12))
    _pending: Dict[Tuple[int, int, str, str], _PendingWave] = field(default_factory=dict)
    _uid_to_pending: Dict[Tuple[int, str], Tuple[int, int, str, str]] = field(default_factory=dict)
    _breach_seen: Set[Tuple[int, str]] = field(default_factory=set)

    def observe_board(self, snapshot, cfg):
        # The next deploy state is public proof that the preceding action phase
        # has ended, so make its realized own-wave result available before this
        # turn's lane decision rather than waiting for a later action frame.
        self._finish_before(snapshot.turn)
        self.geometry_history.append(enemy_geometry(snapshot, cfg))

    def _finish_before(self, turn):
        stale = [key for key in self._pending if key[0] < int(turn)]
        for key in stale:
            item = self._pending.pop(key)
            outcome = WaveOutcome(item.turn, item.unit, item.lane, len(item.ids), len(item.breaches))
            if item.player == 1:
                ledger = self.own_history.setdefault((item.unit, item.lane), deque(maxlen=6))
                ledger.append(outcome)
            else:
                self.enemy_history.append(outcome)
            for uid in item.ids:
                self._uid_to_pending.pop((item.turn, uid), None)
        self._breach_seen = {item for item in self._breach_seen if item[0] >= int(turn) - 1}

    def observe_action_frame(self, frame, cfg):
        """Update from one public action frame, accepting malformed frames safely."""
        if not isinstance(frame, Mapping):
            return
        info = frame.get("turnInfo", [])
        if not isinstance(info, Sequence) or len(info) < 2:
            return
        try:
            turn = int(info[1])
        except (TypeError, ValueError, OverflowError):
            return
        self._finish_before(turn)
        events = frame.get("events", {})
        events = events if isinstance(events, Mapping) else {}
        for event in events.get("spawn", ()):
            if not isinstance(event, Sequence) or len(event) < 4:
                continue
            try:
                xy, kind, uid, player = event[:4]
                player = int(player)
                unit = cfg.mobile_name(int(kind))
                local = canonical_point(xy, player)
            except (TypeError, ValueError, IndexError, OverflowError):
                continue
            if not unit or player not in (1, 2):
                continue
            lane = lane_for_point(local)
            key = (turn, player, unit, lane)
            pending = self._pending.setdefault(key, _PendingWave(turn, player, unit, lane))
            identifier = str(uid)
            pending.ids.add(identifier)
            self._uid_to_pending[(turn, identifier)] = key
        for event in events.get("breach", ()):
            if not isinstance(event, Sequence) or len(event) < 5:
                continue
            try:
                xy, _value, _unused, uid, player = event[:5]
                player = int(player)
                identifier = str(uid)
            except (TypeError, ValueError, IndexError, OverflowError):
                continue
            key = self._uid_to_pending.get((turn, identifier))
            if key is not None and (turn, identifier) not in self._breach_seen:
                self._pending[key].breaches.add(identifier)
                self._breach_seen.add((turn, identifier))
            # A player-two mobile crossing at our bottom edge is a public
            # incoming breach.  Store only the last twelve turn numbers.
            if player == 2:
                try:
                    defender_local = canonical_point(xy, 1)
                except (TypeError, ValueError, IndexError, OverflowError):
                    continue
                if tuple(defender_local) in RIGHT_CORNER:
                    self.right_corner_hits.append(turn)

    def lane_breach_rate(self, unit, lane):
        history = self.own_history.get((unit, lane), ())
        weight = 1.0
        breached = 0.0
        sent = 0.0
        for outcome in reversed(history):
            breached += weight * outcome.breaches
            sent += weight * outcome.count
            weight *= 0.72
        return breached / sent if sent > 0.0 else None

    def lane_failure_streak(self, unit, lane):
        count = 0
        for outcome in reversed(self.own_history.get((unit, lane), ())):
            if outcome.count <= 0 or outcome.breaches > 0:
                break
            count += 1
        return count

    def enemy_lane_repeats(self, lane):
        return sum(1 for item in self.enemy_history if item.lane == lane)

    def enemy_lane_units(self, lane):
        return sum(item.count for item in self.enemy_history if item.lane == lane)

    def preferred_enemy_lane(self):
        ranked = [(self.enemy_lane_repeats(lane), self.enemy_lane_units(lane), lane)
                  for lane in ("right", "left", "center")]
        return max(ranked)[2]

    def right_pressure(self, turn):
        return sum(1 for observed_turn in self.right_corner_hits if int(turn) - observed_turn <= 8)

    def turret_band_repeats(self):
        return sum(1 for item in self.geometry_history if item.turret_band)


@dataclass(frozen=True)
class CornerStatus:
    side: str
    wall_hp: float
    wall_cells: int
    covering_turrets: int
    covering_dps: float


def corner_status(snapshot, cfg, side):
    targets = RIGHT_CORNER if side == "right" else LEFT_CORNER
    turret_targets = tuple(targets)
    wall_hp = 0.0
    wall_cells = 0
    covering = 0
    dps = 0.0
    for unit in snapshot.own_stationary():
        point = unit.x, unit.y
        if unit.unit == cfg.wall.shorthand and point in targets:
            wall_hp += max(0.0, unit.hp)
            wall_cells += 1
        if unit.unit != cfg.turret.shorthand:
            continue
        distance = min(math.hypot(unit.x - x, unit.y - y) for x, y in turret_targets)
        if distance <= max(0.0, unit.attack_range) + 1.0e-9:
            covering += 1
            dps += max(0.0, unit.damage_mobile)
    return CornerStatus(side, wall_hp, wall_cells, covering, dps)


@dataclass(frozen=True)
class PlanAction:
    kind: str
    unit: str
    x: int
    y: int
    count: int = 1


@dataclass(frozen=True)
class Decision:
    label: str
    reasons: Tuple[str, ...]
    actions: Tuple[PlanAction, ...]

    def telemetry(self):
        actions = ",".join("%s:%s@%d,%d*%d" %
                           (action.kind, action.unit, action.x, action.y, action.count)
                           for action in self.actions) or "hold"
        return "policy=%s reasons=%s actions=%s" % (
            self.label, ";".join(self.reasons), actions)


class _Planner:
    """A tiny config-priced legality/affordability ledger for one deploy turn."""

    def __init__(self, snapshot, cfg):
        self.cfg = cfg
        self.sp = finite(snapshot.my_sp, 0.0, lower=0.0)
        self.mp = finite(snapshot.my_mp, 0.0, lower=0.0)
        self.cells = {}
        self.upgraded = {}
        for unit in snapshot.own_stationary():
            self.cells[(unit.x, unit.y)] = unit.unit
            self.upgraded[(unit.x, unit.y)] = bool(unit.upgraded)
        self.actions = []

    def build(self, spec, point):
        x, y = int(point[0]), int(point[1])
        if (not spec.shorthand or spec.sp_cost <= 0.0 or not in_own_arena((x, y))
                or (x, y) in self.cells or self.sp + 1.0e-9 < spec.sp_cost):
            return False
        self.sp -= spec.sp_cost
        self.cells[(x, y)] = spec.shorthand
        self.upgraded[(x, y)] = False
        self.actions.append(PlanAction("build", spec.shorthand, x, y))
        return True

    def upgrade(self, point):
        x, y = int(point[0]), int(point[1])
        unit = self.cells.get((x, y), "")
        if not unit or self.upgraded.get((x, y), False):
            return False
        spec = next((candidate for candidate in
                     (self.cfg.wall, self.cfg.support, self.cfg.turret)
                     if candidate.shorthand == unit), None)
        if spec is None or (spec.upgrade_sp <= 0.0 and spec.upgrade_mp <= 0.0):
            return False
        if self.sp + 1.0e-9 < spec.upgrade_sp or self.mp + 1.0e-9 < spec.upgrade_mp:
            return False
        self.sp -= spec.upgrade_sp
        self.mp -= spec.upgrade_mp
        self.upgraded[(x, y)] = True
        self.actions.append(PlanAction("upgrade", "", x, y))
        return True

    def mobile(self, spec, point, wanted):
        x, y = int(point[0]), int(point[1])
        if (not spec.shorthand or spec.mp_cost <= 0.0 or not is_mobile_edge((x, y))
                or int(wanted) <= 0):
            return 0
        count = min(int(wanted), 20, int((self.mp + 1.0e-9) // spec.mp_cost))
        if count <= 0:
            return 0
        self.mp -= count * spec.mp_cost
        self.actions.append(PlanAction("deploy", spec.shorthand, x, y, count))
        return count


def _corner_turrets(side):
    right = ((24, 12), (25, 11), (24, 10), (23, 11), (26, 10), (25, 9))
    return right if side == "right" else tuple((27 - x, y) for x, y in right)


def _corner_walls(side):
    return RIGHT_CORNER if side == "right" else LEFT_CORNER


def _add_corner_repair(planner, snapshot, cfg, side, target_cover):
    """Spend on covering turret DPS before any missing-corner wall replacement."""
    current = corner_status(snapshot, cfg, side)
    candidates = _corner_turrets(side)
    # Upgrade only turrets that retain coverage under the config's upgraded
    # range; Terminal upgrades trade range for damage, so blind upgrade is not
    # a repair.  Builds fill remaining coverage before wall work.
    for point in candidates[:3]:
        # Prefer an upgrade only when the upgraded config range still covers
        # the corner.  This restores real turret DPS without silently turning a
        # long-range defender into a non-covering unit.
        distance = min(math.hypot(point[0] - x, point[1] - y) for x, y in _corner_walls(side))
        if distance <= cfg.turret.upgrade_range + 1.0e-9:
            planner.upgrade(point)
            current = corner_status_from_planner(planner, cfg, side)
    for point in candidates:
        if current.covering_turrets >= target_cover:
            break
        planner.build(cfg.turret, point)
        current = corner_status_from_planner(planner, cfg, side)
    for point in _corner_walls(side):
        # A legal wall-health upgrade is applied only after coverage work.  It
        # is a complement to, never a substitute for, corner turret DPS.
        planner.upgrade(point)
    for point in _corner_walls(side):
        planner.build(cfg.wall, point)


def corner_status_from_planner(planner, cfg, side):
    targets = RIGHT_CORNER if side == "right" else LEFT_CORNER
    wall_hp = 0.0
    wall_cells = 0
    covering = 0
    dps = 0.0
    for point, unit in planner.cells.items():
        if unit == cfg.wall.shorthand and point in targets:
            wall_cells += 1
            wall_hp += (cfg.wall.upgrade_health if planner.upgraded.get(point, False)
                        else cfg.wall.health)
        if unit != cfg.turret.shorthand:
            continue
        distance = min(math.hypot(point[0] - x, point[1] - y) for x, y in targets)
        upgraded = planner.upgraded.get(point, False)
        attack_range = cfg.turret.attack_range
        damage = cfg.turret.damage_mobile
        if upgraded:
            attack_range = cfg.turret.upgrade_range
            damage = cfg.turret.upgrade_damage_mobile
        if distance <= attack_range + 1.0e-9:
            covering += 1
            dps += damage
    return CornerStatus(side, wall_hp, wall_cells, covering, dps)


def _add_baseline_defense(planner, snapshot, cfg):
    """Small symmetric foundation; right is checked first because it is exposed."""
    if snapshot.turn > 4:
        return
    for point in ((24, 12), (3, 12), (25, 11), (2, 11), (13, 11), (14, 11)):
        planner.build(cfg.turret, point)
    for point in ((27, 13), (0, 13), (26, 12), (1, 12)):
        planner.build(cfg.wall, point)


def _attack_scores(memory, cfg, geometry, use_memory, geometry_repeats):
    scores = {"left": 0.0, "center": 0.25, "right": 0.0}
    if use_memory:
        for lane in scores:
            rate = memory.lane_breach_rate(cfg.scout.shorthand, lane)
            if rate is not None:
                scores[lane] += 2.5 * rate
            scores[lane] -= 0.55 * memory.lane_failure_streak(cfg.scout.shorthand, lane)
    # A public continuous turret band invalidates only the exact apex option.
    # Near-centre and other lanes remain eligible via the normal score path.
    if geometry.turret_band:
        scores["center"] -= 4.0 + min(2.0, 0.5 * max(0, geometry_repeats - 1))
    counts = dict(zip(("left", "center", "right"), geometry.turrets_by_lane))
    for lane in scores:
        scores[lane] -= 0.04 * counts[lane]
    return scores


def _spawn_for_lane(lane, exact_center):
    if lane == "left":
        return 11, 2
    if lane == "right":
        return 16, 2
    return (13, 0) if exact_center else (16, 2)


def choose_policy(snapshot, cfg, memory, deadline=None, rules=None):
    """Choose a single deterministic procedural turn policy.

    ``deadline`` is monotonic time.  Supplying it makes the pure decision layer
    independently testable and ensures an expired budget is a legal hold/fallback
    rather than a partial, unaffordable plan.
    """
    if deadline is not None and time.monotonic() >= deadline:
        return Decision("deadline-fallback", ("deadline-expired",), ())
    if not cfg.valid:
        return Decision("safe-fallback", ("invalid-config",), ())

    rules = rules or RuleToggles()
    observed_geometry = enemy_geometry(snapshot, cfg)
    geometry = observed_geometry if rules.geometry else Geometry(False, 0, -1, 0, 0, (0, 0, 0))
    planner = _Planner(snapshot, cfg)
    geometry_repeats = memory.turret_band_repeats() if rules.geometry else 0
    reasons = ["band=%d/%d repeats=%d" %
               (int(geometry.turret_band), geometry.turret_band_run, geometry_repeats),
               "rules=" + rules.label()]
    labels = []
    right = corner_status(snapshot, cfg, "right")
    left = corner_status(snapshot, cfg, "left")
    threat_lane = memory.preferred_enemy_lane()
    right_pressure = memory.right_pressure(snapshot.turn)
    repeated_right = threat_lane == "right" and memory.enemy_lane_repeats("right") >= 2
    right_weak = (right.covering_turrets < 6 or right.wall_cells < 2 or
                  right.wall_hp < max(1.0, cfg.wall.health) * 1.25)
    if rules.corner and (right_pressure > 0 or repeated_right) and right_weak:
        _add_corner_repair(planner, snapshot, cfg, "right", 6)
        labels.append("corner-right-dps-repair")
        reasons.append("right-pressure=%d cover=%d wall=%d" %
                       (right_pressure, right.covering_turrets, right.wall_cells))
    elif (rules.corner and threat_lane == "left" and
          memory.enemy_lane_repeats("left") >= 2 and left.covering_turrets < 4):
        _add_corner_repair(planner, snapshot, cfg, "left", 4)
        labels.append("corner-left-repair")
        reasons.append("left-repeat=%d" % memory.enemy_lane_repeats("left"))
    else:
        _add_baseline_defense(planner, snapshot, cfg)

    dense_enemy = (memory.enemy_lane_repeats(threat_lane) >= 2 and
                   memory.enemy_lane_units(threat_lane) >= 8)
    if rules.screens and (dense_enemy or right_pressure >= 2):
        screen_point = _spawn_for_lane(threat_lane, False)
        if planner.mobile(cfg.interceptor, screen_point, 3) > 0:
            labels.append("defensive-interceptor-screen")
            reasons.append("screen-%s" % threat_lane)

    scores = _attack_scores(memory, cfg, geometry, rules.lane_memory, geometry_repeats)
    lane = max((scores[name], name) for name in ("right", "left", "center"))[1]
    all_failed = rules.lane_memory and all(
        memory.lane_failure_streak(cfg.scout.shorthand, name) >= 2
        for name in ("left", "center", "right"))
    exact_center = lane == "center" and not geometry.turret_band and \
        (not rules.lane_memory or memory.lane_failure_streak(cfg.scout.shorthand, "center") == 0)
    spawn = _spawn_for_lane(lane, exact_center)
    scout_affordable = (int((planner.mp + 1.0e-9) // cfg.scout.mp_cost)
                        if cfg.scout.mp_cost > 0.0 else 0)
    demo_affordable = (int((planner.mp + 1.0e-9) // cfg.demolisher.mp_cost)
                       if cfg.demolisher.mp_cost > 0.0 else 0)

    if all_failed or scout_affordable <= 0:
        labels.append("hold-bank")
        reasons.append("bank=%d all-failed=%d" % (scout_affordable, int(all_failed)))
    elif geometry.enemy_walls >= 8 and demo_affordable >= 2:
        if planner.mobile(cfg.demolisher, spawn, min(4, demo_affordable)) > 0:
            labels.append("demolisher-pressure")
            reasons.append("wall-heavy=%d lane=%s" % (geometry.enemy_walls, lane))
        else:
            labels.append("hold-bank")
    else:
        history = memory.own_history.get((cfg.scout.shorthand, lane), ()) if rules.lane_memory else ()
        wanted = 2 if not history else min(8, max(3, scout_affordable // 2))
        if planner.mobile(cfg.scout, spawn, wanted) > 0:
            if geometry.turret_band or (rules.lane_memory and lane != "center" and
                                        memory.lane_failure_streak(cfg.scout.shorthand, "center") > 0):
                labels.append("alternate-lane-scouts")
            elif wanted <= 2:
                labels.append("small-probe")
            else:
                labels.append("scout-pressure")
            reasons.append("lane=%s score=%.2f exact=%d" % (lane, scores[lane], int(exact_center)))
        else:
            labels.append("hold-bank")

    return Decision("+".join(labels) or "hold-bank", tuple(reasons), tuple(planner.actions))
