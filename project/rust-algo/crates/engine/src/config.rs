//! Game configuration parsed from the config JSON the engine sends at game
//! start. Every mechanic is data-driven from this config -- season configs
//! differ (e.g. supports that shield vs. supports that generate resources),
//! so nothing about unit behavior is hardcoded.

use crate::json::Value;

pub const WALL: usize = 0;
pub const SUPPORT: usize = 1;
pub const TURRET: usize = 2;
pub const SCOUT: usize = 3;
pub const DEMOLISHER: usize = 4;
pub const INTERCEPTOR: usize = 5;
pub const REMOVE: usize = 6;
pub const UPGRADE: usize = 7;

pub const NUM_STRUCTURES: usize = 3;
pub const NUM_MOBILE: usize = 3;
pub const NUM_UNIT_TYPES: usize = 6;

#[derive(Debug, Clone, Default)]
pub struct UnitStats {
    pub start_health: f32,
    pub attack_range: f32,
    pub shield_range: f32,
    /// Damage dealt to mobile units ("walkers").
    pub damage_walker: f32,
    /// Damage dealt to structures ("towers").
    pub damage_tower: f32,
    /// Moves once every `frames_per_move` frames (derived from `speed`).
    pub frames_per_move: u32,
    pub cost_sp: f32,
    pub cost_mp: f32,
    pub shield_per_unit: f32,
    pub shield_bonus_per_y: f32,
    pub shield_decay: f32,
    pub generates_sp: f32,
    pub generates_mp: f32,
    pub self_destruct_damage_walker: f32,
    pub self_destruct_damage_tower: f32,
    pub self_destruct_range: f32,
    pub self_destruct_steps_required: u32,
    pub player_breach_damage: f32,
    pub refund_percentage: f32,
    pub get_hit_radius: f32,
}

impl UnitStats {
    fn from_json(v: &Value, base: Option<&UnitStats>) -> UnitStats {
        // For upgrades, unspecified fields inherit from the base stats
        // (mirrors GameUnit.upgrade in gamelib).
        let d = base.cloned().unwrap_or_default();
        let speed = v.get("speed").and_then(|s| s.as_f32());
        let frames_per_move = match speed {
            Some(s) if s > 0.0 => (1.0 / s).round() as u32,
            Some(_) => 0,
            None => d.frames_per_move,
        };
        UnitStats {
            start_health: v.num_or("startHealth", d.start_health),
            attack_range: v.num_or("attackRange", d.attack_range),
            shield_range: v.num_or("shieldRange", d.shield_range),
            damage_walker: v.num_or("attackDamageWalker", d.damage_walker),
            damage_tower: v.num_or("attackDamageTower", d.damage_tower),
            frames_per_move,
            // Upgrade cost semantics differ from other fields and are handled
            // by `Config::upgrade_cost`; here we store the raw values.
            cost_sp: v.num_or("cost1", if base.is_some() { 0.0 } else { 0.0 }),
            cost_mp: v.num_or("cost2", 0.0),
            shield_per_unit: v.num_or("shieldPerUnit", d.shield_per_unit),
            shield_bonus_per_y: v.num_or("shieldBonusPerY", d.shield_bonus_per_y),
            shield_decay: v.num_or("shieldDecay", d.shield_decay),
            generates_sp: v.num_or("generatesResource1", d.generates_sp),
            generates_mp: v.num_or("generatesResource2", d.generates_mp),
            self_destruct_damage_walker: v
                .num_or("selfDestructDamageWalker", d.self_destruct_damage_walker),
            self_destruct_damage_tower: v
                .num_or("selfDestructDamageTower", d.self_destruct_damage_tower),
            self_destruct_range: v.num_or("selfDestructRange", d.self_destruct_range),
            self_destruct_steps_required: v.num_or(
                "selfDestructStepsRequired",
                d.self_destruct_steps_required as f32,
            ) as u32,
            player_breach_damage: v.num_or("playerBreachDamage", d.player_breach_damage),
            refund_percentage: v.num_or("refundPercentage", d.refund_percentage),
            get_hit_radius: v.num_or("getHitRadius", d.get_hit_radius),
        }
    }
}

#[derive(Debug, Clone, Default)]
pub struct Resources {
    pub bits_per_round: f32,
    pub cores_per_round: f32,
    pub bit_decay_per_round: f32,
    pub bit_growth_rate: f32,
    pub turn_interval_for_bit_schedule: u32,
    pub starting_hp: f32,
    pub starting_bits: f32,
    pub starting_cores: f32,
    pub cores_for_player_damage: f32,
    pub max_bits: f32,
}

