//! Candidate-move generation for the flat PUCT search (see
//! `Mcts::search_candidates`).
//!
//! Motivation (aftergputrain.replay post-mortem): the atomic-placement tree
//! has ~1500 edges per node, but on CPU the per-simulation cost is a full
//! action-phase turn sim, so the search only affords a few to a few-hundred
//! simulations per move. Spent over 1500 near-duplicate atomic placements,
//! that budget evaluates essentially nothing, and expert iteration has no
//! expert -- it just clones the (stall-heavy) policy prior back onto itself.
//!
//! Instead we hand the search a short list of *whole-turn* candidate
//! deployments -- a handful of robust strategic templates plus several
//! deployments sampled from the policy net -- so even a tiny sim budget
//! compares real strategies. The policy/value net and the atomic action
//! space are untouched: candidates are scored *by* the policy net, and
//! self-play still decomposes the chosen deployment into atomic BC samples,
//! so behavior cloning keeps sharpening the prior over time.

use crate::actions::Action;
use crate::features::flip_cell;
use engine::config::*;
use engine::geometry::*;
use engine::state::{BuildAction, Deployment, GameState};

/// A scout attack has enough density to matter only once it contains a real
/// wave.  Five isolated scouts merely donate MP to a prepared defense and,
/// worse, reveal a lane while the useful MP is still being accumulated.
/// An exception lets a small finishing force close out a nearly dead enemy.
const MIN_SCOUT_WAVE_UNITS: usize = 8;

/// Perspective -> real coords for the acting player (own side at bottom).
#[inline]
fn to_real(player: usize, x: i32, y: i32) -> (i32, i32) {
    if player == 1 {
        flip_cell(x, y)
    } else {
        (x, y)
    }
}

/// A builder that accumulates a legal deployment for `player`, tracking
/// resources and this-turn occupancy so every emitted action is legal.
struct Builder<'a> {
    player: usize,
    sp: f32,
    mp: f32,
    occupied: Vec<u16>,
    dep: Deployment,
    state: &'a GameState,
    config: &'a Config,
}

impl<'a> Builder<'a> {
    fn new(state: &'a GameState, config: &'a Config, player: usize) -> Builder<'a> {
        Builder {
            player,
            sp: state.sp[player],
            mp: state.mp[player],
            occupied: Vec::new(),
            dep: Deployment::default(),
            state,
            config,
        }
    }

    fn cell_free(&self, x: i32, y: i32) -> bool {
        self.state.board[idx(x, y)].is_none() && !self.occupied.contains(&(idx(x, y) as u16))
    }

    /// Place a structure at perspective coords; returns true if placed.
    fn place(&mut self, kind: usize, px: i32, py: i32) -> bool {
        let (x, y) = to_real(self.player, px, py);
        let own = if self.player == 0 { y < HALF_ARENA } else { y >= HALF_ARENA };
        if in_bounds(x, y)
            && own
            && self.cell_free(x, y)
            && self.sp >= self.config.base[kind].cost_sp
        {
            self.sp -= self.config.base[kind].cost_sp;
            self.dep.builds.push(BuildAction::Place { kind, x, y });
            self.occupied.push(idx(x, y) as u16);
            return true;
        }
        false
    }

    /// Upgrade an existing own structure at perspective coords.
    fn upgrade(&mut self, px: i32, py: i32) -> bool {
        let (x, y) = to_real(self.player, px, py);
        if !in_bounds(x, y) {
            return false;
        }
        if let Some(s) = self.state.board[idx(x, y)] {
            let (up_sp, up_mp) = self.config.upgrade_cost[s.kind];
            if s.owner == self.player
                && !s.upgraded
                && self.config.has_upgrade[s.kind]
                && self.sp >= up_sp
                && self.mp >= up_mp
            {
                self.sp -= up_sp;
                self.mp -= up_mp;
                self.dep.builds.push(BuildAction::Upgrade { x, y });
                return true;
            }
        }
        false
    }

    /// Spawn as many of `kind` as MP allows at a perspective edge cell.
    fn spawn_all(&mut self, kind: usize, px: i32, py: i32) {
        self.spawn_up_to(kind, px, py, usize::MAX);
    }

    /// Spawn at most `limit` units.  Unlike `spawn_all`, this keeps a
    /// meaningful portion of MP available for a second tempo wave.  The
    /// candidate search needs these choices explicitly: an all-in-only menu
    /// repeatedly teaches the model that the only attack worth making is the
    /// largest possible one.
    fn spawn_up_to(&mut self, kind: usize, px: i32, py: i32, limit: usize) {
        let (x, y) = to_real(self.player, px, py);
        if !on_spawn_edge(self.player, x, y) || self.state.board[idx(x, y)].is_some() {
            return;
        }
        let cost = self.config.base[kind].cost_mp.max(0.001);
        let mut spawned = 0usize;
        while self.mp >= cost && spawned < limit {
            self.mp -= cost;
            self.dep.spawns.push((kind, x, y));
            spawned += 1;
        }
    }

    /// Spawn scouts only when there is a concentrated wave.  This is kept in
    /// the Builder (rather than in MCTS) so every fixed template obeys the
    /// same anti-dribble rule.
    fn spawn_scout_wave(&mut self, px: i32, py: i32, finishing: bool) {
        let cost = self.config.base[SCOUT].cost_mp.max(0.001);
        let count = (self.mp / cost).floor() as usize;
        if finishing || count >= MIN_SCOUT_WAVE_UNITS {
            self.spawn_all(SCOUT, px, py);
        }
    }

    fn finish(self) -> Deployment {
        self.dep
    }
}

