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
        "corner_ping_scouts": 1,
        "belief_weights": {
            "prior_br_lane": 0.42,
            "prior_none": 0.42,
            "bank": 0.18,
            "scout_lane": 0.10,
            "demo_depth": 0.08,
            "both_corner_ping": 0.05,
            "maxmp_wave": 0.07,
            "forecast_flood": 0.04,
        },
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
        "lambda_floor": 0.3,
        "depth2_enable": True,
        "depth2_top_n": 8,
        "depth2_top_n_python": 2,
        "depth2_blend": 0.6,
        "seed": 1337,
    },
    # Operational bounds, not game statistics. These limits are deliberately above every
    # competition.json-reachable value (maxBits=150), so they are inert on the target config while
    # preventing hostile tiny-cost/huge-income configs from expanding billions of Mobile objects.
    "safety": {
        "max_mobiles_per_player": 192,
        "max_numeric_abs": 1.0e30,
        "hard_watchdog_frac": 0.75,
        "submit_reserve_s": 1.0,
        "alarm_reserve_s": 2.0,
    },
    # search_v8_l00_def: config-relative discipline for defense-favored rules. The signal is derived
    # from live unit stats in defense_bias.py (base turret pressure vs scout HP, base wall durability
    # vs scout structure DPS), then used to raise worst-case matrix weight, require larger cannon
    # banks, and value our own structure survival more. Normal competition.json is below the neutral
    # points, so these knobs are inert there.
    "defense_bias": {
        "enable": True,
        "neutral_turret_pressure": 1.05,
        "neutral_wall_pressure": 10.0,
        "neutral_turret_efficiency": 2.5555556,
        "neutral_wall_efficiency": 36.1904762,
        "turret_weight": 0.75,
        "wall_weight": 0.25,
        "max_bias": 1.0,
        "lambda_floor_add": 0.65,
        "lambda_floor_cap": 0.55,
        "cannon_threshold_add": 0.0,
        "own_struct_survival_add": 0.35,
        "double_oracle_br_min_bias": 0.10,
        "full_mp_lane_min_bias": 0.10,
        "v7_maximin_mode": True,
    },
    # search_v6 Task A: the banked shielded scout cannon, now CONFIG-RELATIVE (economy-scaling).
    # The bank gate is expressed in TURNS-OF-MP-INCOME (a multiple of cfg.mp_income(turn)) rather
    # than an absolute MP that was CMA-ES-tuned to competition.json's slow income ramp. Because MP
    # decay is config-constant (0.25 in every shipped config), "k turns of income" is a well-defined,
    # exact, economy-scaling quantity: it auto-adjusts the wave cadence/size to ANY config's economy
    # (jpaulson_edge5's escalating-cannon transfer property). Absolute MP knobs are GONE.
    # Defaults are ADDITIVE (bank_suppress_pokes False, cannon_min_income_mult 0) so v6's candidate
    # set is a strict superset of v3's — the exact sim still gates every commit; it cannot regress.
    "offense": {
        "cannon_base_income_mult": 3.4,        # bank until MP >= this many turns of current MP income
        "cannon_escalation_income_mult": 0.2,  # +turns-of-income added to the gate per wave fired
        "cannon_max_income_mult": 4.2,         # cap on the escalating gate (turns of income)
        "cannon_commit_frac": 1.0,             # fraction of affordable scouts dumped in the wave
        "cannon_min_scouts": 6,                # absolute anti-dribble floor (min wave size)
        "cannon_min_income_mult": 0.0,         # config-relative floor: also require >= this many
                                               #   turns-of-income worth of scouts (0 = off)
        "cannon_corridor": 3,                  # # of lane-aligned shield supports beside the exit path
        "cannon_upgraded": False,              # upgrade the corridor supports (range 7) vs cheap base
        "cannon_disposable": True,             # mark corridor supports for removal (owenz refund)
        "bank_suppress_pokes": False,          # if True, below the gate suppress dribble pokes -> BANK
    },
    # search_v5 GATED anti-cannon counter (jpaulson_edge5 archetype ONLY). Off-target every knob is
    # inert: `enable` gates the whole branch and detection requires a dense UPGRADED enemy fortress
    # AND a fixed-lane shielded-scout MP-sawtooth cannon, so no field bot trips it. On-target we drop
    # the (doomed) search cannon and play a deterministic kill-zone + interceptor screen on the fixed
    # descent lane, plus a demolisher poke into the enemy's lighter center to hold/extend the breach
    # lead (the win is HP margin: an HP TIE at turn 100 loses on compute-time vs a trivial static bot).
    "jpaulson": {
        "enable": True,
        # --- archetype detection (all must hold; latches ON once tripped) ---
        "detect_min_upgraded": 6,      # enemy upgraded structures => dense fully-upgraded fortress
        "detect_min_turrets": 8,       # enemy turret count (fortress, not a rush bot)
        "detect_min_supports": 2,      # enemy support diagonal (shielded-cannon signature; KEY vs owenz)
        "detect_dump_drop": 5.0,       # an enemy MP drop >= this (after banking) = a fired wave
        "detect_min_dumps": 2,         # # of such sawtooth dumps observed before we commit
        "detect_dump_projected_frac": 0.35,
        "detect_dump_min_income_mult": 2.0,
        "detect_max_turn": 28,         # only latch within the opening (past this the pattern is set)
        "detect_min_fixed_waves": 3,   # repeated + escalating waves; rejects flat baseline dumps
        "detect_min_wave_scouts": 3,   # ignore one-scout probes when establishing fixed-lane play
        "detect_fixed_lane_share": 0.8,
        "detect_min_wave_growth": 1,   # jpaulson's attack threshold escalates every fired wave
        # --- kill-zone: extra UPGRADED turrets covering the fixed left descent channel ---
        "channel_turrets": [[9, 7], [10, 6], [11, 5], [8, 6], [12, 4], [9, 5], [12, 3], [13, 2]],
        # --- interceptor screen on the descent lane (body-block + 20-dmg/hit vs the shielded wave) ---
        "intercept_tiles": [[13, 0], [12, 1], [11, 2]],
        "intercept_base": 4,           # interceptors floor per turn (kills small early waves)
        "intercept_per_mp": 0.34,      # + this * enemy banked MP (forecast the escalating wave)
        "intercept_max": 16,           # cap per turn
        "intercept_reserve_mp": 0.0,   # MP kept back from the screen for the demolisher poke
        # --- demolisher poke into the enemy's lighter center (hold/extend our HP lead) ---
        "demo_enable": True,
        "demo_tiles": [[14, 0], [13, 0]],
        "demo_min_surplus_mp": 9.0,    # only poke when MP beyond the screen exceeds this
        "demo_count": 4,
        "demo_every": 3,               # fire the poke at most every N turns (bank between pokes)
    },
    # Scout-bank flood counter.  This is intentionally a separate signature from jpaulson:
    # a small *cumulative* defense, a scout-dominant mobile history, and repeated/higher-bank
    # income-sized waves are all required.  Income multiples make every detector threshold scale
    # with the live economy, while screen sizing reads live unit stats.
    "flood": {
        "enable": True,
        # Dense adaptive funnels are intentionally NOT rejected by structure
        # count: two observed large, nearly pure-scout bursts plus a live MP
        # bank are enough to arm the burst screen.
        "burst_enable": True,
        "burst_min_prior_waves": 2,
        "burst_lookback_turns": 12,
        "burst_min_scout_share": 0.90,
        "detect_bank_income_mult": 2.0,
        "detect_high_bank_income_mult": 3.0,
        "detect_wave_income_mult": 1.25,
        "detect_min_prior_waves": 2,
        "detect_cumulative_structure_sp_fraction": 0.18,
        "detect_cumulative_structure_count_fraction": 0.05,
        "detect_min_scout_mobile_share": 0.95,
        "detect_mobile_history_turns": 64,
        "mode_latch_turns": 6,
        # Strict edge-response gate: no screen or flood-only upgrades before
        # a proven losing pure-scout breach.  This does not inspect opponent
        # structures or upgrades, so a sparse real flood remains eligible.
        "strict_min_scout_spend_share": 0.90,
        "strict_max_non_scout_spend_share": 0.10,
        "breach_lookback_turns": 3,
        # A real flood must keep us essentially scoreless after the opening.
        # This prevents an early losing edge breach from diverting an offense
        # that is already out-racing a scout flooder.
        "seamless_max_our_breaches": 4,
        "seamless_grace_turn": 12,
        "screen_damage_margin": 1.0,
        "screen_mobile_cap": 192,
        "lane_reinforcement_pairs": 1,
        "breach_reinforcement_upgrades": 2,
        # Disabled by default for partial/older params files.  The packaged
        # cfr2_edge params opt in, but the tail still requires a committed v3
        # response followed by a same-tile re-breach.
        "breaker_enable": False,
        "breaker_rebreach_window_turns": 3,
        "breaker_deadline_reserve_s": 0.05,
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
        self.safety = d["safety"]
        self.defense_bias = d["defense_bias"]
        self.offense = d["offense"]
        self.jpaulson = d["jpaulson"]
        self.flood = d["flood"]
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
