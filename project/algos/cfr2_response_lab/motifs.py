"""Compact opponent-fingerprint schema and deterministic response routing."""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

LANES = ("left", "center_left", "center_right", "right")


@dataclass(frozen=True)
class MotifState:
    """Features a neural/Bayesian model may emit after observing a capture.

    Values are deliberately coarse and bounded.  They describe evidence, not actions.  Inference
    belongs upstream; the response lab only consumes this stable contract.
    """

    dense_turret_carpet: float = 0.0
    lane_blocked: float = 0.0
    repeated_lane: str | None = None
    repeated_wave_count: int = 0
    adjacent_center_split: float = 0.0
    demolisher_pressure: float = 0.0
    interceptor_pressure: float = 0.0
    banked_mp: float = 0.0
    sacrificial_targeting: float = 0.0
    turn: int = 0

    def __post_init__(self):
        for key in (
            "dense_turret_carpet", "lane_blocked", "adjacent_center_split",
            "demolisher_pressure", "interceptor_pressure", "banked_mp",
            "sacrificial_targeting",
        ):
            value = float(getattr(self, key))
            object.__setattr__(self, key, max(0.0, min(1.0, value)))
        if self.repeated_lane not in (None, *LANES):
            raise ValueError(f"repeated_lane must be one of {LANES} or None")
        object.__setattr__(self, "repeated_wave_count", max(0, int(self.repeated_wave_count)))
        object.__setattr__(self, "turn", max(0, int(self.turn)))

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | None) -> "MotifState":
        raw = raw or {}
        allowed = {f.name for f in cls.__dataclass_fields__.values()}
        return cls(**{k: v for k, v in raw.items() if k in allowed})

    def to_dict(self) -> dict[str, Any]:
        return {
            "dense_turret_carpet": self.dense_turret_carpet,
            "lane_blocked": self.lane_blocked,
            "repeated_lane": self.repeated_lane,
            "repeated_wave_count": self.repeated_wave_count,
            "adjacent_center_split": self.adjacent_center_split,
            "demolisher_pressure": self.demolisher_pressure,
            "interceptor_pressure": self.interceptor_pressure,
            "banked_mp": self.banked_mp,
            "sacrificial_targeting": self.sacrificial_targeting,
            "turn": self.turn,
        }


def route_labels(motif: MotifState) -> tuple[str, ...]:
    """Map evidence to macro labels; no model or probability logic is hidden here."""
    labels: list[str] = []
    if motif.dense_turret_carpet >= 0.6:
        labels.extend(("counter_carpet", "bank_and_punish", "demolisher_breach"))
    if motif.lane_blocked >= 0.6:
        labels.extend(("lane_inversion", "demolisher_breach", "adjacent_center_split"))
    if motif.repeated_lane and motif.repeated_wave_count >= 2:
        labels.extend(("repeated_lane_punish", "interceptor_screen"))
    if motif.adjacent_center_split >= 0.6:
        labels.extend(("asymmetric_split", "turret_band"))
    if motif.demolisher_pressure >= 0.6:
        labels.extend(("tempo_denial", "interceptor_screen"))
    if motif.sacrificial_targeting >= 0.6:
        labels.append("sacrificial_target")
    if motif.banked_mp >= 0.6:
        labels.append("bank_and_punish")
    return tuple(dict.fromkeys(labels))