fn on_spawn_edge(player: usize, x: i32, y: i32) -> bool {
    let e = edges();
    if player == 0 {
        e[BOTTOM_LEFT].contains(&(x, y)) || e[BOTTOM_RIGHT].contains(&(x, y))
    } else {
        e[TOP_LEFT].contains(&(x, y)) || e[TOP_RIGHT].contains(&(x, y))
    }
}

/// Priority-ordered defensive formation mined from 232 winning top-ladder
/// replays (winner-perspective, own side at the bottom): corner turret
/// clusters, a wall "funnel" line at row y=8, then supports tucked behind.
/// Frequencies (share of winning defenses) are in comments. Placed greedily
/// by the Builder, so it fills as SP allows -- a few corners early, the whole
/// formation once SP has accumulated (which also gives the search a way to
/// spend banked cores instead of hoarding them).
const DEFENSE_PLAN: &[(usize, i32, i32)] = &[
    // Top corner turrets (63-69%).
    (TURRET, 1, 12),
    (TURRET, 2, 12),
    (TURRET, 24, 12),
    (TURRET, 23, 11),
    (TURRET, 22, 11),
    (TURRET, 24, 13),
    (TURRET, 20, 10),
    // Corner walls (88-95%).
    (WALL, 0, 13),
    (WALL, 27, 13),
    (WALL, 1, 13),
    (WALL, 2, 13),
    (WALL, 25, 13),
    (WALL, 26, 13),
    // Wall funnel across row 8 (69-91%).
    (WALL, 10, 8),
    (WALL, 11, 8),
    (WALL, 12, 8),
    (WALL, 13, 8),
    (WALL, 14, 8),
    (WALL, 15, 8),
    (WALL, 16, 8),
    (WALL, 17, 8),
    (WALL, 8, 8),
    (WALL, 9, 8),
    (WALL, 7, 8),
    (WALL, 6, 8),
    (WALL, 5, 8),
    // Secondary turrets (22-28%).
    (TURRET, 3, 12),
    (TURRET, 25, 12),
    (TURRET, 26, 12),
    (TURRET, 3, 13),
    (TURRET, 5, 11),
    (TURRET, 4, 11),
    (TURRET, 7, 10),
    // Supports behind the funnel (48-67%).
    (SUPPORT, 23, 9),
    (SUPPORT, 22, 8),
    (SUPPORT, 19, 8),
    (SUPPORT, 18, 8),
    (SUPPORT, 19, 7),
    (SUPPORT, 18, 7),
    (SUPPORT, 17, 7),
    (SUPPORT, 16, 7),
];

