"""A strict depth-one, at-most-12x12 simultaneous full-action matrix runtime.

Only cells produced by the documented ``begin``/``step_joint`` mechanics API are
used.  There is no proxy column policy and no extra speculative depth: a root action
can replace the safe action only after every cell in the compiler's complete,
deduplicated Cartesian support, every leaf value, and the zero-sum solve have
completed.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import dataclasses
import functools
import hashlib
import importlib
import inspect
import json
import math
import time
from types import SimpleNamespace
from typing import Any, Callable, Mapping, Sequence

try:  # Script/package execution puts algos/hybrid_clean directly on sys.path.
    from core.candidates import CandidateSet, FullAction, ROOT_WIDTH, generate_candidates
    from core.candidates.model import UNIT_NAMES
    from core.candidates.mechanics import (
        ConfigView,
        finite,
        player_resources,
        shortest_path,
        spawn_tiles,
        structures_of,
        unit_id,
    )
except ImportError:  # Package-style unit tests import algos.hybrid_clean.runtime.
    from ..core.candidates import CandidateSet, FullAction, ROOT_WIDTH, generate_candidates
    from ..core.candidates.model import UNIT_NAMES
    from ..core.candidates.mechanics import (
        ConfigView,
        finite,
        player_resources,
        shortest_path,
        spawn_tiles,
        structures_of,
        unit_id,
    )

# The production solver is deliberately imported as a module.  Keeping this call
# visible at the integration boundary prevents a private look-alike solver from
# silently becoming the live implementation again.
_CORE_SOLVER_IMPORT_ERROR: ImportError | None = None
try:
    import core.solvers as _core_solvers
except ImportError as first_error:
    try:
        from ..core import solvers as _core_solvers
    except ImportError as second_error:  # Standalone emergency fallback, tested explicitly.
        _core_solvers = None
        _CORE_SOLVER_IMPORT_ERROR = second_error


class MechanicsUnavailable(RuntimeError):
    """The mechanics worker is absent or did not expose the clean API yet."""


class MatrixDeadline(RuntimeError):
    _terminal_deadline = True


def _rethrow_terminal_interrupt(exc: BaseException) -> None:
    if getattr(exc, "_terminal_deadline", False) or isinstance(exc, (KeyboardInterrupt, SystemExit)):
        raise exc


def _deadline_expired(deadline: Any) -> bool:
    if deadline is None:
        return False
    try:
        expired = getattr(deadline, "expired", None)
        if callable(expired):
            return bool(expired())
        if callable(deadline):
            return bool(deadline())
        absolute = float(deadline)
        return not math.isfinite(absolute) or time.monotonic() >= absolute
    except (TypeError, ValueError, OverflowError):
        return True


def _finite_float(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def _read(source: Any, *names: str, default: Any = None) -> Any:
    for name in names:
        if isinstance(source, Mapping) and name in source:
            return source[name]
        try:
            return getattr(source, name)
        except (AttributeError, TypeError):
            continue
    return default


@dataclass(frozen=True)
class SolverResult:
    """Deterministic zero-sum root solve result, independent of any action labels."""

    row_strategy: tuple[float, ...]
    column_strategy: tuple[float, ...]
    value: float
    iterations: int
    simulator_calls: int
    complete: bool
    selected_row: int
    selected_col: int
    diagnostics: tuple[tuple[str, str], ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class CompletionCertificate:
    """Evidence that a matrix decision is complete enough to be safe to commit."""

    root_width: int
    rows: int
    columns: int
    expected_cells: int
    evaluated_cells: int
    finite_cells: bool
    matrix_complete: bool
    solver_complete: bool
    deadline_hit: bool
    exact_depth: int
    simulator_calls: int
    backend: str
    matrix_digest: str
    reason: str = ""

    @property
    def complete(self) -> bool:
        return self.matrix_complete and self.solver_complete and not self.deadline_hit

    @property
    def accepted(self) -> bool:
        return (
            self.complete
            and self.exact_depth == 1
            and 1 <= self.rows <= self.root_width
            and 1 <= self.columns <= self.root_width
            and self.expected_cells == self.rows * self.columns
            and self.evaluated_cells == self.expected_cells
            and self.finite_cells
        )


@dataclass(frozen=True)
class MatrixDecision:
    action: FullAction
    used_matrix: bool
    certificate: CompletionCertificate
    solver: SolverResult | None
    row_candidates: CandidateSet
    column_candidates: CandidateSet
    reason: str


def _normalize_nonnegative(values: Sequence[float]) -> tuple[float, ...]:
    clean = tuple(max(0.0, finite(value, 0.0, lower=0.0)) for value in values)
    total = sum(clean)
    if total <= 1.0e-15:
        return tuple(1.0 / len(clean) for _ in clean) if clean else ()
    return tuple(value / total for value in clean)


def _stable_argmax(values: Sequence[float]) -> int:
    if not values:
        return 0
    return max(range(len(values)), key=lambda index: (float(values[index]), -index))


def _solver_limit(limits: Any, name: str, default: Any) -> Any:
    if isinstance(limits, Mapping):
        return limits.get(name, default)
    return _read(limits, name, default=default)


def _fallback_solve_root_matrix(matrix: Sequence[Sequence[float]], limits: Any = None) -> SolverResult:
    """Emergency stdlib-only CFR+ used only when ``core.solvers`` cannot import.

    The matrix itself is exact (one real action phase per cell); this merely computes
    deterministic average root strategies.  Invalid, ragged, or non-finite matrices
    are rejected rather than treated as zero-valued rows/columns.
    """
    rows = len(matrix)
    columns = len(matrix[0]) if rows else 0
    if rows <= 0 or columns <= 0 or any(len(row) != columns for row in matrix):
        return SolverResult((), (), 0.0, 0, 0, False, 0, 0, (("solver", "ragged-or-empty"),))
    values: list[list[float]] = []
    for row in matrix:
        converted = []
        for cell in row:
            number = _finite_float(cell)
            if number is None:
                return SolverResult((), (), 0.0, 0, 0, False, 0, 0,
                                    (("solver", "non-finite-cell"),))
            converted.append(number)
        values.append(converted)

    iterations = max(1, min(4096, int(finite(_solver_limit(limits, "iterations", 256), 256,
                                                 lower=1.0, upper=4096.0))))
    deadline = _solver_limit(limits, "deadline", None)
    should_stop = _solver_limit(limits, "should_stop", None)
    row_regret = [0.0] * rows
    column_regret = [0.0] * columns
    row_total = [0.0] * rows
    column_total = [0.0] * columns
    ran = 0

    for iteration in range(1, iterations + 1):
        if iteration == 1 or (iteration & 7) == 0:
            try:
                stopped = bool(should_stop()) if callable(should_stop) else _deadline_expired(deadline)
            except Exception as exc:
                _rethrow_terminal_interrupt(exc)
                stopped = True
            if stopped:
                return SolverResult(tuple(_normalize_nonnegative(row_total)),
                                    tuple(_normalize_nonnegative(column_total)), 0.0, ran, 0,
                                    False, 0, 0, (("solver", "deadline"),))
        row_policy = _normalize_nonnegative(row_regret)
        column_policy = _normalize_nonnegative(column_regret)
        row_values = [sum(values[row][column] * column_policy[column]
                          for column in range(columns)) for row in range(rows)]
        row_value = sum(row_policy[row] * row_values[row] for row in range(rows))
        for row in range(rows):
            row_regret[row] = max(0.0, row_regret[row] + row_values[row] - row_value)

        # The column player receives -A, so its regret update is independently zero-sum.
        column_values = [-sum(row_policy[row] * values[row][column]
                              for row in range(rows)) for column in range(columns)]
        column_value = sum(column_policy[column] * column_values[column]
                           for column in range(columns))
        for column in range(columns):
            column_regret[column] = max(0.0, column_regret[column] + column_values[column] - column_value)

        # Linear averaging is stable and deterministic for a short per-turn solve.
        for row in range(rows):
            row_total[row] += iteration * row_policy[row]
        for column in range(columns):
            column_total[column] += iteration * column_policy[column]
        ran = iteration

    row_strategy = _normalize_nonnegative(row_total)
    column_strategy = _normalize_nonnegative(column_total)
    value = sum(row_strategy[row] * column_strategy[column] * values[row][column]
                for row in range(rows) for column in range(columns))
    return SolverResult(row_strategy, column_strategy, value, ran, 0, True,
                        _stable_argmax(row_strategy), _stable_argmax(column_strategy),
                        (("solver", "runtime-import-fallback-cfr-plus"),))


def _support_token(action: Any, player: int, index: int) -> Any:
    """Return the exact semantic support token consumed by the keyed core solver."""
    canonical = getattr(action, "canonical_bytes", None)
    if callable(canonical):
        try:
            raw = canonical(player)
        except TypeError:
            raw = canonical()
        if isinstance(raw, (bytes, bytearray, memoryview)):
            return bytes(raw)
    # The public compatibility helper has no actions, only matrix positions.
    # A typed tuple remains deterministic and cannot collide across the two roles.
    return ("runtime-root", int(player), int(index))


def _adapt_core_result(core_result: Any, game: Any) -> SolverResult:
    """Translate stable action-ID maps into the runtime's strict ordered certificate."""
    row_ids = tuple(game.p1_ids)
    column_ids = tuple(game.p2_ids)
    raw_rows = getattr(core_result, "p1_strategy", {})
    raw_columns = getattr(core_result, "p2_strategy", {})
    try:
        row_strategy = tuple(float(raw_rows[action_id]) for action_id in row_ids)
        column_strategy = tuple(float(raw_columns[action_id]) for action_id in column_ids)
    except (KeyError, TypeError, ValueError, OverflowError):
        return SolverResult((), (), 0.0, 0, 0, False, 0, 0,
                            (("core-adapter", "keyed-strategy-invalid"),))

    selected_action = getattr(core_result, "selected_action", None)
    if selected_action not in row_ids and _core_solvers is not None:
        selected_action = _core_solvers.select_action(raw_rows, seed=0, selection="argmax")
    try:
        selected_row = row_ids.index(selected_action)
    except ValueError:
        selected_row = _stable_argmax(row_strategy)
    selected_column_action = (
        _core_solvers.select_action(raw_columns, seed=0, selection="argmax")
        if _core_solvers is not None else None
    )
    try:
        selected_col = column_ids.index(selected_column_action)
    except ValueError:
        selected_col = _stable_argmax(column_strategy)
    value = _finite_float(getattr(core_result, "value", None))
    diagnostics = (
        ("solver", "core.solvers.solve_root_matrix"),
        ("termination", str(getattr(core_result, "termination", "unknown"))),
    )
    return SolverResult(
        row_strategy,
        column_strategy,
        0.0 if value is None else value,
        int(getattr(core_result, "iterations", 0) or 0),
        int(getattr(core_result, "simulator_calls", 0) or 0),
        getattr(core_result, "complete", False) is True,
        selected_row,
        selected_col,
        diagnostics,
    )


