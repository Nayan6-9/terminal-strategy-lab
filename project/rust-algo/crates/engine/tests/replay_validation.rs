//! End-to-end validation of the simulator against a real engine replay:
//! for every turn, start from the replay's post-build state, run our action
//! phase with the recorded spawns, and compare the resulting healths and
//! board against the next turn frame the real engine produced.
//!
//! Full frame-parity is the goal; this test currently reports divergence
//! stats and fails only on gross mismatches, so that known ambiguities
//! (attack ordering, shield timing) can be tightened iteratively.

use engine::replay::parse_replay;
use engine::sim::Simulator;

fn load_test_replay() -> Option<String> {
    let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../../../scripts/test_replay.replay");
    std::fs::read_to_string(path).ok()
}

#[test]
fn replay_health_and_board_parity() {
    let Some(text) = load_test_replay() else {
        eprintln!("test replay not found; skipping");
        return;
    };
    let replay = parse_replay(&text).expect("parse replay");
    let sim = Simulator::new(&replay.config);
    let turns = replay.turns();
    assert!(!turns.is_empty(), "replay produced no turns");

    let mut turns_checked = 0;
    let mut health_exact = 0;
    let mut board_cell_mismatches = 0usize;
    let mut worst_health_delta = 0.0f32;

    for t in &turns {
        let Some(next) = &t.next_state else { continue };
        // Start from the engine's own post-build snapshot so build-phase
        // differences cannot contaminate the action-phase check.
        let mut state = t.deployed_state.clone();
        state.turn = t.turn_number;
        sim.simulate_action_phase(&mut state, &t.spawns[0], &t.spawns[1], None);
        state.begin_turn(&replay.config);

        turns_checked += 1;
        let dh0 = (state.health[0] - next.health[0]).abs();
        let dh1 = (state.health[1] - next.health[1]).abs();
        worst_health_delta = worst_health_delta.max(dh0).max(dh1);
        if dh0 < 1e-3 && dh1 < 1e-3 {
            health_exact += 1;
        }
        for i in 0..state.board.len() {
            let ours = state.board[i].map(|s| (s.kind, s.owner));
            let theirs = next.board[i].map(|s| (s.kind, s.owner));
            if ours != theirs {
                board_cell_mismatches += 1;
            }
        }
    }

    eprintln!(
        "replay validation: {} turns, {} exact-health ({}%), worst health delta {}, {} board cell mismatches",
        turns_checked,
        health_exact,
        100 * health_exact / turns_checked.max(1),
        worst_health_delta,
        board_cell_mismatches
    );

    // Loose gate for now: most turns must already match exactly.
    assert!(
        health_exact * 10 >= turns_checked * 5,
        "less than half of turns had exact health parity ({}/{})",
        health_exact,
        turns_checked
    );
}
