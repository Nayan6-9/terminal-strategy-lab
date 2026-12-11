//! Compiled action-phase core for the Terminal simulator.
//!
//! Clean-room port of `sim/simulator.py` + `sim/pathfinder.py` (the validated pure-Python
//! sim, which is itself validated to 100% per-frame parity vs engine.jar). The single PyO3
//! entry `simulate` runs the WHOLE action phase (pathfinder + frame loop + attack/combat) in
//! Rust and returns the final state + summary, so a search agent pays no per-frame marshal.
//!
//! Parity is byte-exact against pysim: every arithmetic op mirrors pysim's precision domain
//! (player hp/sp/mp in f64; unit hp/shield in f32; resource mutations via a banker's-rounding
//! `round01`; f32 casts where pysim calls `f32(...)`). See `sim/COMPILED_CORE.md`.

use pyo3::prelude::*;
use rayon::prelude::*;
use std::collections::{HashSet, VecDeque};

const ARENA: i32 = 28;
const HALF: i32 = 14;
const CELLS: usize = 784; // 28*28
const INF: i32 = 1 << 30;

const DEATH_EPS: f64 = 0.001;
const MOVE_THRESHOLD: f64 = 0.9999;
const RANGE_EPS: f64 = 1e-9;
const CENTER: f64 = 13.5;

// unit type indices (engine order): 0 FF, 1 EF, 2 DF, 3 PI, 4 EI, 5 SI
const EF: usize = 1;
const DF: usize = 2;

// move-direction encoding
const SPAWNED: u8 = 0;
const HORIZONTAL: u8 = 1;
const VERTICAL: u8 = 2;

// target edges: TR=0, TL=1, BL=2, BR=3
const DIR: [(i32, i32); 4] = [(1, 1), (-1, 1), (-1, -1), (1, -1)];
// engine neighbor order: RIGHT, LEFT, DOWN, UP
const NBR: [(i32, i32); 4] = [(1, 0), (-1, 0), (0, 1), (0, -1)];

#[inline(always)]
fn idx(x: i32, y: i32) -> usize {
    (y * ARENA + x) as usize
}

#[inline(always)]
fn in_bounds(x: i32, y: i32) -> bool {
    if x < 0 || x >= ARENA || y < 0 || y >= ARENA {
        return false;
    }
    let rs = if y < HALF { y + 1 } else { ARENA - y };
    let sx = HALF - rs;
    let ex = sx + 2 * rs - 1;
    sx <= x && x <= ex
}

fn edge_tiles(target: usize) -> Vec<(i32, i32)> {
    match target {
        0 => (HALF..ARENA).map(|y| (41 - y, y)).collect(),
        1 => (HALF..ARENA).map(|y| (y - HALF, y)).collect(),
        2 => (0..HALF).map(|y| (13 - y, y)).collect(),
        3 => (0..HALF).map(|y| (y + HALF, y)).collect(),
        _ => Vec::new(),
    }
}

#[inline(always)]
fn idealness(x: i32, y: i32, target: usize) -> i64 {
    let (dx, dy) = DIR[target];
    let yid = if dy == 1 { y } else { ARENA - 1 - y };
    let xid = if dx == 1 { x } else { ARENA - 1 - x };
    (yid * ARENA + xid) as i64
}

// ------------------------------------------------------------------ rounding
// Mirror CPython's round(): round-half-away-from-zero, but ties (exactly .5) to even.
#[inline]
fn round_half_even(x: f64) -> f64 {
    let r = x.round();
    if (x - r).abs() == 0.5 {
        2.0 * (x / 2.0).round()
    } else {
        r
    }
}

// round01(v) == f32(round(v*10)/10) in pysim; returns the f32-valued number as f64.
#[inline]
fn round01(v: f64) -> f64 {
    let r = round_half_even(v * 10.0);
    ((r / 10.0) as f32) as f64
}

// ------------------------------------------------------------------ config
#[derive(Clone, Copy)]
struct Stat {
    speed: f64,
    dmg_mobile: f64,
    dmg_struct: f64,
    attack_range: f64,
    shield_range: f64,
    shield_per_unit: f64,
    shield_bonus_per_y: f64,
    sd_mobile: f64,
    sd_struct: f64,
    sd_range: f64,
    sd_steps: i32,
    breach_damage: f64,
    metal_for_breach: f64,
    refund_pct: f64,
    turns_to_remove: i32,
    cost_sp: f64,
    full_hp: f64,
}

// ------------------------------------------------------------------ units
struct Mob {
    x: i32,
    y: i32,
    type_idx: usize,
    hp: f32,
    shield: f32,
    iuid: i64,
    player: u8,
    target_edge: usize,
    steps_taken: i32,
    move_buildup: f64,
    last_move: u8,
    finished: bool,
    reached: bool,
    breached: bool,
}

struct Str {
    x: i32,
    y: i32,
    type_idx: usize,
    upgraded: bool,
    hp: f32,
    iuid: i64,
    player: u8,
    turn_start_removal: i64, // -1 == None
    shielded: HashSet<i64>,
}

