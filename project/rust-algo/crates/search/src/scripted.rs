//! Scripted opponents for training curricula: a faithful Rust port of the
//! python-algo starter strategy, and a mindless all-in rusher. Both are
//! perspective-generic (play as either seat) and build their deployments
//! through PendingTurn, so everything they emit is legal by construction.
//!
//! Purpose: mirror self-play starting from a behavior-cloned (stall-heavy)
//! prior can take many iterations to discover that open boards get punished.
//! Pitting the net against opponents that attack from turn 0 teaches that
//! lesson directly -- see training/pipeline.py.

use crate::actions::{Action, PendingTurn};
use crate::features::flip_cell;
use crate::mcts::Rng;
use engine::config::*;
use engine::geometry::*;
use engine::pathfinding::full_path;
use engine::sim::EventLog;
use engine::state::{Deployment, GameState};

/// Rust port of python-algo/algo_strategy.py (`starter_strategy`), stateful
/// like the original: it tracks where it got scored on and builds reactive
/// turrets there.
pub struct StarterBot {
    pub player: usize,
    /// Perspective coords (own side at the bottom) of cells we were
    /// breached at.
    scored_on: Vec<(i32, i32)>,
    rng: Rng,
}

impl StarterBot {
    pub fn new(player: usize, seed: u64) -> StarterBot {
        StarterBot {
            player,
            scored_on: Vec::new(),
            rng: Rng::new(seed),
        }
    }

    /// Feed the action-phase event log after each simulated turn so
    /// reactive defense works like the original (on_action_frame).
    pub fn observe(&mut self, log: &EventLog) {
        for &(_frame, owner, x, y) in &log.breaches {
            if owner != self.player {
                self.scored_on.push(self.to_perspective(x, y));
            }
        }
    }

    fn to_perspective(&self, x: i32, y: i32) -> (i32, i32) {
        if self.player == 1 {
            flip_cell(x, y)
        } else {
            (x, y)
        }
    }

    fn to_real(&self, x: i32, y: i32) -> (i32, i32) {
        // flip_cell is its own inverse.
        self.to_perspective(x, y)
    }

    pub fn deployment(&mut self, state: &GameState, config: &Config) -> Deployment {
        let mut pending = PendingTurn::new(state, self.player);

        // -- build_defences: fixed turrets, walls shielding them, upgrades.
        const TURRETS: [(i32, i32); 6] = [(0, 13), (27, 13), (8, 11), (19, 11), (13, 11), (14, 11)];
        const WALLS: [(i32, i32); 2] = [(8, 12), (19, 12)];
        for &(px, py) in &TURRETS {
            self.try_place(&mut pending, state, config, TURRET, px, py);
        }
        for &(px, py) in &WALLS {
            self.try_place(&mut pending, state, config, WALL, px, py);
            self.try_upgrade(&mut pending, state, config, px, py);
        }

        // -- build_reactive_defense: turret one space above each breach.
        let scored: Vec<(i32, i32)> = self.scored_on.clone();
        for (px, py) in scored {
            self.try_place(&mut pending, state, config, TURRET, px, py + 1);
        }

        if state.turn < 5 {
            self.stall_with_interceptors(&mut pending, state, config);
        } else if self.enemy_front_units(state) > 10 {
            self.demolisher_line(&mut pending, state, config);
        } else {
            // Scouts every other turn, from the safer of the two center
            // back cells; spare SP into supports.
            if state.turn % 2 == 1 {
                let (px, py) = self.least_damage_spawn(state, config, &[(13, 0), (14, 0)]);
                self.spawn_all(&mut pending, state, config, SCOUT, px, py);
            }
            const SUPPORTS: [(i32, i32); 4] = [(13, 2), (14, 2), (13, 3), (14, 3)];
            for &(px, py) in &SUPPORTS {
                self.try_place(&mut pending, state, config, SUPPORT, px, py);
            }
        }

        pending.to_deployment()
    }

    fn try_place(
        &self,
        pending: &mut PendingTurn,
        state: &GameState,
        config: &Config,
        kind: usize,
        px: i32,
        py: i32,
    ) -> bool {
        let (x, y) = self.to_real(px, py);
        let action = Action::Place { kind, x, y };
        if pending.is_legal(state, config, action) {
            pending.apply(state, config, action);
            return true;
        }
        false
    }

    fn try_upgrade(
        &self,
        pending: &mut PendingTurn,
        state: &GameState,
        config: &Config,
        px: i32,
        py: i32,
    ) {
        let (x, y) = self.to_real(px, py);
        let action = Action::Upgrade { x, y };
        if pending.is_legal(state, config, action) {
            pending.apply(state, config, action);
        }
    }

