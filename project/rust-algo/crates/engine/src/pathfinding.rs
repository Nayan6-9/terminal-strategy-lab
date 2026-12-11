//! Exact port of gamelib/navigation.py (ShortestPathFinder), which mirrors
//! the game engine's unit pathing:
//!
//! 1. "Idealness" BFS over the unit's reachable pocket to find the tile the
//!    unit most wants to reach (an edge tile if reachable, else the deepest
//!    self-destruct tile).
//! 2. A validation BFS from the ideal tile (or all edge tiles if the edge is
//!    reachable) labels every tile with its distance-to-goal.
//! 3. Units step to a neighbor with lower pathlength, tie-breaking by
//!    alternating movement direction (zigzag) and then by movement toward the
//!    target edge.
//!
//! BFS queue order and neighbor order ([y+1], [y-1], [x+1], [x-1]) are kept
//! identical to the Python reference -- tie-breaking depends on them.

use crate::geometry::*;
use std::collections::VecDeque;

pub const NO_PATH: u16 = u16::MAX;

const HORIZONTAL: u8 = 1;
const VERTICAL: u8 = 2;

/// A validated distance field toward a goal (edge or self-destruct tile),
/// for one particular blocked-set generation.
#[derive(Clone)]
pub struct PathField {
    /// Distance to goal per cell; NO_PATH where unreachable/blocked.
    pub pathlength: Vec<u16>,
    /// The tile the idealness search selected. If it is on the target edge,
    /// the goal is the whole edge.
    pub ideal_tile: (i32, i32),
    /// True if ideal_tile lies on the target edge (i.e. the unit can score).
    pub reaches_edge: bool,
    pub target_edge: usize,
}

#[inline(always)]
fn neighbors(x: i32, y: i32) -> [(i32, i32); 4] {
    [(x, y + 1), (x, y - 1), (x + 1, y), (x - 1, y)]
}

fn edge_direction(target_edge: usize) -> (i32, i32) {
    // Mirrors _get_direction_from_endpoints using the first endpoint.
    let e = edges();
    let (x, y) = e[target_edge][0];
    (
        if x < HALF_ARENA { -1 } else { 1 },
        if y < HALF_ARENA { -1 } else { 1 },
    )
}

fn idealness(x: i32, y: i32, dir: (i32, i32), on_edge: bool) -> u64 {
    if on_edge {
        return u64::MAX;
    }
    let mut v: u64 = 0;
    if dir.1 == 1 {
        v += (28 * y) as u64;
    } else {
        v += (28 * (27 - y)) as u64;
    }
    if dir.0 == 1 {
        v += x as u64;
    } else {
        v += (27 - x) as u64;
    }
    v
}

/// Computes the path field for a unit standing at `start` targeting
/// `target_edge`, given `blocked` (true where a structure occupies the tile).
///
/// Returns None if `start` itself is blocked (mirrors the Python guard).
pub fn compute_field(
    start: (i32, i32),
    target_edge: usize,
    blocked: &[bool; BOARD_CELLS],
) -> Option<PathField> {
    if blocked[idx(start.0, start.1)] {
        return None;
    }
    let edge_list = &edges()[target_edge];
    let mut on_edge = [false; BOARD_CELLS];
    for &(x, y) in edge_list {
        on_edge[idx(x, y)] = true;
    }
    let dir = edge_direction(target_edge);

    // --- Idealness search over the reachable pocket -------------------------
    let mut visited = [false; BOARD_CELLS];
    let mut q = VecDeque::new();
    q.push_back(start);
    visited[idx(start.0, start.1)] = true;
    let mut best_idealness = idealness(start.0, start.1, dir, on_edge[idx(start.0, start.1)]);
    let mut most_ideal = start;

    while let Some((cx, cy)) = q.pop_front() {
        for (nx, ny) in neighbors(cx, cy) {
            if !in_bounds(nx, ny) || blocked[idx(nx, ny)] {
                continue;
            }
            let cur = idealness(nx, ny, dir, on_edge[idx(nx, ny)]);
            if cur > best_idealness {
                best_idealness = cur;
                most_ideal = (nx, ny);
            }
            if !visited[idx(nx, ny)] {
                visited[idx(nx, ny)] = true;
                q.push_back((nx, ny));
            }
        }
    }

    let reaches_edge = on_edge[idx(most_ideal.0, most_ideal.1)];

    // --- Validation BFS: label distance-to-goal -----------------------------
    let mut pathlength = vec![NO_PATH; BOARD_CELLS];
    let mut q = VecDeque::new();
    if reaches_edge {
        // Seed all edge tiles. Blocked seeds get a label but do not expand
        // (mirrors the `current_node.blocked` guard in _validate).
        for &(x, y) in edge_list {
            pathlength[idx(x, y)] = 0;
            q.push_back((x, y));
        }
    } else {
        pathlength[idx(most_ideal.0, most_ideal.1)] = 0;
        q.push_back(most_ideal);
    }

    while let Some((cx, cy)) = q.pop_front() {
        let cur_blocked = blocked[idx(cx, cy)];
        let cur_len = pathlength[idx(cx, cy)];
        for (nx, ny) in neighbors(cx, cy) {
            if !in_bounds(nx, ny) || blocked[idx(nx, ny)] {
                continue;
            }
            let ni = idx(nx, ny);
            if pathlength[ni] == NO_PATH && !cur_blocked {
                pathlength[ni] = cur_len + 1;
                q.push_back((nx, ny));
            }
        }
    }

    Some(PathField {
        pathlength,
        ideal_tile: most_ideal,
        reaches_edge,
        target_edge,
    })
}

