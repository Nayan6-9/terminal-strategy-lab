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
        return 0.0
    try:
        wall = cfg.stat(FF, False)
        turret = cfg.stat(DF, False)
        scout = cfg.stat(PI, False)
        turret_pressure = (turret.dmg_mobile * max(turret.attack_range, 0.01)) \
            / max(scout.health, 0.01)
        wall_pressure = wall.health \
            / max(scout.dmg_struct * max(scout.attack_range, 1.0), 0.01)
    except Exception:
        return 0.0

    t_neutral = max(float(d.get("neutral_turret_pressure", 1.05)), 0.01)
    w_neutral = max(float(d.get("neutral_wall_pressure", 10.0)), 0.01)
    t_excess = max(0.0, turret_pressure / t_neutral - 1.0)
    w_excess = max(0.0, wall_pressure / w_neutral - 1.0)
    raw = (float(d.get("turret_weight", 0.75)) * t_excess
           + float(d.get("wall_weight", 0.25)) * w_excess)
    return min(float(d.get("max_bias", 1.0)), max(0.0, raw))
