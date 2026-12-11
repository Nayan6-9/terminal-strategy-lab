//! Search: PUCT MCTS over sequential placements, feature encoding, static
//! eval, and the shared action-space definition.

pub mod actions;
pub mod candidates;
pub mod eval;
pub mod features;
pub mod mcts;
pub mod scripted;

pub use actions::{Action, PendingTurn};
pub use features::{encode, FEATURE_CHANNELS};
pub use mcts::{Mcts, OppModel, Rng, SearchParams, SearchResult};
pub use scripted::{rush_deployment, StarterBot};
