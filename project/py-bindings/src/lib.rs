//! PyO3 bindings: exposes the Rust engine + MCTS to the Python training
//! pipeline. All heavy lifting (parsing, simulation, search) stays in Rust;
//! Python receives flat byte buffers ready for numpy/torch.
//!
//! Build with maturin:  cd py-bindings && maturin develop --release

use engine::config::Config;
use engine::json;
use engine::replay::parse_replay;
use engine::sim::{EventLog, Simulator};
use engine::state::{BuildAction, Deployment, GameState};
use nn::model::{Network, END_TURN_INDEX};
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyDict};
use search::actions::{Action, PendingTurn};
use search::features::{encode, FEATURE_CHANNELS};
use search::mcts::{Mcts, OppModel, Rng, SearchParams};
use search::scripted::{rush_deployment, StarterBot};
use std::time::{Duration, Instant};

/// Converts a Deployment into canonical (ascending policy-index) atomic
/// action order -- must match the search's canonical-ordering constraint.
fn deployment_to_actions(dep: &Deployment, player: usize) -> Vec<(usize, Action)> {
    let mut actions: Vec<(usize, Action)> = Vec::new();
    for b in &dep.builds {
        let a = match *b {
            BuildAction::Place { kind, x, y } => Action::Place { kind, x, y },
            BuildAction::Upgrade { x, y } => Action::Upgrade { x, y },
            BuildAction::Remove { x, y } => Action::Remove { x, y },
        };
        actions.push((a.to_index(player), a));
    }
    for &(kind, x, y) in &dep.spawns {
        let a = Action::Spawn { kind, x, y };
        actions.push((a.to_index(player), a));
    }
    actions.sort_by_key(|(i, _)| *i);
    actions
}

/// Total on-board structure value (build cost, incl. upgrades) per player.
fn structure_value(state: &GameState, config: &Config) -> [f32; 2] {
    let mut v = [0.0f32; 2];
    for s in state.board.iter().flatten() {
        let value = if s.upgraded {
            config.base[s.kind].cost_sp + config.upgrade_cost[s.kind].0
        } else {
            config.base[s.kind].cost_sp
        };
        v[s.owner] += value;
    }
    v
}

/// Per-turn shaped reward from player 0's perspective: normalized swing in
/// health difference plus (down-weighted) swing in structure value.
fn shaped_reward(before: &GameState, after: &GameState, config: &Config) -> f32 {
    let hp_norm = config.resources.starting_hp.max(1.0);
    let hp_term = ((after.health[0] - before.health[0])
        - (after.health[1] - before.health[1]))
        / hp_norm;
    let sv_b = structure_value(before, config);
    let sv_a = structure_value(after, config);
    let sv_term = ((sv_a[0] - sv_b[0]) - (sv_a[1] - sv_b[1])) / 30.0;
    hp_term + 0.3 * sv_term
}

/// Discounted returns per turn (player-0 perspective), anchored at the final
/// result: G[T] = result, G[t] = r[t] + gamma * G[t+1]. The final value
/// target blends pure outcome with the shaped return via `shaped_mix`.
fn value_targets(rewards: &[f32], result_p0: f32, gamma: f32, shaped_mix: f32) -> Vec<f32> {
    let mut g = vec![0.0f32; rewards.len()];
    let mut acc = result_p0;
    for t in (0..rewards.len()).rev() {
        acc = rewards[t] + gamma * acc;
        g[t] = ((1.0 - shaped_mix) * result_p0 + shaped_mix * acc).clamp(-1.0, 1.0);
    }
    g
}