// ------------------------------------------------------------------ pathfinder
// compute_field(spawn): mirror pathfinder.Pathfinder.compute_field exactly.
fn compute_field(walls: &[bool], edge: usize, spawn: (i32, i32)) -> Vec<i32> {
    // 1. connected component from spawn (engine neighbor order)
    let mut comp = vec![false; CELLS];
    let mut order: Vec<(i32, i32)> = Vec::new();
    let mut q: VecDeque<(i32, i32)> = VecDeque::new();
    comp[idx(spawn.0, spawn.1)] = true;
    order.push(spawn);
    q.push_back(spawn);
    while let Some((x, y)) = q.pop_front() {
        for (dx, dy) in NBR {
            let (nx, ny) = (x + dx, y + dy);
            if in_bounds(nx, ny) && !walls[idx(nx, ny)] && !comp[idx(nx, ny)] {
                comp[idx(nx, ny)] = true;
                order.push((nx, ny));
                q.push_back((nx, ny));
            }
        }
    }
    // 2. anchors
    let etiles = edge_tiles(edge);
    let edges_in = etiles.iter().any(|&(ex, ey)| comp[idx(ex, ey)]);
    let mut anchors: Vec<(i32, i32)> = Vec::new();
    if edges_in {
        for &(ex, ey) in &etiles {
            if !walls[idx(ex, ey)] && in_bounds(ex, ey) {
                anchors.push((ex, ey));
            }
        }
    } else {
        let mut best = spawn;
        let mut best_id: i64 = -1;
        for &(x, y) in &order {
            let iv = idealness(x, y, edge);
            if iv > best_id {
                best_id = iv;
                best = (x, y);
            }
        }
        anchors.push(best);
    }
    // 3. multi-source BFS from anchors -> pathlength
    let mut field = vec![INF; CELLS];
    let mut q2: VecDeque<(i32, i32)> = VecDeque::new();
    for &(ax, ay) in &anchors {
        let i = idx(ax, ay);
        if field[i] == INF {
            field[i] = 0;
            q2.push_back((ax, ay));
        }
    }
    while let Some((x, y)) = q2.pop_front() {
        let d = field[idx(x, y)];
        for (dx, dy) in NBR {
            let (nx, ny) = (x + dx, y + dy);
            if in_bounds(nx, ny) && !walls[idx(nx, ny)] {
                let ni = idx(nx, ny);
                if field[ni] == INF {
                    field[ni] = d + 1;
                    q2.push_back((nx, ny));
                }
            }
        }
    }
    field
}

fn global_field(walls: &[bool], edge: usize) -> Vec<i32> {
    for (ex, ey) in edge_tiles(edge) {
        if !walls[idx(ex, ey)] && in_bounds(ex, ey) {
            return compute_field(walls, edge, (ex, ey));
        }
    }
    vec![INF; CELLS]
}

// get_step: mirror pathfinder.Pathfinder.get_step exactly. Returns (x,y) meaning stuck.
fn get_step(
    walls: &[bool],
    target: usize,
    x: i32,
    y: i32,
    last_move: u8,
    field: &[i32],
) -> (i32, i32) {
    let mut cands: Vec<(i32, i32)> = Vec::with_capacity(5);
    cands.push((x, y));
    for (dx, dy) in NBR {
        let (nx, ny) = (x + dx, y + dy);
        if in_bounds(nx, ny) && !walls[idx(nx, ny)] {
            cands.push((nx, ny));
        }
    }
    // Filter 1+2: keep min pathlength
    let mut best = INF;
    for &(cx, cy) in &cands {
        let v = field[idx(cx, cy)];
        if v < best {
            best = v;
        }
    }
    let mut kept: Vec<(i32, i32)> = cands
        .iter()
        .cloned()
        .filter(|&(cx, cy)| field[idx(cx, cy)] == best)
        .collect();
    // Filter 3: zigzag (change axis vs previous move), only if >1
    if kept.len() > 1 {
        let f: Vec<(i32, i32)> = kept
            .iter()
            .cloned()
            .filter(|&(sx, sy)| {
                if last_move == VERTICAL && sx == x {
                    return false;
                }
                if last_move == HORIZONTAL && sy == y {
                    return false;
                }
                if last_move == SPAWNED && sy == y {
                    return false;
                }
                true
            })
            .collect();
        if !f.is_empty() {
            kept = f;
        }
    }
    // Filter 4: toward target, only if >1
    if kept.len() > 1 {
        let (dx, dy) = DIR[target];
        let f: Vec<(i32, i32)> = kept
            .iter()
            .cloned()
            .filter(|&(sx, sy)| sx == x + dx || sy == y + dy)
            .collect();
        if !f.is_empty() {
            kept = f;
        }
    }
    kept[0]
}

// Field cache mirroring simulator._global_field / _field_for (global + walled-off pockets).
struct PathCache {
    fields: Vec<Vec<i32>>,
    global_idx: [i32; 4],         // -1 uncomputed
    pockets: Vec<(usize, usize)>, // (edge, field index)
}