/// An opponent-agnostic opening that covers both entry flanks before the
/// simultaneous first action phase resolves.  A replay-derived four-
/// interceptor opening was also tested, but with both the control and a
/// matched league checkpoint it lost 30--0 to Starter; this light structure
/// shell remains the safer universal guard.
const OPENING_GUARD: &[(usize, i32, i32)] = &[
    (TURRET, 0, 13),
    (TURRET, 27, 13),
    (TURRET, 8, 11),
    (TURRET, 19, 11),
    (TURRET, 13, 11),
    (TURRET, 14, 11),
    (WALL, 8, 12),
    (WALL, 19, 12),
];

/// Stronger symmetric/funnel opening used by the repository CFR bot. Kept as
/// an explicit A/B arm until it proves it transfers across Starter and the
/// widened zoo under the actual config. It spends 25 SP and four MP, covering
/// both flanks while beginning a long V-channel instead of leaving 26 SP idle.
const FORTRESS_OPENING: &[(usize, i32, i32)] = &[
    (WALL, 0, 13), (WALL, 27, 13), (WALL, 26, 13),
    (TURRET, 2, 12), (TURRET, 3, 10), (TURRET, 4, 10),
    (TURRET, 25, 11), (TURRET, 26, 12),
    (WALL, 1, 13), (WALL, 1, 12), (WALL, 2, 11),
    (WALL, 6, 11), (WALL, 7, 10), (WALL, 8, 9),
    (WALL, 9, 8), (WALL, 10, 7), (WALL, 11, 6),
    (WALL, 12, 5), (WALL, 13, 4), (WALL, 17, 3),
];

/// Turrets worth upgrading first when SP remains (the corner clusters).
const UPGRADE_PRIORITY: &[(i32, i32)] =
    &[(1, 12), (2, 12), (24, 12), (23, 11), (22, 11), (24, 13), (20, 10)];

fn build_core(b: &mut Builder) {
    for &(kind, x, y) in DEFENSE_PLAN {
        b.place(kind, x, y);
    }
    // Spend leftover SP: upgrade the key turrets first (durability/damage)...
    for &(x, y) in UPGRADE_PRIORITY {
        b.upgrade(x, y);
    }
    // ...then upgrade supports. In the live rules, every support grants its
    // shield once to each friendly mobile unit that enters range, so nearby
    // supports stack. Upgrades expand range and add a forward-position bonus.
    for &(kind, x, y) in DEFENSE_PLAN {
        if kind == SUPPORT {
            b.upgrade(x, y);
        }
    }
}

/// First-turn coverage. Keep this separate from the full core: the latter is
/// a good mid-game formation but it cannot justify leaving turn zero empty
/// and trying to repair the resulting breach one turn later.
pub fn opening_guard(state: &GameState, config: &Config, player: usize) -> Deployment {
    if std::env::var("TERMINAL_OPENING").ok().as_deref() == Some("fortress") {
        return fortress_opening_guard(state, config, player);
    }
    let mut b = Builder::new(state, config, player);
    for &(kind, x, y) in OPENING_GUARD {
        b.place(kind, x, y);
    }
    b.finish()
}

pub fn fortress_opening_guard(state: &GameState, config: &Config, player: usize) -> Deployment {
    let mut b = Builder::new(state, config, player);
    for &(kind, x, y) in FORTRESS_OPENING {
        b.place(kind, x, y);
    }
    b.spawn_up_to(INTERCEPTOR, 4, 9, 2);
    b.spawn_up_to(INTERCEPTOR, 23, 9, 2);
    b.finish()
}

