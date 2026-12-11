"""Fail-closed runtime glue, including the restricted H2 CFR+ implementation."""

from .res_cfr_agent import RESCFRDecision, RESCFRRuntime, RestrictedH2Game

from .matrix_agent import (
    CompletionCertificate,
    MatrixDecision,
    MatrixAgent,
    SolverResult,
    generate_mechanics_provider,
    solve_root_matrix,
)

__all__ = [
    "RESCFRDecision",
    "RESCFRRuntime",
    "RestrictedH2Game",
    "CompletionCertificate",
    "MatrixDecision",
    "MatrixAgent",
    "SolverResult",
    "generate_mechanics_provider",
    "solve_root_matrix",
]
