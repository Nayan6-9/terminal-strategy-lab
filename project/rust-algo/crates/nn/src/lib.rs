//! Pure-Rust CPU inference for the policy/value network. The architecture
//! mirrors training/model.py; weights are produced by
//! training/export_weights.py and committed as crates/nn/weights.bin.

pub mod model;
pub mod ops;

pub use model::{Network, Output, END_TURN_INDEX, POLICY_SIZE};