/// A compact support corridor mined from winning ladder replays. These cells
/// overlap the common right-side scout path, so each scout can collect shields
/// from several supports before reaching the enemy defense.
const RIGHT_SHIELD_CLUSTER: &[(i32, i32)] =
    &[(23, 9), (22, 8), (19, 8), (18, 8), (19, 7), (18, 7)];

fn build_shield_cluster(b: &mut Builder, right: bool) {
    for &(x, y) in RIGHT_SHIELD_CLUSTER {
        let px = if right { x } else { ARENA_SIZE - 1 - x };
        b.place(SUPPORT, px, y);
    }
    // Existing supports are upgraded before adding more structures: a wide
    // upgraded aura is much more likely to cover the entire moving wave.
    for &(x, y) in RIGHT_SHIELD_CLUSTER {
        let px = if right { x } else { ARENA_SIZE - 1 - x };
        b.upgrade(px, y);
    }
}

/// Shield corridor plus an all-in scout wave on the matching flank.
pub fn shielded_scout_rush(
    state: &GameState,
    config: &Config,
    player: usize,
    right: bool,
) -> Deployment {
    let mut b = Builder::new(state, config, player);
    build_shield_cluster(&mut b, right);
    let (x, y) = if right { (14, 0) } else { (13, 0) };
    b.spawn_scout_wave(x, y, state.health[1 - player] <= 6.0);
    b.finish()
}

/// A bounded scout wave.  Retaining MP makes two 10--15-unit attacks a real
/// search option instead of forcing the planner to choose between a tiny
/// dribble and spending every bit it owns.
pub fn tempo_scout_wave(
    state: &GameState,
    config: &Config,
    player: usize,
    right: bool,
    units: usize,
) -> Deployment {
    let mut b = Builder::new(state, config, player);
    let (x, y) = if right { (14, 0) } else { (13, 0) };
    b.spawn_up_to(SCOUT, x, y, units);
    b.finish()
}

/// Build a compact shield corridor and launch a bounded wave immediately.
/// This avoids broadcasting a future rush for several turns while supports
/// sit idle.  The full six-support template remains useful for a mature
/// board; this is the economical early/mid-game version.
pub fn shielded_scout_burst(
    state: &GameState,
    config: &Config,
    player: usize,
    right: bool,
    units: usize,
) -> Deployment {
    let mut b = Builder::new(state, config, player);
    for &(x, y) in RIGHT_SHIELD_CLUSTER.iter().take(3) {
        let px = if right { x } else { ARENA_SIZE - 1 - x };
        b.place(SUPPORT, px, y);
    }
    let (x, y) = if right { (14, 0) } else { (13, 0) };
    b.spawn_up_to(SCOUT, x, y, units);
    b.finish()
}

/// Defensive base, banking all MP.
pub fn defensive(state: &GameState, config: &Config, player: usize) -> Deployment {
    let mut b = Builder::new(state, config, player);
    build_core(&mut b);
    b.finish()
}

/// Defensive base plus an interceptor stall (early-game safety). The Builder
/// carries MP across both spawn calls, so the second flank gets the leftover.
pub fn defensive_stall(state: &GameState, config: &Config, player: usize) -> Deployment {
    let mut b = Builder::new(state, config, player);
    build_core(&mut b);
    // Split the screen across both incoming flanks. `spawn_all` on the first
    // cell consumed the whole MP bank, so the old implementation never
    // reached its nominal second flank.
    let affordable = (b.mp / config.base[INTERCEPTOR].cost_mp.max(0.001)).floor() as usize;
    let left = (affordable + 1) / 2;
    let right = affordable / 2;
    b.spawn_up_to(INTERCEPTOR, 3, 10, left);
    b.spawn_up_to(INTERCEPTOR, 24, 10, right);
    b.finish()
}

