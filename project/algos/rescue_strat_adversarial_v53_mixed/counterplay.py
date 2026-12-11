"""Bounded deterministic online opponent modelling and counter selection.

The live strategy owns mechanics and affordability.  This module owns only a
small public-information learner:

* :class:`WaveObservation` is compressed into an :class:`OpponentMotif`;
* :class:`CounterplayModel` learns first/second-order motif transitions;
* response outcomes attach evidence to real controller primitive IDs; and
* :meth:`CounterplayModel.rank_counter_options` combines conservative priors
  with capped, decayed evidence.

There is deliberately no simulation, RNG, wall clock, hidden engine state, or
unbounded event log here.  All coordinates supplied to this module should be
actor-bottom/canonical coordinates.  Counts, costs, MP, breaches, paths, and
damage must be public at the time the corresponding observation is recorded.
"""
from __future__ import annotations

from collections import OrderedDict, defaultdict
from dataclasses import dataclass, field
import math
from typing import Iterable, Mapping, Optional, Sequence, Tuple


REGIONAL_TURRET_RAIL = "regional_turret_rail"
INTERCEPTOR_SCREEN = "interceptor_screen"
HOLD_REARM = "hold_rearm"
SHIELDED_PROBE = "shielded_probe"
DEMO_SETTLE = "demo_settle"
SCREEN_DOOR_AVOIDANCE = "screen_door_avoidance"

RESPONSE_IDS = (
    REGIONAL_TURRET_RAIL,
    INTERCEPTOR_SCREEN,
    HOLD_REARM,
    SHIELDED_PROBE,
    DEMO_SETTLE,
    SCREEN_DOOR_AVOIDANCE,
)


