//! Board state between action phases, frame parsing, deployment application,
//! and start-of-turn economics (removal refunds, resource income, MP decay).

use crate::config::*;
use crate::geometry::*;
use crate::json::Value;

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Structure {
    /// WALL / SUPPORT / TURRET.
    pub kind: usize,
    pub owner: usize,
    pub health: f32,
    pub upgraded: bool,
    pub pending_removal: bool,
}

#[derive(Debug, Clone)]
pub struct GameState {
    pub turn: u32,
    pub health: [f32; 2],
    pub sp: [f32; 2],
    pub mp: [f32; 2],
    /// One structure max per cell; indexed by geometry::idx.
    pub board: Vec<Option<Structure>>,
}

/// One build-phase action, in submission order (order matters: resources are
/// deducted sequentially).
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum BuildAction {
    Place { kind: usize, x: i32, y: i32 },
    Upgrade { x: i32, y: i32 },
    Remove { x: i32, y: i32 },
}

/// A full deployment for one player for one turn.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct Deployment {
    pub builds: Vec<BuildAction>,
    /// (mobile unit kind, x, y); one entry per single unit (stacks repeat).
    pub spawns: Vec<(usize, i32, i32)>,
}

impl GameState {
    pub fn initial(config: &Config) -> GameState {
        GameState {
            turn: 0,
            health: [config.resources.starting_hp; 2],
            sp: [config.resources.starting_cores; 2],
            mp: [config.resources.starting_bits; 2],
            board: vec![None; BOARD_CELLS],
        }
    }

    /// Parses a turn-frame (`turnInfo[0] == 0`) or action-frame JSON into a
    /// state snapshot. Mobile units present in action frames are ignored here;
    /// the simulator owns mobile unit tracking.
    pub fn from_frame(config: &Config, frame: &Value) -> Result<GameState, String> {
        let turn = frame
            .path(&["turnInfo"])
            .and_then(|t| t.idx(1))
            .and_then(|v| v.as_i64())
            .ok_or("missing turnInfo")? as u32;

        let p1 = frame.get("p1Stats").ok_or("missing p1Stats")?;
        let p2 = frame.get("p2Stats").ok_or("missing p2Stats")?;
        let stat = |v: &Value, i: usize| v.idx(i).and_then(|x| x.as_f32()).unwrap_or(0.0);

        let mut state = GameState {
            turn,
            health: [stat(p1, 0), stat(p2, 0)],
            sp: [stat(p1, 1), stat(p2, 1)],
            mp: [stat(p1, 2), stat(p2, 2)],
            board: vec![None; BOARD_CELLS],
        };

        for (player, key) in [(0usize, "p1Units"), (1usize, "p2Units")] {
            let units = frame.get(key).and_then(|u| u.as_arr()).ok_or("missing units")?;
            // Structures first (indices 0..3), then REMOVE (6) and UPGRADE (7)
            // markers, which annotate existing structures. Mobile unit lists
            // (3..6) are intentionally skipped.
            for kind in 0..NUM_STRUCTURES {
                if let Some(list) = units.get(kind).and_then(|l| l.as_arr()) {
                    for u in list {
                        let x = u.idx(0).and_then(|v| v.as_i64()).unwrap_or(-1) as i32;
                        let y = u.idx(1).and_then(|v| v.as_i64()).unwrap_or(-1) as i32;
                        let hp = u.idx(2).and_then(|v| v.as_f32()).unwrap_or(0.0);
                        if in_bounds(x, y) {
                            state.board[idx(x, y)] = Some(Structure {
                                kind,
                                owner: player,
                                health: hp,
                                upgraded: false,
                                pending_removal: false,
                            });
                        }
                    }
                }
            }
            for (marker, is_upgrade) in [(REMOVE, false), (UPGRADE, true)] {
                if let Some(list) = units.get(marker).and_then(|l| l.as_arr()) {
                    for u in list {
                        let x = u.idx(0).and_then(|v| v.as_i64()).unwrap_or(-1) as i32;
                        let y = u.idx(1).and_then(|v| v.as_i64()).unwrap_or(-1) as i32;
                        if in_bounds(x, y) {
                            if let Some(s) = state.board[idx(x, y)].as_mut() {
                                if is_upgrade {
                                    s.upgraded = true;
                                    // Health reported in the frame already
                                    // reflects the upgraded max; nothing to do.
                                } else {
                                    s.pending_removal = true;
                                }
                            }
                        }
                    }
                }
            }
        }
        let _ = config; // config currently unused here; kept for future season quirks
        Ok(state)
    }

    #[inline]
    pub fn structure_at(&self, x: i32, y: i32) -> Option<&Structure> {
        self.board[idx(x, y)].as_ref()
    }

    pub fn blocked_map(&self) -> Box<[bool; BOARD_CELLS]> {
        let mut blocked = Box::new([false; BOARD_CELLS]);
        for (i, s) in self.board.iter().enumerate() {
            if s.is_some() {
                blocked[i] = true;
            }
        }
        blocked
    }

    fn on_own_side(player: usize, y: i32) -> bool {
        if player == 0 {
            y < HALF_ARENA
        } else {
            y >= HALF_ARENA
        }
    }

    fn on_own_spawn_edge(player: usize, x: i32, y: i32) -> bool {
        let e = edges();
        if player == 0 {
            e[BOTTOM_LEFT].contains(&(x, y)) || e[BOTTOM_RIGHT].contains(&(x, y))
        } else {
            e[TOP_LEFT].contains(&(x, y)) || e[TOP_RIGHT].contains(&(x, y))
        }
    }