def _solve_core_root_matrix(matrix: Sequence[Sequence[float]], limits: Any = None,
                            row_actions: Sequence[Any] = (),
                            column_actions: Sequence[Any] = ()) -> SolverResult:
    """Call the clean keyed solver, falling back only on a genuine import miss."""
    if _core_solvers is None:
        return _fallback_solve_root_matrix(matrix, limits)

    rows = len(matrix)
    columns = len(matrix[0]) if rows else 0
    if rows <= 0 or columns <= 0 or any(len(row) != columns for row in matrix):
        return SolverResult((), (), 0.0, 0, 0, False, 0, 0,
                            (("solver", "ragged-or-empty"),))
    supplied_rows = tuple(row_actions)
    supplied_columns = tuple(column_actions)
    if supplied_rows and len(supplied_rows) != rows:
        return SolverResult((), (), 0.0, 0, 0, False, 0, 0,
                            (("core-adapter", "row-support-size-mismatch"),))
    if supplied_columns and len(supplied_columns) != columns:
        return SolverResult((), (), 0.0, 0, 0, False, 0, 0,
                            (("core-adapter", "column-support-size-mismatch"),))
    row_tokens = tuple(_support_token(action, 1, index)
                       for index, action in enumerate(supplied_rows or (None,) * rows))
    column_tokens = tuple(_support_token(action, 2, index)
                          for index, action in enumerate(supplied_columns or (None,) * columns))

    # MatrixGame rejects duplicate semantic supports and retains caller order while
    # publishing keyed policies.  Never catch a solver/runtime failure here and swap
    # algorithms: if core imported, a failure must propagate to MatrixAgent's safe path.
    game = _core_solvers.MatrixGame(
        matrix,
        p1_actions=row_tokens,
        p2_actions=column_tokens,
        complete=True,
        metadata={"source": "hybrid-clean-runtime", "depth": 1},
    )
    raw_deadline = _solver_limit(limits, "deadline", None)
    raw_should_stop = _solver_limit(limits, "should_stop", None)
    numeric_deadline: float | None = None
    if raw_deadline is not None:
        numeric_deadline = _finite_float(raw_deadline)

    def combined_should_stop() -> bool:
        explicit = bool(raw_should_stop()) if callable(raw_should_stop) else False
        duck_deadline = raw_deadline is not None and numeric_deadline is None \
            and _deadline_expired(raw_deadline)
        return explicit or duck_deadline

    solver_limits = {
        "max_iterations": _solver_limit(limits, "max_iterations",
                                         _solver_limit(limits, "iterations", 256)),
        "deadline": numeric_deadline,
        "should_stop": combined_should_stop if callable(raw_should_stop)
                       or (raw_deadline is not None and numeric_deadline is None) else None,
        "safe_action": row_tokens[0],
        "selection": "argmax",
        "seed": int(_solver_limit(limits, "seed", 0) or 0),
        "variant": "cfr+",
        "target_depth": 1,
    }
    # This is the production call the runtime certificate is built around.
    core_result = _core_solvers.solve_root_matrix(game, solver_limits)
    return _adapt_core_result(core_result, game)


