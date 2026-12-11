//! Replay-file parsing. A `.replay` file is newline-delimited JSON: the first
//! line is the game config, followed by one object per frame (turn frames
//! have `turnInfo[0] == 0`, action frames `== 1`, end frame `== 2`).
//!
//! Used by the validation tests and (via py-bindings) the training pipeline
//! to turn replays into supervised samples.

use crate::config::*;
use crate::geometry::{idx, in_bounds, BOARD_CELLS};
use crate::json::{self, Value};
use crate::state::GameState;

pub struct Replay {
    pub config_json: Value,
    pub config: Config,
    pub frames: Vec<Value>,
}

/// One game turn extracted from a replay: the decision-point state, the
/// deployments both players made (reconstructed from spawn events and board
/// diffs), and the resulting next-turn state.
pub struct ReplayTurn {
    pub turn_number: u32,
    /// State at the decision point (what each algo saw).
    pub state: GameState,
    /// Post-build, pre-combat state (first action frame).
    pub deployed_state: GameState,
    /// Mobile spawns per player: (kind, x, y), in id order.
    pub spawns: [Vec<(usize, i32, i32)>; 2],
    /// State at the next decision point.
    pub next_state: Option<GameState>,
    /// Number of action frames the engine used.
    pub action_frames: usize,
    /// Decaying own-breach memory at this decision point, one real-board map
    /// per player. This is historical information the live bot retains from
    /// action frames, so supervised samples must retain it too.
    pub breach_heat: [Vec<f32>; 2],
}

/// Applies protocol breach events to the victim's heat map. A breach event is
/// `[[x, y], damage, unit_kind, unit_id, owner]`, where protocol owner 1 is
/// internal player 0 and owner 2 is internal player 1.
fn update_breach_heat(frame: &Value, heat: &mut [Vec<f32>; 2]) {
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
        if !in_bounds(x, y) {
            continue;
        }
        let owner = if owner == 2 { 1 } else { 0 };
        let victim = 1 - owner;
        let cell = idx(x, y);
        heat[victim][cell] = (heat[victim][cell] + 1.0).min(8.0);
    }
}

pub fn parse_replay(text: &str) -> Result<Replay, String> {
    let mut lines = text.lines().filter(|l| !l.trim().is_empty());
    let config_json = json::parse(lines.next().ok_or("empty replay")?)?;
    let config = Config::parse(&config_json)?;
    let mut frames = Vec::new();
    for line in lines {
        match json::parse(line) {
            Ok(v) => {
                if v.get("turnInfo").is_some() {
                    frames.push(v);
                }
            }
            Err(_) => continue, // trailing metadata lines etc.
        }
    }
    Ok(Replay {
        config_json,
        config,
        frames,
    })
}

fn frame_type(f: &Value) -> i64 {
    f.get("turnInfo")
        .and_then(|t| t.idx(0))
        .and_then(|v| v.as_i64())
        .unwrap_or(-1)
}

/// Extracts mobile spawns from an action frame's spawn events.
/// Spawn event format: `[[x, y], unit_type_index, "id", player]`.
fn spawns_from_events(frame: &Value) -> [Vec<(usize, i32, i32)>; 2] {
    let mut out: [Vec<(usize, i32, i32)>; 2] = [Vec::new(), Vec::new()];
    let spawns = match frame.path(&["events", "spawn"]).and_then(|s| s.as_arr()) {
        Some(s) => s,
        None => return out,
    };
    for ev in spawns {
        let kind = ev.idx(1).and_then(|v| v.as_i64()).unwrap_or(-1) as usize;
        if !(NUM_STRUCTURES..NUM_UNIT_TYPES).contains(&kind) {
            continue; // structure/upgrade/remove spawn events
        }
        let loc = ev.idx(0);
        let x = loc.and_then(|l| l.idx(0)).and_then(|v| v.as_i64()).unwrap_or(-1) as i32;
        let y = loc.and_then(|l| l.idx(1)).and_then(|v| v.as_i64()).unwrap_or(-1) as i32;
        let player = ev.idx(3).and_then(|v| v.as_i64()).unwrap_or(0);
        let player = if player == 2 { 1 } else { 0 };
        if in_bounds(x, y) {
            out[player].push((kind, x, y));
        }
    }
    out
}

impl ReplayTurn {
    /// Reconstructs the full deployment each player made this turn by
    /// diffing the decision-point state against the post-build state and
    /// combining with the spawn events.
    pub fn deployments(&self) -> [crate::state::Deployment; 2] {
        use crate::state::BuildAction;
        let mut deps: [crate::state::Deployment; 2] = Default::default();
        for i in 0..self.state.board.len() {
            let before = &self.state.board[i];
            let after = &self.deployed_state.board[i];
            let (x, y) = crate::geometry::coords(i);
            match (before, after) {
                (None, Some(a)) => deps[a.owner].builds.push(BuildAction::Place {
                    kind: a.kind,
                    x,
                    y,
                }),
                (Some(b), Some(a)) => {
                    if !b.upgraded && a.upgraded {
                        deps[a.owner].builds.push(BuildAction::Upgrade { x, y });
                    }
                    if !b.pending_removal && a.pending_removal {
                        deps[a.owner].builds.push(BuildAction::Remove { x, y });
                    }
                }
                _ => {}
            }
        }
        deps[0].spawns = self.spawns[0].clone();
        deps[1].spawns = self.spawns[1].clone();
        deps
    }
}

impl Replay {
    /// Groups frames into ReplayTurns.
    pub fn turns(&self) -> Vec<ReplayTurn> {
        let mut result: Vec<ReplayTurn> = Vec::new();
        let mut i = 0;
        let mut breach_heat = [vec![0.0f32; BOARD_CELLS], vec![0.0; BOARD_CELLS]];
        while i < self.frames.len() {
            if frame_type(&self.frames[i]) != 0 {
                i += 1;
                continue;
            }
            let turn_frame = &self.frames[i];
            let turn_number = turn_frame
                .get("turnInfo")
                .and_then(|t| t.idx(1))
                .and_then(|v| v.as_i64())
                .unwrap_or(0) as u32;

            // Match bot/main.rs: decay once at the start of each decision
            // turn, then preserve the resulting historical map in samples.
            for h in breach_heat.iter_mut().flatten() {
                *h *= 0.68;
            }
            let heat_at_decision = breach_heat.clone();

            // Collect this turn's action frames.
            let mut j = i + 1;
            let mut action_frames = Vec::new();
            while j < self.frames.len() && frame_type(&self.frames[j]) == 1 {
                action_frames.push(&self.frames[j]);
                j += 1;
            }
            // Next turn frame, if any.
            let next_turn_frame = self.frames[j..]
                .iter()
                .find(|f| frame_type(f) == 0);

            let state = match GameState::from_frame(&self.config, turn_frame) {
                Ok(s) => s,
                Err(_) => {
                    i = j;
                    continue;
                }
            };
            let (deployed_state, spawns) = if let Some(first_action) = action_frames.first() {
                (
                    GameState::from_frame(&self.config, first_action).unwrap_or_else(|_| state.clone()),
                    spawns_from_events(first_action),
                )
            } else {
                (state.clone(), [Vec::new(), Vec::new()])
            };

            result.push(ReplayTurn {
                turn_number,
                state,
                deployed_state,
                spawns,
                next_state: next_turn_frame
                    .and_then(|f| GameState::from_frame(&self.config, f).ok()),
                action_frames: action_frames.len(),
                breach_heat: heat_at_decision,
            });
            for frame in action_frames {
                update_breach_heat(frame, &mut breach_heat);
            }
            i = j;
        }
        result
    }
}
