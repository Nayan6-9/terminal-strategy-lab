//! Terminal game engine reimplementation: state, config, pathfinding, and a
//! fast action-phase simulator. Zero dependencies by design -- this is both
//! the live bot's forward model and (via py-bindings) the self-play
//! simulator for training.

pub mod config;
pub mod geometry;
pub mod json;
pub mod pathfinding;
pub mod replay;
pub mod sim;
pub mod state;

pub use config::Config;
pub use sim::{EventLog, Simulator, TurnOutcome};
pub use state::{BuildAction, Deployment, GameState, Structure};
