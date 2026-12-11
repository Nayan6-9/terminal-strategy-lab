"""Configuration loader for the compact Student-of-Games prototype.

Only planning limits and value preferences live here.  Unit costs, damage, income, and
timing are always read from the game configuration through ``SimConfig``.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

_HERE = Path(__file__).resolve().parent

_DEFAULTS = {
    "value": {
        "hp_weight": 100.0, "struct_weight": 1.0, "resource_weight": 0.25,
        "breach_weight": 30.0, "support_synergy_weight": 0.0,
        "support_synergy_cap": 8, "sat_threshold": 10.0, "race_weight": 5.0,
        "fortress_relax": 2.0, "fortress_turret_thresh": 8, "lane_weight": 0.0,
        "lane_contig_bonus": 0.5,
        # The legacy optional scalar net is deliberately disabled in this
        # branch.  The only learned runtime path is oracle.sog_moe_runtime's
        # strict checkpointed policy/value MoE.
        "value_net_weight": 0.0, "value_scale": 4000.0,
        "struct_coeff": {"wall": [2.0, 5.0], "support": [0.5, 4.0], "turret": [3.0, 9.0]},
    },
    "enumeration": {"max_candidates": 28, "min_attack_mp": 2.0, "mixed_demo_count": 2},
    "opponent": {
        "adversarial": True, "pred_def_max_turrets": 8,
        "pred_def_min_turrets": 1, "pred_density_frac": 0.45,
        "fortress_turret_thresh": 8, "sample_scout_shield": 0.0, "n_lane_samples": 2,
        "corner_ping_scouts": 1, "forecast_turns": 2, "flood_min_scouts": 10,
        "opp_attack_mp_frac": 0.9,
        "belief_weights": {
            "prior_br_lane": 0.42, "prior_none": 0.42, "bank": 0.18,
            "scout_lane": 0.12, "demo_depth": 0.10, "both_corner_ping": 0.05,
            "maxmp_wave": 0.10, "forecast_flood": 0.04,
        },
    },
    "experts": {
        "strategy_set": "all", "restricted": False,
    },
    "search": {
        "seed": 1337, "n_candidates": 28, "max_rollouts": 220, "cfr_sweeps": 24,
        "cfr_regret_clip": 1000000.0, "policy_weight": 0.12,
        "forward_top_k": 3, "expansion_budget": 3, "max_depth": 2,
        "forward_weight": 0.16, "max_frames": 200, "deadline_s": 3.75,
        "final_policy": "argmax", "sample_vs_argmax": "argmax",
        "turn_budget_cap_s": 3.75,
        "cannon_income_multiple": 3.0,
    },
    "sog_moe": {
        "checkpoint_path": "", "checkpoint_id": "untrained",
        "max_depth": 2, "root_actions": 6, "root_columns": 4,
        "max_nodes": 160, "max_joint_cells": 800, "cfr_iterations": 12,
        "max_frames": 160, "max_mobiles_per_player": 160,
        "policy_prior_weight": 0.25, "leaf_value_scale": 1.0,
    },
    "safety": {
        "max_mobiles_per_player": 160,
        "submit_reserve_s": 0.75, "alarm_reserve_s": 0.25,
        "max_turn_budget_s": 3.75,
    },
    "offense": {
        "cannon_commit_frac": 1.0,
        "cannon_min_scouts": 6, "cannon_min_income_mult": 0.0,
        "cannon_corridor": 2, "cannon_upgraded": False,
        "cannon_disposable": True, "bank_suppress_pokes": False,
    },
    "defense_bias": {
        "enable": True, "neutral_turret_efficiency": 2.5555556,
        "neutral_wall_efficiency": 36.1904762, "turret_weight": 0.75,
        "wall_weight": 0.25, "max_bias": 1.0, "own_struct_survival_add": 0.0,
        "full_mp_lane_min_bias": 99.0,
    },
}


def _merge(base, override):
    out = dict(base)
    for key, value in (override or {}).items():
        out[key] = _merge(out[key], value) if isinstance(value, dict) and isinstance(out.get(key), dict) else value
    return out


class Params:
    """Safe, attribute-based view over a JSON tuning surface."""

    def __init__(self, data=None):
        data = _merge(_DEFAULTS, data or {})
        self.raw = data
        for key in _DEFAULTS:
            setattr(self, key, data[key])

    @classmethod
    def load(cls, path=None):
        path = Path(path or os.environ.get("TERMINAL_PARAMS", _HERE / "params.json"))
        try:
            return cls(json.loads(path.read_text()))
        except Exception:
            return cls()
