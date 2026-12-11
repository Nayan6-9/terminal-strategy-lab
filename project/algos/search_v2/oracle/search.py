"""2-phase CRN search with an anytime deadline + best-response maximin (search_v2 — #1).

The sim is deterministic given (my_plan, opp_sample), so a turn is a matrix game M[i,j] with no
per-cell noise; all variance is over opponent columns. We therefore:
  - fix ONE seed-fixed, common opponent column set (CRN) used for EVERY candidate;
  - Phase 1: score all candidates vs column 0 (the best-response prior), cull to top-N;
  - #1: build a 1-iteration double-oracle best-response column — take the phase-1 winner's
    resolved board, find the enemy's least-damage lane over ALL its bottom-edge spawn tiles, size a
    max-MP SHIELDED scout rush there, and append it as an extra CRN column;
  - Phase 2: re-score survivors vs the adversarial columns (samples + BR column) and commit argmax
    of a GATED MAXIMIN score = w_min * min(adversarial cols) + (1-w_min) * mean(all cols), so we
    defend the seam the attacker would actually pick rather than the mean of a fixed prior.
The deadline is checked BEFORE every rollout; on fire we return best-so-far. hold-all-MP is one of
the candidates, so banking wins whenever its maximin score beats every attack — no EV threshold.
"""
from __future__ import annotations
import sys
from pathlib import Path

_SIMDIR = Path(__file__).resolve().parent.parent / "simlib"
sys.path.insert(0, str(_SIMDIR))
from simulator import simulate_action_phase  # noqa: E402
from .adapter import build_state, MSpec, _NEW_BASE, DF, EF, PI
from . import lanes
from .opponent_model import OppSample


class SearchResult:
    def __init__(self, best_idx, best_score, rollouts, phase, note):
        self.best_idx = best_idx
        self.best_score = best_score
        self.rollouts = rollouts
        self.phase = phase
        self.note = note


def _rollout(cfg, valuefn, prep, my_hp, opp_hp, enemy_structs, enemy_sp, sample, turn):
    st = build_state(turn, prep, my_hp, opp_hp, enemy_structs,
                     sample.mobiles, enemy_sp, sample.mp_left)
    post, summary, _sim = simulate_action_phase(st, cfg, max_frames=200)
    return valuefn.score(post, summary, prep.n_mobiles)


def _best_response_column(cfg, prep, enemy_structs, opp_mp, params):
    """#1: enemy's least-damage lane vs THIS resolved defense -> a max-MP shielded scout rush."""
    o = params.opponent
    sc = cfg.stat(PI, False).cost_mp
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
    n = int(opp_mp // sc)
    if n <= 0:
        return None
    hint = _NEW_BASE
    mobs = []
    for _ in range(n):
        mobs.append(MSpec(tile[0], tile[1], PI, cfg.full_hp(PI, False), 2, hint, shield))
        hint += 1
    return OppSample(mobs, round(opp_mp - n * sc, 4), "best_response", adversarial=True)


def search(preps, enemy_structs, enemy_sp, samples, valuefn, cfg,
           my_hp, opp_hp, turn, params, should_stop, opp_mp=0.0):
    """preps: list[Prepared]; samples: CRN OppSample list (samples[0]=prior). Returns SearchResult."""
    n = len(preps)
    if n == 0:
        return SearchResult(0, 0.0, 0, "none", "no candidates")
    max_rollouts = params.search["max_rollouts"]
    top_n = params.search["phase2_top_n"]
    w_min = params.search.get("maximin_weight", 0.6)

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
        return SearchResult(0, 0.0, rollouts, "phase1", "deadline before any rollout")

    scored1.sort(key=lambda z: -z[0])
    survivors = [i for _, i in scored1[:top_n]]

    # --- #1: 1-iteration double-oracle best-response column vs the phase-1 winner's board ---
    columns = list(samples)
    br = _best_response_column(cfg, preps[survivors[0]], enemy_structs, opp_mp, params)
    if br is not None:
        columns.append(br)
    k2 = min(params.opponent["phase2_samples"], len(columns))
    # always include the BR column (last) in phase 2
    col_idx = list(range(1, k2))
    if br is not None and (len(columns) - 1) not in col_idx:
        col_idx.append(len(columns) - 1)

    # --- Phase 2: survivors vs adversarial columns; commit argmax gated-maximin ---
    best_mean = None
    best_mean_idx = survivors[0]
    phase = "phase1"
    for i in survivors:
        vals = [M[(i, 0)]]
        adv = [M[(i, 0)]] if columns[0].adversarial else []
        for j in col_idx:
            if should_stop() or rollouts >= max_rollouts:
                break
            v = _rollout(cfg, valuefn, preps[i], my_hp, opp_hp, enemy_structs, enemy_sp, columns[j], turn)
            M[(i, j)] = v
            rollouts += 1
            vals.append(v)
            if columns[j].adversarial:
                adv.append(v)
            phase = "phase2"
        mean = sum(vals) / len(vals)
        score = (w_min * min(adv) + (1.0 - w_min) * mean) if adv else mean
        if best_mean is None or score > best_mean:
            best_mean, best_mean_idx = score, i
        if should_stop() or rollouts >= max_rollouts:
            break

    if best_mean is not None:
        return SearchResult(best_mean_idx, best_mean, rollouts, phase, "ok")
    return SearchResult(best_idx, best_score, rollouts, "phase1", "phase2 skipped")