/// Emits behavior-cloning samples for one player's turn: one sample per
/// atomic action prefix plus the END_TURN sample. `value` is the value-head
/// target from this player's perspective.
/// Returns the number of samples appended.
#[allow(clippy::too_many_arguments)]
fn emit_turn_samples(
    state: &GameState,
    player: usize,
    dep: &Deployment,
    config: &Config,
    own_breach_heat: &[f32],
    value: f32,
    features_out: &mut Vec<u8>,
    actions_out: &mut Vec<u8>,
    players_out: &mut Vec<u8>,
    turns_out: &mut Vec<u8>,
    values_out: &mut Vec<u8>,
) -> usize {
    let actions = deployment_to_actions(dep, player);
    let mut pending = PendingTurn::new(state, player);
    let mut count = 0;

    let mut push_sample = |feats: &[f32], action_index: usize| {
        for f in feats {
            features_out.extend_from_slice(&f.to_le_bytes());
        }
        actions_out.extend_from_slice(&(action_index as u32).to_le_bytes());
        players_out.push(player as u8);
        turns_out.extend_from_slice(&state.turn.to_le_bytes());
        values_out.extend_from_slice(&value.to_le_bytes());
    };

    for (index, action) in actions {
        // Skip actions the search-side legality model would reject (rare
        // engine quirks); keeps training targets consistent with the mask.
        if !pending.is_legal(state, config, action) {
            continue;
        }
        let feats = encode(
            state,
            player,
            &pending.builds,
            &pending.spawns,
            own_breach_heat,
        );
        push_sample(&feats, index);
        pending.apply(state, config, action);
        count += 1;
    }
    let feats = encode(
        state,
        player,
        &pending.builds,
        &pending.spawns,
        own_breach_heat,
    );
    push_sample(&feats, END_TURN_INDEX);
    count + 1
}

fn game_result(h0: f32, h1: f32) -> f32 {
    if h0 <= 0.0 && h1 <= 0.0 {
        0.0
    } else if h1 <= 0.0 {
        1.0
    } else if h0 <= 0.0 {
        -1.0
    } else if h0 > h1 {
        1.0
    } else if h1 > h0 {
        -1.0
    } else {
        0.0
    }
}

/// Play one deployment-faithful match between two independently supplied
/// networks.  This is deliberately separate from `selfplay_game`: it is an
/// evaluation primitive, so it emits no training samples and never mixes the
/// two policies.  Both sides retain a decaying record of the lanes on which
/// they were breached, matching the deployed stdin/stdout bot.
#[pyfunction]
#[pyo3(signature = (config_json, weights0, weights1, budget_ms=300, seed=1, max_turns=100, net_imagines="mixed", budget_ms0=None, budget_ms1=None))]
fn duel_game(
    config_json: &str,
    weights0: &[u8],
    weights1: &[u8],
    budget_ms: u64,
    seed: u64,
    max_turns: u32,
    net_imagines: &str,
    budget_ms0: Option<u64>,
    budget_ms1: Option<u64>,
) -> PyResult<f32> {
    let cfg_val = json::parse(config_json)
        .map_err(|e| pyo3::exceptions::PyValueError::new_err(e))?;
    let config = Config::parse(&cfg_val)
        .map_err(|e| pyo3::exceptions::PyValueError::new_err(e))?;
    let net0 = Network::from_bytes(weights0)
        .ok_or_else(|| pyo3::exceptions::PyValueError::new_err("invalid weights0"))?;
    let net1 = Network::from_bytes(weights1)
        .ok_or_else(|| pyo3::exceptions::PyValueError::new_err("invalid weights1"))?;
    let nets = [&net0, &net1];
    let mut state = GameState::initial(&config);
    let sim = Simulator::new(&config);
    let deadline_budgets = [
        Duration::from_millis(budget_ms0.unwrap_or(budget_ms)),
        Duration::from_millis(budget_ms1.unwrap_or(budget_ms)),
    ];
    let mut heat = [vec![0.0f32; engine::geometry::BOARD_CELLS], vec![0.0; engine::geometry::BOARD_CELLS]];

    for turn in 0..max_turns {
        for h in heat.iter_mut().flatten() {
            *h *= 0.68;
        }
        let mut deps: [Deployment; 2] = Default::default();
        for player in 0..2usize {
            let params = SearchParams {
                seed: seed
                    .wrapping_mul(0x9E3779B97F4A7C15)
                    .wrapping_add((turn as u64) << 8 | player as u64),
                ..SearchParams::default()
            };
            let opp_model = match net_imagines {
                "rush" => OppModel::Rush,
                "starter" => OppModel::Starter,
                "meta" => OppModel::Meta,
                "netsample" => OppModel::NetSample,
                _ => OppModel::Mixed,
            };
            let mut mcts = Mcts::new(&config, Some(nets[player]), params)
                .with_opponent(opp_model)
                .with_breach_heat(player, &heat[player]);
            deps[player] = mcts
                .search_candidates(&state, player, Instant::now() + deadline_budgets[player])
                .deployment;
        }
        let mut log = EventLog::default();
        sim.simulate_turn(&mut state, &deps[0], &deps[1], Some(&mut log));
        for &(_frame, owner, x, y) in &log.breaches {
            let victim = 1 - owner;
            let cell = engine::geometry::idx(x, y);
            heat[victim][cell] = (heat[victim][cell] + 1.0).min(8.0);
        }
        if state.health[0] <= 0.0 || state.health[1] <= 0.0 {
            break;
        }
    }
    Ok(game_result(state.health[0], state.health[1]))
}

