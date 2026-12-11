"""Value function (citadel_reference_spec.md §7.3). Scores a POST-action sim state from MY
(sim player 1) perspective. HP differential dominates (weight 100 = turn-100 HP tiebreak).

    U = hp_w*(my_hp - opp_hp)
      + struct_w*(my_struct_value - opp_struct_value)      # DEFENSIVE contribution, not refund
      + res_w*(sat(my_sp)-sat(opp_sp) + sat(my_mp)-sat(opp_mp))
      + breach_w*(my_breaches - opp_breaches)
      + synergy_w*(#my_upgraded_supports)*min(#my_mobiles, cap)

struct_value = sum coeff(type,upgraded) * hp_fraction, halved if marked-for-removal.
sat(x) = linear to T, then T + T*ln(1+(x-T)/T)  (discourages hoarding past ~1 turn income).
"""
from __future__ import annotations
from math import log

# type_idx -> struct_coeff key
_COEFF_KEY = {0: "wall", 1: "support", 2: "turret"}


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
        # cache full-hp per (type, upgraded)
        self._full = {(t, u): cfg.full_hp(t, u) for t in (0, 1, 2) for u in (False, True)}

    def _sat(self, x, T=None):
        T = self.T if T is None else T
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

        return u
