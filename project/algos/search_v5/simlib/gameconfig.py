"""Config layer: typed access to game-configs.json for the Python sim/analysis side.

PRIME DIRECTIVE: never hardcode a stat/cost/timing anywhere else. Everything reads from here,
which reads from the config file. When the event config drops, point CONFIG_PATH at it (or pass
a path) and all downstream code adapts. Strategies themselves read config via gamelib at runtime.
"""
from __future__ import annotations
import json
from pathlib import Path
from dataclasses import dataclass

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = ROOT / "C1GamesStarterKit" / "game-configs.json"

# Fixed index order used by the engine + gamelib (stable across seasons).
UNIT_INDEX = {"FF": 0, "EF": 1, "DF": 2, "PI": 3, "EI": 4, "SI": 5, "RM": 6, "UP": 7}
WALL, SUPPORT, TURRET, SCOUT, DEMOLISHER, INTERCEPTOR = "FF", "EF", "DF", "PI", "EI", "SI"
STRUCTURES = {WALL, SUPPORT, TURRET}
MOBILE = {SCOUT, DEMOLISHER, INTERCEPTOR}
SP, MP = 0, 1  # resource indices: cost1=SP, cost2=MP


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
        u = self.upgrade or {}
        return UnitStats(
            shorthand=self.shorthand,
            cost_sp=self.cost_sp + u.get("cost1", 0),
            cost_mp=self.cost_mp + u.get("cost2", 0),
            health=u.get("startHealth", self.health),
            dmg_mobile=u.get("attackDamageWalker", self.dmg_mobile),
            dmg_struct=u.get("attackDamageTower", self.dmg_struct),
            attack_range=u.get("attackRange", self.attack_range),
            shield_range=u.get("shieldRange", self.shield_range),
            shield_per_unit=u.get("shieldPerUnit", self.shield_per_unit),
            shield_bonus_per_y=u.get("shieldBonusPerY", self.shield_bonus_per_y),
            speed=u.get("speed", self.speed),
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
        u = self.upgrade or {}
        return u.get("cost1", self.cost_sp)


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
        r = self.raw["resources"]
        self.starting_hp = r["startingHP"]
        self.starting_sp = r["startingCores"]
        self.starting_mp = r["startingBits"]
        self.sp_per_round = r["coresPerRound"]
        self.mp_per_round = r["bitsPerRound"]
        self.mp_cap = r["maxBits"]
        self.mp_decay = r["bitDecayPerRound"]
        self.mp_growth_rate = r["bitGrowthRate"]
        self.mp_growth_interval = r["turnIntervalForBitSchedule"]
        self.cores_for_player_damage = r.get("coresForPlayerDamage", 0)
        t = self.raw["timingAndReplay"]
        self.turn_soft_ms = t["waitTimeBotSoft"]
        self.turn_hard_ms = t["waitTimeBotMax"]
        self.units = {sh: self._parse_unit(sh) for sh in ("FF", "EF", "DF", "PI", "EI", "SI")}

    def _parse_unit(self, sh) -> UnitStats:
        d = self.raw["unitInformation"][UNIT_INDEX[sh]]
        return UnitStats(
            shorthand=sh,
            cost_sp=d.get("cost1", 0),
            cost_mp=d.get("cost2", 0),
            health=d.get("startHealth", 0),
            dmg_mobile=d.get("attackDamageWalker", 0),
            dmg_struct=d.get("attackDamageTower", 0),
            attack_range=d.get("attackRange", 0),
            shield_range=d.get("shieldRange", 0),
            shield_per_unit=d.get("shieldPerUnit", 0),
            shield_bonus_per_y=d.get("shieldBonusPerY", 0),
            speed=d.get("speed", 0),
            self_destruct_mobile=d.get("selfDestructDamageWalker", 0),
            self_destruct_struct=d.get("selfDestructDamageTower", 0),
            self_destruct_range=d.get("selfDestructRange", 0),
            self_destruct_steps=d.get("selfDestructStepsRequired", 0),
            breach_damage=d.get("playerBreachDamage", 0),
            metal_for_breach=d.get("metalForBreach", 0),
            refund_pct=d.get("refundPercentage", 0),
            turns_to_remove=d.get("turnsRequiredToRemove", 1),
            generates_resource1=d.get("generatesResource1", 0),
            generates_resource2=d.get("generatesResource2", 0),
            upgrade=d.get("upgrade", {}),
        )

    def mp_income(self, turn):
        """Base MP granted at the start of `turn` (before decay of carried MP)."""
        return self.mp_per_round + self.mp_growth_rate * (turn // self.mp_growth_interval)

    def project_mp(self, current_mp, from_turn, turns_ahead):
        """Mirror gamelib project_future_MP: decay carried MP, then add income, each turn."""
        mp = current_mp
        for k in range(1, turns_ahead + 1):
            mp *= (1 - self.mp_decay)
            mp += self.mp_income(from_turn + k)
            mp = round(mp, 1)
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
