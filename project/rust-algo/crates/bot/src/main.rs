//! Terminal bot entry point: the stdin/stdout protocol loop (Rust port of
//! gamelib/algocore.py) dispatching each turn to MCTS.
//!
//! Protocol:
//!   * first message containing "replaySave" is the game config,
//!   * `turnInfo[0] == 0` is a decision point -> we must print two lines
//!     (build phase placements, deploy phase placements),
//!   * `turnInfo[0] == 1` is an action-phase frame (ignored),
//!   * `turnInfo[0] == 2` is game over.

mod fallback;

use engine::config::Config;
use engine::geometry::{idx, in_bounds, BOARD_CELLS};
use engine::json;
use engine::state::{Deployment, GameState};
use nn::model::Network;
use search::mcts::{Mcts, OppModel, SearchParams};
use std::io::{self, BufRead, Write};
use std::panic::{self, AssertUnwindSafe};
use std::time::{Duration, Instant};

/// Safety margin under the 5s soft limit: parsing + I/O + jitter.
const TURN_BUDGET_MS: u64 = 4200;

fn send_line(s: &str) {
    let stdout = io::stdout();
    let mut lock = stdout.lock();
    let _ = writeln!(lock, "{}", s);
    let _ = lock.flush();
}

fn debug(msg: &str) {
    let _ = writeln!(io::stderr(), "{}", msg);
}

