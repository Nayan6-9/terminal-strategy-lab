//! Board geometry for the 28x28 diamond arena. Locations are packed into a
//! `u16` index (`x + 28*y`); helpers here mirror gamelib's GameMap semantics
//! exactly (bounds test, edges, euclidean range queries).

pub const ARENA_SIZE: i32 = 28;
pub const HALF_ARENA: i32 = 14;
pub const BOARD_CELLS: usize = (ARENA_SIZE * ARENA_SIZE) as usize;

pub const TOP_RIGHT: usize = 0;
pub const TOP_LEFT: usize = 1;
pub const BOTTOM_LEFT: usize = 2;
pub const BOTTOM_RIGHT: usize = 3;

#[inline(always)]
pub fn idx(x: i32, y: i32) -> usize {
    (x + y * ARENA_SIZE) as usize
}

#[inline(always)]
pub fn coords(i: usize) -> (i32, i32) {
    ((i as i32) % ARENA_SIZE, (i as i32) / ARENA_SIZE)
}

/// Mirrors GameMap.in_arena_bounds.
#[inline(always)]
pub fn in_bounds(x: i32, y: i32) -> bool {
    if x < 0 || x >= ARENA_SIZE || y < 0 || y >= ARENA_SIZE {
        return false;
    }
    if y < HALF_ARENA {
        let row_size = y + 1;
        let startx = HALF_ARENA - row_size;
        let endx = startx + 2 * row_size - 1;
        x >= startx && x <= endx
    } else {
        let row_size = ARENA_SIZE - 1 - y + 1;
        let startx = HALF_ARENA - row_size;
        let endx = startx + 2 * row_size - 1;
        x >= startx && x <= endx
    }
}

#[inline(always)]
pub fn distance(a: (i32, i32), b: (i32, i32)) -> f32 {
    let dx = (a.0 - b.0) as f32;
    let dy = (a.1 - b.1) as f32;
    (dx * dx + dy * dy).sqrt()
}

/// Edge locations in the same order gamelib produces them
/// (`[0]=top_right, [1]=top_left, [2]=bottom_left, [3]=bottom_right`).
pub fn edges() -> [Vec<(i32, i32)>; 4] {
    let mut top_right = Vec::with_capacity(14);
    let mut top_left = Vec::with_capacity(14);
    let mut bottom_left = Vec::with_capacity(14);
    let mut bottom_right = Vec::with_capacity(14);
    for num in 0..HALF_ARENA {
        top_right.push((HALF_ARENA + num, ARENA_SIZE - 1 - num));
        top_left.push((HALF_ARENA - 1 - num, ARENA_SIZE - 1 - num));
        bottom_left.push((HALF_ARENA - 1 - num, num));
        bottom_right.push((HALF_ARENA + num, num));
    }
    [top_right, top_left, bottom_left, bottom_right]
}

/// Mirrors GameState.get_target_edge: which edge a mobile unit spawned at
/// `(x, y)` paths toward.
pub fn target_edge(x: i32, y: i32) -> usize {
    let left = x < HALF_ARENA;
    let bottom = y < HALF_ARENA;
    match (left, bottom) {
        (true, true) => TOP_RIGHT,
        (true, false) => BOTTOM_RIGHT,
        (false, true) => TOP_LEFT,
        (false, false) => BOTTOM_LEFT,
    }
}

/// All in-bounds board cells, iterated in gamelib GameMap iteration order
/// (row-major from y=0).
pub fn all_cells() -> Vec<(i32, i32)> {
    let mut v = Vec::with_capacity(420);
    for y in 0..ARENA_SIZE {
        for x in 0..ARENA_SIZE {
            if in_bounds(x, y) {
                v.push((x, y));
            }
        }
    }
    v
}

/// Precomputed circular range offsets, mirroring
/// GameMap.get_locations_in_range: cells whose center distance from the
/// origin is `< radius + get_hit_radius`.
pub struct RangeTable {
    /// offsets[(dx, dy)] pairs.
    pub offsets: Vec<(i32, i32)>,
}

impl RangeTable {
    pub fn new(radius: f32, get_hit_radius: f32) -> RangeTable {
        let search = radius.ceil() as i32;
        let mut offsets = Vec::new();
        for dx in -search..=search {
            for dy in -search..=search {
                let d = ((dx * dx + dy * dy) as f32).sqrt();
                if d < radius + get_hit_radius {
                    offsets.push((dx, dy));
                }
            }
        }
        RangeTable { offsets }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn bounds_diamond() {
        assert!(in_bounds(13, 0));
        assert!(in_bounds(14, 0));
        assert!(!in_bounds(12, 0));
        assert!(!in_bounds(15, 0));
        assert!(in_bounds(0, 13));
        assert!(in_bounds(0, 14));
        assert!(!in_bounds(0, 12));
        assert!(!in_bounds(0, 15));
        assert!(in_bounds(27, 13));
        assert!(in_bounds(13, 27));
        assert_eq!(all_cells().len(), 420);
    }

    #[test]
    fn edge_counts() {
        let e = edges();
        for side in &e {
            assert_eq!(side.len(), 14);
            for &(x, y) in side {
                assert!(in_bounds(x, y), "{},{}", x, y);
            }
        }
        assert!(e[TOP_RIGHT].contains(&(14, 27)));
        assert!(e[BOTTOM_LEFT].contains(&(13, 0)));
    }

    #[test]
    fn edge_targets() {
        assert_eq!(target_edge(13, 0), TOP_RIGHT);
        assert_eq!(target_edge(14, 0), TOP_LEFT);
        assert_eq!(target_edge(0, 14), BOTTOM_RIGHT);
        assert_eq!(target_edge(27, 14), BOTTOM_LEFT);
    }
}