impl PathCache {
    fn new() -> Self {
        PathCache {
            fields: Vec::new(),
            global_idx: [-1; 4],
            pockets: Vec::new(),
        }
    }
    fn reset(&mut self) {
        self.fields.clear();
        self.global_idx = [-1; 4];
        self.pockets.clear();
    }
    // Index of the field a mobile at (x,y) heading to `edge` should navigate with.
    fn field_for(&mut self, walls: &[bool], edge: usize, x: i32, y: i32) -> usize {
        if self.global_idx[edge] < 0 {
            let gf = global_field(walls, edge);
            self.fields.push(gf);
            self.global_idx[edge] = (self.fields.len() - 1) as i32;
        }
        let gi = self.global_idx[edge] as usize;
        if self.fields[gi][idx(x, y)] != INF {
            return gi;
        }
        for &(pe, fi) in &self.pockets {
            if pe == edge && self.fields[fi][idx(x, y)] != INF {
                return fi;
            }
        }
        let pf = compute_field(walls, edge, (x, y));
        self.fields.push(pf);
        let fi = self.fields.len() - 1;
        self.pockets.push((edge, fi));
        fi
    }
}

// ------------------------------------------------------------------ combat
#[inline]
fn damage_mobile(hp: &mut f32, shield: &mut f32, dmg: f64) {
    let d = dmg as f32;
    if (d as f64) <= 0.0 {
        return;
    }
    if *shield >= d {
        *shield -= d; // f32
        return;
    }
    let new_hp = *hp - (d - *shield); // f32 nested subtraction
    *hp = new_hp;
    *shield = 0.0;
}

#[inline]
fn damage_structure(hp: &mut f32, dmg: f64) {
    let d = dmg as f32;
    if (d as f64) <= 0.0 {
        return;
    }
    *hp -= d; // shield==0 branch of apply_damage
}

// target-selection comparison key (d2, hp+shield, |y-startY|, -|x-center|, -iuid)
type Key = (i64, f64, f64, f64, i64);

#[inline]
fn key_less(a: &Key, b: &Key) -> bool {
    if a.0 != b.0 {
        return a.0 < b.0;
    }
    if a.1 != b.1 {
        return a.1 < b.1;
    }
    if a.2 != b.2 {
        return a.2 < b.2;
    }
    if a.3 != b.3 {
        return a.3 < b.3;
    }
    a.4 < b.4
}

enum Target {
    None,
    Mob(usize),
    Str(usize),
}

fn pick_target(
    mobiles: &[Mob],
    structures: &[Str],
    ax: i32,
    ay: i32,
    aplayer: u8,
    arange: f64,
    can_hit_struct: bool,
) -> Target {
    let rng2 = arange * arange + RANGE_EPS;
    let start_y = if aplayer == 1 { 0.0 } else { 28.0 };
    let mut best: Option<usize> = None;
    let mut best_key: Option<Key> = None;
    // HIGH: enemy mobiles
    for (ti, t) in mobiles.iter().enumerate() {
        if t.player == aplayer || (t.hp as f64) <= DEATH_EPS || t.breached {
            continue;
        }
        let dx = (t.x - ax) as i64;
        let dy = (t.y - ay) as i64;
        let d2 = dx * dx + dy * dy;
        if (d2 as f64) > rng2 {
            continue;
        }
        let key: Key = (
            d2,
            t.hp as f64 + t.shield as f64,
            (t.y as f64 - start_y).abs(),
            -((t.x as f64 - CENTER).abs()),
            -t.iuid,
        );
        if best_key.is_none() || key_less(&key, best_key.as_ref().unwrap()) {
            best_key = Some(key);
            best = Some(ti);
        }
    }
    if let Some(i) = best {
        return Target::Mob(i);
    }
    if !can_hit_struct {
        return Target::None;
    }
    // LOW: enemy structures
    best = None;
    best_key = None;
    for (ti, t) in structures.iter().enumerate() {
        if t.player == aplayer || (t.hp as f64) <= DEATH_EPS {
            continue;
        }
        let dx = (t.x - ax) as i64;
        let dy = (t.y - ay) as i64;
        let d2 = dx * dx + dy * dy;
        if (d2 as f64) > rng2 {
            continue;
        }
        let key: Key = (
            d2,
            t.hp as f64,
            (t.y as f64 - start_y).abs(),
            -((t.x as f64 - CENTER).abs()),
            -t.iuid,
        );
        if best_key.is_none() || key_less(&key, best_key.as_ref().unwrap()) {
            best_key = Some(key);
            best = Some(ti);
        }
    }
    match best {
        Some(i) => Target::Str(i),
        None => Target::None,
    }
}

// ------------------------------------------------------------------ simulator
struct Sim {
    mobiles: Vec<Mob>,
    structures: Vec<Str>,
    walls: Vec<bool>,
    cache: PathCache,
    edge_mask: [Vec<bool>; 4],
    cfg: [Stat; 12],
    turn: i32,
    p1_hp: f64,
    p1_sp: f64,
    p1_mp: f64,
    p2_hp: f64,
    p2_sp: f64,
    p2_mp: f64,
    breach1: i64,
    breach2: i64,
}