def solve_root_matrix(matrix: Sequence[Sequence[float]], limits: Any = None) -> SolverResult:
    """Compatibility entry point backed by ``core.solvers.solve_root_matrix``."""
    try:
        return _solve_core_root_matrix(matrix, limits)
    except (TypeError, ValueError, OverflowError) as exc:
        return SolverResult((), (), 0.0, 0, 0, False, 0, 0,
                            (("solver", "invalid-matrix:" + type(exc).__name__),))


def _whole_number(value: Any, *, minimum: int, maximum: int) -> int | None:
    if isinstance(value, bool):
        return None
    number = _finite_float(value)
    if number is None or number != math.floor(number):
        return None
    integer = int(number)
    return integer if minimum <= integer <= maximum else None


def _distribution_values(value: Any, width: int) -> tuple[float, ...] | None:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)) or len(value) != width:
        return None
    values = []
    for item in value:
        number = _finite_float(item)
        if number is None or number < -1.0e-12:
            return None
        values.append(max(0.0, number))
    return tuple(values) if abs(sum(values) - 1.0) <= 1.0e-7 else None


def _validate_solver_result(solved: Any, matrix: Sequence[Sequence[float]], matrix_calls: int,
                            iteration_limit: int) -> tuple[bool, str]:
    """Validate an injected solver before its selection can override safe play."""
    rows = len(matrix)
    columns = len(matrix[0]) if rows else 0
    if getattr(solved, "complete", False) is not True:
        return False, "incomplete"
    row_strategy = _distribution_values(getattr(solved, "row_strategy", None), rows)
    if row_strategy is None:
        return False, "row-strategy-invalid"
    column_strategy = _distribution_values(getattr(solved, "column_strategy", None), columns)
    if column_strategy is None:
        return False, "column-strategy-invalid"
    reported_value = _finite_float(getattr(solved, "value", None))
    if reported_value is None:
        return False, "value-non-finite"
    expected_value = sum(
        row_strategy[row] * column_strategy[column] * float(matrix[row][column])
        for row in range(rows) for column in range(columns)
    )
    if abs(reported_value - expected_value) > 1.0e-8 * max(1.0, abs(expected_value)):
        return False, "value-inconsistent"
    if _whole_number(getattr(solved, "iterations", None), minimum=1,
                     maximum=max(1, int(iteration_limit))) is None:
        return False, "iterations-invalid"
    # The root simulator calls are already accounted for by the fully
    # materialized matrix.  A matrix-only solver can report zero, but it may
    # not claim hidden/excess rollout work.
    if _whole_number(getattr(solved, "simulator_calls", None), minimum=0,
                     maximum=max(0, int(matrix_calls))) is None:
        return False, "simulator-calls-invalid"
    if _whole_number(getattr(solved, "selected_row", None), minimum=0, maximum=rows - 1) is None:
        return False, "selected-row-invalid"
    if _whole_number(getattr(solved, "selected_col", None), minimum=0, maximum=columns - 1) is None:
        return False, "selected-column-invalid"
    return True, "complete"


