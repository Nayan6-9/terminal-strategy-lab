//! Static fallback strategy, used when the search panics or anything else
//! goes wrong mid-turn. Deliberately boring: maintain a known-decent
//! defensive formation, bank mobile points, and periodically all-in scouts
//! through a corner. Losing slowly beats forfeiting.

use engine::config::*;
use engine::geometry::{idx, in_bounds};
use engine::state::{BuildAction, Deployment, GameState};

/// Turret positions (front-line V), then walls shielding them.
const TURRETS: [(i32, i32); 6] = [(3, 12), (24, 12), (9, 11), (18, 11), (13, 11), (14, 11)];
const WALLS: [(i32, i32); 10] = [
    (0, 13),
    (27, 13),
    (1, 13),
    (26, 13),
    (3, 13),
    (24, 13),
    (9, 12),
    (18, 12),
    (13, 12),
    (14, 12),
];

pub fn fallback_deployment(state: &GameState, config: &Config) -> Deployment {
    let mut dep = Deployment::default();
    let mut sp = state.sp[0];
    let mut mp = state.mp[0];

    let free = |d: &Deployment, x: i32, y: i32, state: &GameState| {
        in_bounds(x, y)
            && state.board[idx(x, y)].is_none()
            && !d.builds.iter().any(|b| matches!(b, BuildAction::Place { x: bx, y: by, .. } if *bx == x && *by == y))
    };

    for &(x, y) in TURRETS.iter() {
        let cost = config.base[TURRET].cost_sp;
        if sp >= cost && free(&dep, x, y, state) {
            dep.builds.push(BuildAction::Place { kind: TURRET, x, y });
            sp -= cost;
        }
    }
    for &(x, y) in WALLS.iter() {
        let cost = config.base[WALL].cost_sp;
        if sp >= cost && free(&dep, x, y, state) {
            dep.builds.push(BuildAction::Place { kind: WALL, x, y });
            sp -= cost;
        }
    }
    // Spend surplus on turret upgrades.
    if config.has_upgrade[TURRET] {
        for &(x, y) in TURRETS.iter() {
            let (up_sp, up_mp) = config.upgrade_cost[TURRET];
            if sp < up_sp || mp < up_mp {
                break;
            }
            if let Some(s) = state.board[idx(x, y)] {
                if s.owner == 0 && s.kind == TURRET && !s.upgraded {
                    dep.builds.push(BuildAction::Upgrade { x, y });
                    sp -= up_sp;
                    mp -= up_mp;
                }
            }
        }
    }

    // Bank MP; all-in scouts once we have a real punch, alternating corners.
    let scout_cost = config.base[SCOUT].cost_mp.max(0.001);
    if mp >= 12.0 * scout_cost {
        let (x, y) = if state.turn % 2 == 0 { (13, 0) } else { (14, 0) };
        if state.board[idx(x, y)].is_none() {
            let count = (mp / scout_cost).floor() as usize;
            dep.spawns = vec![(SCOUT, x, y); count];
        }
    }
    dep
}