#[inline(always)]
fn cidx(type_idx: usize, upgraded: bool) -> usize {
    type_idx * 2 + upgraded as usize
}

impl Sim {
    fn refresh_walls_bump(&mut self) {
        // walls array already updated by caller (dead tiles cleared); just invalidate the cache.
        self.cache.reset();
    }

    fn system_move(&mut self) {
        let n = self.mobiles.len();
        for i in 0..n {
            let (hp, finished) = (self.mobiles[i].hp, self.mobiles[i].finished);
            if (hp as f64) <= DEATH_EPS || finished {
                continue;
            }
            let type_idx = self.mobiles[i].type_idx;
            let speed = self.cfg[cidx(type_idx, false)].speed;
            self.mobiles[i].move_buildup += speed;
            if self.mobiles[i].move_buildup < MOVE_THRESHOLD {
                continue;
            }
            self.mobiles[i].move_buildup -= 1.0;
            let edge = self.mobiles[i].target_edge;
            let (x, y) = (self.mobiles[i].x, self.mobiles[i].y);
            let last = self.mobiles[i].last_move;
            let fi = self.cache.field_for(&self.walls, edge, x, y);
            let (nx, ny) = get_step(&self.walls, edge, x, y, last, &self.cache.fields[fi]);
            self.mobiles[i].last_move = if ny == y { HORIZONTAL } else { VERTICAL };
            if nx == x && ny == y {
                self.mobiles[i].finished = true;
                self.mobiles[i].reached = self.edge_mask[edge][idx(x, y)];
                continue;
            }
            self.mobiles[i].x = nx;
            self.mobiles[i].y = ny;
            self.mobiles[i].steps_taken += 1;
        }
    }

    fn system_shield_give(&mut self) {
        let ns = self.structures.len();
        for si in 0..ns {
            if self.structures[si].type_idx != EF || (self.structures[si].hp as f64) <= DEATH_EPS {
                continue;
            }
            let st = self.cfg[cidx(EF, self.structures[si].upgraded)];
            if st.shield_per_unit <= 0.0 || st.shield_range <= 0.0 {
                continue;
            }
            let rng = st.shield_range;
            let rng2 = rng * rng + RANGE_EPS;
            let (sx, sy) = (self.structures[si].x, self.structures[si].y);
            let splayer = self.structures[si].player;
            let amount = (st.shield_per_unit
                + (CENTER - (CENTER - sy as f64).abs()) * st.shield_bonus_per_y)
                as f32;
            for m in self.mobiles.iter_mut() {
                if m.player != splayer || (m.hp as f64) <= DEATH_EPS || m.breached {
                    continue;
                }
                if self.structures[si].shielded.contains(&m.iuid) {
                    continue;
                }
                let dx = (m.x - sx) as i64;
                let dy = (m.y - sy) as i64;
                if (dx * dx + dy * dy) as f64 <= rng2 {
                    m.shield += amount; // f32
                    self.structures[si].shielded.insert(m.iuid);
                }
            }
        }
    }

    fn system_breach(&mut self) {
        for i in 0..self.mobiles.len() {
            let m = &self.mobiles[i];
            if m.breached || (m.hp as f64) <= DEATH_EPS {
                continue;
            }
            if m.finished && m.reached {
                let type_idx = m.type_idx;
                let player = m.player;
                let st = self.cfg[cidx(type_idx, false)];
                if player == 1 {
                    self.p2_hp -= st.breach_damage;
                    self.p1_sp = round01(self.p1_sp + st.metal_for_breach);
                    self.breach1 += 1;
                } else {
                    self.p1_hp -= st.breach_damage;
                    self.p2_sp = round01(self.p2_sp + st.metal_for_breach);
                    self.breach2 += 1;
                }
                self.mobiles[i].breached = true;
                self.mobiles[i].hp = 0.0;
            }
        }
    }

    fn system_self_destruct(&mut self) {
        let qualifiers: Vec<usize> = (0..self.mobiles.len())
            .filter(|&i| {
                let m = &self.mobiles[i];
                m.finished && !m.reached && !m.breached && (m.hp as f64) > DEATH_EPS
            })
            .collect();
        for &qi in &qualifiers {
            let (mtype, mx, my, mplayer, steps) = {
                let m = &self.mobiles[qi];
                (m.type_idx, m.x, m.y, m.player, m.steps_taken)
            };
            let st = self.cfg[cidx(mtype, false)];
            if steps >= st.sd_steps {
                let rng2 = st.sd_range * st.sd_range + RANGE_EPS;
                // enemy mobiles (insertion order)
                for ti in 0..self.mobiles.len() {
                    if ti == qi {
                        continue;
                    }
                    let (tp, thp, tx, ty) = {
                        let t = &self.mobiles[ti];
                        (t.player, t.hp, t.x, t.y)
                    };
                    if tp == mplayer || (thp as f64) <= DEATH_EPS {
                        continue;
                    }
                    let dx = (tx - mx) as i64;
                    let dy = (ty - my) as i64;
                    if (dx * dx + dy * dy) as f64 <= rng2 {
                        let t = &mut self.mobiles[ti];
                        damage_mobile(&mut t.hp, &mut t.shield, st.sd_mobile);
                    }
                }
                // enemy structures (insertion order)
                for t in self.structures.iter_mut() {
                    if t.player == mplayer || (t.hp as f64) <= DEATH_EPS {
                        continue;
                    }
                    let dx = (t.x - mx) as i64;
                    let dy = (t.y - my) as i64;
                    if (dx * dx + dy * dy) as f64 <= rng2 {
                        damage_structure(&mut t.hp, st.sd_struct);
                    }
                }
            }
            self.mobiles[qi].hp = 0.0;
        }
    }

