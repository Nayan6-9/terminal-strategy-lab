"""Immutable, replay-compatible mechanics core for the hybrid rescue agent."""
from .adapters import (
    ReplayJointMetadata,
    action_from_record,
    joint_actions_from_replay_frame,
    public_state_from_live,
    public_state_from_record,
    public_state_from_replay_frame,
    public_state_from_sim,
)
from .arena import ArenaEdge, ArenaNode, NodeArena, NodeId, begin, default_arena, reset_default_arena, step_joint
from .canonical import (
    FeatureState,
    FeatureStructureState,
    action_hash,
    canonical_action,
    canonical_public_state,
    canonical_state,
    information_set_key,
    rotate_action,
    rotate_public_state,
    state_hash,
)
from .mechanics import ConfigAdapter, RuleStats, config_adapter, resolve_joint, resolve_replay_joint
from .model import (
    ACTION_VERSION,
    FEATURE_STATE_VERSION,
    PUBLIC_STATE_VERSION,
    TRANSITION_VERSION,
    ActionPhaseSummary,
    FullAction,
    HistoryEvent,
    MobileDeploy,
    PlayerState,
    PublicState,
    StationaryOp,
    StructureState,
    Transition,
)
from .policy import (
    ExplicitLexicographicTiebreakPolicy,
    NoGuessTerminalPolicy,
    TerminalPolicy,
    TerminalResolution,
)
from .terminal_adapter import SimultaneousTerminalGame, SymmetricLeafUtility, candidate_to_game_action

__all__ = [
    "ACTION_VERSION", "FEATURE_STATE_VERSION", "PUBLIC_STATE_VERSION", "TRANSITION_VERSION",
    "ActionPhaseSummary", "ArenaEdge", "ArenaNode", "ConfigAdapter", "ExplicitLexicographicTiebreakPolicy", "FeatureState",
    "FeatureStructureState", "FullAction", "HistoryEvent", "MobileDeploy", "NoGuessTerminalPolicy",
    "NodeArena", "NodeId", "PlayerState", "PublicState", "RuleStats", "StationaryOp",
    "ReplayJointMetadata", "StructureState", "TerminalPolicy", "TerminalResolution", "Transition", "action_from_record",
    "action_hash", "begin", "canonical_action", "canonical_public_state", "canonical_state",
    "config_adapter", "default_arena", "information_set_key", "joint_actions_from_replay_frame", "public_state_from_live", "public_state_from_record",
    "public_state_from_replay_frame", "public_state_from_sim", "reset_default_arena", "resolve_joint", "resolve_replay_joint",
    "rotate_action", "rotate_public_state", "state_hash", "step_joint",
    "SimultaneousTerminalGame", "SymmetricLeafUtility", "candidate_to_game_action",
]