class _MechanicsCaller:
    """Optional mechanics bridge with a circuit-breaking compiled-to-Python fallback."""

    def __init__(self, provider: Any, *, compiled_disabled: bool = False):
        self.provider = provider
        self.compiled_disabled = bool(compiled_disabled)
        self.backend_switched = False
        self._backend = self._backend_name()

    def _backend_name(self) -> str:
        backend = _read(self.provider, "backend", "backend_name", default="unknown")
        try:
            backend = backend() if callable(backend) else backend
        except Exception as exc:
            _rethrow_terminal_interrupt(exc)
            backend = "unknown"
        return str(backend or "unknown")

    @property
    def backend(self) -> str:
        return "python-fallback" if self.compiled_disabled else self._backend

    def begin(self, state: Any) -> Any:
        begin = _read(self.provider, "begin", default=None)
        if not callable(begin):
            raise MechanicsUnavailable("begin absent")
        return begin(state)

    def coerce_config(self, cfg: Any) -> Any:
        """Normalize only core.game's positional config reader to canonical IDs.

        Candidate compilation and live replay already key units by shorthand.  The
        current core.game adapter accepts numeric type IDs, so a valid reordered
        ``unitInformation`` list must be normalized before that adapter sees it.
        The engine also strips unknown provenance keys before sending config to a
        bot.  For that live protocol boundary, restore the replay-verified official
        engine's legacy economy ordering as a semantic rule (all amounts and ramp
        parameters still come from cfg).  Explicit or checked-in provenance always
        wins.  Other mechanics providers receive their original config unchanged.
        """
        module_name = str(_read(self.provider, "__name__", default=""))
        if not module_name.startswith(("core.game", "algos.hybrid_clean.core.game")):
            return cfg
        if not isinstance(cfg, Mapping):
            return cfg
        entries = cfg.get("unitInformation", ())
        if not isinstance(entries, (tuple, list)):
            raise MechanicsUnavailable("core config has no unitInformation")
        by_name: dict[str, Any] = {}
        for entry in entries:
            if not isinstance(entry, Mapping):
                continue
            name = str(entry.get("shorthand", "")).upper()
            if name in UNIT_NAMES and name not in by_name:
                by_name[name] = entry
        if any(name not in by_name for name in UNIT_NAMES):
            raise MechanicsUnavailable("core config canonical unit map incomplete")
        ordered = tuple(by_name[name] for name in UNIT_NAMES)
        resources = cfg.get("resources", {})
        resources = resources if isinstance(resources, Mapping) else {}
        has_economy_provenance = bool(
            cfg.get("economyRestoreRule") or resources.get("economyRestoreRule")
            or cfg.get("_official") or cfg.get("_source")
        )
        reorder_units = tuple(entries[:len(UNIT_NAMES)]) != ordered
        if not reorder_units and has_economy_provenance:
            return cfg
        normalized = dict(cfg)
        if reorder_units:
            normalized["unitInformation"] = list(ordered) + list(entries[len(UNIT_NAMES):])
        if not has_economy_provenance:
            normalized_resources = dict(resources)
            normalized_resources["economyRestoreRule"] = "legacy"
            normalized["resources"] = normalized_resources
        return normalized

    def coerce_state(self, state: Any, cfg: Any) -> Any:
        """Use an explicit future bridge, with a narrow core.game compatibility path."""
        for name in ("coerce_public_state", "adapt_public_state", "public_state_from_runtime"):
            converter = _read(self.provider, name, default=None)
            if not callable(converter):
                continue
            try:
                return converter(state, cfg)
            except TypeError:
                try:
                    return converter(state)
                except Exception as exc:
                    _rethrow_terminal_interrupt(exc)
                    continue
            except Exception as exc:
                _rethrow_terminal_interrupt(exc)
                continue
        module_name = str(_read(self.provider, "__name__", default=""))
        if not module_name.startswith(("core.game", "algos.hybrid_clean.core.game")):
            return state
        try:
            from core.game.model import PublicState
            if isinstance(state, PublicState):
                return state
            from core.game.adapters import public_state_from_record
            if getattr(state, "identity_complete", True) is False:
                raise MechanicsUnavailable("live state lacks stable creation identities")
            p1 = player_resources(state, 1)
            p2 = player_resources(state, 2)
            records = []
            raw_structures = _read(state, "structures", default=())
            for ordinal, structure in enumerate(tuple(raw_structures)):
                xy = _read(structure, "xy", default=None)
                if xy is None:
                    xy = (_read(structure, "x", default=None), _read(structure, "y", default=None))
                try:
                    x, y = int(xy[0]), int(xy[1])
                    owner = int(_read(structure, "player", default=0))
                    unit = unit_id(_read(structure, "unit", "unit_type", "type_idx", default=-1))
                except (TypeError, ValueError, IndexError):
                    raise MechanicsUnavailable("live structure is malformed")
                if owner not in (1, 2) or unit not in (0, 1, 2):
                    raise MechanicsUnavailable("live structure has invalid owner or stationary type")
                creation_id = _read(structure, "creation_id", "uid", "id", default=None)
                if creation_id is None or not str(creation_id):
                    raise MechanicsUnavailable("live structure lacks stable creation identity")
                records.append({
                    "creation_id": str(creation_id),
                    "engine_uid": _read(structure, "engine_uid", default=None),
                    "player": owner,
                    "unit_type": unit,
                    "xy": [x, y],
                    "hp": _read(structure, "hp", "health", default=0.0),
                    "upgraded": bool(_read(structure, "upgraded", "up", default=False)),
                    "age": int(finite(_read(structure, "age", default=0), 0.0, lower=0.0)),
                    "pending_removal": bool(_read(structure, "pending_removal", "rm", default=False)),
                })
            return public_state_from_record({
                "turn": int(finite(_read(state, "turn", default=0), 0.0, lower=0.0)),
                "p1": {"hp": p1.hp, "sp": p1.sp, "mp": p1.mp},
                "p2": {"hp": p2.hp, "sp": p2.sp, "mp": p2.mp},
                "structures": records,
                "history": _read(state, "history", default=()),
            }, cfg=cfg)
        except MechanicsUnavailable:
            raise
        except Exception as exc:
            _rethrow_terminal_interrupt(exc)
            # A conversion failure is intentionally deferred to begin(), which fails closed.
            return state

    def coerce_action(self, action: FullAction, player: int) -> Any:
        """Bridge our resolved stream into a future core.game FullAction when requested."""
        for name in ("coerce_action", "action_from_candidate", "action_from_runtime"):
            converter = _read(self.provider, name, default=None)
            if not callable(converter):
                continue
            try:
                return converter(action, player)
            except TypeError:
                try:
                    return converter(action)
                except Exception as exc:
                    _rethrow_terminal_interrupt(exc)
                    continue
            except Exception as exc:
                _rethrow_terminal_interrupt(exc)
                continue
        module_name = str(_read(self.provider, "__name__", default=""))
        if not module_name.startswith(("core.game", "algos.hybrid_clean.core.game")):
            return action
        try:
            from core.game.model import FullAction as GameFullAction, MobileDeploy, StationaryOp
            stationary = tuple(
                StationaryOp(op.kind, (op.x, op.y), op.unit if op.kind == "build" else None, order=index)
                for index, op in enumerate(action.stationary)
            )
            mobile = tuple(
                MobileDeploy(op.unit, (op.x, op.y), op.count, order=index)
                for index, op in enumerate(action.mobile)
            )
            return GameFullAction(stationary, mobile)
        except Exception as exc:
            _rethrow_terminal_interrupt(exc)
            return action

    @staticmethod
    def _coerce(result: Any) -> Any:
        if isinstance(result, tuple) and len(result) >= 2:
            # A transitional provider may return the documented fields as
            # ``(next_state, summary, metadata)``. Metadata must still attest
            # completion and backend identity; raw low-level simulator tuples
            # without those fields deliberately fail validation below.
            meta = result[2] if len(result) > 2 else {}
            return SimpleNamespace(
                next_state=result[0], summary=result[1], meta=meta,
                terminal_utility_p1=_read(meta, "terminal_utility_p1", "terminal_utility", default=None),
                terminal_reason=_read(meta, "terminal_reason", default=None),
                complete=_read(meta, "complete", default=None),
                action_phase_complete=_read(meta, "action_phase_complete", default=None),
                backend=_read(meta, "backend", default=None),
            )
        return result

    def step_joint(self, node: Any, action_p1: FullAction, action_p2: FullAction, cfg: Any) -> Any:
        fallback = _read(self.provider, "python_step_joint", "step_joint_python",
                         "fallback_step_joint", default=None)
        primary = fallback if self.compiled_disabled else _read(self.provider, "safe_step_joint", "step_joint", default=None)
        if not callable(primary):
            raise MechanicsUnavailable("step_joint absent")
        p1 = self.coerce_action(action_p1, 1)
        p2 = self.coerce_action(action_p2, 2)
        try:
            return self._coerce(primary(node, p1, p2, cfg))
        except BaseException as exc:
            if getattr(exc, "_terminal_deadline", False):
                raise
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            # A mechanics worker may expose an explicit Python reference implementation.
            if not callable(fallback):
                raise
            self.compiled_disabled = True
            self.backend_switched = True
            return self._coerce(fallback(node, p1, p2, cfg))