    fn system_attack(&mut self) {
        // freeze attacker order at entry: all turrets (insertion order) then non-breached mobiles.
        let turrets: Vec<usize> = (0..self.structures.len())
            .filter(|&i| self.structures[i].type_idx == DF)
            .collect();
        let mobs: Vec<usize> = (0..self.mobiles.len())
            .filter(|&i| !self.mobiles[i].breached)
            .collect();
        for &si in &turrets {
            let (ax, ay, aplayer, up, type_idx) = {
                let a = &self.structures[si];
                (a.x, a.y, a.player, a.upgraded, a.type_idx)
            };
            let st = self.cfg[cidx(type_idx, up)];
            if st.dmg_mobile <= 0.0 && st.dmg_struct <= 0.0 {
                continue;
            }
            let tgt = pick_target(
                &self.mobiles,
                &self.structures,
                ax,
                ay,
                aplayer,
                st.attack_range,
                st.dmg_struct > 0.0,
            );
            match tgt {
                Target::Mob(i) => {
                    let t = &mut self.mobiles[i];
                    damage_mobile(&mut t.hp, &mut t.shield, st.dmg_mobile);
                }
                Target::Str(i) => {
                    damage_structure(&mut self.structures[i].hp, st.dmg_struct);
                }
                Target::None => {}
            }
        }
        for &mi in &mobs {
            let (ax, ay, aplayer, type_idx) = {
                let a = &self.mobiles[mi];
                (a.x, a.y, a.player, a.type_idx)
            };
            let st = self.cfg[cidx(type_idx, false)];
            if st.dmg_mobile <= 0.0 && st.dmg_struct <= 0.0 {
                continue;
            }
            let tgt = pick_target(
                &self.mobiles,
                &self.structures,
                ax,
                ay,
                aplayer,
                st.attack_range,
                st.dmg_struct > 0.0,
            );
            match tgt {
                Target::Mob(i) => {
                    let t = &mut self.mobiles[i];
                    damage_mobile(&mut t.hp, &mut t.shield, st.dmg_mobile);
                }
                Target::Str(i) => {
                    damage_structure(&mut self.structures[i].hp, st.dmg_struct);
                }
                Target::None => {}
            }
        }
    }

    fn clear_destroyed(&mut self) {
        let any_dead = self.structures.iter().any(|s| (s.hp as f64) <= DEATH_EPS);
        if any_dead {
            for s in self.structures.iter() {
                if (s.hp as f64) <= DEATH_EPS {
                    self.walls[idx(s.x, s.y)] = false;
                }
            }
            self.structures.retain(|s| (s.hp as f64) > DEATH_EPS);
            self.refresh_walls_bump();
        }
        self.mobiles.retain(|m| (m.hp as f64) > DEATH_EPS);
    }

    fn system_remove_own_unit(&mut self) {
        let mut removed: Vec<usize> = Vec::new();
        for i in 0..self.structures.len() {
            let s = &self.structures[i];
            if s.turn_start_removal < 0 {
                continue;
            }
            let st = self.cfg[cidx(s.type_idx, s.upgraded)];
            if s.turn_start_removal + (st.turns_to_remove as i64) <= self.turn as i64 {
                let total_cost = st.cost_sp;
                let max_hp = st.full_hp;
                let hp_pct = if max_hp > 0.0 {
                    (s.hp as f64) / max_hp
                } else {
                    0.0
                };
                let refund = round01(total_cost * hp_pct * st.refund_pct);
                if s.player == 1 {
                    self.p1_sp = round01(self.p1_sp + refund);
                } else {
                    self.p2_sp = round01(self.p2_sp + refund);
                }
                removed.push(i);
            }
        }
        if !removed.is_empty() {
            let rmset: HashSet<usize> = removed.iter().cloned().collect();
            for &i in &removed {
                let s = &self.structures[i];
                self.walls[idx(s.x, s.y)] = false;
            }
            let mut k = 0usize;
            self.structures.retain(|_| {
                let keep = !rmset.contains(&k);
                k += 1;
                keep
            });
            self.refresh_walls_bump();
        }
    }