/// A small two-flank interceptor screen plus a real scout wave. This is the
/// simultaneous answer to a large opponent MP bank: pure offense leaks the
/// return cannon, while an all-interceptor turn surrenders initiative and is
/// later overwritten by the tempo guard. Four one-MP interceptors leave room
/// for at least eight scouts once this template becomes eligible.
pub fn screened_scout_wave(
    state: &GameState,
    config: &Config,
    player: usize,
    right: bool,
) -> Deployment {
    let mut b = Builder::new(state, config, player);
    b.spawn_up_to(INTERCEPTOR, 3, 10, 2);
    b.spawn_up_to(INTERCEPTOR, 24, 10, 2);
    let (x, y) = if right { (14, 0) } else { (13, 0) };
    b.spawn_scout_wave(x, y, state.health[1 - player] <= 6.0);
    b.finish()
}

/// Defensive base plus all remaining MP as scouts from one corner.
pub fn defensive_scout_rush(
    state: &GameState,
    config: &Config,
    player: usize,
    left: bool,
) -> Deployment {
    let mut b = Builder::new(state, config, player);
    build_core(&mut b);
    let (x, y) = if left { (13, 0) } else { (14, 0) };
    b.spawn_scout_wave(x, y, state.health[1 - player] <= 6.0);
    b.finish()
}

/// Demolisher line (walls on row 11) with demolishers behind, from the
/// python starter's demolisher_line_strategy.
pub fn demolisher_line(state: &GameState, config: &Config, player: usize) -> Deployment {
    let mut b = Builder::new(state, config, player);
    for x in (6..=27).rev() {
        b.place(WALL, x, 11);
    }
    b.spawn_all(DEMOLISHER, 24, 10);
    b.finish()
}

/// Pure all-in: every MP into scouts from one corner, no build. A blunt
/// tempo option the search can pick when the opponent is wide open.
pub fn all_in_scouts(state: &GameState, config: &Config, player: usize, left: bool) -> Deployment {
    let mut b = Builder::new(state, config, player);
    let (x, y) = if left { (13, 0) } else { (14, 0) };
    b.spawn_scout_wave(x, y, state.health[1 - player] <= 6.0);
    b.finish()
}

/// Pure all-in demolisher wave from a corner edge cell. Winners spawn
/// demolishers about as much as scouts, launching from (24,10) on the right
/// and (3,10) on the left (both bottom-edge cells) -- the top demolisher
/// cells in the mined replays.
pub fn demolisher_wave(state: &GameState, config: &Config, player: usize, right: bool) -> Deployment {
    let mut b = Builder::new(state, config, player);
    let (x, y) = if right { (24, 10) } else { (3, 10) };
    b.spawn_all(DEMOLISHER, x, y);
    b.finish()
}

/// EMP/demolisher pressure followed by a scout screen in the same action
/// phase.  It gives the search an explicit softening option; the previous
/// menu offered only a pure EMP all-in whose delayed structural payoff was
/// routinely undervalued against a same-turn scout score.
pub fn demolisher_scout_combo(
    state: &GameState,
    config: &Config,
    player: usize,
    right: bool,
) -> Deployment {
    let mut b = Builder::new(state, config, player);
    let (dx, dy) = if right { (24, 10) } else { (3, 10) };
    b.spawn_up_to(DEMOLISHER, dx, dy, 2);
    let (sx, sy) = if right { (14, 0) } else { (13, 0) };
    b.spawn_scout_wave(sx, sy, state.health[1 - player] <= 6.0);
    b.finish()
}

/// A few reasonable all-in wave shapes (no build) the search can compare and
/// the model can learn from: scouts from center, demolishers from either
/// corner. Used both as playable candidates and as the wave options weighed
/// in the banking (bank-then-wave) valuation.
pub fn wave_options(state: &GameState, config: &Config, player: usize) -> Vec<Deployment> {
    vec![
        all_in_scouts(state, config, player, false), // scouts from (14,0)
        demolisher_wave(state, config, player, true), // demolishers right
        demolisher_wave(state, config, player, false), // demolishers left
    ]
}