#[allow(clippy::too_many_arguments)]
fn samples_dict<'py>(
    py: Python<'py>,
    features: Vec<u8>,
    actions: Vec<u8>,
    players: Vec<u8>,
    turns: Vec<u8>,
    values: Vec<u8>,
    count: usize,
    result_p0: f32,
) -> PyResult<Bound<'py, PyDict>> {
    let d = PyDict::new(py);
    d.set_item("features", PyBytes::new(py, &features))?;
    d.set_item("actions", PyBytes::new(py, &actions))?;
    d.set_item("players", PyBytes::new(py, &players))?;
    d.set_item("turns", PyBytes::new(py, &turns))?;
    d.set_item("values", PyBytes::new(py, &values))?;
    d.set_item("count", count)?;
    d.set_item("channels", FEATURE_CHANNELS)?;
    d.set_item("result_p0", result_p0)?;
    Ok(d)
}

/// Parses a .replay file into supervised behavior-cloning samples for both
/// players. Value targets blend the final result with discounted shaped
/// returns (hp + structure swings): `shaped_mix=0` -> pure outcome,
/// `shaped_mix=1` -> pure shaped return.
#[pyfunction]
#[pyo3(signature = (replay_text, gamma=0.97, shaped_mix=0.5))]
fn replay_to_samples<'py>(
    py: Python<'py>,
    replay_text: &str,
    gamma: f32,
    shaped_mix: f32,
) -> PyResult<Bound<'py, PyDict>> {
    let replay = parse_replay(replay_text)
        .map_err(|e| pyo3::exceptions::PyValueError::new_err(e))?;
    let turns = replay.turns();

    // Prefer the engine's own verdict (endStats.winner on the final frame);
    // fall back to comparing final healths.
    let result = replay
        .frames
        .iter()
        .rev()
        .find_map(|f| f.path(&["endStats", "winner"]).and_then(|w| w.as_i64()))
        .map(|w| match w {
            1 => 1.0f32,
            2 => -1.0,
            _ => 0.0,
        })
        .or_else(|| {
            replay
                .frames
                .last()
                .and_then(|f| GameState::from_frame(&replay.config, f).ok())
                .map(|s| game_result(s.health[0], s.health[1]))
        })
        .unwrap_or(0.0);

    let rewards: Vec<f32> = turns
        .iter()
        .map(|t| match &t.next_state {
            Some(next) => shaped_reward(&t.state, next, &replay.config),
            None => 0.0,
        })
        .collect();
    let targets = value_targets(&rewards, result, gamma, shaped_mix);

    let mut features = Vec::new();
    let mut actions = Vec::new();
    let mut players = Vec::new();
    let mut turn_ids = Vec::new();
    let mut values = Vec::new();
    let mut count = 0;

    for (t, &v0) in turns.iter().zip(targets.iter()) {
        let deps = t.deployments();
        for player in 0..2usize {
            let value = if player == 0 { v0 } else { -v0 };
            count += emit_turn_samples(
                &t.state,
                player,
                &deps[player],
                &replay.config,
                &t.breach_heat[player],
                value,
                &mut features,
                &mut actions,
                &mut players,
                &mut turn_ids,
                &mut values,
            );
        }
    }

    samples_dict(py, features, actions, players, turn_ids, values, count, result)
}