    fn run(&mut self, max_frames: i32, trace: bool, trace_out: &mut Vec<FrameSnap>) -> i32 {
        let mut frame = 0;
        while frame < max_frames {
            self.system_move();
            self.system_shield_give();
            self.system_breach();
            self.system_self_destruct();
            self.system_attack();
            self.clear_destroyed();
            self.system_remove_own_unit();
            if trace {
                trace_out.push(self.snapshot());
            }
            frame += 1;
            if self.p1_hp <= 0.0 || self.p2_hp <= 0.0 {
                break;
            }
            if self.mobiles.is_empty() {
                break;
            }
        }
        frame
    }

    fn snapshot(&self) -> FrameSnap {
        FrameSnap {
            players: [
                self.p1_hp, self.p1_sp, self.p1_mp, self.p2_hp, self.p2_sp, self.p2_mp,
            ],
            mobiles: self
                .mobiles
                .iter()
                .map(|m| {
                    vec![
                        m.iuid as f64,
                        m.x as f64,
                        m.y as f64,
                        m.hp as f64,
                        m.shield as f64,
                        m.player as f64,
                    ]
                })
                .collect(),
            structures: self
                .structures
                .iter()
                .map(|s| {
                    vec![
                        s.iuid as f64,
                        s.x as f64,
                        s.y as f64,
                        s.hp as f64,
                        s.player as f64,
                    ]
                })
                .collect(),
        }
    }
}

struct FrameSnap {
    players: [f64; 6],
    mobiles: Vec<Vec<f64>>,
    structures: Vec<Vec<f64>>,
}

// ------------------------------------------------------------------ PyO3 entry
type SimReturn = (
    i32,                                                   // frames
    Vec<f64>,      // players [p1hp,p1sp,p1mp,p2hp,p2sp,p2mp]
    Vec<Vec<f64>>, // mobiles_out [iuid,x,y,hp,shield,player]
    Vec<Vec<f64>>, // structs_out [iuid,x,y,hp,player]
    Vec<i64>,      // [breach1, breach2]
    Option<Vec<(Vec<f64>, Vec<Vec<f64>>, Vec<Vec<f64>>)>>, // trace
);

type SimInput = (
    Vec<Vec<f64>>, // structs [x,y,type,up,hp,iuid,player,rm]
    Vec<Vec<f64>>, // mobiles [x,y,type,hp,shield,iuid,player,edge,...]
    Vec<f64>,      // players [p1hp,p1sp,p1mp,p2hp,p2sp,p2mp]
    i32,           // turn
);

type SummaryReturn = Vec<f64>;

/// Run the full action phase in Rust. Inputs are struct-of-rows (all f64) to dodge PyO3's
/// 12-element tuple-extraction limit. Returns final state + summary (see SimReturn).
#[pyfunction]
#[pyo3(signature = (structs, mobiles, players, config, turn, max_frames=200, trace=false))]
fn simulate(
    py: Python<'_>,
    structs: Vec<Vec<f64>>, // [x,y,type,up,hp,iuid,player,rm]
    mobiles: Vec<Vec<f64>>, // [x,y,type,hp,shield,iuid,player,edge,(steps,buildup,last,finished,reached,breached)]
    players: Vec<f64>,      // [p1hp,p1sp,p1mp,p2hp,p2sp,p2mp]
    config: Vec<Vec<f64>>,  // 12 rows of 17 stat fields
    turn: i32,
    max_frames: i32,
    trace: bool,
) -> PyResult<SimReturn> {
    // Release the GIL for the compute; re-marshal at the end.
    let result =
        py.allow_threads(|| run_sim(structs, mobiles, players, config, turn, max_frames, trace));
    Ok(result)
}

/// Run a batch of pre-action states in one PyO3 call. Each state row is
/// `(structs, mobiles, players, turn)` and the return value is exactly the same tuple shape as
/// `simulate(...)`, one item per input state, preserving input order.
#[pyfunction]
#[pyo3(signature = (states, config, max_frames=200, trace=false))]
fn simulate_batch(
    py: Python<'_>,
    states: Vec<SimInput>,
    config: Vec<Vec<f64>>,
    max_frames: i32,
    trace: bool,
) -> PyResult<Vec<SimReturn>> {
    let result = py.allow_threads(|| {
        let cfg = parse_config(&config);
        states
            .into_par_iter()
            .map(|(structs, mobiles, players, turn)| {
                run_sim_with_cfg(structs, mobiles, players, cfg, turn, max_frames, trace)
            })
            .collect()
    });
    Ok(result)
}

/// Run a batch and return only compact numeric summary rows:
/// [frames, p1_hp_delta, p2_hp_delta, p1_breaches, p2_breaches, p1_sp_gained, p2_sp_gained,
///  p1_survivor_count, p2_survivor_count, p1_hp_end, p2_hp_end, p1_sp_end, p2_sp_end,
///  p1_mp_end, p2_mp_end].
#[pyfunction]
#[pyo3(signature = (states, config, max_frames=200))]
fn simulate_batch_summary(
    py: Python<'_>,
    states: Vec<SimInput>,
    config: Vec<Vec<f64>>,
    max_frames: i32,
) -> PyResult<Vec<SummaryReturn>> {
    let result = py.allow_threads(|| {
        let cfg = parse_config(&config);
        states
            .into_par_iter()
            .map(|(structs, mobiles, players, turn)| {
                run_sim_summary_with_cfg(structs, mobiles, players, cfg, turn, max_frames)
            })
            .collect()
    });
    Ok(result)
}

