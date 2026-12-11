"""Fail-closed depth-one runtime glue for the clean hybrid agent."""

from .matrix_agent import (
    CompletionCertificate,
    MatrixDecision,
    MatrixAgent,
    SolverResult,
    generate_mechanics_provider,
    solve_root_matrix,
)
from .deep_cfr_agent import DeepCFRRuntime, RuntimeDecision

__all__ = [
    "CompletionCertificate",
    "MatrixDecision",
    "MatrixAgent",
    "SolverResult",
    "generate_mechanics_provider",
    "solve_root_matrix",
    "DeepCFRRuntime",
    "RuntimeDecision",
]
