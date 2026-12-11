//! Board -> network input encoding. MUST stay in lockstep with
//! training/model.py (FEATURE_CHANNELS and plane meanings) and
//! training/replay_parser.py.
//!
//! Everything is encoded from the perspective of the player to move: for
//! player 1 the board is rotated 180 degrees so "own side" is always the
//! bottom half.

use engine::config::*;
use engine::geometry::*;
use engine::state::GameState;
use nn::ops::HW;

pub const FEATURE_CHANNELS: usize = 25;

// Plane indices.
const P_OWN_STRUCT: usize = 0; // 0..3 by kind, hp fraction
const P_OWN_UPGRADED: usize = 3;
const P_OWN_REMOVAL: usize = 4;
const P_ENEMY_STRUCT: usize = 5; // 5..8 by kind
const P_ENEMY_UPGRADED: usize = 8;
const P_ENEMY_REMOVAL: usize = 9;
const P_PENDING_BUILD: usize = 10; // 10..13 planned structures by kind
const P_PENDING_SPAWN: usize = 13; // 13..16 planned mobile spawns by kind (count/5)
const P_OWN_HEALTH: usize = 16;
const P_ENEMY_HEALTH: usize = 17;
const P_OWN_SP: usize = 18;
const P_OWN_MP: usize = 19;
const P_ENEMY_SP: usize = 20;
const P_ENEMY_MP: usize = 21;
const P_TURN: usize = 22;
const P_ARENA: usize = 23;
/// Where the acting player was breached recently. Values are a decaying,
/// clipped heat map reconstructed from action frames; it lets the policy and
/// value heads distinguish an untouched base from one repeatedly leaking on
/// the same lane.
const P_OWN_BREACH_HEAT: usize = 24;

/// Rotate a cell 180 degrees (perspective flip for player 1).
#[inline]
pub fn flip_cell(x: i32, y: i32) -> (i32, i32) {
    (ARENA_SIZE - 1 - x, ARENA_SIZE - 1 - y)
}

/// Encodes `state` from `player`'s perspective, including the deployment
/// this player has accumulated so far this turn (pending builds/spawns are
/// their own planes so the net can see the partial plan during the
/// sequential-placement search).
pub fn encode(
    state: &GameState,
    player: usize,
    pending_builds: &[(usize, i32, i32)],
    pending_spawns: &[(usize, i32, i32)],
    own_breach_heat: &[f32],
) -> Vec<f32> {
    let mut input = vec![0.0f32; FEATURE_CHANNELS * HW];
    let me = player;
    let opp = 1 - player;

    let mut set = |plane: usize, x: i32, y: i32, v: f32| {
        let (px, py) = if player == 1 { flip_cell(x, y) } else { (x, y) };
        input[plane * HW + (py as usize) * 28 + px as usize] = v;
    };
    let mut add = |plane: usize, x: i32, y: i32, v: f32, input: &mut Vec<f32>| {
        let (px, py) = if player == 1 { flip_cell(x, y) } else { (x, y) };
        input[plane * HW + (py as usize) * 28 + px as usize] += v;
    };

    for (x, y) in all_cells() {
        if let Some(s) = state.board[idx(x, y)] {
            let max_hp = if s.upgraded {
                // upgraded start health via owner-agnostic lookup
                s.health.max(1.0)
            } else {
                s.health.max(1.0)
            };
            let _ = max_hp;
            let hp_frac = (s.health / 100.0).min(1.5); // scale-free-ish; nets learn the scale
            if s.owner == me {
                set(P_OWN_STRUCT + s.kind, x, y, hp_frac);
                if s.upgraded {
                    set(P_OWN_UPGRADED, x, y, 1.0);
                }
                if s.pending_removal {
                    set(P_OWN_REMOVAL, x, y, 1.0);
                }
            } else {
                set(P_ENEMY_STRUCT + s.kind, x, y, hp_frac);
                if s.upgraded {
                    set(P_ENEMY_UPGRADED, x, y, 1.0);
                }
                if s.pending_removal {
                    set(P_ENEMY_REMOVAL, x, y, 1.0);
                }
            }
        }
    }

    for &(kind, x, y) in pending_builds {
        if kind < NUM_STRUCTURES {
            set(P_PENDING_BUILD + kind, x, y, 1.0);
        }
    }
    for &(kind, x, y) in pending_spawns {
        if (NUM_STRUCTURES..NUM_UNIT_TYPES).contains(&kind) {
            add(P_PENDING_SPAWN + kind - NUM_STRUCTURES, x, y, 0.2, &mut input);
        }
    }

    // Preserve heat in the same player-relative coordinates as every board
    // plane. Four recent breaches is a saturated strong signal; the exact
    // count is less important than the lane and whether it is recurring.
    for (x, y) in all_cells() {
        let heat = own_breach_heat.get(idx(x, y)).copied().unwrap_or(0.0);
        if heat > 0.0 {
            let (px, py) = if player == 1 { flip_cell(x, y) } else { (x, y) };
            input[P_OWN_BREACH_HEAT * HW + (py as usize) * 28 + px as usize] =
                (heat / 4.0).min(1.0);
        }
    }

    // Broadcast scalar planes over the arena mask.
    let scalars = [
        // Kept at the original /40 scale for checkpoint compatibility. The
        // new breach-aware model is fine-tuned on the same representation;
        // changing an existing plane would invalidate the proven control.
        (P_OWN_HEALTH, state.health[me] / 40.0),
        (P_ENEMY_HEALTH, state.health[opp] / 40.0),
        (P_OWN_SP, state.sp[me] / 50.0),
        (P_OWN_MP, state.mp[me] / 30.0),
        (P_ENEMY_SP, state.sp[opp] / 50.0),
        (P_ENEMY_MP, state.mp[opp] / 30.0),
        (P_TURN, state.turn as f32 / 100.0),
        (P_ARENA, 1.0),
    ];
    for (x, y) in all_cells() {
        let cell = (y as usize) * 28 + x as usize;
        for &(plane, v) in &scalars {
            input[plane * HW + cell] = v;
        }
    }

    input
}