fn run_sim(
    structs: Vec<Vec<f64>>,
    mobiles: Vec<Vec<f64>>,
    players: Vec<f64>,
    config: Vec<Vec<f64>>,
    turn: i32,
    max_frames: i32,
    trace: bool,
) -> SimReturn {
    let cfg = parse_config(&config);
    run_sim_with_cfg(structs, mobiles, players, cfg, turn, max_frames, trace)
}

fn empty_stat() -> Stat {
    Stat {
        speed: 0.0,
        dmg_mobile: 0.0,
        dmg_struct: 0.0,
        attack_range: 0.0,
        shield_range: 0.0,
        shield_per_unit: 0.0,
        shield_bonus_per_y: 0.0,
        sd_mobile: 0.0,
        sd_struct: 0.0,
        sd_range: 0.0,
        sd_steps: 0,
        breach_damage: 0.0,
        metal_for_breach: 0.0,
        refund_pct: 0.0,
        turns_to_remove: 0,
        cost_sp: 0.0,
        full_hp: 0.0,
    }
}

fn parse_config(config: &[Vec<f64>]) -> [Stat; 12] {
    let mut cfg = [empty_stat(); 12];
    for (i, r) in config.iter().enumerate() {
        cfg[i] = Stat {
            speed: r[0],
            dmg_mobile: r[1],
            dmg_struct: r[2],
            attack_range: r[3],
            shield_range: r[4],
            shield_per_unit: r[5],
            shield_bonus_per_y: r[6],
            sd_mobile: r[7],
            sd_struct: r[8],
            sd_range: r[9],
            sd_steps: r[10] as i32,
            breach_damage: r[11],
            metal_for_breach: r[12],
            refund_pct: r[13],
            turns_to_remove: r[14] as i32,
            cost_sp: r[15],
            full_hp: r[16],
        };
    }
    cfg
}

fn run_sim_with_cfg(
    structs: Vec<Vec<f64>>,
    mobiles: Vec<Vec<f64>>,
    players: Vec<f64>,
    cfg: [Stat; 12],
    turn: i32,
    max_frames: i32,
    trace: bool,
) -> SimReturn {
    // structures + walls
    let mut walls = vec![false; CELLS];
    let mut svec: Vec<Str> = Vec::with_capacity(structs.len());
    for r in &structs {
        let x = r[0] as i32;
        let y = r[1] as i32;
        walls[idx(x, y)] = true;
        svec.push(Str {
            x,
            y,
            type_idx: r[2] as usize,
            upgraded: r[3] != 0.0,
            hp: r[4] as f32,
            iuid: r[5] as i64,
            player: r[6] as u8,
            turn_start_removal: r[7] as i64,
            shielded: HashSet::new(),
        });
    }

    // mobiles
    let mut mvec: Vec<Mob> = Vec::with_capacity(mobiles.len());
    for r in &mobiles {
        mvec.push(Mob {
            x: r[0] as i32,
            y: r[1] as i32,
            type_idx: r[2] as usize,
            hp: r[3] as f32,
            shield: r[4] as f32,
            iuid: r[5] as i64,
            player: r[6] as u8,
            target_edge: r[7] as usize,
            steps_taken: if r.len() > 8 { r[8] as i32 } else { 0 },
            move_buildup: if r.len() > 9 { r[9] } else { 0.0 },
            last_move: if r.len() > 10 { r[10] as u8 } else { SPAWNED },
            finished: if r.len() > 11 { r[11] != 0.0 } else { false },
            reached: if r.len() > 12 { r[12] != 0.0 } else { false },
            breached: if r.len() > 13 { r[13] != 0.0 } else { false },
        });
    }

    let edge_mask: [Vec<bool>; 4] = [
        build_edge_mask(0),
        build_edge_mask(1),
        build_edge_mask(2),
        build_edge_mask(3),
    ];

    let mut sim = Sim {
        mobiles: mvec,
        structures: svec,
        walls,
        cache: PathCache::new(),
        edge_mask,
        cfg,
        turn,
        p1_hp: players[0],
        p1_sp: players[1],
        p1_mp: players[2],
        p2_hp: players[3],
        p2_sp: players[4],
        p2_mp: players[5],
        breach1: 0,
        breach2: 0,
    };

    let mut trace_out: Vec<FrameSnap> = Vec::new();
    let frames = sim.run(max_frames, trace, &mut trace_out);

    let players_out = vec![
        sim.p1_hp, sim.p1_sp, sim.p1_mp, sim.p2_hp, sim.p2_sp, sim.p2_mp,
    ];
    let mobiles_out: Vec<Vec<f64>> = sim
        .mobiles
        .iter()
        .map(|m| {
            vec![
                m.iuid as f64,
                m.x as f64,
                m.y as f64,
                m.hp as f64,
                m.shield as f64,
                m.player as f64,
                m.type_idx as f64,
            ]
        })
        .collect();
    let structs_out: Vec<Vec<f64>> = sim
        .structures
        .iter()
        .map(|s| {
            vec![
                s.iuid as f64,
                s.x as f64,
                s.y as f64,
                s.hp as f64,
                s.player as f64,
                s.type_idx as f64,
                s.upgraded as u8 as f64,
            ]
        })
        .collect();
    let trace_ret = if trace {
        Some(
            trace_out
                .into_iter()
                .map(|f| (f.players.to_vec(), f.mobiles, f.structures))
                .collect(),
        )
    } else {
        None
    };

    (
        frames,
        players_out,
        mobiles_out,
        structs_out,
        vec![sim.breach1, sim.breach2],
        trace_ret,
    )
}