def _finite(value: object, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def count_bucket(count: int) -> str:
    """Return a config-independent coarse unit-count bucket."""
    count = max(0, int(count))
    if count <= 1:
        return "single"
    if count <= 4:
        return "probe"
    if count <= 8:
        return "small"
    if count <= 15:
        return "medium"
    if count <= 23:
        return "burst"
    return "mass"


def cadence_bucket(gap: Optional[int]) -> str:
    if gap is None:
        return "first"
    gap = max(0, int(gap))
    if gap <= 1:
        return "back_to_back"
    if gap <= 3:
        return "short"
    if gap <= 6:
        return "medium"
    if gap <= 10:
        return "long"
    return "dormant"


def _cadence_window(bucket: str) -> Tuple[int, int]:
    return {
        "back_to_back": (1, 1),
        "short": (2, 3),
        "medium": (4, 6),
        "long": (7, 10),
        "dormant": (11, 20),
        "first": (1, 10),
    }.get(bucket, (1, 10))


def lane_family(point: Optional[Sequence[int]], arena_size: int = 28) -> str:
    """Compress an actor-bottom coordinate into a stable lane/depth family."""
    if point is None or len(point) != 2:
        return "unknown"
    x, y = int(point[0]), int(point[1])
    width = max(3, int(arena_size))
    third = width / 3.0
    if x < third:
        side = "left"
    elif x >= 2.0 * third:
        side = "right"
    else:
        side = "center"
    half = max(1, width // 2)
    if y <= max(1, half // 4):
        depth = "edge"
    elif y < half:
        depth = "flank"
    else:
        depth = "far"
    return side + "_" + depth


def _normalize_mix(unit_mix: Iterable[Tuple[str, int]]) -> Tuple[Tuple[str, int], ...]:
    merged = defaultdict(int)
    for name, count in unit_mix:
        clean = str(name).strip().lower() or "unknown"
        merged[clean] += max(0, int(count))
    return tuple(sorted((name, count) for name, count in merged.items() if count > 0))


@dataclass(frozen=True)
class WaveObservation:
    """One completed public enemy wave.

    ``unit_mix`` contains semantic or config shorthand names and counts.
    ``wave_cost`` is the public MP cost of the wave, if known.  ``path`` and
    ``corridor_family`` are optional; a breach exit or final observed move is a
    suitable public corridor signal.
    """

    turn: int
    unit_mix: Tuple[Tuple[str, int], ...]
    spawn: Optional[Tuple[int, int]] = None
    path: Tuple[Tuple[int, int], ...] = ()
    corridor_family: Optional[str] = None
    opponent_mp_before: Optional[float] = None
    wave_cost: Optional[float] = None
    breaches: int = 0
    structure_damage: float = 0.0
    arena_size: int = 28

    @classmethod
    def create(
        cls,
        turn: int,
        unit_mix: Mapping[str, int] | Iterable[Tuple[str, int]],
        **kwargs: object,
    ) -> "WaveObservation":
        rows = unit_mix.items() if isinstance(unit_mix, Mapping) else unit_mix
        return cls(turn=int(turn), unit_mix=_normalize_mix(rows), **kwargs)


@dataclass(frozen=True, order=True)
class OpponentMotif:
    """Compressed bounded-memory key for an observed opponent wave."""

    primary_type: str
    unit_mix: Tuple[Tuple[str, str], ...]
    spawn_family: str
    corridor_family: str
    count_bucket: str
    cadence_bucket: str
    bank_context: str
    impact_bucket: str

    def target(self) -> "TransitionTarget":
        return TransitionTarget(
            spawn_family=self.spawn_family,
            corridor_family=self.corridor_family,
            primary_type=self.primary_type,
            count_bucket=self.count_bucket,
            cadence_bucket=self.cadence_bucket,
        )


@dataclass(frozen=True, order=True)
class TransitionTarget:
    spawn_family: str
    corridor_family: str
    primary_type: str
    count_bucket: str
    cadence_bucket: str


@dataclass(frozen=True)
class PredictedAlternative:
    target: TransitionTarget
    probability: float
    evidence: float


@dataclass(frozen=True)
class TransitionPrediction:
    predicted_turn: Optional[int]
    turn_window: Tuple[int, int]
    spawn_family: str
    corridor_family: str
    primary_type: str
    count_bucket: str
    cadence_bucket: str
    confidence: float
    evidence: float
    order: int
    lane_switch_uncertainty: float
    alternatives: Tuple[PredictedAlternative, ...]
    explanation: str


@dataclass(frozen=True)
class CounterContext:
    """Public, normalized context used to rank already-affordable responses."""

    motif: Optional[OpponentMotif] = None
    prediction: Optional[TransitionPrediction] = None
    imminent: bool = False
    bank_armed: bool = False
    screen_door_risk: bool = False
    offense_stalled: bool = False
    lane_switch_uncertainty: Optional[float] = None


@dataclass(frozen=True)
class CounterOption:
    response_id: str
    score: float
    confidence: float
    evidence: float
    explanation: str
    average_public_cost: Tuple[Tuple[str, float], ...] = ()


@dataclass
class _DecayedWeight:
    weight: float = 0.0
    gap_weighted_sum: float = 0.0
    last_step: int = 0

    def decay_to(self, step: int, decay: float) -> None:
        elapsed = max(0, int(step) - int(self.last_step))
        if elapsed:
            factor = decay ** elapsed
            self.weight *= factor
            self.gap_weighted_sum *= factor
            self.last_step = int(step)

    def add(self, step: int, decay: float, weight: float, gap: int = 0) -> None:
        self.decay_to(step, decay)
        self.weight += weight
        self.gap_weighted_sum += weight * max(0, int(gap))


@dataclass
class _ResponseWeight:
    evidence: float = 0.0
    successes: float = 0.0
    breaches: float = 0.0
    route_changes: float = 0.0
    costs: dict[str, float] = field(default_factory=dict)
    last_step: int = 0

    def decay_to(self, step: int, decay: float) -> None:
        elapsed = max(0, int(step) - int(self.last_step))
        if not elapsed:
            return
        factor = decay ** elapsed
        self.evidence *= factor
        self.successes *= factor
        self.breaches *= factor
        self.route_changes *= factor
        self.costs = {key: value * factor for key, value in self.costs.items()}
        self.last_step = int(step)

    def add(
        self,
        step: int,
        decay: float,
        succeeded: bool,
        breaches: int,
        route_changed: bool,
        public_cost: Mapping[str, float],
        weight: float,
    ) -> None:
        self.decay_to(step, decay)
        self.evidence += weight
        self.successes += weight * int(bool(succeeded))
        # One pathological sample must not dominate later ranking.
        self.breaches += weight * min(24.0, max(0.0, _finite(breaches)))
        self.route_changes += weight * int(bool(route_changed))
        for key, value in sorted(public_cost.items())[:4]:
            clean = str(key).strip().lower()[:24] or "resource"
            if clean not in self.costs and len(self.costs) >= 4:
                continue
            amount = min(1_000_000.0, max(0.0, _finite(value)))
            self.costs[clean] = self.costs.get(clean, 0.0) + weight * amount


class CounterplayModel:
    """Small online motif predictor and response-outcome learner."""

    def __init__(
        self,
        *,
        max_motifs: int = 64,
        max_transitions: int = 256,
        max_response_entries: int = 192,
        decay: float = 0.94,
        min_transition_observations: float = 2.0,
        order2_min_observations: float = 4.0,
        min_response_observations: float = 2.0,
        max_learned_influence: float = 0.55,
    ) -> None:
        if min(max_motifs, max_transitions, max_response_entries) <= 0:
            raise ValueError("memory bounds must be positive")
        if not 0.0 < decay <= 1.0:
            raise ValueError("decay must be in (0, 1]")
        self.max_motifs = int(max_motifs)
        self.max_transitions = int(max_transitions)
        self.max_response_entries = int(max_response_entries)
        self.decay = float(decay)
        self.min_transition_observations = max(1.0, float(min_transition_observations))
        self.order2_min_observations = max(
            self.min_transition_observations, float(order2_min_observations))
        self.min_response_observations = max(1.0, float(min_response_observations))
        self.max_learned_influence = min(0.8, max(0.0, float(max_learned_influence)))

        self._step = 0
        self._last_turn: Optional[int] = None
        self._history: Tuple[OpponentMotif, ...] = ()
        self._motifs: OrderedDict[OpponentMotif, _DecayedWeight] = OrderedDict()
        self._transitions: OrderedDict[
            Tuple[int, Tuple[OpponentMotif, ...], TransitionTarget], _DecayedWeight
        ] = OrderedDict()
        self._responses: OrderedDict[
            Tuple[OpponentMotif, str], _ResponseWeight
        ] = OrderedDict()

    @property
    def last_motif(self) -> Optional[OpponentMotif]:
        return self._history[-1] if self._history else None

    def encode(self, observation: WaveObservation) -> OpponentMotif:
        mix = _normalize_mix(observation.unit_mix)
        total = sum(count for _name, count in mix)
        primary = min(
            mix,
            key=lambda row: (-row[1], row[0]),
            default=("unknown", 0),
        )[0]
        spawn_family = lane_family(observation.spawn, observation.arena_size)
        if observation.corridor_family:
            corridor = str(observation.corridor_family).strip().lower()
        elif observation.path:
            corridor = lane_family(observation.path[-1], observation.arena_size)
        else:
            corridor = spawn_family
        gap = None if self._last_turn is None else max(0, int(observation.turn) - self._last_turn)

        mp = observation.opponent_mp_before
        cost = observation.wave_cost
        if mp is not None and cost is not None and _finite(cost) > 0.0:
            ratio = max(0.0, _finite(mp)) / _finite(cost)
            if ratio >= 1.5:
                bank = "banked_burst"
            elif ratio <= 1.15:
                bank = "all_in"
            else:
                bank = "funded"
        elif total >= 16:
            bank = "burst_unknown_bank"
        else:
            bank = "unknown_bank"

        breaches = max(0, int(observation.breaches))
        damaged = _finite(observation.structure_damage) > 0.0
        if breaches == 0:
            impact = "attrition" if damaged else "held"
        elif breaches * 5 <= max(1, total):
            impact = "leak_damage" if damaged else "leak"
        else:
            impact = "breach_damage" if damaged else "breach"

        return OpponentMotif(
            primary_type=primary,
            unit_mix=tuple((name, count_bucket(count)) for name, count in mix),
            spawn_family=spawn_family,
            corridor_family=corridor or "unknown",
            count_bucket=count_bucket(total),
            cadence_bucket=cadence_bucket(gap),
            bank_context=bank,
            impact_bucket=impact,
        )

    def observe_wave(self, observation: WaveObservation, *, weight: float = 1.0) -> OpponentMotif:
        motif = self.encode(observation)
        self.observe_motif(motif, turn=observation.turn, weight=weight)
        return motif

    def observe_motif(self, motif: OpponentMotif, *, turn: int, weight: float = 1.0) -> None:
        """Observe a completed motif; caller must invoke this after prediction."""
        self._step += 1
        clean_weight = min(1.0, max(0.0, _finite(weight)))
        if clean_weight <= 0.0:
            return
        turn = int(turn)
        gap = 0 if self._last_turn is None else max(0, turn - self._last_turn)

        stat = self._motifs.pop(motif, _DecayedWeight(last_step=self._step))
        stat.add(self._step, self.decay, clean_weight)
        self._motifs[motif] = stat
        while len(self._motifs) > self.max_motifs:
            self._motifs.popitem(last=False)

        if self._history:
            self._add_transition(1, self._history[-1:], motif.target(), gap, clean_weight)
        if len(self._history) >= 2:
            self._add_transition(2, self._history[-2:], motif.target(), gap, clean_weight)

        self._history = (self._history + (motif,))[-2:]
        self._last_turn = turn

    def _add_transition(
        self,
        order: int,
        context: Tuple[OpponentMotif, ...],
        target: TransitionTarget,
        gap: int,
        weight: float,
    ) -> None:
        key = (int(order), tuple(context), target)
        stat = self._transitions.pop(key, _DecayedWeight(last_step=self._step))
        stat.add(self._step, self.decay, weight, gap)
        self._transitions[key] = stat
        while len(self._transitions) > self.max_transitions:
            self._transitions.popitem(last=False)

    def _distribution(
        self, order: int, context: Tuple[OpponentMotif, ...]
    ) -> list[Tuple[TransitionTarget, float, float]]:
        rows = []
        for key, stat in list(self._transitions.items()):
            row_order, row_context, target = key
            if row_order != order or row_context != context:
                continue
            stat.decay_to(self._step, self.decay)
            if stat.weight > 1e-9:
                rows.append((target, stat.weight, stat.gap_weighted_sum))
                self._transitions.move_to_end(key)
        return rows

    def predict_next(self, *, current_turn: Optional[int] = None) -> Optional[TransitionPrediction]:
        if not self._history:
            return None
        order = 1
        context = self._history[-1:]
        rows = self._distribution(order, context)
        evidence = sum(row[1] for row in rows)
        if len(self._history) >= 2:
            order2_context = self._history[-2:]
            order2_rows = self._distribution(2, order2_context)
            order2_evidence = sum(row[1] for row in order2_rows)
            if order2_evidence >= self.order2_min_observations:
                order, context, rows, evidence = 2, order2_context, order2_rows, order2_evidence
        if not rows or evidence <= 1e-9:
            return None

        rows.sort(key=lambda row: (-row[1], row[0]))
        best_target, best_weight, best_gap_sum = rows[0]
        raw_probability = best_weight / evidence
        lane_weights = defaultdict(float)
        for target, weight, _gap_sum in rows:
            lane_weights[target.corridor_family] += weight
        lane_certainty = max(lane_weights.values(), default=0.0) / evidence
        lane_uncertainty = min(1.0, max(0.0, 1.0 - lane_certainty))
        evidence_factor = min(1.0, evidence / (self.min_transition_observations + 2.0))
        confidence = raw_probability * evidence_factor * (0.5 + 0.5 * lane_certainty)

        mean_gap = best_gap_sum / best_weight if best_weight > 1e-9 else 0.0
        if mean_gap <= 0.0:
            low_gap, high_gap = _cadence_window(best_target.cadence_bucket)
            mean_gap = (low_gap + high_gap) / 2.0
        # The expected turn is anchored to the last observed wave.  An as-of
        # turn later than that does not move a missed prediction into the future.
        base_turn = self._last_turn
        predicted_turn = None if base_turn is None else base_turn + max(1, int(round(mean_gap)))
        low_gap, high_gap = _cadence_window(best_target.cadence_bucket)
        window = (
            0 if base_turn is None else base_turn + low_gap,
            0 if base_turn is None else base_turn + high_gap,
        )
        alternatives = tuple(
            PredictedAlternative(target, weight / evidence, weight)
            for target, weight, _gap_sum in rows[:5]
        )
        maturity = "mature" if evidence >= self.min_transition_observations else "thin"
        overdue = (
            current_turn is not None and predicted_turn is not None
            and int(current_turn) > predicted_turn)
        explanation = (
            f"order-{order} {maturity} evidence={evidence:.2f}; "
            f"top={raw_probability:.3f}; lane-switch-uncertainty={lane_uncertainty:.3f}; "
            f"overdue={str(overdue).lower()}"
        )
        return TransitionPrediction(
            predicted_turn=predicted_turn,
            turn_window=window,
            spawn_family=best_target.spawn_family,
            corridor_family=best_target.corridor_family,
            primary_type=best_target.primary_type,
            count_bucket=best_target.count_bucket,
            cadence_bucket=best_target.cadence_bucket,
            confidence=round(confidence, 9),
            evidence=round(evidence, 9),
            order=order,
            lane_switch_uncertainty=round(lane_uncertainty, 9),
            alternatives=alternatives,
            explanation=explanation,
        )

    def record_response_outcome(
        self,
        motif: OpponentMotif,
        response_id: str,
        *,
        public_cost: Optional[Mapping[str, float]] = None,
        subsequent_breaches: int = 0,
        route_changed: bool = False,
        succeeded: bool,
        weight: float = 1.0,
    ) -> None:
        if response_id not in RESPONSE_IDS:
            raise ValueError("unknown response_id: " + str(response_id))
        clean_weight = min(1.0, max(0.0, _finite(weight)))
        if clean_weight <= 0.0:
            return
        key = (motif, response_id)
        stat = self._responses.pop(key, _ResponseWeight(last_step=self._step))
        stat.add(
            self._step,
            self.decay,
            succeeded=bool(succeeded),
            breaches=max(0, int(subsequent_breaches)),
            route_changed=bool(route_changed),
            public_cost=public_cost or {},
            weight=clean_weight,
        )
        self._responses[key] = stat
        while len(self._responses) > self.max_response_entries:
            self._responses.popitem(last=False)

    def _response_prior(self, response_id: str, context: CounterContext, lane_risk: float) -> float:
        imminent = float(bool(context.imminent))
        bank = float(bool(context.bank_armed))
        screen = float(bool(context.screen_door_risk))
        stalled = float(bool(context.offense_stalled))
        if response_id == HOLD_REARM:
            return 0.20 + 0.24 * lane_risk - 0.12 * imminent
        if response_id == REGIONAL_TURRET_RAIL:
            return 0.16 + 0.19 * imminent + 0.10 * bank + 0.05 * lane_risk
        if response_id == INTERCEPTOR_SCREEN:
            return 0.08 + 0.27 * imminent + 0.08 * bank - 0.12 * lane_risk
        if response_id == SCREEN_DOOR_AVOIDANCE:
            return 0.06 + 0.38 * screen + 0.08 * lane_risk
        if response_id == SHIELDED_PROBE:
            return 0.01 + 0.24 * stalled - 0.10 * imminent - 0.05 * screen
        if response_id == DEMO_SETTLE:
            return -0.02 + 0.19 * stalled - 0.07 * imminent - 0.06 * screen
        return 0.0

    def rank_counter_options(
        self,
        available_ids: Iterable[str],
        context: Optional[CounterContext] = None,
    ) -> Tuple[CounterOption, ...]:
        """Rank affordable controller primitives without inventing actions.

        Thin response evidence contributes zero learned influence.  This makes
        the deterministic context prior the safe fallback and prevents a lone
        poisoned sample from selecting an expensive counter.
        """
        context = context or CounterContext()
        available = tuple(dict.fromkeys(str(row) for row in available_ids))
        unknown = sorted(set(available) - set(RESPONSE_IDS))
        if unknown:
            raise ValueError("unknown response IDs: " + ", ".join(unknown))
        prediction = context.prediction
        lane_risk = context.lane_switch_uncertainty
        if lane_risk is None:
            lane_risk = prediction.lane_switch_uncertainty if prediction else 0.5
        lane_risk = min(1.0, max(0.0, _finite(lane_risk, 0.5)))
        motif = context.motif or self.last_motif

        ranked = []
        for response_id in available:
            prior = self._response_prior(response_id, context, lane_risk)
            evidence = successes = avg_breaches = route_rate = 0.0
            average_cost: Tuple[Tuple[str, float], ...] = ()
            learned = 0.0
            stat = self._responses.get((motif, response_id)) if motif is not None else None
            if stat is not None:
                stat.decay_to(self._step, self.decay)
                evidence = stat.evidence
                if evidence > 1e-9:
                    successes = stat.successes / evidence
                    avg_breaches = stat.breaches / evidence
                    route_rate = stat.route_changes / evidence
                    average_cost = tuple(
                        sorted((key, value / evidence) for key, value in stat.costs.items())
                    )
                self._responses.move_to_end((motif, response_id))
            mature = evidence >= self.min_response_observations
            if mature:
                posterior_success = (stat.successes + 1.0) / (evidence + 2.0)  # type: ignore[union-attr]
                breach_quality = 1.0 / (1.0 + avg_breaches)
                quality = 0.72 * posterior_success + 0.28 * breach_quality
                maturity = evidence / (evidence + self.min_response_observations)
                learned = (quality - 0.5) * 2.0 * self.max_learned_influence * maturity
                # Lane-local counters lose some authority when observed routes switch.
                if response_id in (REGIONAL_TURRET_RAIL, INTERCEPTOR_SCREEN):
                    learned -= self.max_learned_influence * 0.20 * max(lane_risk, route_rate)
            prediction_confidence = prediction.confidence if prediction else 0.0
            confidence = max(prediction_confidence, min(1.0, evidence / (evidence + 3.0)))
            score = prior + learned
            evidence_label = (
                f"learned n={evidence:.2f} success={successes:.3f} "
                f"breaches={avg_breaches:.3f}"
                if mature else f"safe-prior; thin response evidence n={evidence:.2f}"
            )
            explanation = (
                f"prior={prior:.3f}; learned={learned:.3f}; {evidence_label}; "
                f"lane-switch-uncertainty={lane_risk:.3f}"
            )
            ranked.append(CounterOption(
                response_id=response_id,
                score=round(score, 9),
                confidence=round(confidence, 9),
                evidence=round(evidence, 9),
                explanation=explanation,
                average_public_cost=average_cost,
            ))
        ranked.sort(key=lambda row: (-row.score, -row.confidence, row.response_id))
        return tuple(ranked)

    def snapshot(self) -> dict[str, object]:
        """Return bounded diagnostics without exposing mutable internal state."""
        return {
            "step": self._step,
            "last_turn": self._last_turn,
            "motifs": len(self._motifs),
            "transitions": len(self._transitions),
            "response_entries": len(self._responses),
            "bounds": {
                "motifs": self.max_motifs,
                "transitions": self.max_transitions,
                "response_entries": self.max_response_entries,
            },
            "history_length": len(self._history),
        }


__all__ = [
    "CounterContext",
    "CounterOption",
    "CounterplayModel",
    "DEMO_SETTLE",
    "HOLD_REARM",
    "INTERCEPTOR_SCREEN",
    "OpponentMotif",
    "PredictedAlternative",
    "REGIONAL_TURRET_RAIL",
    "RESPONSE_IDS",
    "SCREEN_DOOR_AVOIDANCE",
    "SHIELDED_PROBE",
    "TransitionPrediction",
    "TransitionTarget",
    "WaveObservation",
    "cadence_bucket",
    "count_bucket",
    "lane_family",
]