    pub fn can_place_structure(&self, player: usize, kind: usize, x: i32, y: i32, config: &Config) -> bool {
        Config::is_structure(kind)
            && in_bounds(x, y)
            && Self::on_own_side(player, y)
            && self.board[idx(x, y)].is_none()
            && self.sp[player] >= config.base[kind].cost_sp
    }

    pub fn can_spawn_mobile(&self, player: usize, kind: usize, x: i32, y: i32, config: &Config) -> bool {
        kind >= NUM_STRUCTURES
            && kind < NUM_UNIT_TYPES
            && in_bounds(x, y)
            && Self::on_own_spawn_edge(player, x, y)
            && self.board[idx(x, y)].is_none()
            && self.mp[player] >= config.base[kind].cost_mp
    }

    /// Applies one player's deployment in order, silently skipping invalid
    /// actions (the real engine ignores them too). Returns the number of
    /// actions applied.
    pub fn apply_deployment(&mut self, player: usize, dep: &Deployment, config: &Config) -> usize {
        let mut applied = 0;
        for b in &dep.builds {
            match *b {
                BuildAction::Place { kind, x, y } => {
                    if self.can_place_structure(player, kind, x, y, config) {
                        self.sp[player] -= config.base[kind].cost_sp;
                        self.board[idx(x, y)] = Some(Structure {
                            kind,
                            owner: player,
                            health: config.base[kind].start_health,
                            upgraded: false,
                            pending_removal: false,
                        });
                        applied += 1;
                    }
                }
                BuildAction::Upgrade { x, y } => {
                    if !in_bounds(x, y) || !Self::on_own_side(player, y) {
                        continue;
                    }
                    let cell = idx(x, y);
                    if let Some(s) = self.board[cell] {
                        let (cost_sp, cost_mp) = config.upgrade_cost[s.kind];
                        if s.owner == player
                            && !s.upgraded
                            && config.has_upgrade[s.kind]
                            && self.sp[player] >= cost_sp
                            && self.mp[player] >= cost_mp
                        {
                            self.sp[player] -= cost_sp;
                            self.mp[player] -= cost_mp;
                            let su = self.board[cell].as_mut().unwrap();
                            // Health scales up by the max-health delta
                            // (current damage is preserved).
                            let extra =
                                config.upgraded[s.kind].start_health - config.base[s.kind].start_health;
                            su.upgraded = true;
                            su.health += extra;
                            applied += 1;
                        }
                    }
                }
                BuildAction::Remove { x, y } => {
                    if !in_bounds(x, y) || !Self::on_own_side(player, y) {
                        continue;
                    }
                    if let Some(s) = self.board[idx(x, y)].as_mut() {
                        if s.owner == player {
                            s.pending_removal = true;
                            applied += 1;
                        }
                    }
                }
            }
        }
        applied
    }

    /// Start-of-turn upkeep for both players, in engine order:
    /// 1. flagged structures are removed and partially refunded,
    /// 2. MP decays,
    /// 3. per-round + structure-generated income is added,
    /// 4. resources are rounded to 0.1 (the engine reports 0.1 precision).
    pub fn begin_turn(&mut self, config: &Config) {
        self.turn += 1;

        // 1. Removals + refunds.
        for i in 0..BOARD_CELLS {
            if let Some(s) = self.board[i] {
                if s.pending_removal {
                    let stats = config.stats(s.kind, s.upgraded);
                    let total_cost = if s.upgraded {
                        config.base[s.kind].cost_sp + config.upgrade_cost[s.kind].0
                    } else {
                        config.base[s.kind].cost_sp
                    };
                    let refund = stats.refund_percentage
                        * total_cost
                        * (s.health / stats.start_health).clamp(0.0, 1.0);
                    self.sp[s.owner] += refund;
                    self.board[i] = None;
                }
            }
        }

        // 2 + 3. Resource update.
        let r = &config.resources;
        let ramp_ups = (self.turn / r.turn_interval_for_bit_schedule) as f32;
        for p in 0..2 {
            self.mp[p] *= 1.0 - r.bit_decay_per_round;
            self.mp[p] += r.bits_per_round + r.bit_growth_rate * ramp_ups;
            self.sp[p] += r.cores_per_round;
        }

        // Structure-generated resources (e.g. season-5 supports generate SP).
        for i in 0..BOARD_CELLS {
            if let Some(s) = self.board[i] {
                let stats = config.stats(s.kind, s.upgraded);
                self.sp[s.owner] += stats.generates_sp;
                self.mp[s.owner] += stats.generates_mp;
            }
        }

        // 4. Round + cap.
        for p in 0..2 {
            self.mp[p] = (self.mp[p] * 10.0).round() / 10.0;
            self.sp[p] = (self.sp[p] * 10.0).round() / 10.0;
            if self.mp[p] > r.max_bits {
                self.mp[p] = r.max_bits;
            }
        }
    }

    /// Serializes a deployment into the two protocol lines (build, deploy).
    pub fn serialize_deployment(dep: &Deployment, config: &Config) -> (String, String) {
        let mut builds: Vec<(&str, i32, i32)> = Vec::new();
        for b in &dep.builds {
            match *b {
                BuildAction::Place { kind, x, y } => {
                    builds.push((config.shorthand[kind].as_str(), x, y))
                }
                BuildAction::Upgrade { x, y } => {
                    builds.push((config.shorthand[UPGRADE].as_str(), x, y))
                }
                BuildAction::Remove { x, y } => {
                    builds.push((config.shorthand[REMOVE].as_str(), x, y))
                }
            }
        }
        let spawns: Vec<(&str, i32, i32)> = dep
            .spawns
            .iter()
            .map(|&(k, x, y)| (config.shorthand[k].as_str(), x, y))
            .collect();
        (
            crate::json::write_placements(&builds),
            crate::json::write_placements(&spawns),
        )
    }
}
