"""Public-state MoE shortlist and deterministic G1/G2 fallback policy.

G3's actual score is produced in ``sog_search.choose`` from shared CRN rollouts.  This module is
intentionally cheap: it only decides which registered domains are admissible and supplies the
starter-style prior to use when the turn budget expires before a complete G3 row exists.
"""
from __future__ import annotations

import math
import random

from .experts import resolve_expert_set
from .moe_experts import public_features
from .safety import bounded_count, finite_number


class GateDecision:
    def __init__(self, names, prior, features, reasons, open_flank, exploration=False):
        self.names = tuple(names)
        self.prior = prior
        self.features = dict(features)
        self.reasons = tuple(reasons)
        self.open_flank = open_flank
        self.exploration = bool(exploration)

    def allows(self, label):
        return any(resolve_expert_set(name, restricted=True).allows(label) for name in self.names)

    def row_expert(self, label):
        # ``all`` is a baseline candidate rather than an owning specialist.  It is deliberately
        # checked last: putting it first would classify every row as generalist and make the
        # specialists unscoreable.
        for name in self.names:
            if name == "all":
                continue
            if resolve_expert_set(name, restricted=True).allows(label):
                return name
        return "all"

    def allows_specialist(self, label):
        """Whether a label belongs to a currently-shortlisted restricted domain."""
        return any(name != "all" and resolve_expert_set(name, restricted=True).allows(label)
                   for name in self.names)


class MoEGate:
    """Small stateful gate; only the D4 gap side persists between its four-turn reassessments."""

    def __init__(self, seed=1337):
        self.seed = int(seed)
        self._open_flank = None
        self._open_flank_turn = -1

    def decide(self, board, breaches, params):
        features = public_features(board, breaches)
        turn = int(board.turn)
        cfg = getattr(params, "moe", {})
        # The generalist is mandatory and never consumes the bounded specialist capacity.
        max_specialists = max(1, bounded_count(
            cfg.get("max_specialists", cfg.get("max_experts", 5)), 8))
        reasons = []

        # G1, literal policy form: first five turns stall; later high front density gets the
        # demolisher-line expert, otherwise a least-damage full scout wave.  Its config-relative
        # threshold is calculated by revalidate and is 10 on the supplied config.
        if turn < 5:
            prior = "fortress"
            reasons.append("g1_stall")
        elif features["front_density"] > features["front_threshold"]:
            prior = "siege"
            reasons.append("g1_dense_front")
        else:
            prior = "scout_rush"
            reasons.append("g1_scout")

        # D4 reassesses only after warmup and then every four turns. Ties in the public feature
        # are resolved by the fixed seed, preserving reproducibility without global RNG state.
        if (self._open_flank is None or turn <= 3 or
                (turn > 3 and (turn - self._open_flank_turn) >= 4)):
            weak = features["weak_flank"]
            if features["flank_asymmetry"] <= 1e-9:
                weak = random.Random(self.seed + turn * 1009).choice(("left", "right"))
            self._open_flank, self._open_flank_turn = weak, turn
            reasons.append("d4_reassess")

        # ``all`` is the real, unrestricted SoG2 domain.  The planner keeps an independently
        # enumerated SoG2-compatible candidate pool for it, then admits specialists only as
        # margin-gated alternatives.  This is the non-regression baseline.
        names = ["all"]

        def add(name, why):
            if name == "all" or name in names or len(names) - 1 >= max_specialists:
                return
            names.append(name)
            reasons.append(why)

        # Keep G1 and the never-forfeit fortress in every bounded specialist shortlist. G3 scores
        # them against the unrestricted baseline rather than hard-restricting the turn to them.
        add(prior, "g1_prior")
        add("fortress", "never_forfeit")

        # Defensive candidates follow when history says a rush is active.  The simulator then,
        # not a hand threshold, decides whether they actually win.
        if features["rush"]:
            add("reactive", "breach_or_rush")
            if features["maze_valid"]:
                add("maze", "rush_maze")
        if turn >= 4 and features["flank_asymmetry"] > 0:
            add("adaptive_gap", "weak_flank")
            if features["demo_affordable"] > 0:
                add("siege_flanked", "coupled_demo")
        if features["front_density"] > features["front_threshold"] and features["maze_valid"]:
            add("maze", "dense_maze")
        if prior == "siege" and features["demo_affordable"] <= 0:
            add("funnel_v", "wait_for_demo")
        elif prior == "scout_rush" and features["scout_affordable"] <= 0:
            add("funnel_v", "wait_for_scout")
        else:
            add("funnel_v", "v_hedge")

        # G2 is deliberately opt-in. Its random MP band is derived from the current MP income and
        # unit cost, then sampled from a local fixed-seed RNG so it is deterministic per turn.
        exploration = bool(cfg.get("explore_g2", False))
        if exploration and turn >= 5:
            scout_cost = max(1e-9, finite_number(board.cfg.stat(3, False).cost_mp, 0.0, lower=0.0))
            income = max(scout_cost, board.cfg.mp_income(turn))
            low = int(math.ceil(2.0 * income / scout_cost) * scout_cost)
            high = max(low, int(math.ceil(4.0 * income / scout_cost) * scout_cost))
            band = random.Random(self.seed + turn * 7919).randint(low, high)
            if board.my_mp > band:
                add("scout_rush", "g2_allin")
            elif board.my_mp * 3.0 > band * 2.0:
                add("siege", "g2_demo_band")
            features["g2_band"] = band

        # A null/disabled domain (currently economy) is never inserted. ``all`` is unconditional,
        # so an empty specialist set still has a full legal generalist search; fortress remains in
        # normal shortlists as the explicit never-forfeit G1 option.
        return GateDecision(names, prior, features, reasons, self._open_flank, exploration)
