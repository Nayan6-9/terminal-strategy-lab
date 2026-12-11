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
    """Belief EV and belief-independent completed-column minimum."""
    if not payoffs:
        return 0.0, 0.0
    if len(weights) != len(payoffs):
        weights = [1.0] * len(payoffs)
    values = [finite_number(v, -DEFAULT_NUMERIC_ABS,
                            lower=-DEFAULT_NUMERIC_ABS, upper=DEFAULT_NUMERIC_ABS)
              for v in payoffs]
    clean_weights = [finite_number(w, 0.0, lower=0.0) for w in weights]
    total = sum(clean_weights)
    belief_ev = (sum(values) / len(values) if total <= 1e-12
                 else sum(v * w for v, w in zip(values, clean_weights)) / total)
    return belief_ev, min(values)


class ScenarioDecision(NamedTuple):
    best_idx: int
    best_ev: float
    maximin_idx: int
    maximin_value: float
    security_floor: Optional[float]
    eligible: Tuple[int, ...]


def select_one_step_scenario(row_stats, tau):
    """Choose one deterministic scenario row, filtered by the explicit maximin floor."""
    if not row_stats:
        return ScenarioDecision(0, 0.0, 0, 0.0, None, ())
    clean = {int(i): (finite_number(ev, -DEFAULT_NUMERIC_ABS,
                                    lower=-DEFAULT_NUMERIC_ABS, upper=DEFAULT_NUMERIC_ABS),
                      finite_number(worst, -DEFAULT_NUMERIC_ABS,
                                    lower=-DEFAULT_NUMERIC_ABS, upper=DEFAULT_NUMERIC_ABS))
             for i, (ev, worst) in row_stats.items()}
    indices = list(clean)
    maximin_idx = max(indices, key=lambda i: (clean[i][1], clean[i][0], -i))
    maximin_value = clean[maximin_idx][1]
    tau = finite_number(tau, 0.0, lower=0.0, upper=1.0)
    floor = None if tau <= 0.0 else tau * maximin_value
    if floor is None:
        eligible = indices
    else:
        eps = 1e-9 * max(1.0, abs(floor), abs(maximin_value))
        eligible = [i for i in indices if clean[i][1] + eps >= floor]
        if not eligible:
            eligible = [maximin_idx]
    best_idx = max(eligible, key=lambda i: (clean[i][0], clean[i][1], -i))
    return ScenarioDecision(best_idx, clean[best_idx][0], maximin_idx, maximin_value,
                            floor, tuple(eligible))


def matrix_game_score(payoffs, weights, lambda_floor):
    """Blend belief EV with a belief-independent worst-case floor.

    `payoffs` is one completed row of M[i,j]. `weights` are the opponent-model belief weights for
    the same columns. The floor is deliberately just min(payoffs): every threat column counts,
    regardless of whether the opponent model thinks that column is likely.
    """
    if not payoffs:
        return 0.0, 0.0, 0.0
    lam = max(0.0, min(1.0, float(lambda_floor)))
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
    return (1.0 - lam) * ev + lam * worst, ev, worst


class ValueFn:
    def __init__(self, cfg, params):
        self.cfg = cfg
        v = params.value
        self.hp_w = v["hp_weight"]
        self.struct_w = v["struct_weight"]
        self.res_w = v["resource_weight"]
        self.retained_mp_w = finite_number(v.get("retained_mp_weight", 0.0), 0.0,
                                           lower=0.0)
        self.route_failure_w = finite_number(v.get("scout_route_failure_weight", 0.0), 0.0,
                                             lower=0.0)
        self.zero_breach_scout_w = finite_number(
            v.get("zero_breach_scout_weight", 0.0), 0.0, lower=0.0)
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

    def score(self, post, summary, n_my_mobiles, unreachable_scouts=0, n_my_scouts=0):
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
        # MP has continuation value even when the inherited symmetric resource channel is tuned
        # to zero.  This makes a one-turn search pay an opportunity cost for a dead full-bank wave.
        u += self.retained_mp_w * self._sat(post.p1.mp, my_T)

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

        if unreachable_scouts and self.route_failure_w:
            scout_cost = finite_number(self.cfg.stat(3, False).cost_mp, 0.0, lower=0.0)
            u -= self.route_failure_w * scout_cost * max(0, int(unreachable_scouts))
        if (n_my_scouts and self.zero_breach_scout_w
                and int(summary.get("p1_breaches", 0)) <= 0):
            scout_cost = finite_number(self.cfg.stat(3, False).cost_mp, 0.0, lower=0.0)
            u -= self.zero_breach_scout_w * scout_cost * max(0, int(n_my_scouts))

        return finite_number(u, -DEFAULT_NUMERIC_ABS,
                             lower=-DEFAULT_NUMERIC_ABS, upper=DEFAULT_NUMERIC_ABS)
