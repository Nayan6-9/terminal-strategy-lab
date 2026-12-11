"""Value function (citadel_reference_spec.md §7.3 + search_v3 #9). Scores a POST-action sim state
from MY (sim player 1) perspective. HP differential dominates (weight 100 = turn-100 HP tiebreak).

    U = hp_w*(my_hp - opp_hp)
      + struct_w*(my_struct_value - opp_struct_value)      # DEFENSIVE contribution, not refund
      + res_w*(sat(my_sp)-sat(opp_sp) + sat(my_mp)-sat(opp_mp))
      + breach_w*(my_breaches - opp_breaches)
      + synergy_w*(#my_upgraded_supports)*min(#my_mobiles, cap)
      + lane_w*lane_coverage(my funnel/front)               # #9 channeling / anti-leak

struct_value = sum coeff(type,upgraded) * hp_fraction, halved if marked-for-removal.
sat(x) = linear to T, then T + T*ln(1+(x-T)/T)  (discourages hoarding past ~1 turn income).
"""
from __future__ import annotations
from math import log
from typing import NamedTuple, Optional, Tuple
from .defense_bias import defense_bias
from .safety import DEFAULT_NUMERIC_ABS, finite_number

# type_idx -> struct_coeff key
_COEFF_KEY = {0: "wall", 1: "support", 2: "turret"}

# #9: the wall-funnel + front-perimeter tiles (bottom-relative, matching enumerator.fortress_plan).
# A contiguous run of MY structures on these tiles CHANNELS mobiles into the turret killzone; a GAP
# lets them stroll the open low side-band (the empirically-leaked seam). The raw Σcoeff struct term
# is coverage-blind — this term makes the search value a covered, gap-free front over scattered iron.
_FUNNEL = frozenset({
    # left V-arm
    (6, 11), (7, 10), (8, 9), (9, 8), (10, 7), (11, 6), (12, 5), (13, 4),
    # right V-arm
    (17, 3), (18, 4), (19, 5), (20, 6), (21, 7), (22, 8), (23, 9), (24, 10),
    # center front
    (14, 3), (15, 3), (16, 3),
    # corner / front perimeter
    (0, 13), (27, 13), (26, 13), (1, 12), (2, 11), (3, 11), (4, 11), (24, 12), (24, 13),
})
_NEIGH8 = ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1))


def payoff_stats(payoffs, weights):
    """Return ``(belief_ev, worst_case)`` for one completed payoff-matrix row.

    Belief weights affect only EV.  Every completed threat column participates in the minimum,
    including zero-belief adversarial columns injected by the defense-favored double oracle.
    """
    if not payoffs:
        return 0.0, 0.0
    if len(weights) != len(payoffs):
        weights = [1.0] * len(payoffs)
    payoffs = [finite_number(v, -DEFAULT_NUMERIC_ABS,
                             lower=-DEFAULT_NUMERIC_ABS) for v in payoffs]
    clean_w = [finite_number(w, 0.0, lower=0.0) for w in weights]
    total = sum(clean_w)
    if total <= 1e-12:
        ev = sum(payoffs) / len(payoffs)
    else:
        ev = sum(v * w for v, w in zip(payoffs, clean_w)) / total
    worst = min(payoffs)
    return ev, worst


def matrix_game_score(payoffs, weights, lambda_floor):
    """Legacy fixed-blend score, retained for focused parity/audit probes."""
    ev, worst = payoff_stats(payoffs, weights)
    lam = max(0.0, min(1.0, finite_number(lambda_floor, 0.0)))
    return (1.0 - lam) * ev + lam * worst, ev, worst


class RNRDecision(NamedTuple):
    """Deterministic pure-strategy Restricted Nash Response decision."""

    best_idx: int
    best_ev: float
    maximin_idx: int
    maximin_value: float
    security_floor: Optional[float]
    eligible: Tuple[int, ...]
    used_maximin_fallback: bool


