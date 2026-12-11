//! The atomic action space the MCTS searches over. One game turn is a
//! *sequence* of atomic actions ending in END_TURN, which turns Terminal's
//! combinatorial per-turn action space into an AlphaZero-shaped tree.
//!
//! Action index layout (matches the policy head):
//!   plane * 784 + y*28 + x, planes:
//!     0..3  place wall/support/turret
//!     3..6  spawn scout/demolisher/interceptor (edge cells only)
//!     6     upgrade structure at cell
//!     7     remove structure at cell
//!   8*784  END_TURN
//!
//! Coordinates in action indices are always in the *acting player's
//! perspective* (flipped for player 1), consistent with features::encode.

use crate::features::flip_cell;
use engine::config::*;
use engine::geometry::*;
use engine::state::{BuildAction, Deployment, GameState};
use nn::model::{END_TURN_INDEX, POLICY_SIZE};

pub const UPGRADE_PLANE: usize = 6;
pub const REMOVE_PLANE: usize = 7;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Action {
    Place { kind: usize, x: i32, y: i32 },
    Spawn { kind: usize, x: i32, y: i32 },
    Upgrade { x: i32, y: i32 },
    Remove { x: i32, y: i32 },
    EndTurn,
}

impl Action {
    /// Board coords here are real (unflipped) coords; `player` converts to
    /// the perspective-relative policy index.
    pub fn to_index(&self, player: usize) -> usize {
        let f = |x: i32, y: i32| {
            let (px, py) = if player == 1 { flip_cell(x, y) } else { (x, y) };
            (py as usize) * 28 + px as usize
        };
        match *self {
            Action::Place { kind, x, y } => kind * 784 + f(x, y),
            Action::Spawn { kind, x, y } => kind * 784 + f(x, y),
            Action::Upgrade { x, y } => UPGRADE_PLANE * 784 + f(x, y),
            Action::Remove { x, y } => REMOVE_PLANE * 784 + f(x, y),
            Action::EndTurn => END_TURN_INDEX,
        }
    }

    pub fn from_index(index: usize, player: usize) -> Action {
        if index == END_TURN_INDEX {
            return Action::EndTurn;
        }
        let plane = index / 784;
        let cell = index % 784;
        let (mut x, mut y) = ((cell % 28) as i32, (cell / 28) as i32);
        if player == 1 {
            let (fx, fy) = flip_cell(x, y);
            x = fx;
            y = fy;
        }
        match plane {
            p if p < NUM_STRUCTURES => Action::Place { kind: p, x, y },
            p if p < NUM_UNIT_TYPES => Action::Spawn { kind: p, x, y },
            UPGRADE_PLANE => Action::Upgrade { x, y },
            _ => Action::Remove { x, y },
        }
    }
}

/// A partially-built turn for one player during tree search: the base state
/// plus accumulated actions and remaining resources.
#[derive(Debug, Clone)]
pub struct PendingTurn {
    pub player: usize,
    pub sp: f32,
    pub mp: f32,
    pub builds: Vec<(usize, i32, i32)>, // structures placed (kind, x, y)
    pub upgrades: Vec<(i32, i32)>,
    pub removes: Vec<(i32, i32)>,
    pub spawns: Vec<(usize, i32, i32)>,
    /// Cells occupied this turn by planned structures.
    planned_occupied: Vec<u16>,
}

impl PendingTurn {
    pub fn new(state: &GameState, player: usize) -> PendingTurn {
        PendingTurn {
            player,
            sp: state.sp[player],
            mp: state.mp[player],
            builds: Vec::new(),
            upgrades: Vec::new(),
            removes: Vec::new(),
            spawns: Vec::new(),
            planned_occupied: Vec::new(),
        }
    }

    fn occupied(&self, x: i32, y: i32) -> bool {
        self.planned_occupied.contains(&(idx(x, y) as u16))
    }

