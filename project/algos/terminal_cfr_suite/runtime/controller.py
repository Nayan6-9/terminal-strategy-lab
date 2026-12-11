"""Safe runtime consumption for the restricted Terminal CFR suite.

The two modes intentionally remain separate:

* ``full_tree_cfr_plus`` is synchronous full-tree CFR+ over every reachable
  joint-action cell in the configured restricted horizon;
* ``external_sampling_mccfr`` alternates a seeded traverser, enumerates that
  traverser's actions, and samples opponent/chance paths.

Neither mode is described as a full-game solver.  A result is consumable only
with a completed certificate; otherwise the public, deterministic safe action
is returned.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import time
from typing import Any, Mapping

from ..core.game import FullAction, PublicState, SimultaneousTerminalGame, candidate_to_game_action
from ..core.candidates import generate_candidates
from ..core.solvers import ExternalSamplingMCCFR, SolveLimits, select_action, solve_restricted_game


FULL_TREE_CFR_PLUS = "full_tree_cfr_plus"
EXTERNAL_SAMPLING_MCCFR = "external_sampling_mccfr"
_MODES = frozenset((FULL_TREE_CFR_PLUS, EXTERNAL_SAMPLING_MCCFR))


@dataclass(frozen=True)
class CFRRuntimeSettings:
    """Explicit algorithm/runtime budgets read from a caller-owned mapping."""

    mode: str
    horizon: int
    support_width: int
    iteration_budget: int
    simulator_call_budget: int
    seed: int
    solver_soft_fraction: float

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "CFRRuntimeSettings":
        if not isinstance(value, Mapping):
            raise TypeError("terminal CFR settings must be a mapping")
        mode = str(value.get("mode", "")).strip().lower()
        if mode not in _MODES:
            raise ValueError("mode must be full_tree_cfr_plus or external_sampling_mccfr")
        horizon = _positive_int(value, "horizon")
        width = _positive_int(value, "support_width")
        iterations = _positive_int(value, "iteration_budget")
        calls = _positive_int(value, "simulator_call_budget")
        seed = _integer(value, "seed")
        fraction = _finite_fraction(value, "solver_soft_fraction")
        return cls(mode, horizon, width, iterations, calls, seed, fraction)


@dataclass(frozen=True)
class CompletionCertificate:
    """Bounded-search publication record; incomplete certificates cannot select."""

    mode: str
    complete: bool
    termination: str
    horizon: int
    requested_support_width: int
    p1_support_size: int
    p2_support_size: int
    iteration_budget: int
    iterations: int
    simulator_call_budget: int
    simulator_calls: int
    seed: int
    soft_limit_seconds: float
    hard_limit_seconds: float
    selected_action_id: str | None
    fallback_reason: str | None = None

    @property
    def accepted(self) -> bool:
        return self.complete and self.fallback_reason is None and self.selected_action_id is not None


@dataclass(frozen=True)
class RuntimeDecision:
    action: FullAction
    certificate: CompletionCertificate
    strategy: Mapping[bytes, float]


class TerminalCFRRuntime:
    """Construct, solve, certify, and consume one restricted public game."""

    def __init__(self, settings: CFRRuntimeSettings, *, clock: Any = time.monotonic) -> None:
        self.settings = settings
        self.clock = clock

    def plan(self, state: PublicState, player: int, cfg: Mapping[str, Any]) -> RuntimeDecision:
        if int(player) not in (1, 2):
            raise ValueError("player must be 1 or 2")
        safe = _safe_action(state, int(player), cfg, self.settings.support_width)
        try:
            soft_s, hard_s = _timing_bounds(cfg)
            turn_seed = _turn_seed(self.settings.seed, state, int(player))
            deadline = float(self.clock()) + soft_s * self.settings.solver_soft_fraction
            game = SimultaneousTerminalGame(
                state, cfg, horizon=self.settings.horizon, support_width=self.settings.support_width,
                candidate_deadline=deadline,
            )
            root = game.begin()
            safe = game.safe_action(root, int(player))
            limits = SolveLimits(
                max_iterations=self.settings.iteration_budget,
                max_simulator_calls=self.settings.simulator_call_budget,
                deadline=deadline,
                seed=turn_seed,
                safe_action=safe,
                cfg=cfg,
                variant="cfr+",
                method="cfr+",
                target_depth=self.settings.horizon,
                selection="argmax",
                clock=self.clock,
            )
            if self.settings.mode == FULL_TREE_CFR_PLUS:
                return self._run_full_tree(game, root, int(player), safe, limits, soft_s, hard_s)
            return self._run_external_sampling(game, root, int(player), safe, limits, soft_s, hard_s)
        except Exception as exc:
            return _fallback_decision(
                safe, self.settings, _turn_seed(self.settings.seed, state, int(player)),
                locals().get("soft_s", 0.0), locals().get("hard_s", 0.0),
                reason="runtime-" + type(exc).__name__, p1_support_size=0, p2_support_size=0,
            )

    def _run_full_tree(
        self,
        game: SimultaneousTerminalGame,
        root: str,
        player: int,
        safe: FullAction,
        limits: SolveLimits,
        soft_s: float,
        hard_s: float,
    ) -> RuntimeDecision:
        result = solve_restricted_game(game, limits)
        strategy = result.p1_strategy if player == 1 else result.p2_strategy
        return self._certified_or_fallback(
            game, root, player, safe, strategy, result.complete, result.termination,
            result.iterations, result.simulator_calls, limits, soft_s, hard_s,
        )

    def _run_external_sampling(
        self,
        game: SimultaneousTerminalGame,
        root: str,
        player: int,
        safe: FullAction,
        limits: SolveLimits,
        soft_s: float,
        hard_s: float,
    ) -> RuntimeDecision:
        solver = ExternalSamplingMCCFR(game, seed=limits.seed, limits=limits)
        result = solver.run(self.settings.iteration_budget)
        strategy = result.root_p1_strategy if player == 1 else result.root_p2_strategy
        return self._certified_or_fallback(
            game, root, player, safe, strategy, result.complete, result.termination,
            result.iterations, result.simulator_calls, limits, soft_s, hard_s,
        )

    def _certified_or_fallback(
        self,
        game: SimultaneousTerminalGame,
        root: str,
        player: int,
        safe: FullAction,
        strategy: Mapping[bytes, float],
        complete: bool,
        termination: str,
        iterations: int,
        simulator_calls: int,
        limits: SolveLimits,
        soft_s: float,
        hard_s: float,
    ) -> RuntimeDecision:
        own_records = game.action_records(root, player)
        other_records = game.action_records(root, 3 - player)
        selected = select_action(strategy, seed=limits.seed, selection="argmax") if complete else None
        by_id = {record.action_id: record.action for record in own_records}
        action = by_id.get(selected) if selected is not None else None
        if action is None:
            return _fallback_decision(
                safe, self.settings, limits.seed, soft_s, hard_s,
                reason="solver-" + str(termination), p1_support_size=(len(own_records) if player == 1 else len(other_records)),
                p2_support_size=(len(other_records) if player == 1 else len(own_records)),
                iterations=iterations, simulator_calls=simulator_calls,
            )
        certificate = CompletionCertificate(
            mode=self.settings.mode, complete=True, termination=str(termination),
            horizon=self.settings.horizon, requested_support_width=self.settings.support_width,
            p1_support_size=(len(own_records) if player == 1 else len(other_records)),
            p2_support_size=(len(other_records) if player == 1 else len(own_records)),
            iteration_budget=self.settings.iteration_budget, iterations=int(iterations),
            simulator_call_budget=self.settings.simulator_call_budget, simulator_calls=int(simulator_calls),
            seed=limits.seed, soft_limit_seconds=soft_s, hard_limit_seconds=hard_s,
            selected_action_id=selected.hex(), fallback_reason=None,
        )
        return RuntimeDecision(action=action, certificate=certificate, strategy=dict(strategy))


def _safe_action(state: PublicState, player: int, cfg: Mapping[str, Any], width: int) -> FullAction:
    try:
        candidates = generate_candidates(state, player, cfg, width=width, deadline=None)
        return candidate_to_game_action(candidates.safe_action, player)
    except Exception:
        return FullAction.hold()


def _fallback_decision(
    action: FullAction,
    settings: CFRRuntimeSettings,
    seed: int,
    soft_s: float,
    hard_s: float,
    *,
    reason: str,
    p1_support_size: int,
    p2_support_size: int,
    iterations: int = 0,
    simulator_calls: int = 0,
) -> RuntimeDecision:
    certificate = CompletionCertificate(
        mode=settings.mode, complete=False, termination=reason,
        horizon=settings.horizon, requested_support_width=settings.support_width,
        p1_support_size=p1_support_size, p2_support_size=p2_support_size,
        iteration_budget=settings.iteration_budget, iterations=int(iterations),
        simulator_call_budget=settings.simulator_call_budget, simulator_calls=int(simulator_calls),
        seed=int(seed), soft_limit_seconds=soft_s, hard_limit_seconds=hard_s,
        selected_action_id=None, fallback_reason=reason,
    )
    return RuntimeDecision(action=action, certificate=certificate, strategy={})


def _timing_bounds(cfg: Mapping[str, Any]) -> tuple[float, float]:
    timing = cfg.get("timingAndReplay", {}) if isinstance(cfg, Mapping) else {}
    if not isinstance(timing, Mapping):
        raise ValueError("cfg.timingAndReplay is required")
    soft_ms = _finite_positive(timing.get("waitTimeBotSoft"), "waitTimeBotSoft")
    hard_ms = _finite_positive(timing.get("waitTimeBotMax"), "waitTimeBotMax")
    if hard_ms <= soft_ms:
        raise ValueError("hard time limit must exceed soft time limit")
    return soft_ms / 1000.0, hard_ms / 1000.0


def _turn_seed(seed: int, state: PublicState, player: int) -> int:
    # Never use Python's process-randomized hash().
    return int(seed) ^ int(state.stable_hash()[:16], 16) ^ int(player)


def _positive_int(values: Mapping[str, Any], key: str) -> int:
    value = _integer(values, key)
    if value <= 0:
        raise ValueError("%s must be positive" % key)
    return value


def _integer(values: Mapping[str, Any], key: str) -> int:
    try:
        value = int(values[key])
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ValueError("%s must be an integer" % key) from exc
    return value


def _finite_fraction(values: Mapping[str, Any], key: str) -> float:
    try:
        value = float(values[key])
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ValueError("%s must be a finite fraction" % key) from exc
    if not math.isfinite(value) or value <= 0.0 or value > 1.0:
        raise ValueError("%s must be in (0, 1]" % key)
    return value


def _finite_positive(value: Any, key: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("cfg.%s must be finite and positive" % key) from exc
    if not math.isfinite(number) or number <= 0.0:
        raise ValueError("cfg.%s must be finite and positive" % key)
    return number


__all__ = [
    "CFRRuntimeSettings", "CompletionCertificate", "RuntimeDecision", "TerminalCFRRuntime",
    "EXTERNAL_SAMPLING_MCCFR", "FULL_TREE_CFR_PLUS",
]
