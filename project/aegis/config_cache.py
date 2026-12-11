"""config_cache.py -- single source of truth for every unit stat (DESIGN "Config-key
contract").

``build_cfg(config)`` reads EVERY stat from ``config["unitInformation"]`` and
``config["resources"]`` into named fields once at ``on_game_start``. No stat is ever
a numeric literal anywhere else in the algo. Missing keys FAIL LOUD (KeyError) rather
than silently defaulting -- a wrong stat is worse than a crash we can see.

Shorthands are read from config too (indices 0..7 are fixed by the engine protocol:
FF, EF, DF, PI, EI, SI, RM, UP) so we never hardcode the "FF"/"DF"/... strings.
"""


class CFG(object):
    """Cached, config-derived stats. Plain attribute bag (no dataclass, for py-compat).

    Structure stat pairs use ``_up`` suffix for the upgraded value. Mobile-unit stats
    are keyed by shorthand in the ``sd_dmg`` / ``cost`` / ``upg_cost`` dicts.
    """

    __slots__ = (
        # shorthands (from config, index-fixed by protocol)
        "WALL", "SUPPORT", "TURRET", "SCOUT", "DEMOLISHER", "INTERCEPTOR",
        "REMOVE", "UPGRADE",
        "STRUCTURE_TYPES", "MOBILE_TYPES", "ALL_UNITS",
        # turret
        "turret_dmg", "turret_dmg_up", "turret_rng", "turret_rng_up",
        "turret_hp", "turret_hp_up",
        # wall
        "wall_hp", "wall_hp_up",
        # support
        "support_shield", "support_shield_up", "support_rng", "support_rng_up",
        "support_ybonus", "support_ybonus_up",
        # scout
        "scout_hp", "scout_dmg_i", "scout_dmg_f", "scout_speed", "scout_rng",
        # demolisher
        "demo_hp", "demo_dmg_i", "demo_dmg_f", "demo_rng", "demo_speed", "demo_cost_mp",
        # interceptor
        "intcp_hp", "intcp_dmg_i", "intcp_dmg_f", "intcp_rng", "intcp_speed",
        # self-destruct (keyed by shorthand) + shared range/steps
        "sd_dmg", "sd_range", "sd_steps",
        # costs (keyed by shorthand): base + upgrade
        "cost", "upg_cost",
        # economy / refund / removal
        "refund", "refund_up", "remove_turns", "remove_turns_up",
        "mp_decay", "cores_per_round", "metal_for_breach", "hit_radius",
        "bits_per_round", "bit_growth_rate", "bit_schedule_interval",
        "starting_hp", "starting_sp", "starting_mp", "max_bits",
        # derived
        "global_max_range",
        # index maps
        "unit_index",
    )

    # ---- derived economy helpers (all inputs are config-derived fields above) ----
    def income_at(self, turn):
        """MP income granted on ``turn`` -- gamelib project_future_MP schedule:
        bits_per_round + bit_growth_rate * (turn // bit_schedule_interval)."""
        ramp = turn // self.bit_schedule_interval
        return self.bits_per_round + self.bit_growth_rate * ramp

    def mp_next(self, mp_now, spent, turn):
        """Banked MP after one round: decay hits the leftover, THEN income is added,
        rounded to 1 dp (matches gamelib project_future_MP / the engine per-round update)."""
        leftover = mp_now - spent
        return round(leftover * (1.0 - self.mp_decay) + self.income_at(turn), 1)


def _u(config, idx):
    return config["unitInformation"][idx]


