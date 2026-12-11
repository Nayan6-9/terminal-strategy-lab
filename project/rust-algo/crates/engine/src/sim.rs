//! Action-phase simulator: the forward model MCTS needs. Simulates unit
//! movement (via the pathfinding port), support shielding, targeting and
//! combat, self-destructs, breaches, and structure destruction, frame by
//! frame, until no mobile units remain.
//!
//! Frame order (per the official docs):
//!   1. each mobile unit moves if it is due to move (arrival = breach or
//!      self-destruct),
//!   2. supports grant shields to newly-in-range friendly mobile units,
//!   3. all units attack (damage is simultaneous: units killed this frame
//!      still attack; corpses are not retargeted),
//!   4. dead units are removed; destroyed structures trigger repathing.
//!
//! Ambiguities vs. the real engine (validated/refined against replays):
//!   * attack iteration order (structures in board order, then mobiles in
//!     spawn order),
//!   * shield timing at the spawn frame (granted),
//!   * cores awarded on breach go to the *damaged* player
//!     (`coresForPlayerDamage`).

use crate::config::*;
use crate::geometry::*;
use crate::pathfinding::{self, PathField};
use crate::state::{Deployment, GameState};
use std::collections::HashMap;
use std::rc::Rc;

#[derive(Debug, Clone)]
pub struct MobileUnit {
    pub kind: usize,
    pub owner: usize,
    pub health: f32,
    pub x: i32,
    pub y: i32,
    pub target_edge: usize,
    pub prev_dir: u8,
    pub steps_moved: u32,
    pub alive: bool,
    /// Support tiles that have already shielded this unit (one grant per
    /// support per unit).
    shielded_by: Vec<u16>,
}

/// What happened during one action phase; used for value targets and reward
/// shaping during training, and for debugging.
#[derive(Debug, Clone, Default)]
pub struct TurnOutcome {
    /// Health damage dealt TO each player by breaches.
    pub breach_damage: [f32; 2],
    /// Total SP value of structures each player LOST.
    pub structure_value_lost: [f32; 2],
    /// Units that scored (breached), per owner.
    pub scored_units: [u32; 2],
    pub frames: u32,
}

/// Optional event capture for replay validation.
#[derive(Debug, Clone, Default)]
pub struct EventLog {
    /// (frame, owner, kind, from, to)
    pub moves: Vec<(u32, usize, usize, (i32, i32), (i32, i32))>,
    /// (frame, owner, x, y)
    pub breaches: Vec<(u32, usize, i32, i32)>,
    /// (frame, owner, x, y)
    pub self_destructs: Vec<(u32, usize, i32, i32)>,
    /// (frame, victim_owner, x, y, was_structure)
    pub deaths: Vec<(u32, usize, i32, i32, bool)>,
}

struct FieldCache {
    /// Connected-component label per unblocked cell (usize::MAX = blocked).
    comp: Vec<usize>,
    fields: HashMap<(usize, usize), Rc<PathField>>,
}

impl FieldCache {
    fn rebuild(blocked: &[bool; BOARD_CELLS]) -> FieldCache {
        let mut comp = vec![usize::MAX; BOARD_CELLS];
        let mut next = 0;
        for (x, y) in all_cells() {
            let i = idx(x, y);
            if blocked[i] || comp[i] != usize::MAX {
                continue;
            }
            // Flood fill.
            let mut stack = vec![(x, y)];
            comp[i] = next;
            while let Some((cx, cy)) = stack.pop() {
                for (nx, ny) in [(cx, cy + 1), (cx, cy - 1), (cx + 1, cy), (cx - 1, cy)] {
                    if in_bounds(nx, ny) {
                        let ni = idx(nx, ny);
                        if !blocked[ni] && comp[ni] == usize::MAX {
                            comp[ni] = next;
                            stack.push((nx, ny));
                        }
                    }
                }
            }
            next += 1;
        }
        FieldCache {
            comp,
            fields: HashMap::new(),
        }
    }

