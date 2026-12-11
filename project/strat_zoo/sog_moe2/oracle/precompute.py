"""Safe cache boundaries for SoG2 planning.

Only config-invariant geometry and one-turn *semantic state* rollouts are cached here.  In
particular, no payoff survives a turn: HP, resources, removals, and income make that unsafe.
"""
from __future__ import annotations

import time
from functools import lru_cache


# These are identities/templates rather than populated samples.  The populated CRN columns still
# read the current board, resources and lanes once per turn in ``sample_opponents``.
THREAT_COLUMN_SKELETONS = (
    "belief_prior", "bank", "scout_lane", "demo_depth", "both_corner_ping",
    "maxmp_wave", "forecast_flood",
)


@lru_cache(maxsize=1)
def macro_action_skeletons():
    """Static product order used by the enumerator after dynamic atoms are materialized."""
    defenses = ("fortress", "anchor", "reactive", "empty")
    offenses = ("hold", "scout_lane", "mixed", "demo_lane", "scout_alt", "twoprong", "intercept")
    return tuple((defense, offense) for defense in defenses for offense in offenses)


@lru_cache(maxsize=1)
def static_patterns():
    """Warm the immutable fortress, macro and CRN-column templates once per process."""
    # Local import avoids an enumerator -> precompute import cycle during module initialization.
    from .enumerator import fortress_plan, fortress_tiles
    from . import lanes
    return {
        "fortress_ops": len(fortress_plan()),
        "fortress_tiles": len(fortress_tiles()),
        "macro_skeletons": len(macro_action_skeletons()),
        "threat_column_skeletons": len(THREAT_COLUMN_SKELETONS),
        "my_spawn_tiles": tuple(lanes.my_spawn_tiles()),
        "enemy_spawn_tiles": tuple(lanes.enemy_spawn_tiles()),
    }


def state_hash(state):
    """Canonical, collision-free-within-Python tuple for a rollout cache key.

    The tuple contains every simulator-visible field that can affect an action phase, including
    IDs (tie-breaking), removals, and mobile movement state.  We deliberately retain full float
    values instead of rounding, so this cache cannot silently merge materially distinct states.
    """
    structs = tuple(sorted(
        (int(s.iuid), int(s.xy[0]), int(s.xy[1]), int(s.type_idx), bool(s.upgraded),
         float(s.hp), int(s.player), s.turn_start_removal,
         tuple(sorted(str(uid) for uid in getattr(s, "shielded_already", ()))))
        for s in state.structures
    ))
    mobiles = tuple(sorted(
        (int(m.iuid), int(m.xy[0]), int(m.xy[1]), int(m.type_idx), float(m.hp),
         float(m.shield), int(m.player), int(m.target_edge), int(m.steps_taken),
         float(m.move_buildup), int(m.last_move), bool(m.finished_navigating),
         bool(m.reached_target), bool(m.breached))
        for m in state.mobiles
    ))
    return (
        "sog2-action-phase-v1", int(state.turn),
        float(state.p1.hp), float(state.p1.sp), float(state.p1.mp),
        float(state.p2.hp), float(state.p2.sp), float(state.p2.mp), structs, mobiles,
    )


class TurnRolloutMemo:
    """Per-turn memo for compiled/Python action-phase evaluations.

    Cached results are never mutated by scoring; forward projection clones its input before
    changing it.  Keeping the cache local to ``choose`` makes cross-turn staleness impossible.
    """

    def __init__(self):
        self._values = {}

    def evaluate(self, state, cfg, max_frames, metrics, simulator):
        metrics.rollout_requests += 1
        key = state_hash(state)
        value = self._values.get(key)
        if value is not None:
            metrics.rollout_cache_hits += 1
            return value
        t0 = time.monotonic()
        value = simulator(state, cfg, max_frames=max_frames, safe=True)
        metrics.sim_rollouts += 1
        metrics.node_expansions += 1
        metrics.sim_ms += (time.monotonic() - t0) * 1000.0
        self._values[key] = value
        return value