def _import_mechanics_module(name: str) -> Any:
    """Import our mechanics on the competition's Python 3.9 runtime.

    Python 3.9's :func:`dataclasses.dataclass` has all semantics used by the
    immutable mechanics records except the 3.10-only ``slots=`` option.  Keep
    that compatibility exception scoped to importing a fixed mechanics module
    and restore the stdlib decorator immediately.  Any other import failure is
    left untouched and therefore still disables matrix search.
    """
    original = dataclasses.dataclass
    try:
        supports_slots = "slots" in inspect.signature(original).parameters
    except (TypeError, ValueError):
        supports_slots = True
    if supports_slots:
        return importlib.import_module(name)

    @functools.wraps(original)
    def py39_dataclass(_cls=None, /, **kwargs):
        kwargs.pop("slots", None)
        if _cls is None:
            return original(**kwargs)
        return original(_cls, **kwargs)

    dataclasses.dataclass = py39_dataclass
    try:
        return importlib.import_module(name)
    finally:
        dataclasses.dataclass = original


def _mechanics_module_names() -> tuple[str, ...]:
    """Prefer the game package that belongs to this runtime's candidate ABI."""
    roots: list[str] = []
    candidate_module = str(getattr(FullAction, "__module__", ""))
    marker = ".candidates"
    if marker in candidate_module:
        roots.append(candidate_module.split(marker, 1)[0])
    # Direct upload execution uses ``core``; repository tests can import the
    # same files through ``algos.hybrid_clean.core``.
    roots.extend(("core", "algos.hybrid_clean.core"))
    ordered_roots = tuple(dict.fromkeys(root for root in roots if root))
    suffixes = ("game", "game.api", "game.runtime", "game.mechanics")
    return tuple(root + "." + suffix for root in ordered_roots for suffix in suffixes)


def generate_mechanics_provider() -> Any | None:
    """Load the package-relative exact mechanics API without making it a boot dependency."""
    for name in _mechanics_module_names():
        try:
            provider = _import_mechanics_module(name)
        except Exception as exc:
            _rethrow_terminal_interrupt(exc)
            continue
        if callable(_read(provider, "begin", default=None)) and (
            callable(_read(provider, "step_joint", default=None))
            or callable(_read(provider, "safe_step_joint", default=None))
        ):
            return provider
    return None


