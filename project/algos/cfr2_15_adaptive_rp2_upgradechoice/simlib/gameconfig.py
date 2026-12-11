"""Config layer: typed access to game-configs.json for the Python sim/analysis side.

PRIME DIRECTIVE: never hardcode a stat/cost/timing anywhere else. Everything reads from here,
which reads from the config file. When the event config drops, point CONFIG_PATH at it (or pass
a path) and all downstream code adapts. Strategies themselves read config via gamelib at runtime.
"""
from __future__ import annotations
import json
import math
from pathlib import Path
from dataclasses import dataclass

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = ROOT / "configs" / "special.json"

# Fixed index order used by the engine + gamelib (stable across seasons).
UNIT_INDEX = {"FF": 0, "EF": 1, "DF": 2, "PI": 3, "EI": 4, "SI": 5, "RM": 6, "UP": 7}
WALL, SUPPORT, TURRET, SCOUT, DEMOLISHER, INTERCEPTOR = "FF", "EF", "DF", "PI", "EI", "SI"
STRUCTURES = {WALL, SUPPORT, TURRET}
MOBILE = {SCOUT, DEMOLISHER, INTERCEPTOR}
SP, MP = 0, 1  # resource indices: cost1=SP, cost2=MP

_NUMERIC_ABS = 1.0e30       # comfortably inside float32; only hostile/non-finite values hit it
_BOARD_RANGE_CAP = 40.0     # greater than the 28x28 arena diagonal, hence semantics-preserving

# These are exactly the runtime fields that gamelib.GameUnit.upgrade overlays. Upgrade cost is
# deliberately absent: paying for an otherwise identical unit is not a material game action.
_MATERIAL_UPGRADE_FIELDS = (
    "health", "dmg_mobile", "dmg_struct", "attack_range", "shield_range",
    "shield_per_unit", "shield_bonus_per_y", "speed",
)


def _num(value, default=0.0, *, lo=None, hi=_NUMERIC_ABS):
    try:
        out = float(value)
    except (TypeError, ValueError, OverflowError):
        out = float(default)
    if math.isnan(out):
        out = float(default)
    elif math.isinf(out):
        out = float(hi if out > 0 else (lo if lo is not None else -hi))
    if lo is not None:
        out = max(float(lo), out)
    if hi is not None:
        out = min(float(hi), out)
    return out


def _count(value, default=0, *, lo=0, hi=1_000_000_000):
    return int(_num(value, default, lo=lo, hi=hi))


@dataclass
class UnitStats:
    shorthand: str
    cost_sp: float
    cost_mp: float
    health: float
    dmg_mobile: float      # attackDamageWalker
    dmg_struct: float      # attackDamageTower
    attack_range: float
    shield_range: float
    shield_per_unit: float
    shield_bonus_per_y: float
    speed: float           # moves once every 1/speed frames (0 for structures)
    self_destruct_mobile: float
    self_destruct_struct: float
    self_destruct_range: float
    self_destruct_steps: int
    breach_damage: float
    metal_for_breach: float
    refund_pct: float
    turns_to_remove: int
    generates_resource1: float
    generates_resource2: float
    upgrade: dict          # raw upgrade dict (merge semantics per gamelib unit.upgrade)

    @property
    def is_structure(self):
        return self.shorthand in STRUCTURES

    def upgraded(self) -> "UnitStats":
        """Return a copy with the upgrade dict merged (mirrors gamelib GameUnit.upgrade)."""
        u = self.upgrade if isinstance(self.upgrade, dict) else {}
        return UnitStats(
            shorthand=self.shorthand,
            cost_sp=_num(self.cost_sp + _num(u.get("cost1", 0), 0, lo=0), 0, lo=0),
            cost_mp=_num(self.cost_mp + _num(u.get("cost2", 0), 0, lo=0), 0, lo=0),
            health=_num(u.get("startHealth", self.health), self.health, lo=0),
            dmg_mobile=_num(u.get("attackDamageWalker", self.dmg_mobile), self.dmg_mobile, lo=0),
            dmg_struct=_num(u.get("attackDamageTower", self.dmg_struct), self.dmg_struct, lo=0),
            attack_range=_num(u.get("attackRange", self.attack_range), self.attack_range,
                              lo=0, hi=_BOARD_RANGE_CAP),
            shield_range=_num(u.get("shieldRange", self.shield_range), self.shield_range,
                              lo=0, hi=_BOARD_RANGE_CAP),
            shield_per_unit=_num(u.get("shieldPerUnit", self.shield_per_unit),
                                 self.shield_per_unit, lo=0),
            shield_bonus_per_y=_num(u.get("shieldBonusPerY", self.shield_bonus_per_y),
                                    self.shield_bonus_per_y, lo=0),
            speed=_num(u.get("speed", self.speed), self.speed, lo=0),
            self_destruct_mobile=self.self_destruct_mobile,
            self_destruct_struct=self.self_destruct_struct,
            self_destruct_range=self.self_destruct_range,
            self_destruct_steps=self.self_destruct_steps,
            breach_damage=self.breach_damage,
            metal_for_breach=self.metal_for_breach,
            refund_pct=self.refund_pct,
            turns_to_remove=self.turns_to_remove,
            generates_resource1=self.generates_resource1,
            generates_resource2=self.generates_resource2,
            upgrade={},
        )

    def upgrade_cost(self):
        """SP cost of the upgrade action (gamelib type_cost(upgrade=True): upgrade.cost1 or base)."""
        u = self.upgrade if isinstance(self.upgrade, dict) else {}
        return _num(u.get("cost1", self.cost_sp), self.cost_sp, lo=0)


