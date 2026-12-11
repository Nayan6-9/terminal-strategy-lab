"""Load the tunable-params surface (oracle/params.json) with safe defaults.

Everything here is a STRATEGY knob (value weights, enumeration caps, opp-model params, time
budgets) — the CMA-ES optimizer surface. Stats/costs live in the live config, never here.
Missing keys fall back to defaults so a truncated/edited params.json can never crash the algo.
"""
from __future__ import annotations
import json
from pathlib import Path

_HERE = Path(__file__).resolve().parent

_DEFAULTS = {
    "value": {
        "hp_weight": 100.0,
        "struct_weight": 1.0,
        "resource_weight": 0.5,
        "breach_weight": 25.0,
        "support_synergy_weight": 2.0,
        "support_synergy_cap": 8,
        "sat_threshold": 10.0,
        "race_weight": 4.0,
        "fortress_relax": 3.0,
        "fortress_turret_thresh": 8,
        "lane_weight": 2.0,
        "lane_contig_bonus": 0.5,
        "struct_coeff": {"wall": [1.5, 6.0], "support": [0.5, 10.0], "turret": [4.0, 12.0]},
    },
    "enumeration": {
        "max_candidates": 96,
        "scout_size_fracs": [1.0, 0.5],
        "demolisher_frac": 1.0,
        "interceptor_frac": 1.0,
        "mixed_demo_count": 2,
        "min_attack_mp": 3.0,
        "sp_reserve": 0.0,
        "launchers_center": [[13, 0], [14, 0]],
        "launchers_wide": [[7, 6], [20, 6]],
        "twoprong": [[13, 0], [14, 0]],
    },
    "opponent": {
        "phase1_samples": 1,
        "phase2_samples": 6,
        "adversarial": True,
        "pred_def_max_turrets": 14,
        "pred_def_min_turrets": 1,
        "pred_density_frac": 0.6,
        "fortress_turret_thresh": 8,
        "sample_scout_shield": 0.0,
        "n_lane_samples": 3,
        "forecast_turns": 3,
        "flood_min_scouts": 8,
        "opp_attack_mp_frac": 0.9,
        "opp_launchers": [[13, 27], [14, 27], [7, 21], [20, 21]],
    },
    "search": {
        "phase2_top_n": 24,
        "watchdog_frac": 0.60,
        "max_rollouts": 2500,
        "maximin_weight": 0.6,
        "depth2_enable": True,
        "depth2_top_n": 10,
        "depth2_top_n_python": 2,
        "depth2_blend": 0.6,
        "seed": 1337,
    },
    # v4 Task A: the banked shielded scout cannon (all knobs CMA-ES-tunable, budget-independent).
    # Defaults are ADDITIVE (bank_suppress_pokes False) so v4's candidate set is a strict superset of
    # v3's — the search only commits a cannon when the exact sim scores it above every v3 option; it
    # cannot regress. CMA-ES then explores the aggressive committed-bank regime (suppression on).
    "offense": {
        "cannon_base_mp": 10.0,       # MP to bank before the FIRST wave is even offered
        "cannon_escalation": 1.0,     # +MP added to the threshold per wave already fired (jpaulson)
        "cannon_max_mp": 30.0,        # cap on the escalating threshold
        "cannon_commit_frac": 1.0,    # fraction of affordable scouts dumped in the wave
        "cannon_min_scouts": 6,       # never fire a wave smaller than this
        "cannon_corridor": 3,         # # of lane-aligned shield supports built beside the exit path
        "cannon_upgraded": False,     # upgrade the corridor supports (range 7) vs cheap base (+3)
        "cannon_disposable": True,    # mark corridor supports for removal (owenz refund trick)
        "bank_suppress_pokes": False, # if True, below threshold suppress dribble pokes so we BANK
    },
}


def _merge(base, override):
    out = dict(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


class Params:
    def __init__(self, data=None):
        d = _merge(_DEFAULTS, data or {})
        self.value = d["value"]
        self.enumeration = d["enumeration"]
        self.opponent = d["opponent"]
        self.search = d["search"]
        self.offense = d["offense"]
        self.raw = d

    @classmethod
    def load(cls, path=None):
        # TUNING hook: TERMINAL_PARAMS points at a candidate params.json so ONE algo dir can be
        # evaluated with many configs in the CMA-ES harness (no per-candidate dir copies needed).
        import os
        if path is None:
            path = os.environ.get("TERMINAL_PARAMS")
        path = Path(path) if path else (_HERE / "params.json")
        try:
            data = json.loads(Path(path).read_text())
        except Exception:
            data = {}
        return cls(data)