/// Removes a policy-sampled scout poke that is below the fixed-template wave
/// threshold.  Keeping builds lets the learned policy still make useful
/// defensive progress while its MP is deliberately banked.  Other mobile
/// mixes are left alone: a small EMP or demolisher can be a tactical unit,
/// whereas the observed failure was repeated pure-scout dribbling.
pub fn without_small_scout_dribble(
    mut dep: Deployment,
    state: &GameState,
    _config: &Config,
    player: usize,
) -> Deployment {
    if state.health[1 - player] <= 6.0 {
        return dep;
    }
    let scouts = dep.spawns.iter().filter(|(kind, _, _)| *kind == SCOUT).count();
    let other_mobiles = dep.spawns.len() - scouts;
    if scouts > 0 && scouts < MIN_SCOUT_WAVE_UNITS && other_mobiles == 0 {
        dep.spawns.clear();
    }
    dep
}

/// Upgrade-and-reinforce: no attack, spend SP upgrading existing turrets and
/// backfilling the core. Keeps "consolidate" representable.
pub fn reinforce(state: &GameState, config: &Config, player: usize) -> Deployment {
    let mut b = Builder::new(state, config, player);
    // Upgrade any existing own turret/wall first.
    for (rx, ry) in all_cells() {
        if let Some(s) = state.board[idx(rx, ry)] {
            if s.owner == player && !s.upgraded {
                let (px, py) = to_real(player, rx, ry); // inverse maps back to perspective
                b.upgrade(px, py);
            }
        }
    }
    build_core(&mut b);
    b.finish()
}

/// Spend surplus SP where the opponent has actually scored recently.  The
/// heat map is in real board coordinates and is updated from action frames;
/// only the owner of a breach treats it as a threat.  A turret just behind a
/// breach and a wall in front of it mirror the starter's proven reactive
/// response, while the normal core fills any remaining budget.
pub fn reactive_reinforce(
    state: &GameState,
    config: &Config,
    player: usize,
    breach_heat: &[f32],
) -> Deployment {
    let mut b = Builder::new(state, config, player);
    let mut hot: Vec<(f32, i32, i32)> = all_cells().into_iter()
        .map(|(x, y)| (breach_heat.get(idx(x, y)).copied().unwrap_or(0.0), x, y))
        .filter(|(heat, _, _)| *heat > 0.05)
        .collect();
    hot.sort_by(|a, b| b.0.partial_cmp(&a.0).unwrap_or(std::cmp::Ordering::Equal));

    for (_, x, y) in hot.into_iter().take(3) {
        let (px, py) = if player == 1 { flip_cell(x, y) } else { (x, y) };
        // The perspective coordinate system always has our home edge at y=0.
        // A turret one cell toward the incoming path and a wall one more cell
        // forward protect the lane without trying to build on the enemy half.
        b.place(TURRET, px, py + 1);
        b.place(WALL, px, py + 2);
    }
    build_core(&mut b);
    b.finish()
}

