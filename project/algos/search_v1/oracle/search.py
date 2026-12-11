"""2-phase CRN search with an anytime deadline (citadel_reference_spec.md §7.1/§7.6,
discovery_methods_plan E2).

The sim is deterministic given (my_plan, opp_sample), so a turn is a matrix game M[i,j] with no
per-cell noise; all variance is over opponent columns. We therefore:
  - fix ONE seed-fixed, common opponent column set (CRN) used for EVERY candidate (no anti-CRN
    handoff between phases);
  - Phase 1: score all candidates vs column 0 (the prior), cull to top-N;
  - Phase 2: re-score survivors vs the remaining columns (incl. adversarial), commit argmax MEAN.
The deadline is checked BEFORE every rollout; on fire we return best-so-far. hold-all-MP is one of
the candidates, so banking wins whenever its simulated mean beats every attack — no EV threshold.
"""
from __future__ import annotations
import sys
from pathlib import Path

_SIMDIR = Path(__file__).resolve().parent.parent / "simlib"
sys.path.insert(0, str(_SIMDIR))
from simulator import simulate_action_phase  # noqa: E402
from .adapter import build_state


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


def search(preps, enemy_structs, enemy_sp, samples, valuefn, cfg,
           my_hp, opp_hp, turn, params, should_stop):
    """preps: list[Prepared]; samples: CRN OppSample list (samples[0]=prior). Returns SearchResult."""
    n = len(preps)
    if n == 0:
        return SearchResult(0, 0.0, 0, "none", "no candidates")
    max_rollouts = params.search["max_rollouts"]
    top_n = params.search["phase2_top_n"]
    k2 = min(params.opponent["phase2_samples"], len(samples))

    M = {}            # (i,j) -> value
    rollouts = 0
    best_idx = 0
    best_score = None

    # --- Phase 1: all candidates vs column 0 (CRN prior) ---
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

    # candidates that never got a phase-1 score keep their default (excluded from cull ranking)
    scored1.sort(key=lambda z: -z[0])
    survivors = [i for _, i in scored1[:top_n]]

    # --- Phase 2: survivors vs remaining CRN columns; commit argmax mean ---
    best_mean = None
    best_mean_idx = survivors[0]
    phase = "phase1"
    for i in survivors:
        vals = [M[(i, 0)]]
        for j in range(1, k2):
            if should_stop() or rollouts >= max_rollouts:
                break
            v = _rollout(cfg, valuefn, preps[i], my_hp, opp_hp, enemy_structs, enemy_sp, samples[j], turn)
            M[(i, j)] = v
            rollouts += 1
            vals.append(v)
            phase = "phase2"
        mean = sum(vals) / len(vals)
        if best_mean is None or mean > best_mean:
            best_mean, best_mean_idx = mean, i
        if should_stop() or rollouts >= max_rollouts:
            break

    if best_mean is not None:
        return SearchResult(best_mean_idx, best_mean, rollouts, phase, "ok")
    return SearchResult(best_idx, best_score, rollouts, "phase1", "phase2 skipped")