def _terminal_utility(transition: Any) -> float | None:
    for name in ("terminal_utility_p1", "terminal_utility", "utility", "value"):
        candidate = _read(transition, name, default=None)
        if callable(candidate):
            continue
        number = _finite_float(candidate)
        if number is not None:
            terminal = _read(transition, "terminal", "is_terminal", default=None)
            # ``terminal_utility_p1`` is the documented mechanics API's exact,
            # already-oriented terminal payoff.  It deliberately does not need a
            # separate boolean flag: the sibling ``terminal_reason`` may be its
            # only terminal marker.  Generic ``utility``/``value`` fields remain
            # guarded so an incomplete provider cannot masquerade as a leaf.
            if name in ("terminal_utility_p1", "terminal_utility") or terminal is True:
                return number
    return None


def _transition_state(transition: Any) -> Any:
    return _read(transition, "next_state", "post_state", "state", default=None)


def _has_member(source: Any, name: str) -> bool:
    return (isinstance(source, Mapping) and name in source) or hasattr(source, name)


def _valid_player_state(state: Any, player: int) -> bool:
    direct = _read(state, "p1" if player == 1 else "p2", default=None)
    if direct is None:
        players = _read(state, "players", "player_states", default=None)
        if isinstance(players, Mapping):
            direct = players.get(player, players.get(str(player), players.get(player - 1)))
        elif isinstance(players, (tuple, list)) and len(players) >= player:
            direct = players[player - 1]
    if direct is None:
        return False
    return all(_finite_float(_read(direct, field, field.upper(), default=None)) is not None
               for field in ("hp", "sp", "mp"))


def _valid_post_state(state: Any) -> bool:
    if state is None or not _valid_player_state(state, 1) or not _valid_player_state(state, 2):
        return False
    # Structure identity/order is mechanics-owned, but a post-state must at least expose
    # its persistent stationary collection rather than silently borrowing the pre-state.
    return _has_member(state, "structures") or _has_member(state, "stationary_units")


def _valid_action_summary(summary: Any) -> bool:
    """Require the documented action-phase accounting before scoring a post-state."""
    if summary is None:
        return False
    frames = _finite_float(_read(summary, "frames", default=None))
    if frames is None or frames < 0.0 or frames != math.floor(frames):
        return False
    fields = (
        "p1_hp_delta", "p2_hp_delta", "p1_hp_end", "p2_hp_end",
        "p1_sp_end", "p2_sp_end", "p1_mp_end", "p2_mp_end",
    )
    return all(_finite_float(_read(summary, field, default=None)) is not None for field in fields)


def _validate_transition(transition: Any) -> tuple[bool, str]:
    """Reject incomplete/malformed mechanics output before any procedural scoring."""
    if transition is None:
        return False, "transition-none"
    if _read(transition, "complete", default=None) is not True:
        return False, "transition-incomplete"
    if _read(transition, "action_phase_complete", default=None) is not True:
        return False, "action-phase-incomplete"
    backend = _read(transition, "backend", default=None)
    if not isinstance(backend, str) or not backend.strip():
        return False, "backend-metadata-missing"
    utility = _terminal_utility(transition)
    terminal_marked = (
        _read(transition, "terminal", "is_terminal", default=False) is True
        or _read(transition, "terminal_reason", default=None) is not None
        or _read(transition, "terminal_utility_p1", "terminal_utility", default=None) is not None
    )
    if terminal_marked:
        return (utility is not None, "terminal-utility-missing" if utility is None else "terminal")
    if utility is not None:
        # Some providers expose an exact terminal utility without a separate reason.
        return True, "terminal"
    if not _valid_action_summary(_read(transition, "summary", default=None)):
        return False, "summary-missing-or-invalid"
    if not _valid_post_state(_transition_state(transition)):
        return False, "next-state-missing-or-invalid"
    return True, "nonterminal"


def _material_value(state: Any, player: int, cfg: ConfigView) -> float:
    total = 0.0
    for structure in structures_of(state):
        if structure.player != int(player) or structure.pending_removal:
            continue
        spec = cfg.unit(structure.unit)
        base = spec.cost_sp + spec.cost_mp
        upgrade = spec.upgrade_sp + spec.upgrade_mp if structure.upgraded else 0.0
        total += max(0.0, base + upgrade)
    return total


def _stationary_capital(state: Any, player: int, cfg: ConfigView) -> float:
    """Liquid SP plus the cfg-priced SP already converted into structures."""
    return player_resources(state, player).sp + _material_value(state, player, cfg)