/// Plays one self-play game entirely in Rust (both sides share `weights`,
/// or run heuristic MCTS when weights is None/untrained) and returns
/// behavior-cloning samples of the MCTS-chosen deployments.
///
/// `opponent` selects who the net plays against:
///   * None / "self"  -- both seats run MCTS with `weights` (classic
///     self-play; samples are emitted for BOTH seats),
///   * "starter"      -- the scripted Rust port of python-algo's starter
///     strategy (reactive defense included),
///   * "rush"         -- an all-in attacker with zero defense,
///   * "heuristic"    -- netless heuristic-eval MCTS.
/// If `reference_weights` is supplied, the other seat instead runs MCTS with
/// that frozen network.  Samples/Q targets are emitted only for the learner;
/// this is the response-oracle primitive used by population/league training.
/// With a scripted opponent, samples are emitted ONLY for the net's seat
/// (never behavior-clone the sparring partner), and the net's seat
/// alternates with `seed` unless `net_player` pins it. The returned dict
/// gains "net_player" and "net_result" (+1 net win / -1 loss / 0 draw).
#[pyfunction]
#[pyo3(signature = (config_json, weights=None, budget_ms=250, seed=1, max_turns=100, root_noise=0.25, gamma=0.97, shaped_mix=0.5, opponent=None, net_player=None, max_depth=1, inner_visits=12, use_q=true, net_imagines="mixed", bank_wave_turns=2, reference_weights=None))]
#[allow(clippy::too_many_arguments)]
fn selfplay_game<'py>(
    py: Python<'py>,
    config_json: &str,
    weights: Option<&[u8]>,
    budget_ms: u64,
    seed: u64,
    max_turns: u32,
    root_noise: f32,
    gamma: f32,
    shaped_mix: f32,
    opponent: Option<&str>,
    net_player: Option<usize>,
    max_depth: usize,
    inner_visits: u32,
    use_q: bool,
    net_imagines: &str,
    bank_wave_turns: u32,
    reference_weights: Option<&[u8]>,
) -> PyResult<Bound<'py, PyDict>> {
    let cfg_val = json::parse(config_json)
        .map_err(|e| pyo3::exceptions::PyValueError::new_err(e))?;
    let config = Config::parse(&cfg_val)
        .map_err(|e| pyo3::exceptions::PyValueError::new_err(e))?;
    let net = weights.and_then(Network::from_bytes);
    let reference_net = match reference_weights {
        Some(bytes) => Some(Network::from_bytes(bytes).ok_or_else(|| {
            pyo3::exceptions::PyValueError::new_err("invalid reference_weights")
        })?),
        None => None,
    };

    let opponent = opponent.unwrap_or("self");
    if !matches!(opponent, "self" | "starter" | "rush" | "heuristic") {
        return Err(pyo3::exceptions::PyValueError::new_err(format!(
            "unknown opponent '{opponent}' (expected self|starter|rush|heuristic)"
        )));
    }
    let scripted = opponent != "self";
    if scripted && reference_net.is_some() {
        return Err(pyo3::exceptions::PyValueError::new_err(
            "reference_weights cannot be combined with a scripted opponent",
        ));
    }
    let fixed_reference = reference_net.is_some();
    let net_seat = net_player.unwrap_or((seed % 2) as usize).min(1);
    let opp_seat = 1 - net_seat;

    let mut state = GameState::initial(&config);
    let sim = Simulator::new(&config);
    let mut breach_heat = [
        vec![0.0f32; engine::geometry::BOARD_CELLS],
        vec![0.0; engine::geometry::BOARD_CELLS],
    ];
    let mut starter = StarterBot::new(opp_seat, seed ^ 0xDEFA17);
    let mut rush_rng = Rng::new(seed ^ 0x5EED);

    // Q-head training data: (state + candidate in pending planes) -> the
    // search's mean backed-up value for that candidate. Collected inline
    // (target is available immediately, unlike the outcome-based value
    // targets) for every net-controlled seat.
    let mut q_features: Vec<u8> = Vec::new();
    let mut q_values: Vec<u8> = Vec::new();
    let mut q_count = 0usize;

    // Play the whole game first, recording each decision point, so shaped
    // value targets can be computed from the full trajectory afterward.
    let mut trajectory: Vec<(GameState, [Deployment; 2], [Vec<f32>; 2])> = Vec::new();
    let deadline_budget = Duration::from_millis(budget_ms);
    for turn in 0..max_turns {
        for h in breach_heat.iter_mut().flatten() {
            *h *= 0.68;
        }
        let mut deps: [Deployment; 2] = Default::default();
        for player in 0..2usize {
            if scripted && player == opp_seat {
                deps[player] = match opponent {
                    "starter" => starter.deployment(&state, &config),
                    "rush" => rush_deployment(&state, player, &config, &mut rush_rng),
                    // "heuristic": netless MCTS (heuristic priors + static eval).
                    _ => {
                        let params = SearchParams {
                            seed: seed
                                .wrapping_mul(0x9E3779B97F4A7C15)
                                .wrapping_add((turn as u64) << 8 | player as u64),
                            ..SearchParams::default()
                        };
                        let mut mcts = Mcts::new(&config, None, params);
                        mcts.search_candidates(&state, player, Instant::now() + deadline_budget)
                            .deployment
                    }
                };
                continue;
            }
            let params = SearchParams {
                root_noise,
                max_depth: max_depth.max(1),
                inner_visits: inner_visits.max(1),
                use_q,
                bank_wave_turns: bank_wave_turns.max(2),
                seed: seed
                    .wrapping_mul(0x9E3779B97F4A7C15)
                    .wrapping_add((turn as u64) << 8 | player as u64),
                ..SearchParams::default()
            };
            // What the net's search imagines the opponent will do. Use the
            // SAME value in training, eval, and the deployed bot (main.rs)
            // for consistency -- an earlier mismatch (best-response in
            // training, net-sample in eval/deploy) taught non-transferable
            // starter-specific play. Default "mixed" samples several
            // competent attacker/defender styles so the search stays honest
            // and keeps hunting attacks instead of going passive.
            //   "starter"   -> imagine a starter-like competent foe (default)
            //   "rush"      -> imagine an all-in attacker
            //   "netsample" -> imagine a copy of our own policy (AlphaZero
            //                  style; only sensible once the net is strong)
            //   "match"     -> best-response to the actual scripted sparring
            //                  partner (does NOT transfer to deployment)
            let opp_model = match net_imagines {
                "rush" => OppModel::Rush,
                "starter" => OppModel::Starter,
                "meta" => OppModel::Meta,
                "netsample" => OppModel::NetSample,
                "match" => match opponent {
                    "starter" => OppModel::Starter,
                    "rush" => OppModel::Rush,
                    _ => OppModel::NetSample,
                },
                _ => OppModel::Mixed,
            };
            let player_net = if fixed_reference && player == opp_seat {
                reference_net.as_ref()
            } else {
                net.as_ref()
            };
            let mut mcts = Mcts::new(&config, player_net, params)
                .with_opponent(opp_model)
                .with_breach_heat(player, &breach_heat[player]);
            let result =
                mcts.search_candidates(&state, player, Instant::now() + deadline_budget);
            // Emit Q training data only when the Q-head is in use (the no-Q
            // arm skips both training and using it).
            if use_q && (!fixed_reference || player == net_seat) {
                for (dep, val) in &result.candidates {
                    let builds: Vec<(usize, i32, i32)> = dep
                        .builds
                        .iter()
                        .filter_map(|b| match *b {
                            BuildAction::Place { kind, x, y } => Some((kind, x, y)),
                            _ => None,
                        })
                        .collect();
                    let feats = encode(
                        &state,
                        player,
                        &builds,
                        &dep.spawns,
                        &breach_heat[player],
                    );
                    for f in &feats {
                        q_features.extend_from_slice(&f.to_le_bytes());
                    }
                    q_values.extend_from_slice(&val.to_le_bytes());
                    q_count += 1;
                }
            }
            deps[player] = result.deployment;
        }
        trajectory.push((state.clone(), deps.clone(), breach_heat.clone()));
        // The event log feeds the starter's reactive defense (breach
        // locations), mirroring on_action_frame in the Python original.
        let mut log = EventLog::default();
        sim.simulate_turn(&mut state, &deps[0], &deps[1], Some(&mut log));
        starter.observe(&log);
        for &(_frame, owner, x, y) in &log.breaches {
            let victim = 1 - owner;
            let cell = engine::geometry::idx(x, y);
            breach_heat[victim][cell] = (breach_heat[victim][cell] + 1.0).min(8.0);
        }
        if state.health[0] <= 0.0 || state.health[1] <= 0.0 {
            break;
        }
    }
    let result = game_result(state.health[0], state.health[1]);

    let rewards: Vec<f32> = trajectory
        .iter()
        .enumerate()
        .map(|(i, (s, _, _))| {
            let next = trajectory
                .get(i + 1)
                .map(|(n, _, _)| n)
                .unwrap_or(&state);
            shaped_reward(s, next, &config)
        })
        .collect();
    let targets = value_targets(&rewards, result, gamma, shaped_mix);

    let mut features = Vec::new();
    let mut actions = Vec::new();
    let mut players = Vec::new();
    let mut turn_ids = Vec::new();
    let mut values = Vec::new();
    let mut count = 0;
    for ((s, deps, heat), &v0) in trajectory.iter().zip(targets.iter()) {
        for player in 0..2usize {
            // Never behavior-clone a scripted or frozen-reference sparring
            // partner.  It shapes the learner's return without pulling the
            // policy back toward an ancestor.
            if (scripted || fixed_reference) && player != net_seat {
                continue;
            }
            let value = if player == 0 { v0 } else { -v0 };
            count += emit_turn_samples(
                s,
                player,
                &deps[player],
                &config,
                &heat[player],
                value,
                &mut features,
                &mut actions,
                &mut players,
                &mut turn_ids,
                &mut values,
            );
        }
    }

    let d = samples_dict(py, features, actions, players, turn_ids, values, count, result)?;
    d.set_item("net_player", net_seat)?;
    let net_result = if net_seat == 0 { result } else { -result };
    d.set_item("net_result", net_result)?;
    // Diagnostic only: callers can distinguish an actual loss from a
    // max-turn draw without reconstructing the trajectory.  It is not part
    // of the feature stream or any training target.
    d.set_item("final_hp_p0", state.health[0])?;
    d.set_item("final_hp_p1", state.health[1])?;
    d.set_item("q_features", PyBytes::new(py, &q_features))?;
    d.set_item("q_values", PyBytes::new(py, &q_values))?;
    d.set_item("q_count", q_count)?;
    Ok(d)
}

