"""Explicit terminal-utility policies.

The default intentionally does not invent a winner for an equal-HP terminal.
Callers can opt into a documented rule for a verified engine build, or provide
their own event-authoritative metric cascade.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any, Mapping, Protocol

from .model import PublicState


@dataclass(frozen=True, slots=True)
class TerminalResolution:
    is_terminal: bool
    utility_p1: float | None
    complete: bool
    reason: str | None = None


class TerminalPolicy(Protocol):
    def resolve(
        self,
        state: PublicState,
        *,
        turn_cap: int | None = None,
        context: Mapping[str, Any] | None = None,
    ) -> TerminalResolution:
        ...


@dataclass(frozen=True, slots=True)
class NoGuessTerminalPolicy:
    """Resolve proven HP terminals and expose unresolved cap ties honestly."""

    # The supplied evidence establishes HP depletion, not a simultaneous-KO
    # adjudication rule.  Keep the default honest; a tournament authority may
    # explicitly opt into a draw through this field.
    draw_on_double_ko: bool = False

    def resolve(
        self,
        state: PublicState,
        *,
        turn_cap: int | None = None,
        context: Mapping[str, Any] | None = None,
    ) -> TerminalResolution:
        p1_dead, p2_dead = state.p1.hp <= 0.0, state.p2.hp <= 0.0
        if p1_dead and p2_dead:
            if self.draw_on_double_ko:
                return TerminalResolution(True, 0.0, True, "double_ko_draw")
            return TerminalResolution(True, None, False, "double_ko_policy_required")
        if p1_dead:
            return TerminalResolution(True, -1.0, True, "p1_hp_depleted")
        if p2_dead:
            return TerminalResolution(True, 1.0, True, "p2_hp_depleted")
        if turn_cap is None or state.turn < int(turn_cap):
            return TerminalResolution(False, None, True, None)
        if state.p1.hp > state.p2.hp:
            return TerminalResolution(True, 1.0, True, "turn_cap_hp")
        if state.p1.hp < state.p2.hp:
            return TerminalResolution(True, -1.0, True, "turn_cap_hp")
        # Do not turn this into a draw: the supplied fixtures show a further
        # stationary-board comparison, while its complete cascade is unknown.
        return TerminalResolution(True, None, False, "turn_cap_equal_hp_tiebreak_unresolved")


@dataclass(frozen=True, slots=True)
class JavaEngineTimingTiebreakPolicy:
    """Opt into the bundled Java engine's HP/time terminal adjudication.

    ``GameMain.processEndGame`` compares HP, then each player's cumulative
    ``PlayerStats.totalTimeSpent``.  Equal totals are settled with the engine's
    unseeded ``Random.nextBoolean()``, which this deterministic mechanics core
    deliberately reports as unresolved rather than guessing.

    The supplied context must contain non-negative finite numeric values under
    ``p1_total_computation_time`` and ``p2_total_computation_time``.  The
    policy also applies the documented timing rule to a simultaneous KO.
    """

    def resolve(
        self,
        state: PublicState,
        *,
        turn_cap: int | None = None,
        context: Mapping[str, Any] | None = None,
    ) -> TerminalResolution:
        base = NoGuessTerminalPolicy().resolve(state, turn_cap=turn_cap, context=context)
        if not (
            base.is_terminal
            and not base.complete
            and base.reason in {
                "double_ko_policy_required",
                "turn_cap_equal_hp_tiebreak_unresolved",
            }
        ):
            # HP is always the primary comparator; this includes ordinary
            # depletion and unequal-HP turn-cap terminals.
            return base

        values = context or {}
        try:
            p1_time = float(values["p1_total_computation_time"])
            p2_time = float(values["p2_total_computation_time"])
        except (KeyError, TypeError, ValueError, OverflowError):
            return TerminalResolution(True, None, False, "missing_tiebreak_metric:total_computation_time")
        if (
            not math.isfinite(p1_time)
            or not math.isfinite(p2_time)
            or p1_time < 0.0
            or p2_time < 0.0
        ):
            return TerminalResolution(True, None, False, "invalid_tiebreak_metric:total_computation_time")
        if p1_time == p2_time:
            return TerminalResolution(True, None, False, "engine_random_tiebreak_unresolved")
        return TerminalResolution(
            True,
            1.0 if p1_time < p2_time else -1.0,
            True,
            "total_computation_time",
        )


@dataclass(frozen=True, slots=True)
class ExplicitLexicographicTiebreakPolicy:
    """Opt-in endgame policy driven only by caller-provided public metrics.

    ``keys`` are searched after HP equality.  A key prefixed with ``-`` means
    smaller is better (e.g. ``-total_computation_time``); otherwise larger is
    better.  Missing/non-numeric metrics leave the terminal unresolved.  This
    class is intentionally explicit rather than a claim about current rules.
    """

    keys: tuple[str, ...]
    # This remains opt-in just like ``NoGuessTerminalPolicy``.  Supplying
    # lexicographic keys authorizes only the equal-HP turn-cap cascade, not a
    # separate simultaneous-KO adjudication rule.
    double_ko_draw: bool = False

    def resolve(
        self,
        state: PublicState,
        *,
        turn_cap: int | None = None,
        context: Mapping[str, Any] | None = None,
    ) -> TerminalResolution:
        base = NoGuessTerminalPolicy(self.double_ko_draw).resolve(state, turn_cap=turn_cap, context=context)
        if not (base.is_terminal and base.reason == "turn_cap_equal_hp_tiebreak_unresolved"):
            return base
        values = context or {}
        for key_spec in self.keys:
            low_wins = key_spec.startswith("-")
            key = key_spec[1:] if low_wins else key_spec
            try:
                p1 = float(values[f"p1_{key}"])
                p2 = float(values[f"p2_{key}"])
            except (KeyError, TypeError, ValueError):
                return TerminalResolution(True, None, False, f"missing_tiebreak_metric:{key}")
            if not (math.isfinite(p1) and math.isfinite(p2)):
                return TerminalResolution(True, None, False, f"invalid_tiebreak_metric:{key}")
            if p1 == p2:
                continue
            p1_wins = p1 < p2 if low_wins else p1 > p2
            return TerminalResolution(True, 1.0 if p1_wins else -1.0, True, f"turn_cap_{key}")
        return TerminalResolution(True, None, False, "turn_cap_explicit_tiebreak_still_equal")
