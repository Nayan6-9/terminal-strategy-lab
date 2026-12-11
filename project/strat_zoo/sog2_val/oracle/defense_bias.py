"""Config-relative defense-pressure helpers for search_v8_l00_def.

The bot should be more conservative only when the live rules make static defense unusually
efficient. This file derives that signal from unit stats, not from config filenames.
"""
from __future__ import annotations

from .adapter import FF, DF, PI


def defense_bias(cfg, params):
    """Return 0 for normal/mobile-favorable configs, rising toward 1 for defense-heavy configs."""
    cached = getattr(params, "_defense_bias_cache", None)
    if cached is not None:
        return cached
    d = getattr(params, "defense_bias", {})
    if not d.get("enable", True):
        params._defense_bias_cache = 0.0
        return 0.0
    try:
        wall = cfg.stat(FF, False)
        wall_up = cfg.stat(FF, True)
        turret = cfg.stat(DF, False)
        turret_up = cfg.stat(DF, True)
        scout = cfg.stat(PI, False)
        sp_income = max(float(cfg.sp_per_round), 0.0)
        mp_income = max(float(cfg.mp_income(0)), 0.0)
        if scout.cost_mp <= 0 or mp_income <= 0:
            return 0.0
        mobile_afford = mp_income / scout.cost_mp

        def afford_ratio(stat):
            # The supplied gamelib treats a zero-total-cost unit as unaffordable, so it contributes
            # no economic defensive pressure here either.
            if stat.cost_sp <= 0:
                return 0.0
            return (sp_income / stat.cost_sp) / max(mobile_afford, 0.01)

        def turret_eff(stat):
            raw = (stat.dmg_mobile * max(stat.attack_range, 0.01)) \
                / max(scout.health, 0.01)
            return raw * afford_ratio(stat)

        def wall_eff(stat):
            raw = stat.health \
                / max(scout.dmg_struct * max(scout.attack_range, 1.0), 0.01)
            return raw * afford_ratio(stat)

        # Base + upgraded economics both matter; averaging avoids a discontinuous "best variant"
        # jump while retaining the original signal's intended defense-favored ordering.
        turret_pressure = 0.5 * (turret_eff(turret) + turret_eff(turret_up))
        wall_pressure = 0.5 * (wall_eff(wall) + wall_eff(wall_up))
    except Exception:
        params._defense_bias_cache = 0.0
        return 0.0

    t_neutral = max(float(d.get("neutral_turret_efficiency", 2.5555556)), 0.01)
    w_neutral = max(float(d.get("neutral_wall_efficiency", 36.1904762)), 0.01)
    t_excess = max(0.0, turret_pressure / t_neutral - 1.0)
    w_excess = max(0.0, wall_pressure / w_neutral - 1.0)
    raw = (float(d.get("turret_weight", 0.75)) * t_excess
           + float(d.get("wall_weight", 0.25)) * w_excess)
    result = min(float(d.get("max_bias", 1.0)), max(0.0, raw))
    params._defense_bias_cache = result
    return result