/// Update our defensive memory from an action-phase frame.  In the protocol a
/// breach event is `[[x,y], damage, unit_kind, unit_id, owner]`; our bot is
/// player 1 / internal seat 0, so an event owned by player 2 means we were
/// scored on.  The heat is deliberately kept outside the reconstructed board
/// state: breach events are historical information, not a current unit.
fn record_enemy_breaches(frame: &json::Value, heat: &mut [f32]) {
    let Some(events) = frame.path(&["events", "breach"]).and_then(|v| v.as_arr()) else {
        return;
    };
    for event in events {
        let Some(loc) = event.idx(0).and_then(|v| v.as_arr()) else { continue };
        let (Some(x), Some(y), Some(owner)) = (
            loc.get(0).and_then(|v| v.as_i64()),
            loc.get(1).and_then(|v| v.as_i64()),
            event.idx(4).and_then(|v| v.as_i64()),
        ) else { continue };
        let (x, y) = (x as i32, y as i32);
        if owner != 1 && in_bounds(x, y) {
            let cell = idx(x, y);
            heat[cell] = (heat[cell] + 1.0).min(8.0);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn records_only_breaches_against_our_seat() {
        let frame = json::parse(
            r#"{"events":{"breach":[[[4,9],1,3,"id",2],[[5,9],1,3,"id",1]]}}"#,
        )
        .unwrap();
        let mut heat = vec![0.0; BOARD_CELLS];
        record_enemy_breaches(&frame, &mut heat);
        assert_eq!(heat[idx(4, 9)], 1.0);
        assert_eq!(heat[idx(5, 9)], 0.0);
    }
}

fn main() {
    debug("---------------- Starting MCTS Algo (rust) --------------------");

    // Evaluation/training can select a checkpoint without rebuilding or
    // replacing the protected embedded weights.  The contest environment
    // does not set TERMINAL_WEIGHTS, so deployment behavior is unchanged.
    let net = std::env::var("TERMINAL_WEIGHTS")
        .ok()
        .and_then(|path| match std::fs::read(&path) {
            Ok(bytes) => {
                let loaded = Network::from_bytes(&bytes);
                if loaded.is_none() {
                    debug(&format!("invalid TERMINAL_WEIGHTS file: {}", path));
                }
                loaded
            }
            Err(e) => {
                debug(&format!("could not read TERMINAL_WEIGHTS {}: {}", path, e));
                None
            }
        })
        .or_else(Network::embedded);
    match &net {
        Some(n) => debug(&format!(
            "loaded network: {} channels x {} blocks",
            n.channels, n.blocks
        )),
        None => debug("no trained weights embedded; running heuristic-eval MCTS"),
    }

    let mut config: Option<Config> = None;
    // Local-eval override: TURN_BUDGET_MS=500 makes matches fast. Ignored
    // (absent) on the platform, where the full budget is always correct.
    let budget_override = std::env::var("TURN_BUDGET_MS")
        .ok()
        .and_then(|v| v.parse::<u64>().ok());
    let mut turn_budget = Duration::from_millis(budget_override.unwrap_or(TURN_BUDGET_MS));
    let mut turn_counter = 0u64;
    let mut breach_heat = vec![0.0f32; BOARD_CELLS];

    let stdin = io::stdin();
    for line in stdin.lock().lines() {
        let line = match line {
            Ok(l) => l,
            Err(_) => break, // parent process died
        };
        if line.trim().is_empty() {
            continue;
        }

        if line.contains("replaySave") {
            // Game config message.
            match json::parse(&line).and_then(|v| {
                // Respect the server-configured soft limit if present
                // (unless a local TURN_BUDGET_MS override is active).
                if budget_override.is_none() {
                    if let Some(soft) = v
                        .path(&["timingAndReplay", "waitTimeBotSoft"])
                        .and_then(|x| x.as_f64())
                    {
                        let ms = ((soft as u64).saturating_sub(800)).clamp(1000, TURN_BUDGET_MS);
                        turn_budget = Duration::from_millis(ms);
                    }
                }
                Config::parse(&v)
            }) {
                Ok(c) => {
                    debug("config parsed");
                    config = Some(c);
                }
                Err(e) => debug(&format!("config parse error: {}", e)),
            }
            continue;
        }

        if !line.contains("turnInfo") {
            debug("unexpected message");
            continue;
        }

        let frame = match json::parse(&line) {
            Ok(f) => f,
            Err(e) => {
                debug(&format!("frame parse error: {}", e));
                continue;
            }
        };
        let state_type = frame
            .get("turnInfo")
            .and_then(|t| t.idx(0))
            .and_then(|v| v.as_i64())
            .unwrap_or(-1);

        match state_type {
            0 => {
                let started = Instant::now();
                // Forget a lane only gradually: one isolated score should
                // not dictate the whole base, but repeated scores must force
                // a response on the next decision turn.
                for h in &mut breach_heat {
                    *h *= 0.68;
                }
                let cfg = match &config {
                    Some(c) => c,
                    None => {
                        debug("no config yet; sending empty turn");
                        send_line("[]");
                        send_line("[]");
                        continue;
                    }
                };
                let state = match GameState::from_frame(cfg, &frame) {
                    Ok(s) => s,
                    Err(e) => {
                        debug(&format!("state parse error: {}; empty turn", e));
                        send_line("[]");
                        send_line("[]");
                        continue;
                    }
                };

                turn_counter += 1;
                let params = SearchParams {
                    seed: 0x9E3779B97F4A7C15 ^ (turn_counter.wrapping_mul(0xA24BAED4963EE407)),
                    ..SearchParams::default()
                };
                let deadline = started + turn_budget;

                // A panic anywhere in the search must not forfeit the match:
                // catch it and play the static fallback strategy instead.
                let searched = panic::catch_unwind(AssertUnwindSafe(|| {
                    // Imagine a MIX of competent opponents (rush/starter/self)
                    // so the search stays defensively honest and keeps hunting
                    // attacks, robust to an unknown contest opponent rather
                    // than tuned to one. Must match the imagination used in
                    // training/eval (see selfplay_game net_imagines).
                    let mut mcts =
                        Mcts::new(cfg, net.as_ref(), params)
                            .with_opponent(OppModel::Mixed)
                            .with_breach_heat(0, &breach_heat);
                    let r = mcts.search_candidates(&state, 0, deadline);
                    (r.deployment, r.simulations, r.root_value)
                }));
                let (deployment, sims, root_value): (Deployment, u32, f32) = match searched {
                    Ok(r) => r,
                    Err(_) => {
                        debug("SEARCH PANICKED -- using fallback strategy");
                        (fallback::fallback_deployment(&state, cfg), 0, 0.0)
                    }
                };

                let (build_line, deploy_line) =
                    GameState::serialize_deployment(&deployment, cfg);
                send_line(&build_line);
                send_line(&deploy_line);
                debug(&format!(
                    "turn {}: {} sims, root value {:.3}, {} builds, {} spawns, {} ms",
                    state.turn,
                    sims,
                    root_value,
                    deployment.builds.len(),
                    deployment.spawns.len(),
                    started.elapsed().as_millis()
                ));
            }
            1 => {
                // Action frames contain the only authoritative record of
                // where the opponent actually breached.  Keep that signal so
                // the candidate search can spend SP on the attacked lane.
                record_enemy_breaches(&frame, &mut breach_heat);
            }
            2 => {
                debug("got end state, exiting");
                break;
            }
            _ => debug("unknown turnInfo type"),
        }
    }
}
