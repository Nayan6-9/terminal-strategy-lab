//! Static evaluation used when no trained network is available (and blended
//! with the value net as a sanity anchor). Positive = good for `player`.
//!
//! Two design constraints learned from match analysis (aftergputrain.replay):
//!
//! 1. Banked resources must be worth much less than resources doing work on
//!    the board, and their credit must flatten out: a 90-SP war chest is not
//!    9x better than a 10-SP buffer. On-board structure value gets full
//!    weight; banked SP a small soft-capped credit (below banked MP, since
//!    saving MP for a massed attack is real strategy while idle SP neither
//!    shoots nor blocks).
//!
//! 2. The hp gap and the material gap saturate *independently*. A single
//!    tanh over one summed score goes flat once the hp gap is hopeless, and
//!    then every candidate action evaluates identically -- the search stops
//!    discriminating exactly when it most needs to spend everything.

use engine::config::*;
use engine::geometry::*;
use engine::state::GameState;

const W_HP: f32 = 0.7;
const W_MATERIAL: f32 = 0.3;
const HP_SCALE: f32 = 15.0;
const MATERIAL_SCALE: f32 = 30.0;

/// Marginal credit per banked point (on-board structure value is 1.0).
const BANKED_SP_WEIGHT: f32 = 0.15;
const BANKED_MP_WEIGHT: f32 = 0.35;
/// Banked credit flattens beyond roughly this many points.
const BANKED_SP_CAP: f32 = 10.0;
const BANKED_MP_CAP: f32 = 15.0;
/// Keep a small construction reserve, but regard larger idle SP as a
/// liability.  Structures can be placed immediately; unlike MP, SP does not
/// compound into a one-turn attack.  This prevents the value blend from
/// preferring a 30-SP bank to a defended base.
const SP_RESERVE: f32 = 8.0;
const IDLE_SP_PENALTY: f32 = 0.25;

/// Diminishing-returns credit for a banked amount: linear near zero,
/// asymptotically `cap`.
fn soft_cap(amount: f32, cap: f32) -> f32 {
    cap * (amount / cap).tanh()
}

pub fn static_eval(state: &GameState, player: usize, config: &Config) -> f32 {
    let opp = 1 - player;

    let mut structure_value = [0.0f32; 2];
    for (x, y) in all_cells() {
        if let Some(s) = state.board[idx(x, y)] {
            let value = if s.upgraded {
                config.base[s.kind].cost_sp + config.upgrade_cost[s.kind].0
            } else {
                config.base[s.kind].cost_sp
            };
            let stats = config.stats(s.kind, s.upgraded);
            let hp_frac = (s.health / stats.start_health.max(1.0)).clamp(0.0, 1.0);
            structure_value[s.owner] += value * (0.4 + 0.6 * hp_frac);
        }
    }

    let banked = |p: usize| {
        BANKED_SP_WEIGHT * soft_cap(state.sp[p], BANKED_SP_CAP)
            - IDLE_SP_PENALTY * (state.sp[p] - SP_RESERVE).max(0.0)
            + BANKED_MP_WEIGHT * soft_cap(state.mp[p], BANKED_MP_CAP)
    };

    let hp_diff = state.health[player] - state.health[opp];
    let material_diff =
        (structure_value[player] + banked(player)) - (structure_value[opp] + banked(opp));

    W_HP * (hp_diff / HP_SCALE).tanh() + W_MATERIAL * (material_diff / MATERIAL_SCALE).tanh()
}

#[cfg(test)]
mod tests {
    use super::*;
    use engine::json;
    use engine::state::Structure;

    fn test_config() -> Config {
        let cfg_str = std::fs::read_to_string(
            std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../game-configs.json"),
        )
        .expect("game-configs.json");
        let v = json::parse(&cfg_str).unwrap();
        Config::parse(&v).unwrap()
    }

    fn place_walls(state: &mut GameState, config: &Config, owner: usize, n: usize) {
        let y = if owner == 0 { 13 } else { 14 };
        let mut placed = 0;
        for x in 0..ARENA_SIZE {
            if placed == n {
                break;
            }
            if in_bounds(x, y) && state.board[idx(x, y)].is_none() {
                state.board[idx(x, y)] = Some(Structure {
                    kind: WALL,
                    owner,
                    health: config.stats(WALL, false).start_health,
                    upgraded: false,
                    pending_removal: false,
                });
                placed += 1;
            }
        }
        assert_eq!(placed, n, "not enough free cells in test row");
    }

    /// Same total SP: on the board beats in the bank.
    #[test]
    fn built_beats_hoarded() {
        let config = test_config();
        let wall_cost = config.base[WALL].cost_sp;

        let mut hoarded = GameState::initial(&config);
        hoarded.sp[0] = 10.0 * wall_cost;

        let mut built = GameState::initial(&config);
        built.sp[0] = 0.0;
        place_walls(&mut built, &config, 0, 10);

        assert!(
            static_eval(&built, 0, &config) > static_eval(&hoarded, 0, &config) + 0.01,
            "structures on the board must eval above the same SP hoarded"
        );
    }

    /// Banked credit flattens: growing the bank 20 -> 90 SP is worth less
    /// than converting a fraction of it into structures.
    #[test]
    fn hoarding_has_diminishing_returns() {
        let config = test_config();

        let mut small_bank = GameState::initial(&config);
        small_bank.sp[0] = 20.0;
        let mut big_bank = GameState::initial(&config);
        big_bank.sp[0] = 90.0;

        let hoard_gain =
            static_eval(&big_bank, 0, &config) - static_eval(&small_bank, 0, &config);

        let mut spent = small_bank.clone();
        let wall_cost = config.base[WALL].cost_sp;
        spent.sp[0] = 20.0 - 5.0 * wall_cost;
        place_walls(&mut spent, &config, 0, 5);
        let build_gain = static_eval(&spent, 0, &config) - static_eval(&small_bank, 0, &config);

        assert!(
            build_gain > hoard_gain,
            "building 5 walls ({build_gain}) must beat banking 70 more SP ({hoard_gain})"
        );
    }

    /// The exact failure state from aftergputrain.replay: hp 1 vs 29 with a
    /// huge bank. The eval must still visibly improve when SP becomes a
    /// structure -- a single saturated tanh goes flat here and the search
    /// stops caring.
    #[test]
    fn discriminates_when_far_behind() {
        let config = test_config();
        let mut losing = GameState::initial(&config);
        losing.health = [1.0, 29.0];
        losing.sp[0] = 91.0;

        let base = static_eval(&losing, 0, &config);
        assert!(base < -0.3, "hopeless hp gap should read as losing");

        let mut building = losing.clone();
        let wall_cost = config.base[WALL].cost_sp;
        building.sp[0] -= 10.0 * wall_cost;
        place_walls(&mut building, &config, 0, 10);

        let delta = static_eval(&building, 0, &config) - base;
        assert!(
            delta > 0.005,
            "building from a huge bank while losing must move the eval (delta {delta})"
        );
    }

    /// Zero-sum sanity: eval from the two seats is (approximately) opposite.
    #[test]
    fn antisymmetric() {
        let config = test_config();
        let mut state = GameState::initial(&config);
        state.health = [25.0, 32.0];
        state.sp = [12.0, 40.0];
        state.mp = [9.0, 3.0];
        place_walls(&mut state, &config, 0, 6);
        place_walls(&mut state, &config, 1, 11);

        let a = static_eval(&state, 0, &config);
        let b = static_eval(&state, 1, &config);
        assert!((a + b).abs() < 1e-5, "evals must be antisymmetric: {a} vs {b}");
    }
}