    fn field(
        &mut self,
        pos: (i32, i32),
        target_edge: usize,
        blocked: &[bool; BOARD_CELLS],
    ) -> Option<Rc<PathField>> {
        let label = self.comp[idx(pos.0, pos.1)];
        if label == usize::MAX {
            return None;
        }
        if let Some(f) = self.fields.get(&(target_edge, label)) {
            return Some(f.clone());
        }
        let f = Rc::new(pathfinding::compute_field(pos, target_edge, blocked)?);
        self.fields.insert((target_edge, label), f.clone());
        Some(f)
    }
}

pub struct Simulator<'a> {
    pub config: &'a Config,
    range_tables: HashMap<u32, RangeTable>,
}

fn range_key(r: f32) -> u32 {
    (r * 100.0).round() as u32
}

impl<'a> Simulator<'a> {
    pub fn new(config: &'a Config) -> Simulator<'a> {
        let mut sim = Simulator {
            config,
            range_tables: HashMap::new(),
        };
        // Precompute range tables for every distinct range in the config.
        let hit = config.base[WALL].get_hit_radius;
        for i in 0..NUM_UNIT_TYPES {
            for stats in [&config.base[i], &config.upgraded[i]] {
                for r in [
                    stats.attack_range,
                    stats.shield_range,
                    stats.self_destruct_range,
                ] {
                    if r > 0.0 {
                        sim.range_tables
                            .entry(range_key(r))
                            .or_insert_with(|| RangeTable::new(r, hit));
                    }
                }
            }
        }
        sim
    }

    fn table(&self, r: f32) -> Option<&RangeTable> {
        self.range_tables.get(&range_key(r))
    }

    /// Runs a full turn: applies both deployments, simulates the action
    /// phase, then advances start-of-turn upkeep for the next turn.
    pub fn simulate_turn(
        &self,
        state: &mut GameState,
        dep0: &Deployment,
        dep1: &Deployment,
        events: Option<&mut EventLog>,
    ) -> TurnOutcome {
        state.apply_deployment(0, dep0, self.config);
        state.apply_deployment(1, dep1, self.config);
        let outcome = self.simulate_action_phase(state, &dep0.spawns, &dep1.spawns, events);
        state.begin_turn(self.config);
        outcome
    }

    /// Simulates only the action phase. `spawns0`/`spawns1` are the mobile
    /// unit spawn lists (kind, x, y), already validated/paid by
    /// apply_deployment.
    pub fn simulate_action_phase(
        &self,
        state: &mut GameState,
        spawns0: &[(usize, i32, i32)],
        spawns1: &[(usize, i32, i32)],
        mut events: Option<&mut EventLog>,
    ) -> TurnOutcome {
        let mut outcome = TurnOutcome::default();
        let mut units: Vec<MobileUnit> = Vec::new();

        for (player, spawns) in [(0usize, spawns0), (1usize, spawns1)] {
            for &(kind, x, y) in spawns {
                if kind < NUM_STRUCTURES || kind >= NUM_UNIT_TYPES || !in_bounds(x, y) {
                    continue;
                }
                units.push(MobileUnit {
                    kind,
                    owner: player,
                    health: self.config.base[kind].start_health,
                    x,
                    y,
                    target_edge: if player == 0 {
                        target_edge(x, y)
                    } else {
                        // Player 1 units target the bottom edges: mirror the
                        // quadrant logic.
                        target_edge(x, y)
                    },
                    prev_dir: 0,
                    steps_moved: 0,
                    alive: true,
                    shielded_by: Vec::new(),
                });
            }
        }

        if units.is_empty() {
            return outcome;
        }

        let mut blocked = state.blocked_map();
        let mut cache = FieldCache::rebuild(&blocked);

        // Spawn-frame shields.
        self.grant_shields(state, &mut units);

        let max_frames = 2000;
        for frame in 1..=max_frames {
            outcome.frames = frame;
            let mut board_changed = false;

            // -- 1. Movement ------------------------------------------------
            for ui in 0..units.len() {
                if !units[ui].alive {
                    continue;
                }
                let fpm = self.config.base[units[ui].kind].frames_per_move.max(1);
                if frame % fpm != 0 {
                    continue;
                }
                let pos = (units[ui].x, units[ui].y);
                let edge = units[ui].target_edge;
                let field = match cache.field(pos, edge, &blocked) {
                    Some(f) => f,
                    None => continue,
                };
                if field.pathlength[idx(pos.0, pos.1)] == 0 {
                    // Already at destination (e.g. spawned walled-in).
                    self.arrive(state, &mut units, ui, &mut outcome, &mut events, frame, &mut board_changed);
                } else {
                    let next = pathfinding::choose_next_move(pos, units[ui].prev_dir, &field, &blocked);
                    if next != pos {
                        units[ui].prev_dir = pathfinding::step_direction(pos, next);
                        units[ui].x = next.0;
                        units[ui].y = next.1;
                        units[ui].steps_moved += 1;
                        if let Some(ev) = events.as_deref_mut() {
                            ev.moves.push((frame, units[ui].owner, units[ui].kind, pos, next));
                        }
                        if field.pathlength[idx(next.0, next.1)] == 0 {
                            self.arrive(state, &mut units, ui, &mut outcome, &mut events, frame, &mut board_changed);
                        }
                    }
                }
            }

            // -- 2. Shields -------------------------------------------------
            self.grant_shields(state, &mut units);

            // -- 3. Attacks -------------------------------------------------
            // Structures first (board order), then mobiles (spawn order).
            // Damage lands immediately; units killed earlier in the frame
            // still attack (simultaneity), but cannot be chosen as targets
            // once health <= 0.
            for (x, y) in all_cells() {
                let (kind, owner, upgraded, alive) = match state.board[idx(x, y)] {
                    Some(s) => (s.kind, s.owner, s.upgraded, s.health > 0.0),
                    None => continue,
                };
                if !alive {
                    continue;
                }
                let stats = self.config.stats(kind, upgraded);
                if stats.damage_walker <= 0.0 && stats.damage_tower <= 0.0 {
                    continue;
                }
                self.attack_once(state, &mut units, (x, y), owner, stats, &mut outcome, &mut board_changed, &mut events, frame);
            }
            for ui in 0..units.len() {
                if !units[ui].alive {
                    continue;
                }
                let (kind, owner) = (units[ui].kind, units[ui].owner);
                let stats = &self.config.base[kind];
                if stats.damage_walker <= 0.0 && stats.damage_tower <= 0.0 {
                    continue;
                }
                let pos = (units[ui].x, units[ui].y);
                self.attack_once(state, &mut units, pos, owner, stats, &mut outcome, &mut board_changed, &mut events, frame);
            }

            // -- 4. Cleanup -------------------------------------------------
            for u in units.iter_mut() {
                if u.alive && u.health <= 0.0 {
                    u.alive = false;
                    if let Some(ev) = events.as_deref_mut() {
                        ev.deaths.push((frame, u.owner, u.x, u.y, false));
                    }
                }
            }
            for (x, y) in all_cells() {
                let cell = idx(x, y);
                if let Some(s) = state.board[cell] {
                    if s.health <= 0.0 {
                        let value = if s.upgraded {
                            self.config.base[s.kind].cost_sp + self.config.upgrade_cost[s.kind].0
                        } else {
                            self.config.base[s.kind].cost_sp
                        };
                        outcome.structure_value_lost[s.owner] += value;
                        state.board[cell] = None;
                        board_changed = true;
                        if let Some(ev) = events.as_deref_mut() {
                            ev.deaths.push((frame, s.owner, x, y, true));
                        }
                    }
                }
            }

            if board_changed {
                blocked = state.blocked_map();
                cache = FieldCache::rebuild(&blocked);
                // Units repath from scratch; direction memory persists.
            }

            if units.iter().all(|u| !u.alive) {
                break;
            }
        }

        outcome
    }

    /// Handles a unit reaching pathlength-0: breach if on the target edge,
    /// otherwise self-destruct.
    #[allow(clippy::too_many_arguments)]
    fn arrive(
        &self,
        state: &mut GameState,
        units: &mut [MobileUnit],
        ui: usize,
        outcome: &mut TurnOutcome,
        events: &mut Option<&mut EventLog>,
        frame: u32,
        board_changed: &mut bool,
    ) {
        let (x, y, owner, kind) = {
            let u = &units[ui];
            (u.x, u.y, u.owner, u.kind)
        };
        let stats = &self.config.base[kind];
        let on_target_edge = edges()[units[ui].target_edge].contains(&(x, y));

        if on_target_edge {
            let victim = 1 - owner;
            state.health[victim] -= stats.player_breach_damage;
            // The damaged player is compensated with SP.
            state.sp[victim] +=
                self.config.resources.cores_for_player_damage * stats.player_breach_damage;
            outcome.breach_damage[victim] += stats.player_breach_damage;
            outcome.scored_units[owner] += 1;
            units[ui].alive = false;
            if let Some(ev) = events.as_deref_mut() {
                ev.breaches.push((frame, owner, x, y));
            }
        } else {
            // Self-destruct. Damage only if the unit walked far enough.
            if units[ui].steps_moved >= stats.self_destruct_steps_required
                && stats.self_destruct_range > 0.0
            {
                if let Some(table) = self.table(stats.self_destruct_range) {
                    let offsets = table.offsets.clone();
                    for (dx, dy) in offsets {
                        let (tx, ty) = (x + dx, y + dy);
                        if !in_bounds(tx, ty) {
                            continue;
                        }
                        // Enemy structures.
                        if let Some(s) = state.board[idx(tx, ty)].as_mut() {
                            if s.owner != owner && s.health > 0.0 {
                                s.health -= stats.self_destruct_damage_tower;
                                if s.health <= 0.0 {
                                    *board_changed = true;
                                }
                            }
                        }
                        // Enemy mobiles.
                        for other in units.iter_mut() {
                            if other.alive
                                && other.owner != owner
                                && other.x == tx
                                && other.y == ty
                            {
                                other.health -= stats.self_destruct_damage_walker;
                            }
                        }
                    }
                }
            }
            units[ui].alive = false;
            if let Some(ev) = events.as_deref_mut() {
                ev.self_destructs.push((frame, owner, x, y));
            }
        }
    }

    /// One attack by the unit/structure at `pos` owned by `owner` with
    /// `stats`: pick a target per the engine's priority rules, apply damage.
    #[allow(clippy::too_many_arguments)]
    fn attack_once(
        &self,
        state: &mut GameState,
        units: &mut [MobileUnit],
        pos: (i32, i32),
        owner: usize,
        stats: &UnitStats,
        outcome: &mut TurnOutcome,
        board_changed: &mut bool,
        _events: &mut Option<&mut EventLog>,
        _frame: u32,
    ) {
        if stats.attack_range <= 0.0 {
            return;
        }
        let table = match self.table(stats.attack_range) {
            Some(t) => t,
            None => return,
        };

        // Target selection state, mirroring GameState.get_target.
        #[derive(Clone, Copy)]
        enum Target {
            Mobile(usize),
            Structure(usize),
        }
        let mut target: Option<Target> = None;
        let mut t_stationary = true;
        let mut t_distance = f32::MAX;
        let mut t_health = f32::MAX;
        let mut t_y = ARENA_SIZE;
        let mut t_x_distance = -1.0f32;

        for &(dx, dy) in &table.offsets {
            let (tx, ty) = (pos.0 + dx, pos.1 + dy);
            if !in_bounds(tx, ty) {
                continue;
            }
            let dist = distance(pos, (tx, ty));

            // Collect candidates at this cell: the structure, then any
            // mobile units.
            let mut consider = |is_structure: bool,
                                cand: Target,
                                health: f32,
                                target: &mut Option<Target>,
                                t_stationary: &mut bool,
                                t_distance: &mut f32,
                                t_health: &mut f32,
                                t_y: &mut i32,
                                t_x_distance: &mut f32| {
                let mut new_target = false;
                if *t_stationary && !is_structure {
                    new_target = true;
                } else if !*t_stationary && is_structure {
                    return;
                }
                if *t_distance > dist {
                    new_target = true;
                } else if *t_distance < dist && !new_target {
                    return;
                }
                if *t_health > health {
                    new_target = true;
                } else if *t_health < health && !new_target {
                    return;
                }
                // Furthest downfield relative to the attacker's owner.
                if owner == 0 {
                    if *t_y > ty {
                        new_target = true;
                    } else if *t_y < ty && !new_target {
                        return;
                    }
                } else if *t_y < ty {
                    new_target = true;
                } else if *t_y > ty && !new_target {
                    return;
                }
                let x_dist = (HALF_ARENA as f32 - 0.5 - tx as f32).abs();
                if *t_x_distance < x_dist {
                    new_target = true;
                }
                if new_target {
                    *target = Some(cand);
                    *t_stationary = is_structure;
                    *t_distance = dist;
                    *t_health = health;
                    *t_y = ty;
                    *t_x_distance = x_dist;
                }
            };

            if stats.damage_tower > 0.0 {
                if let Some(s) = state.board[idx(tx, ty)] {
                    if s.owner != owner && s.health > 0.0 {
                        consider(
                            true,
                            Target::Structure(idx(tx, ty)),
                            s.health,
                            &mut target,
                            &mut t_stationary,
                            &mut t_distance,
                            &mut t_health,
                            &mut t_y,
                            &mut t_x_distance,
                        );
                    }
                }
            }
            if stats.damage_walker > 0.0 {
                for (ui, u) in units.iter().enumerate() {
                    if u.alive && u.owner != owner && u.health > 0.0 && u.x == tx && u.y == ty {
                        consider(
                            false,
                            Target::Mobile(ui),
                            u.health,
                            &mut target,
                            &mut t_stationary,
                            &mut t_distance,
                            &mut t_health,
                            &mut t_y,
                            &mut t_x_distance,
                        );
                    }
                }
            }
        }

        match target {
            Some(Target::Structure(cell)) => {
                if let Some(s) = state.board[cell].as_mut() {
                    s.health -= stats.damage_tower;
                    if s.health <= 0.0 {
                        *board_changed = true;
                    }
                    let _ = outcome;
                }
            }
            Some(Target::Mobile(ui)) => {
                units[ui].health -= stats.damage_walker;
            }
            None => {}
        }
    }

    /// Supports grant shields to friendly mobile units in range, once per
    /// (support, unit) pair.
    fn grant_shields(&self, state: &GameState, units: &mut [MobileUnit]) {
        for (x, y) in all_cells() {
            let s = match state.board[idx(x, y)] {
                Some(s) if s.kind == SUPPORT && s.health > 0.0 => s,
                _ => continue,
            };
            let stats = self.config.stats(SUPPORT, s.upgraded);
            if stats.shield_per_unit <= 0.0 && stats.shield_bonus_per_y <= 0.0 {
                continue;
            }
            if stats.shield_range <= 0.0 {
                continue;
            }
            let hit = stats.get_hit_radius;
            let range = stats.shield_range;
            let tile = idx(x, y) as u16;
            // Progress toward the enemy: raw y for player 0, mirrored for
            // player 1 (shieldBonusPerY rewards forward supports).
            let y_progress = if s.owner == 0 {
                y as f32
            } else {
                (ARENA_SIZE - 1 - y) as f32
            };
            let amount = stats.shield_per_unit + stats.shield_bonus_per_y * y_progress;
            for u in units.iter_mut() {
                if !u.alive || u.owner != s.owner {
                    continue;
                }
                if u.shielded_by.contains(&tile) {
                    continue;
                }
                if distance((x, y), (u.x, u.y)) < range + hit {
                    u.health += amount;
                    u.shielded_by.push(tile);
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::state::BuildAction;

    fn test_config() -> Config {
        let cfg_str = std::fs::read_to_string(
            std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
                .join("../../../game-configs.json"),
        )
        .expect("game-configs.json");
        let v = crate::json::parse(&cfg_str).unwrap();
        Config::parse(&v).unwrap()
    }

    #[test]
    fn scout_scores_on_open_board() {
        let config = test_config();
        let sim = Simulator::new(&config);
        let mut state = GameState::initial(&config);
        let dep0 = Deployment {
            builds: vec![],
            spawns: vec![(SCOUT, 13, 0)],
        };
        let dep1 = Deployment::default();
        let out = sim.simulate_turn(&mut state, &dep0, &dep1, None);
        assert_eq!(out.scored_units[0], 1);
        assert!(state.health[1] < config.resources.starting_hp);
    }

    #[test]
    fn live_supports_stack_shields_once_each() {
        let config = test_config();
        assert_eq!(config.base[SUPPORT].shield_range, 3.5);
        assert_eq!(config.base[SUPPORT].shield_per_unit, 3.0);
        assert_eq!(config.upgraded[SUPPORT].shield_range, 7.0);
        assert_eq!(config.upgraded[SUPPORT].shield_per_unit, 4.0);
        assert_eq!(config.upgraded[SUPPORT].shield_bonus_per_y, 0.3);
        // The live config omits wall-upgrade cost1; official gamelib semantics
        // fall back to the base placement cost, so upgrading costs 1 SP.
        assert_eq!(config.upgrade_cost[WALL].0, 1.0);

        let sim = Simulator::new(&config);
        let mut state = GameState::initial(&config);
        state.apply_deployment(
            0,
            &Deployment {
                builds: vec![
                    BuildAction::Place { kind: SUPPORT, x: 12, y: 2 },
                    BuildAction::Place { kind: SUPPORT, x: 14, y: 2 },
                ],
                spawns: vec![],
            },
            &config,
        );
        let mut units = vec![MobileUnit {
            kind: SCOUT,
            owner: 0,
            health: config.base[SCOUT].start_health,
            x: 13,
            y: 0,
            target_edge: TOP_RIGHT,
            prev_dir: 0,
            steps_moved: 0,
            alive: true,
            shielded_by: Vec::new(),
        }];

        sim.grant_shields(&state, &mut units);
        assert_eq!(units[0].health, config.base[SCOUT].start_health + 6.0);
        // A support can shield a given unit only once, even while it remains
        // inside the overlapping ranges on later frames.
        sim.grant_shields(&state, &mut units);
        assert_eq!(units[0].health, config.base[SCOUT].start_health + 6.0);
    }

    #[test]
    fn turret_kills_scout() {
        let config = test_config();
        let sim = Simulator::new(&config);
        let mut state = GameState::initial(&config);
        // Enemy wall across their whole front with a single defended gap at
        // x=14: the scout is forced through the funnel and shot down.
        let mut builds = Vec::new();
        for x in 0..28 {
            if x != 14 {
                builds.push(BuildAction::Place { kind: WALL, x, y: 14 });
            }
        }
        builds.push(BuildAction::Place { kind: TURRET, x: 13, y: 15 });
        builds.push(BuildAction::Place { kind: TURRET, x: 15, y: 15 });
        builds.push(BuildAction::Place { kind: TURRET, x: 14, y: 16 });
        let dep1 = Deployment { builds, spawns: vec![] };
        let dep0 = Deployment {
            builds: vec![],
            spawns: vec![(SCOUT, 13, 0)],
        };
        let out = sim.simulate_turn(&mut state, &dep0, &dep1, None);
        assert_eq!(out.scored_units[0], 0, "scout should die in the funnel");
        assert_eq!(state.health[1], config.resources.starting_hp);
    }

    #[test]
    fn walled_in_scout_self_destructs_harmlessly() {
        let config = test_config();
        let sim = Simulator::new(&config);
        let mut state = GameState::initial(&config);
        // Fully wall in the spawn point before spawning.
        let dep0 = Deployment {
            builds: vec![
                BuildAction::Place { kind: WALL, x: 12, y: 1 },
                BuildAction::Place { kind: WALL, x: 13, y: 1 },
                BuildAction::Place { kind: WALL, x: 14, y: 1 },
                BuildAction::Place { kind: WALL, x: 14, y: 0 },
            ],
            spawns: vec![(SCOUT, 13, 0)],
        };
        let dep1 = Deployment::default();
        let out = sim.simulate_turn(&mut state, &dep0, &dep1, None);
        assert_eq!(out.scored_units[0], 0);
        assert_eq!(out.breach_damage[1], 0.0);
    }

    #[test]
    fn economy_advances() {
        let config = test_config();
        let sim = Simulator::new(&config);
        let mut state = GameState::initial(&config);
        let sp_before = state.sp[0];
        let mp_before = state.mp[0];
        sim.simulate_turn(&mut state, &Deployment::default(), &Deployment::default(), None);
        assert_eq!(state.turn, 1);
        assert!(state.sp[0] > sp_before, "SP income");
        // MP: decay then +5.
        let expected = ((mp_before * (1.0 - config.resources.bit_decay_per_round)
            + config.resources.bits_per_round)
            * 10.0)
            .round()
            / 10.0;
        assert!((state.mp[0] - expected).abs() < 1e-3);
    }
}