/// The fixed strategic templates (before policy-sampled candidates are added
/// by the search). Empty/no-op is represented implicitly by END_TURN in the
/// search, so it is not included here.
pub fn templates(state: &GameState, config: &Config, player: usize) -> Vec<Deployment> {
    let mut t = vec![
        defensive(state, config, player),
        defensive_stall(state, config, player),
        defensive_scout_rush(state, config, player, true),
        defensive_scout_rush(state, config, player, false),
        shielded_scout_rush(state, config, player, true),
        shielded_scout_rush(state, config, player, false),
        demolisher_line(state, config, player),
        all_in_scouts(state, config, player, true),
        reinforce(state, config, player),
    ];
    // Keep the normal menu compact.  Candidate-Q inference and the live clock
    // both suffer when every tactical idea is offered on every board; tempo
    // attacks only matter in the window where they are genuinely distinct
    // from either an 8-unit starter wave or an all-in.
    let mp = state.mp[player];
    if (10.0..16.0).contains(&mp) {
        t.push(tempo_scout_wave(state, config, player, true, 10));
        t.push(tempo_scout_wave(state, config, player, false, 10));
        if state.sp[player] >= 8.0 {
            t.push(shielded_scout_burst(state, config, player, true, 10));
            t.push(shielded_scout_burst(state, config, player, false, 10));
        }
    }
    // EMP plus scouts is meaningful only once there is enough MP for both
    // the two EMPs and the minimum non-dribble scout wave.
    if mp >= 14.0 {
        t.push(demolisher_scout_combo(state, config, player, true));
        t.push(demolisher_scout_combo(state, config, player, false));
    }
    if mp >= 12.0 && state.mp[1 - player] >= 12.0 {
        t.push(screened_scout_wave(state, config, player, true));
        t.push(screened_scout_wave(state, config, player, false));
    }
    if state.turn == 0 {
        t.push(opening_guard(state, config, player));
    }
    // Data-grounded all-in waves (scouts center, demolishers each corner) so
    // the search has real offense options and the model learns which win.
    t.extend(wave_options(state, config, player));
    t
}

/// Maps a deployment to the atomic policy-action indices it comprises (for
/// scoring candidates under the policy net). Order is irrelevant here.
pub fn deployment_action_indices(dep: &Deployment, player: usize) -> Vec<usize> {
    let mut out = Vec::with_capacity(dep.builds.len() + dep.spawns.len());
    for b in &dep.builds {
        let a = match *b {
            BuildAction::Place { kind, x, y } => Action::Place { kind, x, y },
            BuildAction::Upgrade { x, y } => Action::Upgrade { x, y },
            BuildAction::Remove { x, y } => Action::Remove { x, y },
        };
        out.push(a.to_index(player));
    }
    for &(kind, x, y) in &dep.spawns {
        out.push(Action::Spawn { kind, x, y }.to_index(player));
    }
    out
}

/// Deduplicate deployments by their (sorted) action-index multiset so the
/// search never wastes a slot on two identical candidates.
pub fn dedup(mut deps: Vec<Deployment>, player: usize) -> Vec<Deployment> {
    let mut seen: Vec<Vec<usize>> = Vec::new();
    deps.retain(|d| {
        let mut key = deployment_action_indices(d, player);
        key.sort_unstable();
        if seen.contains(&key) {
            false
        } else {
            seen.push(key);
            true
        }
    });
    deps
}

#[cfg(test)]
mod tests {
    use super::*;
    use engine::json;

    fn test_config() -> Config {
        let cfg_str = std::fs::read_to_string(
            std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../game-configs.json"),
        )
        .expect("game-configs.json");
        let v = json::parse(&cfg_str).unwrap();
        Config::parse(&v).unwrap()
    }

    fn assert_all_own_side(dep: &Deployment, player: usize) {
        for b in &dep.builds {
            if let BuildAction::Place { y, .. } = b {
                if player == 0 {
                    assert!(*y < HALF_ARENA, "p0 build off own side at y={y}");
                } else {
                    assert!(*y >= HALF_ARENA, "p1 build off own side at y={y}");
                }
            }
        }
    }

    #[test]
    fn templates_are_legal_and_perspective_correct() {
        let config = test_config();
        for player in 0..2usize {
            let state = GameState::initial(&config);
            for dep in templates(&state, &config, player) {
                assert_all_own_side(&dep, player);
                for &(_, x, y) in &dep.spawns {
                    assert!(on_spawn_edge(player, x, y), "spawn off edge at {x},{y}");
                }
            }
        }
    }

    #[test]
    fn defensive_builds_the_core() {
        let config = test_config();
        let state = GameState::initial(&config); // 40 SP -> whole core affordable
        let dep = defensive(&state, &config, 0);
        let turrets = dep
            .builds
            .iter()
            .filter(|b| matches!(b, BuildAction::Place { kind, .. } if *kind == TURRET))
            .count();
        assert!(turrets >= 5, "defensive template should place the turret core, got {turrets}");
    }

