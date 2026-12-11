"""Pure-stdlib solvers for hybrid-clean's frozen simultaneous restricted games."""

from .actions import (ActionRecord, ActionRegistry, action_records, canonical_action_bytes,
                      canonical_object_bytes, resolve_action_id, stable_action_hash, stable_action_hex)
from .common import (ActionId, DeadlineExceeded, IncompleteGameError, SolveLimits, SolverError,
                     SolverResult)
from .matrix import (MatrixGame, MatrixNash, MatrixRegretSolver, MatrixSolveResult, NashConv,
                     coerce_matrix_game, column_action_values, expected_payoff, matrix_shape, nash_conv, nashconv, normalize,
                     nash_conv_value, regret_matching, row_action_values, select_action, solve_cfr_plus,
                     solve_exact_matrix, solve_matrix_nash, solve_matrix_regret_matching, solve_rm,
                     solve_rm_plus, solve_root_matrix, solve_zero_sum_matrix, uniform,
                     validate_matrix)
from .game import (FrozenPublicTree, FrozenPublicStateTree, FrozenTree, InfoSetKey,
                   SimultaneousExtensiveGame, Transition, begin_node, call_step_joint, infoset_key, p2_infoset_key)
from .oracle import (RecursiveMatrixNashOracle, RecursiveNashResult, solve_d2_oracle,
                     solve_exact_d2, solve_recursive_d2)
from .cfr import (CFRPlus, FullTreeCFR, FullTreeCFRPlus, FullTreeCFRResult, LCFR, LazyDCFR,
                  solve_frozen_tree_cfr_plus, solve_restricted_game)
from .mccfr import (ExternalSamplingMCCFR, ExternalSamplingMCCFRSolver, MCCFR, MCCFRResult,
                    solve_external_sampling_mccfr)
from .search import DeadlineSafeGrowingTree, GrowingTreeSearch, RootBuild, SearchCFR

__all__ = [
    "ActionId", "ActionRecord", "ActionRegistry", "DeadlineExceeded", "IncompleteGameError",
    "SolveLimits", "SolverError", "SolverResult", "canonical_action_bytes", "canonical_object_bytes",
    "stable_action_hash", "stable_action_hex", "action_records", "resolve_action_id",
    "MatrixGame", "MatrixNash", "MatrixRegretSolver", "MatrixSolveResult", "NashConv",
    "validate_matrix", "coerce_matrix_game", "matrix_shape", "normalize", "uniform", "expected_payoff", "row_action_values",
    "column_action_values", "regret_matching", "nash_conv", "nashconv", "nash_conv_value", "solve_matrix_nash",
    "solve_exact_matrix", "solve_zero_sum_matrix", "solve_root_matrix", "select_action",
    "solve_matrix_regret_matching", "solve_rm", "solve_rm_plus", "solve_cfr_plus",
    "Transition", "InfoSetKey", "SimultaneousExtensiveGame", "FrozenPublicTree", "FrozenTree",
    "FrozenPublicStateTree", "begin_node", "call_step_joint", "infoset_key", "p2_infoset_key", "RecursiveMatrixNashOracle",
    "RecursiveNashResult", "solve_exact_d2", "solve_recursive_d2", "solve_d2_oracle",
    "FullTreeCFR", "FullTreeCFRPlus", "CFRPlus", "FullTreeCFRResult", "LCFR", "LazyDCFR",
    "solve_restricted_game", "solve_frozen_tree_cfr_plus", "ExternalSamplingMCCFR",
    "ExternalSamplingMCCFRSolver", "MCCFR", "MCCFRResult", "solve_external_sampling_mccfr",
    "GrowingTreeSearch", "DeadlineSafeGrowingTree", "SearchCFR", "RootBuild",
]