    pub fn is_legal(&self, state: &GameState, config: &Config, action: Action) -> bool {
        let me = self.player;
        let own_side = |y: i32| if me == 0 { y < HALF_ARENA } else { y >= HALF_ARENA };
        match action {
            Action::EndTurn => true,
            Action::Place { kind, x, y } => {
                kind < NUM_STRUCTURES
                    && in_bounds(x, y)
                    && own_side(y)
                    && state.board[idx(x, y)].is_none()
                    && !self.occupied(x, y)
                    && self.sp >= config.base[kind].cost_sp
            }
            Action::Spawn { kind, x, y } => {
                (NUM_STRUCTURES..NUM_UNIT_TYPES).contains(&kind)
                    && in_bounds(x, y)
                    && on_spawn_edge(me, x, y)
                    && state.board[idx(x, y)].is_none()
                    && !self.occupied(x, y)
                    && self.mp >= config.base[kind].cost_mp
            }
            Action::Upgrade { x, y } => {
                if !in_bounds(x, y) || !own_side(y) || self.upgrades.contains(&(x, y)) {
                    return false;
                }
                match state.board[idx(x, y)] {
                    Some(s) => {
                        s.owner == me
                            && !s.upgraded
                            && config.has_upgrade[s.kind]
                            && self.sp >= config.upgrade_cost[s.kind].0
                            && self.mp >= config.upgrade_cost[s.kind].1
                    }
                    None => false,
                }
            }
            Action::Remove { x, y } => {
                if !in_bounds(x, y) || !own_side(y) || self.removes.contains(&(x, y)) {
                    return false;
                }
                matches!(state.board[idx(x, y)], Some(s) if s.owner == me && !s.pending_removal)
            }
        }
    }

    /// Applies a legal action (caller must have checked legality).
    pub fn apply(&mut self, state: &GameState, config: &Config, action: Action) {
        match action {
            Action::EndTurn => {}
            Action::Place { kind, x, y } => {
                self.sp -= config.base[kind].cost_sp;
                self.builds.push((kind, x, y));
                self.planned_occupied.push(idx(x, y) as u16);
            }
            Action::Spawn { kind, x, y } => {
                self.mp -= config.base[kind].cost_mp;
                self.spawns.push((kind, x, y));
            }
            Action::Upgrade { x, y } => {
                if let Some(s) = state.board[idx(x, y)] {
                    self.sp -= config.upgrade_cost[s.kind].0;
                    self.mp -= config.upgrade_cost[s.kind].1;
                }
                self.upgrades.push((x, y));
            }
            Action::Remove { x, y } => {
                self.removes.push((x, y));
            }
        }
    }

    /// Converts the accumulated actions into an engine Deployment.
    pub fn to_deployment(&self) -> Deployment {
        let mut builds: Vec<BuildAction> = Vec::new();
        for &(kind, x, y) in &self.builds {
            builds.push(BuildAction::Place { kind, x, y });
        }
        for &(x, y) in &self.upgrades {
            builds.push(BuildAction::Upgrade { x, y });
        }
        for &(x, y) in &self.removes {
            builds.push(BuildAction::Remove { x, y });
        }
        Deployment {
            builds,
            spawns: self.spawns.clone(),
        }
    }
}

pub fn on_spawn_edge(player: usize, x: i32, y: i32) -> bool {
    let e = edges();
    if player == 0 {
        e[BOTTOM_LEFT].contains(&(x, y)) || e[BOTTOM_RIGHT].contains(&(x, y))
    } else {
        e[TOP_LEFT].contains(&(x, y)) || e[TOP_RIGHT].contains(&(x, y))
    }
}

/// Legality mask over the full policy vector for the current pending turn.
/// `min_index` implements the canonical-ordering constraint: within a turn,
/// actions must be chosen in non-decreasing policy-index order (repeats
/// allowed only for spawn stacking), which collapses permutations of the
/// same deployment into one tree path.
pub fn legal_mask(
    state: &GameState,
    config: &Config,
    pending: &PendingTurn,
    min_index: usize,
) -> Vec<bool> {
    let mut mask = vec![false; POLICY_SIZE];
    mask[END_TURN_INDEX] = true;
    for plane in 0..8usize {
        for cell in 0..784usize {
            let index = plane * 784 + cell;
            if index < min_index {
                continue;
            }
            let action = Action::from_index(index, pending.player);
            // Spawns may repeat (stacking); everything else must strictly
            // advance the index.
            if index == min_index && !matches!(action, Action::Spawn { .. }) {
                continue;
            }
            if pending.is_legal(state, config, action) {
                mask[index] = true;
            }
        }
    }
    mask
}