def restricted_nash_response(row_stats, tau):
    """Choose the highest-belief-EV row satisfying the explicit RNR security floor.

    ``row_stats`` maps candidate index to ``(belief_ev, min_payoff)``.  For ``tau == 0`` the
    constraint is deliberately disabled, making that endpoint the exact pure best response to the
    belief.  For ``tau > 0`` the required floor is the work-order definition
    ``tau * max_i min_j M[i,j]``.  If all payoffs are negative, an intermediate fraction can be
    stricter than the attainable maximin value; in that mathematically empty case we fall back to
    the maximin row instead of violating the never-forfeit boundary.

    EV ties retain the completed survivor order used by the prior pure-EV rule.  That order comes
    from deterministic candidate enumeration and phase-1 sorting, so no sampling enters deployment.
    """
    if not row_stats:
        return RNRDecision(0, 0.0, 0, 0.0, None, (), True)

    clean = {}
    for idx, (ev, worst) in row_stats.items():
        i = int(idx)
        clean[i] = (
            finite_number(ev, -DEFAULT_NUMERIC_ABS,
                          lower=-DEFAULT_NUMERIC_ABS, upper=DEFAULT_NUMERIC_ABS),
            finite_number(worst, -DEFAULT_NUMERIC_ABS,
                          lower=-DEFAULT_NUMERIC_ABS, upper=DEFAULT_NUMERIC_ABS),
        )

    # A normal dict preserves the caller's completed-survivor order.  Retaining that order makes
    # tau=0 an exact control for the previous pure-EV commit, including equal-EV ties.
    indices = list(clean)
    maximin_idx = max(indices, key=lambda i: (clean[i][1], clean[i][0], -i))
    maximin_value = clean[maximin_idx][1]
    tau = max(0.0, min(1.0, finite_number(tau, 0.0)))

    if tau <= 0.0:
        security_floor = None
        eligible = indices
        used_maximin_fallback = False
    else:
        security_floor = tau * maximin_value
        eps = 1e-9 * max(1.0, abs(security_floor), abs(maximin_value))
        eligible = [i for i in indices if clean[i][1] + eps >= security_floor]
        used_maximin_fallback = not eligible
        if not eligible:
            eligible = [maximin_idx]

    # max() keeps the first row on an EV tie, matching the old deterministic survivor-order rule.
    best_idx = max(eligible, key=lambda i: clean[i][0])
    return RNRDecision(best_idx, clean[best_idx][0], maximin_idx, maximin_value,
                       security_floor, tuple(eligible), used_maximin_fallback)


def dbr_security_tau(base_tau, turn, observed_waves, belief_identified, search_params):
    """Confidence-weight ``base_tau`` using only already-observed opponent evidence.

    Early turns or fewer than ``dbr_min_observed_waves`` qualifying scout waves are thin evidence,
    so security is scaled upward.  Once the existing fixed-wave/jpaulson evidence identifies the
    opponent, security is scaled downward to exploit that belief.  The zero endpoint stays exactly
    zero and all arithmetic is bounded/finite.
    """
    tau = max(0.0, min(1.0, finite_number(base_tau, 0.0)))
    if tau <= 0.0 or not search_params.get("rnr_dbr_enable", True):
        return tau

    early_turns = max(0, int(finite_number(search_params.get("dbr_early_turns", 8), 8,
                                           lower=0.0, upper=10000.0)))
    min_waves = max(0, int(finite_number(
        search_params.get("dbr_min_observed_waves", 3), 3, lower=0.0, upper=10000.0)))
    waves = max(0, int(finite_number(observed_waves, 0, lower=0.0, upper=10000.0)))

    if belief_identified:
        scale = finite_number(search_params.get("dbr_identified_scale", 0.5), 0.5,
                              lower=0.0, upper=1.0)
    elif int(turn) < early_turns or waves < min_waves:
        scale = finite_number(search_params.get("dbr_thin_evidence_scale", 1.25), 1.25,
                              lower=1.0, upper=10.0)
    else:
        scale = 1.0
    return max(0.0, min(1.0, tau * scale))