def has_material_upgrade(base: UnitStats, upgraded: UnitStats, tolerance=1.0e-9) -> bool:
    """Whether an upgrade changes any live gamelib stat, in either direction.

    A range or health reduction does not cancel a damage, shielding, or speed change. Keeping this
    predicate config-derived and shared prevents live plan resolution and stationary projections
    from disagreeing as event configurations evolve.
    """
    tol = max(0.0, _num(tolerance, 1.0e-9, lo=0.0))
    for field in _MATERIAL_UPGRADE_FIELDS:
        before = _num(getattr(base, field), 0.0)
        after = _num(getattr(upgraded, field), before)
        if not math.isclose(before, after, rel_tol=tol, abs_tol=tol):
            return True
    return False


class GameConfig:
    def __init__(self, path=DEFAULT_CONFIG_PATH, raw=None):
        # Vendored: accept either a file path or an already-parsed config dict (`raw`),
        # so the live algo builds straight from the config gamelib hands it (no file I/O,
        # zero hardcoded stats).
        if raw is not None:
            self.path = None
            self.raw = raw
        else:
            self.path = Path(path)
            self.raw = json.loads(self.path.read_text())
        r = self.raw.get("resources", {})
        self.starting_hp = _num(r.get("startingHP", 0), 0, lo=0)
        self.starting_sp = _num(r.get("startingCores", 0), 0, lo=0)
        self.starting_mp = _num(r.get("startingBits", 0), 0, lo=0)
        self.sp_per_round = _num(r.get("coresPerRound", 0), 0, lo=0)
        self.mp_per_round = _num(r.get("bitsPerRound", 0), 0, lo=0)
        self.mp_cap = _num(r.get("maxBits", 0), 0, lo=0)
        self.mp_decay = _num(r.get("bitDecayPerRound", 0), 0, lo=0, hi=1.0)
        self.mp_growth_rate = _num(r.get("bitGrowthRate", 0), 0, lo=0)
        self.mp_growth_interval = _count(r.get("turnIntervalForBitSchedule", 1), 1, lo=1)
        self.cores_for_player_damage = _num(r.get("coresForPlayerDamage", 0), 0, lo=0)
        t = self.raw.get("timingAndReplay", {})
        self.turn_soft_ms = _num(t.get("waitTimeBotSoft", 15000), 15000, lo=0)
        self.turn_hard_ms = _num(t.get("waitTimeBotMax", 35000), 35000, lo=0)
        self.units = {sh: self._parse_unit(sh) for sh in ("FF", "EF", "DF", "PI", "EI", "SI")}

    def _parse_unit(self, sh) -> UnitStats:
        d = self.raw["unitInformation"][UNIT_INDEX[sh]]
        if not isinstance(d, dict):
            d = {}
        return UnitStats(
            shorthand=sh,
            cost_sp=_num(d.get("cost1", 0), 0, lo=0),
            cost_mp=_num(d.get("cost2", 0), 0, lo=0),
            health=_num(d.get("startHealth", 0), 0, lo=0),
            dmg_mobile=_num(d.get("attackDamageWalker", 0), 0, lo=0),
            dmg_struct=_num(d.get("attackDamageTower", 0), 0, lo=0),
            attack_range=_num(d.get("attackRange", 0), 0, lo=0, hi=_BOARD_RANGE_CAP),
            shield_range=_num(d.get("shieldRange", 0), 0, lo=0, hi=_BOARD_RANGE_CAP),
            shield_per_unit=_num(d.get("shieldPerUnit", 0), 0, lo=0),
            shield_bonus_per_y=_num(d.get("shieldBonusPerY", 0), 0, lo=0),
            speed=_num(d.get("speed", 0), 0, lo=0),
            self_destruct_mobile=_num(d.get("selfDestructDamageWalker", 0), 0, lo=0),
            self_destruct_struct=_num(d.get("selfDestructDamageTower", 0), 0, lo=0),
            self_destruct_range=_num(d.get("selfDestructRange", 0), 0,
                                     lo=0, hi=_BOARD_RANGE_CAP),
            self_destruct_steps=_count(d.get("selfDestructStepsRequired", 0), 0, lo=0),
            breach_damage=_num(d.get("playerBreachDamage", 0), 0, lo=0),
            metal_for_breach=_num(d.get("metalForBreach", 0), 0, lo=0),
            refund_pct=_num(d.get("refundPercentage", 0), 0, lo=0),
            turns_to_remove=_count(d.get("turnsRequiredToRemove", 1), 1, lo=0),
            generates_resource1=_num(d.get("generatesResource1", 0), 0, lo=0),
            generates_resource2=_num(d.get("generatesResource2", 0), 0, lo=0),
            upgrade=d.get("upgrade", {}) if isinstance(d.get("upgrade", {}), dict) else {},
        )

    def mp_income(self, turn):
        """Base MP granted at the start of `turn` (before decay of carried MP)."""
        turn = _count(turn, 0, lo=0)
        return _num(self.mp_per_round
                    + self.mp_growth_rate * (turn // self.mp_growth_interval), 0, lo=0)

    def project_mp(self, current_mp, from_turn, turns_ahead):
        """Mirror gamelib project_future_MP: decay carried MP, then add income, each turn."""
        mp = _num(current_mp, 0, lo=0)
        from_turn = _count(from_turn, 0, lo=0)
        turns_ahead = _count(turns_ahead, 0, lo=0, hi=1000)
        for k in range(1, turns_ahead + 1):
            mp *= (1 - self.mp_decay)
            mp += self.mp_income(from_turn + k)
            mp = round(_num(mp, 0, lo=0), 1)
        return min(mp, self.mp_cap)


if __name__ == "__main__":
    import sys
    cfg = GameConfig(sys.argv[1] if len(sys.argv) > 1 else DEFAULT_CONFIG_PATH)
    print(f"config: {cfg.path}")
    print(f"HP={cfg.starting_hp} SP0={cfg.starting_sp} MP0={cfg.starting_mp} "
          f"MP/round={cfg.mp_per_round} decay={cfg.mp_decay} cap={cfg.mp_cap}")
    print(f"MP income turn 0/10/20/30: {[cfg.mp_income(t) for t in (0,10,20,30)]}")
    print(f"project MP from 10 units at turn 5, +3 turns: {cfg.project_mp(10, 5, 3)}")
    for sh, u in cfg.units.items():
        up = u.upgraded()
        print(f"  {sh}: costSP={u.cost_sp} costMP={u.cost_mp} hp={u.health} "
              f"dmg(m/s)={u.dmg_mobile}/{u.dmg_struct} range={u.attack_range} speed={u.speed} "
              f"| upg: hp={up.health} dmg={up.dmg_mobile}/{up.dmg_struct} range={up.attack_range} "
              f"upgcost={u.upgrade_cost()} shield={up.shield_per_unit}")