/// Mirrors _better_direction.
fn better_direction(
    prev_tile: (i32, i32),
    new_tile: (i32, i32),
    prev_best: (i32, i32),
    prev_dir: u8,
    dir: (i32, i32),
) -> bool {
    if prev_dir == HORIZONTAL && new_tile.0 != prev_best.0 {
        return prev_tile.1 != new_tile.1;
    }
    if prev_dir == VERTICAL && new_tile.1 != prev_best.1 {
        return prev_tile.0 != new_tile.0;
    }
    if prev_dir == 0 {
        return prev_tile.1 != new_tile.1;
    }
    // Both candidate moves are on the same axis: prefer moving toward the
    // target edge.
    if new_tile.1 == prev_best.1 {
        if dir.0 == 1 && new_tile.0 > prev_best.0 {
            return true;
        }
        if dir.0 == -1 && new_tile.0 < prev_best.0 {
            return true;
        }
        return false;
    }
    if new_tile.0 == prev_best.0 {
        if dir.1 == 1 && new_tile.1 > prev_best.1 {
            return true;
        }
        if dir.1 == -1 && new_tile.1 < prev_best.1 {
            return true;
        }
        return false;
    }
    true
}

/// Mirrors _choose_next_move: one step of unit movement. `prev_dir` is 0 on
/// a unit's first move, then HORIZONTAL/VERTICAL. Returns the chosen tile
/// (may equal `current` when there is nowhere better to go).
pub fn choose_next_move(
    current: (i32, i32),
    prev_dir: u8,
    field: &PathField,
    blocked: &[bool; BOARD_CELLS],
) -> (i32, i32) {
    let dir = edge_direction(field.target_edge);
    let mut ideal = current;
    let mut best_len = field.pathlength[idx(current.0, current.1)];

    for (nx, ny) in neighbors(current.0, current.1) {
        if !in_bounds(nx, ny) || blocked[idx(nx, ny)] {
            continue;
        }
        let len = field.pathlength[idx(nx, ny)];
        if len == NO_PATH {
            continue;
        }
        let mut new_best = false;
        if len > best_len {
            continue;
        } else if len < best_len {
            new_best = true;
        }
        if !new_best && !better_direction(current, (nx, ny), ideal, prev_dir, dir) {
            continue;
        }
        ideal = (nx, ny);
        best_len = len;
    }
    ideal
}

/// Direction constant for a step from `from` to `to` (for prev_dir state).
pub fn step_direction(from: (i32, i32), to: (i32, i32)) -> u8 {
    if from.0 == to.0 {
        VERTICAL
    } else {
        HORIZONTAL
    }
}

/// Full path for a unit (used for analysis/parity tests against gamelib;
/// the simulator itself steps frame by frame with choose_next_move).
pub fn full_path(
    start: (i32, i32),
    target_edge: usize,
    blocked: &[bool; BOARD_CELLS],
) -> Option<Vec<(i32, i32)>> {
    let field = compute_field(start, target_edge, blocked)?;
    let mut path = vec![start];
    let mut current = start;
    let mut prev_dir = 0u8;
    while field.pathlength[idx(current.0, current.1)] != 0 {
        let next = choose_next_move(current, prev_dir, &field, blocked);
        if next == current {
            break;
        }
        prev_dir = step_direction(current, next);
        path.push(next);
        current = next;
    }
    Some(path)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn no_blocks() -> [bool; BOARD_CELLS] {
        [false; BOARD_CELLS]
    }

    #[test]
    fn open_board_reaches_edge() {
        let blocked = no_blocks();
        let path = full_path((13, 0), TOP_RIGHT, &blocked).unwrap();
        let last = *path.last().unwrap();
        assert!(edges()[TOP_RIGHT].contains(&last), "ended at {:?}", last);
        // Nearest top-right edge tile from (13,0) is 28 steps away
        // (e.g. (14,27) or (27,14)); the path includes the start node.
        assert_eq!(path.len(), 29);
    }

    #[test]
    fn zigzag_on_first_move_prefers_vertical() {
        let blocked = no_blocks();
        let path = full_path((13, 0), TOP_RIGHT, &blocked).unwrap();
        // prev_dir == 0 requires a y-change on the first move.
        assert_eq!(path[1].0, 13);
        assert_eq!(path[1].1, 1);
    }

    #[test]
    fn walled_in_unit_targets_pocket_tile() {
        let mut blocked = no_blocks();
        // Seal the unit in a small pocket near the bottom-left spawn.
        for x in 10..=16 {
            for y in 0..=4 {
                if in_bounds(x, y) && !(x == 13 && y == 0) && !(x == 13 && y == 1) {
                    blocked[idx(x, y)] = true;
                }
            }
        }
        let field = compute_field((13, 0), TOP_RIGHT, &blocked).unwrap();
        assert!(!field.reaches_edge);
        // Deepest tile in the pocket (highest idealness) is (13,1).
        assert_eq!(field.ideal_tile, (13, 1));
    }

    #[test]
    fn blocked_start_returns_none() {
        let mut blocked = no_blocks();
        blocked[idx(13, 0)] = true;
        assert!(compute_field((13, 0), TOP_RIGHT, &blocked).is_none());
    }
}