/// Runs one candidate search for debugging: returns (build_line,
/// deploy_line, simulations, root_value). `max_depth`/`inner_visits` control
/// multi-turn lookahead (depth 1 = the flat one-ply bandit) so depth can be
/// A/B-compared.
#[pyfunction]
#[pyo3(signature = (config_json, frame_json, weights=None, budget_ms=4000, max_depth=1, inner_visits=12, use_q=true, bank_wave_turns=2, net_imagines="mixed"))]
fn mcts_move(
    config_json: &str,
    frame_json: &str,
    weights: Option<&[u8]>,
    budget_ms: u64,
    max_depth: usize,
    inner_visits: u32,
    use_q: bool,
    bank_wave_turns: u32,
    net_imagines: &str,
) -> PyResult<(String, String, u32, f32)> {
    let cfg_val = json::parse(config_json)
        .map_err(|e| pyo3::exceptions::PyValueError::new_err(e))?;
    let config = Config::parse(&cfg_val)
        .map_err(|e| pyo3::exceptions::PyValueError::new_err(e))?;
    let frame = json::parse(frame_json)
        .map_err(|e| pyo3::exceptions::PyValueError::new_err(e))?;
    let state = GameState::from_frame(&config, &frame)
        .map_err(|e| pyo3::exceptions::PyValueError::new_err(e))?;
    let net = weights.and_then(Network::from_bytes);

    let params = SearchParams {
        max_depth: max_depth.max(1),
        inner_visits: inner_visits.max(1),
        use_q,
        bank_wave_turns: bank_wave_turns.max(2),
        ..SearchParams::default()
    };
    let opp_model = match net_imagines {
        "rush" => OppModel::Rush,
        "starter" => OppModel::Starter,
        "meta" => OppModel::Meta,
        "netsample" => OppModel::NetSample,
        _ => OppModel::Mixed,
    };
    let mut mcts = Mcts::new(&config, net.as_ref(), params).with_opponent(opp_model);
    let result =
        mcts.search_candidates(&state, 0, Instant::now() + Duration::from_millis(budget_ms));
    let (build, deploy) = GameState::serialize_deployment(&result.deployment, &config);
    Ok((build, deploy, result.simulations, result.root_value))
}