    #[test]
    fn all_in_spends_the_bits() {
        let config = test_config();
        let mut state = GameState::initial(&config);
        state.mp[0] = 12.0;
        let dep = all_in_scouts(&state, &config, 0, true);
        let cost = config.base[SCOUT].cost_mp;
        assert_eq!(dep.spawns.len(), (12.0 / cost).floor() as usize);
        assert!(dep.builds.is_empty());
    }

    #[test]
    fn scouts_wait_for_a_real_wave() {
        let config = test_config();
        let mut state = GameState::initial(&config);
        state.mp[0] = 5.0;
        assert!(all_in_scouts(&state, &config, 0, true).spawns.is_empty());
        state.mp[0] = 8.0;
        assert_eq!(all_in_scouts(&state, &config, 0, true).spawns.len(), 8);
    }

    #[test]
    fn opening_guard_builds_light_symmetric_shell() {
        let config = test_config();
        let state = GameState::initial(&config);
        let dep = opening_guard(&state, &config, 0);
        let turrets = dep.builds.iter().filter(|b| matches!(b,
            BuildAction::Place { kind, .. } if *kind == TURRET
        )).count();
        let walls = dep.builds.iter().filter(|b| matches!(b,
            BuildAction::Place { kind, .. } if *kind == WALL
        )).count();
        assert_eq!((turrets, walls, dep.spawns.len()), (6, 2, 0));
    }

    #[test]
    fn fortress_opening_matches_the_proven_sp_and_mobile_budget() {
        let config = test_config();
        let state = GameState::initial(&config);
        let dep = fortress_opening_guard(&state, &config, 0);
        let walls = dep.builds.iter().filter(|b| matches!(b,
            BuildAction::Place { kind, .. } if *kind == WALL
        )).count();
        let turrets = dep.builds.iter().filter(|b| matches!(b,
            BuildAction::Place { kind, .. } if *kind == TURRET
        )).count();
        assert_eq!((walls, turrets, dep.spawns.len()), (15, 5, 4));
    }

    #[test]
    fn defensive_stall_reaches_both_flanks() {
        let config = test_config();
        let state = GameState::initial(&config);
        let dep = defensive_stall(&state, &config, 0);
        assert!(dep.spawns.iter().any(|&(_, x, y)| (x, y) == (3, 10)));
        assert!(dep.spawns.iter().any(|&(_, x, y)| (x, y) == (24, 10)));
    }

    #[test]
    fn screened_wave_defends_both_flanks_and_still_attacks() {
        let config = test_config();
        let mut state = GameState::initial(&config);
        state.mp[0] = 14.0;
        let dep = screened_scout_wave(&state, &config, 0, true);
        assert_eq!(dep.spawns.iter().filter(|(k, _, _)| *k == INTERCEPTOR).count(), 4);
        assert_eq!(dep.spawns.iter().filter(|(k, _, _)| *k == SCOUT).count(), 10);
        assert!(dep.spawns.iter().any(|&(_, x, y)| (x, y) == (3, 10)));
        assert!(dep.spawns.iter().any(|&(_, x, y)| (x, y) == (24, 10)));
    }

    #[test]
    fn reactive_reinforce_spends_at_a_breached_lane() {
        let config = test_config();
        let state = GameState::initial(&config);
        let mut heat = vec![0.0; BOARD_CELLS];
        heat[idx(4, 9)] = 3.0;
        let dep = reactive_reinforce(&state, &config, 0, &heat);
        assert!(dep.builds.iter().any(|b| matches!(b,
            BuildAction::Place { kind, x: 4, y: 10 } if *kind == TURRET
        )));
    }

    #[test]
    fn dedup_collapses_identical() {
        let config = test_config();
        let state = GameState::initial(&config);
        let a = defensive(&state, &config, 0);
        let b = defensive(&state, &config, 0);
        assert_eq!(dedup(vec![a, b], 0).len(), 1);
    }
}
