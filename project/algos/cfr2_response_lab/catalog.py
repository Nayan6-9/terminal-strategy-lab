"""Diverse deterministic offense/defense macro catalog.

Coordinates are canonical bottom-relative coordinates.  The catalog is intentionally explicit:
each macro is inspectable, reproducible, and easy to score in a matrix or tool-calling policy.
"""
from __future__ import annotations

from .actions import (
    B, D, R, U, Build, Deploy, Macro, mirror_macro,
    DEMOLISHER, INTERCEPTOR, SCOUT, SUPPORT, TURRET, WALL,
)
from .motifs import MotifState, route_labels


def _base_macros() -> tuple[Macro, ...]:
    return (
        Macro("turret_carpet", "defense", tuple(
            B(TURRET, x, y) for x, y in (
                (2, 12), (3, 10), (4, 10), (5, 8), (6, 9), (7, 8), (8, 7), (9, 6),
                (10, 6), (11, 5), (12, 5), (13, 4), (13, 7), (12, 8), (8, 10),
                (5, 11), (3, 12), (10, 9),
            )), tags=("carpet", "coverage"),
            rationale="Spend the available SP on a broad stationary kill band."),
        Macro("turret_band", "defense", tuple(
            B(TURRET, x, y) for x, y in ((4, 10), (6, 9), (8, 8), (10, 7), (12, 6), (13, 5), (3, 12), (5, 11))),
            tags=("band", "lane"), rationale="Compact side-band coverage that can rotate by mirror."),
        Macro("disposable_rebuild", "defense", tuple(
            B(WALL, x, y) for x, y in ((1, 12), (2, 11), (4, 10), (6, 9), (8, 8), (10, 7), (12, 6))),
            offense=(D(SCOUT, 13, 0, 2),), tags=("disposable", "funnel"),
            rationale="Cheap rebuildable funnel paired with a small probe."),
        Macro("decoy_feint_wave", "offense", offense=(
            D(SCOUT, 13, 0, 2), D(SCOUT, 14, 0, 1), D(DEMOLISHER, 14, 0, 1)),
            tags=("feint", "mixed"), rationale="Adjacent scout noise hides a demolisher prong."),
        Macro("adjacent_center_split", "offense", offense=(
            D(SCOUT, 13, 0, 1), D(SCOUT, 14, 0, 1)),
            tags=("split", "center"), rationale="Test both adjacent central seams instead of mirroring one lane."),
        Macro("asymmetric_split", "offense", offense=(
            D(SCOUT, 13, 0, 1), D(SCOUT, 7, 6, 1), D(DEMOLISHER, 14, 0, 1)),
            tags=("split", "asymmetric"), rationale="Put pressure on a center lane and a distant flank."),
        Macro("demolisher_breach", "offense", offense=(
            D(DEMOLISHER, 13, 0, 3), D(DEMOLISHER, 14, 0, 2)),
            tags=("breach", "structure_damage"), rationale="Use structure-damaging units when scouts are route-fragile."),
        Macro("interceptor_screen", "defense", offense=(
            D(INTERCEPTOR, 13, 0, 2), D(INTERCEPTOR, 14, 0, 2)),
            tags=("screen", "tempo"), rationale="Spend MP on simultaneous-action insurance against a mobile rush."),
        Macro("support_corridor", "hybrid", defense=tuple(
            B(SUPPORT, x, y) for x, y in ((12, 1), (11, 2), (10, 3))),
            offense=(D(SCOUT, 13, 0, 3),), tags=("support", "corridor"),
            rationale="Build a path-adjacent shield corridor before a compact wave."),
        Macro("sacrificial_target", "defense", defense=(
            B(WALL, 13, 5), B(WALL, 14, 5), B(TURRET, 12, 6)),
            tags=("sacrifice", "targeting"), rationale="Offer disposable front structures while preserving a kill tile."),
        Macro("lane_inversion", "hybrid", defense=(
            B(WALL, 13, 5), B(WALL, 13, 6), B(WALL, 14, 6)),
            offense=(D(SCOUT, 20, 6, 2), D(DEMOLISHER, 20, 6, 1)),
            tags=("inversion", "blocked_lane"), rationale="Close the expected seam and launch from its mirror flank."),
        Macro("bank_and_punish", "offense", offense=(
            D(DEMOLISHER, 13, 0, 4), D(SCOUT, 14, 0, 3)),
            tags=("bank", "punish"), rationale="Hold the bank until a high-value structure wave is affordable."),
        Macro("tempo_denial", "hybrid", defense=(
            B(TURRET, 3, 12), B(TURRET, 5, 11), B(WALL, 7, 10)),
            offense=(D(INTERCEPTOR, 13, 0, 2),), tags=("tempo", "deny"),
            rationale="Small static pressure plus interceptors denies a fast opponent cadence."),
        Macro("rebuild_rotate", "defense", defense=(
            R(13, 5), R(13, 6), B(WALL, 8, 8), B(TURRET, 10, 7), B(TURRET, 12, 6)),
            tags=("rebuild", "rotate"), rationale="Remove stale front pieces and re-form the next kill band."),
        Macro("counter_carpet", "hybrid", defense=(
            B(TURRET, 3, 12), B(TURRET, 5, 11), B(TURRET, 7, 10), U(3, 12), U(5, 11)),
            offense=(D(DEMOLISHER, 13, 0, 2),), tags=("counter", "carpet"),
            rationale="Match dense stationary defense with upgrades and structure damage."),
        Macro("repeated_lane_punish", "hybrid", defense=(
            B(TURRET, 4, 10), B(TURRET, 6, 9), B(TURRET, 8, 8), B(WALL, 10, 7)),
            offense=(D(INTERCEPTOR, 13, 0, 2), D(DEMOLISHER, 14, 0, 1)),
            tags=("repeat", "lane_punish"), rationale="Invest along the repeated seam while threatening its adjacent exit."),
    )


def catalog(motif: MotifState | None = None, orientation: str = "left") -> tuple[Macro, ...]:
    """Return a deterministic catalog; motif routing only prioritizes labels, never infers them."""
    base = list(_base_macros())
    routed = route_labels(motif or MotifState())
    rank = {name: i for i, name in enumerate(routed)}
    base.sort(key=lambda m: (rank.get(m.name, len(rank) + 1), m.name))
    if orientation == "left":
        return tuple(base)
    if orientation == "right":
        return tuple(mirror_macro(m) for m in base)
    raise ValueError("orientation must be 'left' or 'right'")


def by_name(name: str, motif: MotifState | None = None, orientation: str = "left") -> Macro:
    for macro in catalog(motif, orientation):
        if macro.name == name:
            return macro
    raise KeyError(name)