#[derive(Debug, Clone)]
pub struct Config {
    /// Base stats per unit index (0..6).
    pub base: [UnitStats; NUM_UNIT_TYPES],
    /// Upgraded stats per unit index; equals base if no upgrade exists.
    pub upgraded: [UnitStats; NUM_UNIT_TYPES],
    pub has_upgrade: [bool; NUM_UNIT_TYPES],
    /// SP/MP cost of applying an upgrade (defaults to base cost when the
    /// upgrade block does not override it, mirroring gamelib type_cost).
    pub upgrade_cost: [(f32, f32); NUM_UNIT_TYPES],
    pub shorthand: [String; 8],
    pub resources: Resources,
}

impl Config {
    pub fn parse(v: &Value) -> Result<Config, String> {
        let units = v
            .get("unitInformation")
            .and_then(|u| u.as_arr())
            .ok_or("missing unitInformation")?;
        if units.len() < 8 {
            return Err("unitInformation too short".into());
        }

        let mut base: [UnitStats; NUM_UNIT_TYPES] = Default::default();
        let mut upgraded: [UnitStats; NUM_UNIT_TYPES] = Default::default();
        let mut has_upgrade = [false; NUM_UNIT_TYPES];
        let mut upgrade_cost = [(0.0f32, 0.0f32); NUM_UNIT_TYPES];
        let mut shorthand: [String; 8] = Default::default();

        for i in 0..8 {
            shorthand[i] = units[i]
                .get("shorthand")
                .and_then(|s| s.as_str())
                .unwrap_or("")
                .to_string();
        }

        for i in 0..NUM_UNIT_TYPES {
            let u = &units[i];
            base[i] = UnitStats::from_json(u, None);
            if let Some(up) = u.get("upgrade") {
                has_upgrade[i] = true;
                let mut merged = UnitStats::from_json(up, Some(&base[i]));
                // Upgrade cost: absent fields fall back to the *base* cost
                // (see gamelib GameState.type_cost with upgrade=True).
                upgrade_cost[i] = (
                    up.num_or("cost1", base[i].cost_sp),
                    up.num_or("cost2", base[i].cost_mp),
                );
                merged.cost_sp = base[i].cost_sp + upgrade_cost[i].0;
                merged.cost_mp = base[i].cost_mp + upgrade_cost[i].1;
                upgraded[i] = merged;
            } else {
                upgraded[i] = base[i].clone();
                upgrade_cost[i] = (base[i].cost_sp, base[i].cost_mp);
            }
        }

        let r = v.get("resources").ok_or("missing resources")?;
        let resources = Resources {
            bits_per_round: r.num_or("bitsPerRound", 5.0),
            cores_per_round: r.num_or("coresPerRound", 5.0),
            bit_decay_per_round: r.num_or("bitDecayPerRound", 0.25),
            bit_growth_rate: r.num_or("bitGrowthRate", 1.0),
            turn_interval_for_bit_schedule: r.num_or("turnIntervalForBitSchedule", 10.0) as u32,
            starting_hp: r.num_or("startingHP", 30.0),
            starting_bits: r.num_or("startingBits", 5.0),
            starting_cores: r.num_or("startingCores", 40.0),
            cores_for_player_damage: r.num_or("coresForPlayerDamage", 1.0),
            max_bits: r.num_or("maxBits", 150.0),
        };

        Ok(Config {
            base,
            upgraded,
            has_upgrade,
            upgrade_cost,
            shorthand,
            resources,
        })
    }

    pub fn stats(&self, unit_type: usize, is_upgraded: bool) -> &UnitStats {
        if is_upgraded {
            &self.upgraded[unit_type]
        } else {
            &self.base[unit_type]
        }
    }

    pub fn is_structure(unit_type: usize) -> bool {
        unit_type < NUM_STRUCTURES
    }

    /// Max attack range over all unit definitions; used to bound targeting
    /// searches.
    pub fn max_attack_range(&self) -> f32 {
        let mut m: f32 = 0.0;
        for i in 0..NUM_UNIT_TYPES {
            m = m.max(self.base[i].attack_range).max(self.upgraded[i].attack_range);
        }
        m
    }
}