class ValueFn:
    def __init__(self, cfg, params):
        self.cfg = cfg
        v = params.value
        self.hp_w = v["hp_weight"]
        self.struct_w = v["struct_weight"]
        self.res_w = v["resource_weight"]
        self.breach_w = v["breach_weight"]
        self.syn_w = v["support_synergy_weight"]
        self.syn_cap = v["support_synergy_cap"]
        self.T = v["sat_threshold"]
        self.coeff = v["struct_coeff"]
        # #8: race / anti-slow-bleed + relaxed banking under a detected fortress
        self.race_w = v.get("race_weight", 4.0)
        self.fortress_relax = v.get("fortress_relax", 3.0)
        self.fortress_thresh = v.get("fortress_turret_thresh", 8)
        # #9: lane-coverage / channeling reward (contiguous funnel + front coverage)
        self.lane_w = v.get("lane_weight", 6.0)
        self.lane_contig_bonus = v.get("lane_contig_bonus", 0.5)
        # cache full-hp per (type, upgraded)
        self._full = {(t, u): cfg.full_hp(t, u) for t in (0, 1, 2) for u in (False, True)}
        self.def_bias = defense_bias(cfg, params)
        self.own_struct_survival_add = params.defense_bias.get("own_struct_survival_add", 0.0)

    def _lane_coverage(self, structures):
        """#9: MY contiguous coverage of the funnel/front channeling tiles. Walls + turrets both
        count (a turret on the arm also blocks + fires); a covered tile adjacent to another covered
        funnel tile earns a contiguity bonus (a gap-free wall the mobiles cannot slip through)."""
        occ = set()
        for s in structures:
            if s.player == 1 and s.type_idx in (0, 2) and s.xy in _FUNNEL:
                occ.add(s.xy)
        if not occ:
            return 0.0
        cov = float(len(occ))
        for (x, y) in occ:
            for (dx, dy) in _NEIGH8:
                if (x + dx, y + dy) in occ:
                    cov += self.lane_contig_bonus
                    break
        return cov

    def _sat(self, x, T=None):
        T = finite_number(self.T if T is None else T, 1.0, lower=1e-9)
        x = finite_number(x, 0.0, lower=0.0)
        if x <= T:
            return x
        return T + T * log(1.0 + (x - T) / T)

    def _struct_value(self, structures, player):
        total = 0.0
        for s in structures:
            if s.player != player or s.type_idx not in _COEFF_KEY:
                continue
            base, up = self.coeff[_COEFF_KEY[s.type_idx]]
            c = up if s.upgraded else base
            full = self._full[(s.type_idx, s.upgraded)]
            frac = (s.hp / full) if full > 0 else 0.0
            if s.turn_start_removal is not None:
                c *= 0.5
            total += c * frac
        return total

    def score(self, post, summary, n_my_mobiles):
        my_hp, opp_hp = post.p1.hp, post.p2.hp
        u = self.hp_w * (my_hp - opp_hp)

        my_sv = self._struct_value(post.structures, 1)
        opp_sv = self._struct_value(post.structures, 2)
        u += self.struct_w * (my_sv - opp_sv)
        if self.def_bias > 0 and self.own_struct_survival_add:
            u += self.struct_w * self.own_struct_survival_add * self.def_bias * my_sv

        # #8: a dense enemy turret ring => relax MY banking penalty so multi-turn MP/SP hoarding
        # toward a shielded alpha strike is not punished (banking must be able to win the argmax).
        enemy_turrets = sum(1 for s in post.structures
                            if s.player == 2 and s.type_idx == 2)
        my_T = self.T * self.fortress_relax if enemy_turrets >= self.fortress_thresh else self.T
        u += self.res_w * (self._sat(post.p1.sp, my_T) - self._sat(post.p2.sp)
                           + self._sat(post.p1.mp, my_T) - self._sat(post.p2.mp))

        u += self.breach_w * (summary["p1_breaches"] - summary["p2_breaches"])

        # #8: race / anti-slow-bleed — reward the net HP exchange THIS turn (damage dealt minus
        # taken). A passive hold that bleeds HP while dealing none is penalized; a committed
        # shielded cannon that trades up is rewarded, breaking the "bank into death" tie.
        u += self.race_w * (summary["p2_hp_delta"] - summary["p1_hp_delta"])

        n_up_sup = sum(1 for s in post.structures
                       if s.player == 1 and s.type_idx == 1 and s.upgraded)
        if n_up_sup and n_my_mobiles:
            u += self.syn_w * n_up_sup * min(n_my_mobiles, self.syn_cap)

        # #9: reward contiguous funnel/front coverage that channels mobiles into the killzone.
        if self.lane_w:
            u += self.lane_w * self._lane_coverage(post.structures)

        return finite_number(u, -DEFAULT_NUMERIC_ABS,
                             lower=-DEFAULT_NUMERIC_ABS, upper=DEFAULT_NUMERIC_ABS)
