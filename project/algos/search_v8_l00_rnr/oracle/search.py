"""2-phase CRN matrix search + pure-strategy RNR/DBR + DEPTH-2 lookahead.

The sim is deterministic given (my_plan, opp_sample), so a turn is a matrix game M[i,j] with no
per-cell noise; all variance is over opponent columns. We therefore:
  - fix ONE seed-fixed, common opponent column set (CRN) used for EVERY candidate;
  - Phase 1: score all candidates vs column 0 (the best-response prior), cull to top-N;
  - Phase 2: re-score survivors vs the full threat set. Pure RNR maximizes belief-weighted EV
    subject to min_j M[i,j] >= tau * max_i min_j M[i,j]. DBR confidence-weights tau using the
    existing observed-wave / anti-jpaulson evidence. tau=0 is the exact pure-EV control.
  - DEPTH-2 (search_v3): the top `depth2_top_n` RNR-eligible survivors get a +1-turn projection
    (oracle/depth.py): accrue the deploy-phase economy, continue our fortress, let the opponent
    play its BANKED best-response wave, take the better of {bank, dump our banked wave},
    re-simulate, and commit argmax of `combined = blend*EV + (1-blend)*s2` within the same RNR
    feasible set. This values a
    multi-turn banked-shielded-wave (ours AND theirs) that the 1-ply score cannot see.
The sim call is the ~40x COMPILED CORE (simulate_action_phase_rs, safe=True) with a byte-exact
pure-Python fallback. The deadline is checked BEFORE every rollout (phase-1, phase-2, AND depth-2);
on fire we return best-so-far. hold-all-MP is a candidate, so banking wins whenever its combined
score beats every attack — no EV threshold.
"""
from __future__ import annotations
import os
import sys
from pathlib import Path

_SIMDIR = Path(__file__).resolve().parent.parent / "simlib"
sys.path.insert(0, str(_SIMDIR))
from compiled_core import simulate_action_phase_rs, core_available  # noqa: E402
from .adapter import build_state, MSpec, _NEW_BASE, DF, EF, PI
from . import lanes
from .opponent_model import OppSample
from .depth import depth2_score
from .value import dbr_security_tau, payoff_stats, restricted_nash_response
from .defense_bias import defense_bias
from .safety import bounded_affordable, bounded_count, finite_number, mobile_cap


class SearchResult:
    def __init__(self, best_idx, best_score, rollouts, phase, note):
        self.best_idx = best_idx
        self.best_score = best_score
        self.rollouts = rollouts
        self.phase = phase
        self.note = note


def _rollout_post(cfg, valuefn, prep, my_hp, opp_hp, enemy_structs, enemy_sp, sample, turn):
    """One action-phase rollout via the COMPILED core (safe=True). Returns (score, post_state)."""
    st = build_state(turn, prep, my_hp, opp_hp, enemy_structs,
                     sample.mobiles, enemy_sp, sample.mp_left)
    post, summary, _meta = simulate_action_phase_rs(st, cfg, max_frames=200, safe=True)
    return valuefn.score(post, summary, prep.n_mobiles), post


def _rollout(cfg, valuefn, prep, my_hp, opp_hp, enemy_structs, enemy_sp, sample, turn):
    return _rollout_post(cfg, valuefn, prep, my_hp, opp_hp, enemy_structs, enemy_sp, sample, turn)[0]


def _best_response_column(cfg, prep, enemy_structs, opp_mp, params):
    """#1: enemy's least-damage lane vs THIS resolved defense -> a max-MP shielded scout rush."""
    o = params.opponent
    cap = mobile_cap(params)
    sc = finite_number(cfg.stat(PI, False).cost_mp, 0.0, lower=0.0)
    opp_mp = finite_number(opp_mp, 0.0, lower=0.0)
    if opp_mp < sc or sc <= 0:
        return None
    walls = {(s.x, s.y) for s in prep.structs}
    for s in enemy_structs:
        walls.add((s.x, s.y))
    cov = lanes.turret_coverage(prep.structs, cfg, player=1)
    res = lanes.least_damage_lane(walls, cov, lanes.enemy_spawn_tiles())
    if res is None:
        return None
    tile = res[0]
    shield = o.get("sample_scout_shield", 0.0)
    if shield <= 0:
        shield = 2.0 * cfg.stat(EF, False).shield_per_unit
    n = bounded_affordable(opp_mp, sc, cap)
    if n <= 0:
        return None
    hint = _NEW_BASE
    mobs = []
    for _ in range(n):
        mobs.append(MSpec(tile[0], tile[1], PI, cfg.full_hp(PI, False), 2, hint, shield))
        hint += 1
    # This is an adversarial security column, not part of the learned belief q.
    return OppSample(mobs, round(opp_mp - n * sc, 4), "best_response", adversarial=True,
                     belief_weight=0.0)