/// Replay parity check (same as the Rust test): returns divergence stats.
#[pyfunction]
fn validate_replay<'py>(py: Python<'py>, replay_text: &str) -> PyResult<Bound<'py, PyDict>> {
    let replay = parse_replay(replay_text)
        .map_err(|e| pyo3::exceptions::PyValueError::new_err(e))?;
    let sim = Simulator::new(&replay.config);
    let turns = replay.turns();

    let mut checked = 0u32;
    let mut health_exact = 0u32;
    let mut cell_mismatches = 0u32;
    let mut worst_delta = 0.0f32;

    for t in &turns {
        let Some(next) = &t.next_state else { continue };
        let mut state = t.deployed_state.clone();
        state.turn = t.turn_number;
        sim.simulate_action_phase(&mut state, &t.spawns[0], &t.spawns[1], None);
        state.begin_turn(&replay.config);
        checked += 1;
        let d = (state.health[0] - next.health[0])
            .abs()
            .max((state.health[1] - next.health[1]).abs());
        worst_delta = worst_delta.max(d);
        if d < 1e-3 {
            health_exact += 1;
        }
        for i in 0..state.board.len() {
            let ours = state.board[i].map(|s| (s.kind, s.owner));
            let theirs = next.board[i].map(|s| (s.kind, s.owner));
            if ours != theirs {
                cell_mismatches += 1;
            }
        }
    }

    let d = PyDict::new(py);
    d.set_item("turns", checked)?;
    d.set_item("health_exact", health_exact)?;
    d.set_item("cell_mismatches", cell_mismatches)?;
    d.set_item("worst_health_delta", worst_delta)?;
    Ok(d)
}

#[pyfunction]
fn feature_channels() -> usize {
    FEATURE_CHANNELS
}

#[pyfunction]
fn policy_size() -> usize {
    nn::model::POLICY_SIZE
}

#[pymodule]
fn terminal_rs(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(replay_to_samples, m)?)?;
    m.add_function(wrap_pyfunction!(selfplay_game, m)?)?;
    m.add_function(wrap_pyfunction!(duel_game, m)?)?;
    m.add_function(wrap_pyfunction!(mcts_move, m)?)?;
    m.add_function(wrap_pyfunction!(validate_replay, m)?)?;
    m.add_function(wrap_pyfunction!(feature_channels, m)?)?;
    m.add_function(wrap_pyfunction!(policy_size, m)?)?;
    Ok(())
}
