"""2-phase CRN matrix-game search + belief-independent floor + DEPTH-2 lookahead (search_v8).

The sim is deterministic given (my_plan, opp_sample), so a turn is a matrix game M[i,j] with no
per-cell noise; all variance is over opponent columns. We therefore:
  - fix ONE seed-fixed, common opponent column set (CRN) used for EVERY candidate;
  - Phase 1: score all candidates vs column 0 (the best-response prior), cull to top-N;
  - Phase 2: re-score survivors vs the full threat set and commit the matrix-game row score
    s1 = (1-lambda_floor) * EV_belief(row) + lambda_floor * min_j(row[j]).
    The EV term uses opponent-model belief weights; the floor deliberately ignores belief and mins
    over EVERY threat macro-action in the set.
  - DEPTH-2 (search_v3): the top `depth2_top_n` survivors by s1 get a +1-turn projection
    (oracle/depth.py): accrue the deploy-phase economy, continue our fortress, let the opponent
    play its BANKED best-response wave, take the better of {bank, dump our banked wave},
    re-simulate, and commit argmax of `combined = blend*s1 + (1-blend)*s2`. This values a
    multi-turn banked-shielded-wave (ours AND theirs) that the 1-ply score cannot see.
The sim call is the ~40x COMPILED CORE (simulate_action_phase_rs, safe=True) with a byte-exact
pure-Python fallback. The deadline is checked BEFORE every rollout (phase-1, phase-2, AND depth-2);
on fire we return best-so-far. hold-all-MP is a candidate, so banking wins whenever its combined
score beats every attack — no EV threshold.
"""
from __future__ import annotations
import sys
from pathlib import Path

_SIMDIR = Path(__file__).resolve().parent.parent / "simlib"
sys.path.insert(0, str(_SIMDIR))
from compiled_core import simulate_action_phase_rs, core_available  # noqa: E402
from .adapter import build_state, MSpec, _NEW_BASE, DF, EF, PI
from . import lanes
from .opponent_model import OppSample
from .depth import depth2_score
from .value import matrix_game_score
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
    projected_structs = sample.structures if sample.structures is not None else enemy_structs
    projected_sp = enemy_sp if sample.sp_left is None else sample.sp_left
    st = build_state(turn, prep, my_hp, opp_hp, projected_structs,
                     sample.mobiles, projected_sp, sample.mp_left)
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
    return OppSample(mobs, round(opp_mp - n * sc, 4), "best_response", adversarial=True)


def search(preps, enemy_structs, enemy_sp, samples, valuefn, cfg,
           my_hp, opp_hp, turn, params, should_stop, opp_mp=0.0, safe_idx=0):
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
    lambda_floor = params.search.get("lambda_floor", params.search.get("maximin_weight", 0.6))
    db = getattr(params, "_defense_bias_cache", None)
    if db is None:
        db = defense_bias(cfg, params)
    use_v7_mode = db >= params.defense_bias.get("double_oracle_br_min_bias", 0.05) \
        and params.defense_bias.get("v7_maximin_mode", True)
    if db > 0:
        d = params.defense_bias
        lambda_floor = min(d.get("lambda_floor_cap", 0.55),
                           lambda_floor + db * d.get("lambda_floor_add", 0.65))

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

    # --- Phase 2: survivors vs full matrix; s1 = (1-lambda)EV_belief + lambda*worst_case ---
    best_mean = None
    best_mean_idx = survivors[0]
    s1_by_i = {}          # candidate -> phase-2 matrix-game score s1
    worst_col_by_i = {}   # candidate -> argmin column among completed threat cells
    phase = "phase1"
    for i in survivors:
        vals_by_j = {0: M[(i, 0)]}
        vals = [M[(i, 0)]]
        adv = [M[(i, 0)]] if use_v7_mode and columns[0].adversarial else []
        row_complete = True
        for j in col_idx:
            if should_stop() or rollouts >= max_rollouts:
                row_complete = False
                break
            v = _rollout(cfg, valuefn, preps[i], my_hp, opp_hp, enemy_structs, enemy_sp, columns[j], turn)
            M[(i, j)] = v
            rollouts += 1
            vals_by_j[j] = v
            vals.append(v)
            if use_v7_mode and columns[j].adversarial:
                adv.append(v)
            phase = "phase2"
        if not row_complete:
            break
        if use_v7_mode:
            mean = sum(vals) / len(vals)
            w_min = params.search.get("maximin_weight", 0.6)
            score = (w_min * min(adv) + (1.0 - w_min) * mean) if adv else mean
        else:
            ordered_js = sorted(vals_by_j)
            vals = [vals_by_j[j] for j in ordered_js]
            weights = [getattr(columns[j], "belief_weight", 1.0) for j in ordered_js]
            score, _ev, _worst = matrix_game_score(vals, weights, lambda_floor)
        s1_by_i[i] = score
        worst_col_by_i[i] = min(vals_by_j, key=lambda j: vals_by_j[j])
        if best_mean is None or score > best_mean:
            best_mean, best_mean_idx = score, i
        if should_stop() or rollouts >= max_rollouts:
            break

    if best_mean is None:
        return SearchResult(best_idx, best_score, rollouts, "phase1", "phase2 skipped")

    # --- DEPTH-2: project the top survivors one turn forward; commit argmax combined = blend*s1+(1-blend)*s2 ---
    d2_n = bounded_count(params.search.get("depth2_top_n", 6), max(1, len(survivors)))
    if not core_available():                 # pure-python fallback: keep depth-2 tiny (budget adapts)
        d2_n = min(d2_n, params.search.get("depth2_top_n_python", 2))
    blend = params.search.get("depth2_blend", 0.6)
    if params.search.get("depth2_enable", True) and d2_n > 0 and not should_stop():
        # each depth-2 line faces that row's current worst completed threat column
        scored2 = sorted(s1_by_i.items(), key=lambda kv: -kv[1])[:d2_n]
        best_comb = None
        best_comb_idx = best_mean_idx
        did_depth = False
        depth_complete = True
        fixed_d2_col = columns[-1] if use_v7_mode and br is not None else columns[0]
        for i, s1 in scored2:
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
            comb = blend * s1 + (1.0 - blend) * s2
            did_depth = True
            if best_comb is None or comb > best_comb:
                best_comb, best_comb_idx = comb, i
        if depth_complete and did_depth and best_comb is not None:
            return SearchResult(best_comb_idx, best_comb, rollouts, "depth2", "ok")

    return SearchResult(best_mean_idx, best_mean, rollouts, phase, "ok")