    fn spawn_all(
        &self,
        pending: &mut PendingTurn,
        state: &GameState,
        config: &Config,
        kind: usize,
        px: i32,
        py: i32,
    ) {
        let (x, y) = self.to_real(px, py);
        let action = Action::Spawn { kind, x, y };
        while pending.is_legal(state, config, action) {
            pending.apply(state, config, action);
        }
    }

    /// stall_with_interceptors: dump MP into interceptors at random
    /// unblocked friendly edge cells.
    fn stall_with_interceptors(
        &mut self,
        pending: &mut PendingTurn,
        state: &GameState,
        config: &Config,
    ) {
        let e = edges();
        let mut cells: Vec<(i32, i32)> = if self.player == 0 {
            e[BOTTOM_LEFT].iter().chain(e[BOTTOM_RIGHT].iter()).cloned().collect()
        } else {
            e[TOP_LEFT].iter().chain(e[TOP_RIGHT].iter()).cloned().collect()
        };
        cells.retain(|&(x, y)| state.board[idx(x, y)].is_none());
        if cells.is_empty() {
            return;
        }
        let cost = config.base[INTERCEPTOR].cost_mp.max(0.001);
        while pending.mp >= cost {
            let (x, y) = cells[(self.rng.next_u64() as usize) % cells.len()];
            let action = Action::Spawn { kind: INTERCEPTOR, x, y };
            if !pending.is_legal(state, config, action) {
                break;
            }
            pending.apply(state, config, action);
        }
    }

    /// detect_enemy_unit(valid_y=[14, 15]): enemy stationary units on their
    /// two front rows (perspective).
    fn enemy_front_units(&self, state: &GameState) -> usize {
        let mut count = 0;
        for py in [14, 15] {
            for px in 0..ARENA_SIZE {
                if !in_bounds_perspective(px, py) {
                    continue;
                }
                let (x, y) = self.to_real(px, py);
                if matches!(state.board[idx(x, y)], Some(s) if s.owner != self.player) {
                    count += 1;
                }
            }
        }
        count
    }

    /// demolisher_line_strategy: wall line on row 11, demolishers behind it.
    fn demolisher_line(&self, pending: &mut PendingTurn, state: &GameState, config: &Config) {
        for px in (6..=27).rev() {
            self.try_place(pending, state, config, WALL, px, 11);
        }
        self.spawn_all(pending, state, config, DEMOLISHER, 24, 10);
    }

    /// least_damage_spawn_location: walk each candidate's path and sum
    /// turret damage it would soak; pick the safest.
    fn least_damage_spawn(
        &self,
        state: &GameState,
        config: &Config,
        options: &[(i32, i32)],
    ) -> (i32, i32) {
        let mut blocked = [false; BOARD_CELLS];
        for (i, s) in state.board.iter().enumerate() {
            blocked[i] = s.is_some();
        }

        let mut best = options[0];
        let mut best_damage = f32::INFINITY;
        for &(px, py) in options {
            let (x, y) = self.to_real(px, py);
            if state.board[idx(x, y)].is_some() {
                continue;
            }
            let path = match full_path((x, y), target_edge(x, y), &blocked) {
                Some(p) => p,
                None => continue,
            };
            let mut damage = 0.0f32;
            for &(cx, cy) in &path {
                for (bx, by) in all_cells() {
                    if let Some(s) = state.board[idx(bx, by)] {
                        if s.owner != self.player && s.kind == TURRET {
                            let stats = config.stats(TURRET, s.upgraded);
                            if distance((cx, cy), (bx, by)) <= stats.attack_range {
                                damage += stats.damage_walker;
                            }
                        }
                    }
                }
            }
            if damage < best_damage {
                best_damage = damage;
                best = (px, py);
            }
        }
        best
    }
}

/// Perspective rows exist for every x only within the diamond; reuse the
/// real-board bounds check after mapping back.
fn in_bounds_perspective(px: i32, py: i32) -> bool {
    in_bounds(px, py)
}