def build_cfg(config):
    """Construct a fully-populated CFG from the engine config dict. Fails loud on
    any missing required key (KeyError)."""
    cfg = CFG()

    # -- shorthands (protocol-fixed indices) --
    ui = config["unitInformation"]
    cfg.WALL = ui[0]["shorthand"]
    cfg.SUPPORT = ui[1]["shorthand"]
    cfg.TURRET = ui[2]["shorthand"]
    cfg.SCOUT = ui[3]["shorthand"]
    cfg.DEMOLISHER = ui[4]["shorthand"]
    cfg.INTERCEPTOR = ui[5]["shorthand"]
    cfg.REMOVE = ui[6]["shorthand"]
    cfg.UPGRADE = ui[7]["shorthand"]
    cfg.STRUCTURE_TYPES = [cfg.WALL, cfg.SUPPORT, cfg.TURRET]
    cfg.MOBILE_TYPES = [cfg.SCOUT, cfg.DEMOLISHER, cfg.INTERCEPTOR]
    cfg.ALL_UNITS = list(cfg.MOBILE_TYPES) + list(cfg.STRUCTURE_TYPES)
    cfg.unit_index = {
        cfg.WALL: 0, cfg.SUPPORT: 1, cfg.TURRET: 2,
        cfg.SCOUT: 3, cfg.DEMOLISHER: 4, cfg.INTERCEPTOR: 5,
        cfg.REMOVE: 6, cfg.UPGRADE: 7,
    }

    wall, sup, tur = _u(config, 0), _u(config, 1), _u(config, 2)
    sco, dem, itc = _u(config, 3), _u(config, 4), _u(config, 5)

    # -- upgrade OVERLAY semantics (must match gamelib.unit.GameUnit.upgrade()) --
    # Upgrading a structure overlays ITS upgrade dict onto the base stats: any field
    # present in ``upgrade`` overrides the base, any field ABSENT stays at the base
    # value (upgraded = upgrade.get(field, base)). Reading upgrade fields with a bare
    # ["field"] index crashes on the live config, where e.g. the turret upgrade dict
    # has NO startHealth/refundPercentage/turnsRequiredToRemove -- those are unchanged
    # by the upgrade and must fall through to the base value. This helper is the ONLY
    # correct way to derive every ``_up`` stat.
    def up_of(unit_def, field, base_val):
        return unit_def.get("upgrade", {}).get(field, base_val)

    # -- turret (DF) --
    cfg.turret_dmg = tur["attackDamageWalker"]
    cfg.turret_dmg_up = up_of(tur, "attackDamageWalker", cfg.turret_dmg)
    cfg.turret_rng = tur["attackRange"]
    cfg.turret_rng_up = up_of(tur, "attackRange", cfg.turret_rng)
    cfg.turret_hp = tur["startHealth"]
    cfg.turret_hp_up = up_of(tur, "startHealth", cfg.turret_hp)

    # -- wall (FF) --
    cfg.wall_hp = wall["startHealth"]
    cfg.wall_hp_up = up_of(wall, "startHealth", cfg.wall_hp)

    # -- support (EF) --
    cfg.support_shield = sup["shieldPerUnit"]
    cfg.support_shield_up = up_of(sup, "shieldPerUnit", cfg.support_shield)
    cfg.support_rng = sup["shieldRange"]
    cfg.support_rng_up = up_of(sup, "shieldRange", cfg.support_rng)
    cfg.support_ybonus = sup["shieldBonusPerY"]
    cfg.support_ybonus_up = up_of(sup, "shieldBonusPerY", cfg.support_ybonus)

    # -- scout (PI) --
    cfg.scout_hp = sco["startHealth"]
    cfg.scout_dmg_i = sco["attackDamageWalker"]
    cfg.scout_dmg_f = sco["attackDamageTower"]
    cfg.scout_speed = sco["speed"]
    cfg.scout_rng = sco["attackRange"]

    # -- demolisher (EI) --
    cfg.demo_hp = dem["startHealth"]
    cfg.demo_dmg_i = dem["attackDamageWalker"]
    cfg.demo_dmg_f = dem["attackDamageTower"]
    cfg.demo_rng = dem["attackRange"]
    cfg.demo_speed = dem["speed"]
    cfg.demo_cost_mp = dem["cost2"]

    # -- interceptor (SI) --
    cfg.intcp_hp = itc["startHealth"]
    cfg.intcp_dmg_i = itc["attackDamageWalker"]
    cfg.intcp_dmg_f = itc["attackDamageTower"]
    cfg.intcp_rng = itc["attackRange"]
    cfg.intcp_speed = itc["speed"]

    # -- self-destruct (per mobile shorthand) + shared range/steps --
    cfg.sd_dmg = {
        cfg.SCOUT: sco["selfDestructDamageWalker"],
        cfg.DEMOLISHER: dem["selfDestructDamageWalker"],
        cfg.INTERCEPTOR: itc["selfDestructDamageWalker"],
    }
    # range/steps are identical across mobiles; read from scout as canonical.
    cfg.sd_range = sco["selfDestructRange"]
    cfg.sd_steps = sco["selfDestructStepsRequired"]

    # -- costs (SP for structures via cost1, MP for mobiles via cost2) --
    cfg.cost = {
        cfg.WALL: [wall.get("cost1", 0), wall.get("cost2", 0)],
        cfg.SUPPORT: [sup.get("cost1", 0), sup.get("cost2", 0)],
        cfg.TURRET: [tur.get("cost1", 0), tur.get("cost2", 0)],
        cfg.SCOUT: [sco.get("cost1", 0), sco.get("cost2", 0)],
        cfg.DEMOLISHER: [dem.get("cost1", 0), dem.get("cost2", 0)],
        cfg.INTERCEPTOR: [itc.get("cost1", 0), itc.get("cost2", 0)],
    }
    cfg.upg_cost = {
        cfg.WALL: [wall["upgrade"].get("cost1", cfg.cost[cfg.WALL][0]),
                   wall["upgrade"].get("cost2", cfg.cost[cfg.WALL][1])],
        cfg.SUPPORT: [sup["upgrade"].get("cost1", cfg.cost[cfg.SUPPORT][0]),
                      sup["upgrade"].get("cost2", cfg.cost[cfg.SUPPORT][1])],
        cfg.TURRET: [tur["upgrade"].get("cost1", cfg.cost[cfg.TURRET][0]),
                     tur["upgrade"].get("cost2", cfg.cost[cfg.TURRET][1])],
    }

    # -- refund / removal (structures share refundPercentage / turnsRequiredToRemove) --
    # These are NOT changed by an upgrade on the live config (the turret upgrade dict
    # omits both), so ``_up`` falls through to the base value via the overlay helper.
    cfg.refund = tur["refundPercentage"]
    cfg.refund_up = up_of(tur, "refundPercentage", cfg.refund)
    cfg.remove_turns = tur["turnsRequiredToRemove"]
    cfg.remove_turns_up = up_of(tur, "turnsRequiredToRemove", cfg.remove_turns)

    # -- economy / resources (DERIVED entirely from the resources block; DESIGN sec 0) --
    # Nothing here is a numeric literal -- start values, per-turn income, the MP ramp
    # interval, growth rate, decay and cap ALL come from config keys so a config swap
    # re-derives the whole economy. income(t) = bits_per_round + bit_growth_rate *
    # (t // bit_schedule_interval); mp_next = round((mp-spent)*(1-mp_decay) + income, 1).
    res = config["resources"]
    cfg.mp_decay = res["bitDecayPerRound"]
    cfg.cores_per_round = res["coresPerRound"]
    # metalForBreach lives on the mobile units (all 1); read from scout as canonical.
    cfg.metal_for_breach = sco["metalForBreach"]
    cfg.hit_radius = wall["getHitRadius"]
    cfg.bits_per_round = res["bitsPerRound"]
    cfg.bit_growth_rate = res["bitGrowthRate"]
    cfg.bit_schedule_interval = res["turnIntervalForBitSchedule"]
    cfg.starting_hp = res["startingHP"]
    cfg.starting_sp = res["startingCores"]
    cfg.starting_mp = res["startingBits"]
    cfg.max_bits = res["maxBits"]

    # -- derived: global max attack range across all units (cached once) --
    cfg.global_max_range = 0.0
    for u in config["unitInformation"]:
        r = u.get("attackRange", 0)
        if r > cfg.global_max_range:
            cfg.global_max_range = r

    return cfg