def _route_fraction(state: Any, player: int, cfg: ConfigView) -> float:
    """Cheap symmetric reachability term sampled across four actor edge lanes."""
    blocked = {(s.x, s.y) for s in structures_of(state)}
    tiles = spawn_tiles(player, cfg.board_size)
    if not tiles:
        return 0.0
    indexes = sorted({0, len(tiles) // 3, (2 * len(tiles)) // 3, len(tiles) - 1})
    open_count = sum(shortest_path(tiles[index], player, blocked, cfg.board_size) is not None
                     for index in indexes)
    return open_count / max(1, len(indexes))


def procedural_leaf(transition: Any, cfg: Any, fallback_state: Any = None) -> float:
    """Finite P1 utility; P2's utility is exactly its negation by construction."""
    terminal = _terminal_utility(transition)
    if terminal is not None:
        return terminal
    view = ConfigView(cfg)
    post = _transition_state(transition)
    if post is None:
        raise ValueError("procedural leaf requires a post-state")
    p1 = player_resources(post, 1)
    p2 = player_resources(post, 2)
    hp_scale = max(1.0, view.starting_hp)
    sp_scale = max(1.0, view.sp_income)
    mp_scale = max(1.0, view.mp_cap, view.mp_income)
    hp_term = (p1.hp - p2.hp) / hp_scale
    stationary_capital_term = (
        _stationary_capital(post, 1, view) - _stationary_capital(post, 2, view)
    ) / sp_scale
    mp_term = (p1.mp - p2.mp) / mp_scale
    route_term = _route_fraction(post, 1, view) - _route_fraction(post, 2, view)
    utility = hp_term + 0.12 * stationary_capital_term + 0.08 * mp_term + 0.10 * route_term
    if not math.isfinite(utility):
        raise ValueError("non-finite-procedural-leaf")
    return float(utility)


def _matrix_digest(matrix: Sequence[Sequence[float]]) -> str:
    payload = [[format(float(cell), ".12g") for cell in row] for row in matrix]
    encoded = json.dumps(payload, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    return hashlib.sha256(encoded).hexdigest()


class MatrixAgent:
    """Strict simultaneous root solver with a deterministic safe-action floor."""

    def __init__(self, *, root_width: int = ROOT_WIDTH, solver_iterations: int = 256,
                 mechanics: Any = None, solver: Callable[[Sequence[Sequence[float]], Any], SolverResult] | None = None):
        # Candidate generation may legitimately deduplicate equivalent templates.  The
        # contract therefore treats ROOT_WIDTH as a cap and certifies the complete actual
        # support, never imaginary padding or a partially generated width.
        self.root_width = ROOT_WIDTH
        self.solver_iterations = max(1, min(4096, int(solver_iterations)))
        self.mechanics = mechanics
        # ``None`` means the keyed core solver.  An injected callable is test/experiment
        # surface only and still has to pass the exact same completion validation.
        self.solver = solver
        # A provider can expose a Python reference path after its compiled call
        # panics. Persist that circuit breaker across turns so a fresh matrix is
        # eventually evaluated on one backend instead of failing on cell one
        # forever.
        self._compiled_disabled_provider_ids: set[int] = set()

    def _certificate(self, *, rows: int, columns: int, evaluated: int, finite_cells: bool,
                     matrix_complete: bool, solver_complete: bool, deadline_hit: bool,
                     calls: int, backend: str, matrix: Sequence[Sequence[float]], reason: str) -> CompletionCertificate:
        return CompletionCertificate(
            self.root_width, rows, columns, rows * columns, evaluated,
            finite_cells, matrix_complete, solver_complete, deadline_hit, 1, calls, backend,
            _matrix_digest(matrix) if matrix else "", reason,
        )

    @staticmethod
    def _safe_for(player: int, rows: CandidateSet, columns: CandidateSet) -> FullAction:
        return rows.safe_action if int(player) == 1 else columns.safe_action

    @staticmethod
    def _support_is_valid(candidates: CandidateSet, player: int, width_cap: int) -> bool:
        if not (1 <= len(candidates) <= width_cap):
            return False
        hashes = [action.canonical_bytes(player) for action in candidates.actions]
        return len(set(hashes)) == len(hashes)

    @staticmethod
    def _support_diagnostic_failure(candidates: CandidateSet) -> str | None:
        """Reject a support whose optional compiler expansion was interrupted."""
        for source, message in candidates.diagnostics:
            diagnostic = (str(source) + ":" + str(message)).lower()
            if "deadline" in diagnostic:
                return "candidate-compiler-deadline"
            if "incomplete" in diagnostic:
                return "candidate-compiler-incomplete"
            if "unavailable" in diagnostic:
                return "candidate-compiler-unavailable"
        return None

    def plan(self, state: Any, player: int, cfg: Any, *, deadline: Any = None,
             mechanics: Any = None) -> MatrixDecision:
        """Return the matrix action only when its completion certificate is accepted."""
        actor = 1 if int(player) != 2 else 2
        rows = generate_candidates(state, 1, cfg, self.root_width, deadline)
        columns = generate_candidates(state, 2, cfg, self.root_width, deadline)
        safe = self._safe_for(actor, rows, columns)
        provider = mechanics if mechanics is not None else self.mechanics
        provider = provider if provider is not None else generate_mechanics_provider()
        backend = "unavailable"
        matrix: list[list[float]] = []

        if _deadline_expired(deadline):
            certificate = self._certificate(rows=len(rows), columns=len(columns), evaluated=0,
                                            finite_cells=True, matrix_complete=False, solver_complete=False,
                                            deadline_hit=True, calls=0, backend=backend, matrix=matrix,
                                            reason="deadline-before-matrix")
            return MatrixDecision(safe, False, certificate, None, rows, columns, certificate.reason)
        row_diagnostic = self._support_diagnostic_failure(rows)
        column_diagnostic = self._support_diagnostic_failure(columns)
        if row_diagnostic or column_diagnostic:
            reason = "row-" + row_diagnostic if row_diagnostic else "column-" + str(column_diagnostic)
            certificate = self._certificate(rows=len(rows), columns=len(columns), evaluated=0,
                                            finite_cells=True, matrix_complete=False, solver_complete=False,
                                            deadline_hit="deadline" in reason, calls=0,
                                            backend=backend, matrix=matrix,
                                            reason=reason)
            return MatrixDecision(safe, False, certificate, None, rows, columns, certificate.reason)
        if not self._support_is_valid(rows, 1, self.root_width) or not self._support_is_valid(columns, 2, self.root_width):
            certificate = self._certificate(rows=len(rows), columns=len(columns), evaluated=0,
                                            finite_cells=True, matrix_complete=False, solver_complete=False,
                                            deadline_hit=False, calls=0, backend=backend, matrix=matrix,
                                            reason="empty-oversize-or-duplicate-root-support")
            return MatrixDecision(safe, False, certificate, None, rows, columns, certificate.reason)
        if provider is None:
            certificate = self._certificate(rows=len(rows), columns=len(columns), evaluated=0,
                                            finite_cells=True, matrix_complete=False, solver_complete=False,
                                            deadline_hit=False, calls=0, backend=backend, matrix=matrix,
                                            reason="mechanics-unavailable")
            return MatrixDecision(safe, False, certificate, None, rows, columns, certificate.reason)

        caller = _MechanicsCaller(
            provider, compiled_disabled=id(provider) in self._compiled_disabled_provider_ids,
        )
        backend = caller.backend
        transition_backend: str | None = None
        calls = 0
        try:
            mechanics_cfg = caller.coerce_config(cfg)
            node = caller.begin(caller.coerce_state(state, mechanics_cfg))
        except BaseException as exc:
            certificate = self._certificate(rows=len(rows), columns=len(columns), evaluated=0,
                                            finite_cells=True, matrix_complete=False, solver_complete=False,
                                            deadline_hit=getattr(exc, "_terminal_deadline", False), calls=0,
                                            backend=caller.backend, matrix=matrix,
                                            reason="begin-failed:" + type(exc).__name__)
            return MatrixDecision(safe, False, certificate, None, rows, columns, certificate.reason)

        for row_action in rows.actions:
            current_row: list[float] = []
            matrix.append(current_row)
            for column_action in columns.actions:
                if _deadline_expired(deadline):
                    certificate = self._certificate(rows=len(rows), columns=len(columns), evaluated=calls,
                                                    finite_cells=True, matrix_complete=False, solver_complete=False,
                                                    deadline_hit=True, calls=calls,
                                                    backend=transition_backend or caller.backend,
                                                    matrix=matrix, reason="deadline-during-matrix")
                    return MatrixDecision(safe, False, certificate, None, rows, columns, certificate.reason)
                try:
                    transition = caller.step_joint(node, row_action, column_action, mechanics_cfg)
                    if caller.backend_switched:
                        # Values before this cell came from a different backend.  Do not mix
                        # them into a nominally exact matrix; the safe root is the only valid
                        # response until a whole future matrix runs on one backend.
                        self._compiled_disabled_provider_ids.add(id(provider))
                        certificate = self._certificate(
                            rows=len(rows), columns=len(columns), evaluated=calls,
                            finite_cells=False, matrix_complete=False, solver_complete=False,
                            deadline_hit=False, calls=calls, backend=caller.backend,
                            matrix=matrix, reason="backend-switched-during-matrix",
                        )
                        return MatrixDecision(safe, False, certificate, None, rows, columns, certificate.reason)
                    valid_transition, transition_reason = _validate_transition(transition)
                    if not valid_transition:
                        raise ValueError(transition_reason)
                    cell_backend = str(_read(transition, "backend", default=""))
                    if transition_backend is None:
                        transition_backend = cell_backend
                    elif cell_backend != transition_backend:
                        # A provider can hide a compiled→Python circuit breaker behind
                        # its clean API.  A root matrix must still come from one exact
                        # backend, so do not retain the compiled prefix as a valid solve.
                        certificate = self._certificate(
                            rows=len(rows), columns=len(columns), evaluated=calls,
                            finite_cells=False, matrix_complete=False, solver_complete=False,
                            deadline_hit=False, calls=calls, backend=transition_backend,
                            matrix=matrix, reason="transition-backend-changed-during-matrix",
                        )
                        return MatrixDecision(safe, False, certificate, None, rows, columns,
                                              certificate.reason)
                    value = procedural_leaf(transition, cfg, state)
                    if not math.isfinite(value):
                        raise ValueError("non-finite-leaf")
                except BaseException as exc:
                    if caller.backend_switched:
                        self._compiled_disabled_provider_ids.add(id(provider))
                    certificate = self._certificate(
                        rows=len(rows), columns=len(columns), evaluated=calls,
                        finite_cells=False, matrix_complete=False, solver_complete=False,
                        deadline_hit=getattr(exc, "_terminal_deadline", False), calls=calls,
                        backend=transition_backend or caller.backend, matrix=matrix,
                        reason="joint-transition-failed:" + type(exc).__name__,
                    )
                    return MatrixDecision(safe, False, certificate, None, rows, columns, certificate.reason)
                current_row.append(value)
                calls += 1

        solver_limits = {"iterations": self.solver_iterations, "deadline": deadline}
        try:
            if self.solver is None:
                solved = _solve_core_root_matrix(
                    matrix, solver_limits, rows.actions, columns.actions,
                )
            else:
                solved = self.solver(matrix, solver_limits)
        except BaseException as exc:
            certificate = self._certificate(rows=len(rows), columns=len(columns), evaluated=calls,
                                            finite_cells=True, matrix_complete=True, solver_complete=False,
                                            deadline_hit=getattr(exc, "_terminal_deadline", False), calls=calls,
                                            backend=transition_backend or caller.backend, matrix=matrix,
                                            reason="solver-failed:" + type(exc).__name__)
            return MatrixDecision(safe, False, certificate, None, rows, columns, certificate.reason)
        solver_valid, solver_reason = _validate_solver_result(solved, matrix, calls, self.solver_iterations)
        certificate = self._certificate(rows=len(rows), columns=len(columns), evaluated=calls,
                                        finite_cells=True, matrix_complete=True,
                                        solver_complete=solver_valid,
                                        deadline_hit=_deadline_expired(deadline), calls=calls,
                                        backend=transition_backend or caller.backend, matrix=matrix,
                                        reason="complete" if solver_valid else "solver-invalid:" + solver_reason)
        if not certificate.accepted:
            return MatrixDecision(safe, False, certificate, solved, rows, columns, certificate.reason)

        index = int(solved.selected_row) if actor == 1 else int(solved.selected_col)
        support = rows.actions if actor == 1 else columns.actions
        if not (0 <= index < len(support)):
            rejected = self._certificate(rows=len(rows), columns=len(columns), evaluated=calls,
                                         finite_cells=True, matrix_complete=True, solver_complete=False,
                                         deadline_hit=False, calls=calls,
                                         backend=transition_backend or caller.backend, matrix=matrix,
                                         reason="solver-index-invalid")
            return MatrixDecision(safe, False, rejected, solved, rows, columns, rejected.reason)
        return MatrixDecision(support[index], True, certificate, solved, rows, columns, "complete")