/// All-in attacker with zero defense: dumps every MP into scouts (or, 30% of
/// the time, demolishers) on one random open edge cell, every single turn.
/// The bluntest possible teacher of "an open board gets punished".
pub fn rush_deployment(
    state: &GameState,
    player: usize,
    config: &Config,
    rng: &mut Rng,
) -> Deployment {
    let e = edges();
    let mut cells: Vec<(i32, i32)> = if player == 0 {
        e[BOTTOM_LEFT].iter().chain(e[BOTTOM_RIGHT].iter()).cloned().collect()
    } else {
        e[TOP_LEFT].iter().chain(e[TOP_RIGHT].iter()).cloned().collect()
    };
    cells.retain(|&(x, y)| state.board[idx(x, y)].is_none());
    if cells.is_empty() {
        return Deployment::default();
    }
    let (x, y) = cells[(rng.next_u64() as usize) % cells.len()];
    let kind = if rng.next_f32() < 0.3 { DEMOLISHER } else { SCOUT };
    let cost = config.base[kind].cost_mp.max(0.001);
    let count = (state.mp[player] / cost).floor() as usize;
    Deployment {
        builds: Vec::new(),
        spawns: vec![(kind, x, y); count],
    }
}

/// A *competent* opponent: builds the mined funnel defense (so our imagined
/// offense has to actually crack a real base) AND sends massed waves every
/// other turn (so our imagined defense has to hold). Reuses the search's own
/// best templates -- pure `rush_deployment` has no structures, which teaches
/// the net that attacking is easy; this doesn't. The strongest sparring
/// partner we can build without a smarter opponent.
pub fn meta_bot_deployment(
    state: &GameState,
    player: usize,
    config: &Config,
    rng: &mut Rng,
) -> Deployment {
    // Funnel defense (spends SP only; leaves MP for the wave).
    let mut dep = crate::candidates::defensive(state, config, player);
    // Massed wave every other turn (scouts or demolishers), spending MP.
    if state.turn % 2 == 1 {
        let wave = if rng.next_f32() < 0.6 {
            crate::candidates::all_in_scouts(state, config, player, rng.next_f32() < 0.5)
        } else {
            crate::candidates::demolisher_wave(state, config, player, rng.next_f32() < 0.5)
        };
        dep.spawns = wave.spawns;
    }
    dep
}

#[cfg(test)]
mod tests {
    use super::*;
    use engine::json;
    use engine::sim::Simulator;

    fn test_config() -> Config {
        let cfg_str = std::fs::read_to_string(
            std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../game-configs.json"),
        )
        .expect("game-configs.json");
        let v = json::parse(&cfg_str).unwrap();
        Config::parse(&v).unwrap()
    }

    /// Starter vs starter for 30 turns: no panics, deployments stay legal
    /// (PendingTurn guarantees it, but the sim would surface corruption),
    /// and both bots actually build from turn 0.
    #[test]
    fn starter_vs_starter_full_game() {
        let config = test_config();
        let sim = Simulator::new(&config);
        let mut state = GameState::initial(&config);
        let mut bots = [StarterBot::new(0, 7), StarterBot::new(1, 11)];

        let first_turn_deps: Vec<Deployment> =
            bots.iter_mut().map(|b| b.deployment(&state, &config)).collect();
        for dep in &first_turn_deps {
            assert!(
                dep.builds.len() >= 6,
                "starter must build its core defense on turn 0, got {} builds",
                dep.builds.len()
            );
        }

        for _ in 0..30 {
            let d0 = bots[0].deployment(&state, &config);
            let d1 = bots[1].deployment(&state, &config);
            let mut log = EventLog::default();
            sim.simulate_turn(&mut state, &d0, &d1, Some(&mut log));
            bots[0].observe(&log);
            bots[1].observe(&log);
            if state.health[0] <= 0.0 || state.health[1] <= 0.0 {
                break;
            }
        }
    }

    /// The rusher must punch an empty board: after a few turns of rush vs a
    /// do-nothing opponent, the do-nothing side has lost health.
    #[test]
    fn rush_punishes_open_board() {
        let config = test_config();
        let sim = Simulator::new(&config);
        let mut state = GameState::initial(&config);
        let mut rng = Rng::new(3);

        for _ in 0..4 {
            let d1 = rush_deployment(&state, 1, &config, &mut rng);
            sim.simulate_turn(&mut state, &Deployment::default(), &d1, None);
        }
        assert!(
            state.health[0] < config.resources.starting_hp,
            "player 0 never defended; the rusher must have scored"
        );
    }

    /// Perspective sanity: as player 1, the starter's fixed defense lands on
    /// the top half of the board.
    #[test]
    fn starter_builds_on_own_side() {
        let config = test_config();
        let state = GameState::initial(&config);
        for player in 0..2usize {
            let mut bot = StarterBot::new(player, 5);
            let dep = bot.deployment(&state, &config);
            for b in &dep.builds {
                if let engine::state::BuildAction::Place { y, .. } = b {
                    if player == 0 {
                        assert!(*y < HALF_ARENA, "player 0 build at y={y}");
                    } else {
                        assert!(*y >= HALF_ARENA, "player 1 build at y={y}");
                    }
                }
            }
        }
    }
}