def search(preps, enemy_structs, enemy_sp, samples, valuefn, cfg,
           my_hp, opp_hp, turn, params, should_stop, opp_mp=0.0, safe_idx=0,
           observed_waves=0, belief_identified=False):
    """preps: list[Prepared]; samples: CRN OppSample list (samples[0]=prior). Returns SearchResult."""
    n = len(preps)
    if n == 0:
        return SearchResult(0, 0.0, 0, "none", "no candidates")
    safe_idx = max(0, min(n - 1, int(safe_idx)))
    max_rollouts = bounded_count(params.search["max_rollouts"], 100000)
    top_n = max(1, bounded_count(params.search["phase2_top_n"], max(1, n)))
    if not samples:
        samples = [OppSample([], finite_number(opp_mp, 0.0, lower=0.0),
                             "threat_bank", belief_weight=1.0)]
    base_tau = params.search.get("rnr_tau", 0.75)
    # Experiment-only hook used by tools/experiments/rnr wrappers. The submitted/default variant
    # remains fully specified by params.json.
    if os.environ.get("TERMINAL_RNR_TAU") is not None:
        base_tau = os.environ.get("TERMINAL_RNR_TAU")
    dbr_params = params.search
    if os.environ.get("TERMINAL_RNR_DBR") is not None:
        dbr_params = dict(params.search)
        dbr_params["rnr_dbr_enable"] = os.environ.get("TERMINAL_RNR_DBR", "1").lower() \
            not in ("0", "false", "no", "off")
    tau = dbr_security_tau(base_tau, turn, observed_waves, belief_identified, dbr_params)
    db = getattr(params, "_defense_bias_cache", None)
    if db is None:
        db = defense_bias(cfg, params)
    use_v7_mode = db >= params.defense_bias.get("double_oracle_br_min_bias", 0.05) \
        and params.defense_bias.get("v7_maximin_mode", True)
    rollouts = 0
    best_idx = 0
    best_score = None
    M = {}

    # --- Phase 1: all candidates vs column 0 (best-response prior) ---
    scored1 = []
    for i in range(n):
        if should_stop() or rollouts >= max_rollouts:
            break
        v = _rollout(cfg, valuefn, preps[i], my_hp, opp_hp, enemy_structs, enemy_sp, samples[0], turn)
        M[(i, 0)] = v
        rollouts += 1
        scored1.append((v, i))
        if best_score is None or v > best_score:
            best_score, best_idx = v, i

    if not scored1:
        return SearchResult(safe_idx, 0.0, rollouts, "phase1", "deadline before any rollout")
    if len(scored1) != n:
        return SearchResult(safe_idx, M.get((safe_idx, 0), 0.0), rollouts,
                            "phase1-incomplete", "incomplete phase1 -> safe row")

    scored1.sort(key=lambda z: -z[0])
    survivors = [i for _, i in scored1[:top_n]]

    # --- Phase 2 columns: the explicit, per-turn threat set from opponent_model.
    # Every survivor faces the same columns (CRN). Belief weights are only for EV; worst_case uses
    # all columns irrespective of those weights.
    columns = list(samples)
    br = None
    if use_v7_mode:
        br = _best_response_column(cfg, preps[survivors[0]], enemy_structs, opp_mp, params)
        if br is not None:
            columns.append(br)
    if not columns:
        columns = [OppSample([], opp_mp, "threat_bank", belief_weight=1.0)]
    if use_v7_mode:
        k2 = min(params.opponent["phase2_samples"], len(columns))
        col_idx = list(range(1, k2))
        if br is not None and (len(columns) - 1) not in col_idx:
            col_idx.append(len(columns) - 1)
    else:
        col_idx = list(range(1, len(columns)))

    # --- Phase 2: build complete rows, then solve the pure RNR filter+argmax once globally. ---
    row_stats = {}        # candidate -> (belief EV, belief-independent worst case)
    worst_col_by_i = {}   # candidate -> argmin column among completed threat cells
    phase = "phase1"
    for i in survivors:
        vals_by_j = {0: M[(i, 0)]}
        row_complete = True
        for j in col_idx:
            if should_stop() or rollouts >= max_rollouts:
                row_complete = False
                break
            v = _rollout(cfg, valuefn, preps[i], my_hp, opp_hp, enemy_structs, enemy_sp, columns[j], turn)
            M[(i, j)] = v
            rollouts += 1
            vals_by_j[j] = v
            phase = "phase2"
        if not row_complete:
            break
        ordered_js = sorted(vals_by_j)
        vals = [vals_by_j[j] for j in ordered_js]
        weights = [getattr(columns[j], "belief_weight", 1.0) for j in ordered_js]
        row_stats[i] = payoff_stats(vals, weights)
        worst_col_by_i[i] = min(vals_by_j, key=lambda j: vals_by_j[j])
        if should_stop() or rollouts >= max_rollouts:
            break

    if not row_stats:
        return SearchResult(best_idx, best_score, rollouts, "phase1", "phase2 skipped")

    rnr = restricted_nash_response(row_stats, tau)
    best_rnr_idx = rnr.best_idx
    best_rnr_score = rnr.best_ev

    # --- DEPTH-2: project only RNR-feasible rows and commit within that same security set. ---
    d2_n = bounded_count(params.search.get("depth2_top_n", 6), max(1, len(survivors)))
    if not core_available():                 # pure-python fallback: keep depth-2 tiny (budget adapts)
        d2_n = min(d2_n, params.search.get("depth2_top_n_python", 2))
    blend = params.search.get("depth2_blend", 0.6)
    if params.search.get("depth2_enable", True) and d2_n > 0 and not should_stop():
        # each depth-2 line faces that row's current worst completed threat column
        # Stable EV-only sorting preserves the old tau=0 control's survivor-order tie behavior.
        scored2 = sorted(((i, row_stats[i][0]) for i in rnr.eligible),
                         key=lambda kv: -kv[1])[:d2_n]
        best_comb = None
        best_comb_idx = best_rnr_idx
        did_depth = False
        depth_complete = True
        fixed_d2_col = columns[-1] if use_v7_mode and br is not None else columns[0]
        for i, belief_ev in scored2:
            if should_stop() or rollouts + 3 > max_rollouts:
                depth_complete = False
                break
            d2_col = fixed_d2_col if use_v7_mode else columns[worst_col_by_i.get(i, 0)]
            _s, post1 = _rollout_post(cfg, valuefn, preps[i], my_hp, opp_hp,
                                      enemy_structs, enemy_sp, d2_col, turn)
            rollouts += 1
            try:
                s2, d2_rollouts, complete = depth2_score(
                    cfg, valuefn, params, post1, turn, should_stop=should_stop)
                rollouts += d2_rollouts
                if not complete:
                    depth_complete = False
                    break
            except Exception:
                depth_complete = False
                break
            comb = blend * belief_ev + (1.0 - blend) * s2
            did_depth = True
            if best_comb is None or comb > best_comb:
                best_comb, best_comb_idx = comb, i
        if depth_complete and did_depth and best_comb is not None:
            floor_note = "off" if rnr.security_floor is None else f"{rnr.security_floor:.3g}"
            fb_note = " maximin-fallback" if rnr.used_maximin_fallback else ""
            return SearchResult(best_comb_idx, best_comb, rollouts, "depth2",
                                f"rnr tau={tau:.3g} floor={floor_note} "
                                f"eligible={len(rnr.eligible)}{fb_note}")

    floor_note = "off" if rnr.security_floor is None else f"{rnr.security_floor:.3g}"
    fb_note = " maximin-fallback" if rnr.used_maximin_fallback else ""
    return SearchResult(best_rnr_idx, best_rnr_score, rollouts, phase,
                        f"rnr tau={tau:.3g} floor={floor_note} "
                        f"eligible={len(rnr.eligible)}{fb_note}")