fn run_sim_summary_with_cfg(
    structs: Vec<Vec<f64>>,
    mobiles: Vec<Vec<f64>>,
    players: Vec<f64>,
    cfg: [Stat; 12],
    turn: i32,
    max_frames: i32,
) -> SummaryReturn {
    let p1_hp0 = players[0];
    let p2_hp0 = players[3];
    let p1_sp0 = players[1];
    let p2_sp0 = players[4];

    let mut walls = vec![false; CELLS];
    let mut svec: Vec<Str> = Vec::with_capacity(structs.len());
    for r in &structs {
        let x = r[0] as i32;
        let y = r[1] as i32;
        walls[idx(x, y)] = true;
        svec.push(Str {
            x,
            y,
            type_idx: r[2] as usize,
            upgraded: r[3] != 0.0,
            hp: r[4] as f32,
            iuid: r[5] as i64,
            player: r[6] as u8,
            turn_start_removal: r[7] as i64,
            shielded: HashSet::new(),
        });
    }

    let mut mvec: Vec<Mob> = Vec::with_capacity(mobiles.len());
    for r in &mobiles {
        mvec.push(Mob {
            x: r[0] as i32,
            y: r[1] as i32,
            type_idx: r[2] as usize,
            hp: r[3] as f32,
            shield: r[4] as f32,
            iuid: r[5] as i64,
            player: r[6] as u8,
            target_edge: r[7] as usize,
            steps_taken: if r.len() > 8 { r[8] as i32 } else { 0 },
            move_buildup: if r.len() > 9 { r[9] } else { 0.0 },
            last_move: if r.len() > 10 { r[10] as u8 } else { SPAWNED },
            finished: if r.len() > 11 { r[11] != 0.0 } else { false },
            reached: if r.len() > 12 { r[12] != 0.0 } else { false },
            breached: if r.len() > 13 { r[13] != 0.0 } else { false },
        });
    }

    let edge_mask: [Vec<bool>; 4] = [
        build_edge_mask(0),
        build_edge_mask(1),
        build_edge_mask(2),
        build_edge_mask(3),
    ];

    let mut sim = Sim {
        mobiles: mvec,
        structures: svec,
        walls,
        cache: PathCache::new(),
        edge_mask,
        cfg,
        turn,
        p1_hp: players[0],
        p1_sp: players[1],
        p1_mp: players[2],
        p2_hp: players[3],
        p2_sp: players[4],
        p2_mp: players[5],
        breach1: 0,
        breach2: 0,
    };

    let mut trace_out: Vec<FrameSnap> = Vec::new();
    let frames = sim.run(max_frames, false, &mut trace_out);
    let p1_survivors = sim.mobiles.iter().filter(|m| m.player == 1).count() as f64;
    let p2_survivors = sim.mobiles.iter().filter(|m| m.player == 2).count() as f64;

    vec![
        frames as f64,
        round4(p1_hp0 - sim.p1_hp),
        round4(p2_hp0 - sim.p2_hp),
        sim.breach1 as f64,
        sim.breach2 as f64,
        round4(sim.p1_sp - p1_sp0),
        round4(sim.p2_sp - p2_sp0),
        p1_survivors,
        p2_survivors,
        sim.p1_hp,
        sim.p2_hp,
        sim.p1_sp,
        sim.p2_sp,
        sim.p1_mp,
        sim.p2_mp,
    ]
}

#[inline]
fn round4(v: f64) -> f64 {
    round_half_even(v * 10000.0) / 10000.0
}

fn build_edge_mask(edge: usize) -> Vec<bool> {
    let mut m = vec![false; CELLS];
    for (x, y) in edge_tiles(edge) {
        m[idx(x, y)] = true;
    }
    m
}

#[pymodule]
fn sim_rs(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(simulate, m)?)?;
    m.add_function(wrap_pyfunction!(simulate_batch, m)?)?;
    m.add_function(wrap_pyfunction!(simulate_batch_summary, m)?)?;
    m.add(
        "__doc__",
        "Compiled action-phase core (parity with sim/simulator.py).",
    )?;
    Ok(())
}
