# WORK ORDER — sog2_val: plug the learned value net into sog2's CVPN leaf value → strat_zoo/sog2_val

## Roles
The reviewer is planner + INDEPENDENT verifier (re-gates via
`tools/run_gate.py strat_zoo/sog2_val`; you do NOT self-grade). Read `strat_zoo/SPEC.md`,
`pipelines/rl/POSTTRAIN.md`, `strat_zoo/sog2/oracle/value.py`, `strat_zoo/sog2/oracle/sog_search.py`,
`pipelines/rl/features.py`, `pipelines/rl/train_value.py` FIRST. Working dir
`/Users/your-user/Dev/terminal`. Target: **`strat_zoo/sog2_val/`** (copy `strat_zoo/sog2/` first;
leave `sog2/` untouched).

## Context (RSL iteration 1 — the learned CVPN)
The cluster RL job produced **`results/value_net.pt`** — a `ValueNet` (`pipelines/rl/train_value.py`:
9413→256→128→1, BCEWithLogits so the output is a **logit**; `P(win)=sigmoid(logit)`) trained on 25,466
self-play (state,outcome) records to **96.9% val-acc**. Goal: use it as sog2's learned leaf value and
measure whether it beats sog2's verified **10/15**. **This is a torch-backed OFFLINE EVAL variant**
(the Mac has torch+numpy) — NOT the stdlib-only submission; productionizing (Rust/stdlib inference) only
happens if this wins. Say so in the report.

## Task
1. **`oracle/learned_value.py`:** load `value_net.pt` once at startup (bundle a copy in
   `strat_zoo/sog2_val/value_net.pt`; load with `torch`, `eval()`, `torch.no_grad()`, CPU). Add
   `featurize_state(post_state, cfg, my_player=1)` that marshals a sog2 `State` into the exact `rec`
   `featurize()` expects (`pipelines/rl/features.py`): per-type FF/EF/DF/PI/EI/SI cell lists for
   `my`/`opp` (from `my_player`'s perspective — walls/supports/turrets with HP, mobiles as presence)
   + scalars `my_hp/opp_hp/my_sp/my_mp/turn`. **Perspective must match training** (value = P(win) for
   the searching player = P1/my). Reuse `features.featurize` + `train_value.ValueNet` directly
   (add repo root to `sys.path`); do not re-implement the arch.
2. **Blend into the leaf value (don't blindly replace):** wrap `ValueFn` so `score(post, summary, n)`
   returns `u_heuristic + w_net · value_scale · (2·P(win) − 1)` — i.e. center P(win) to [−1,1] and scale
   to the heuristic utility's range. Expose `value_net_weight` (`w_net`) and `value_scale` in
   `params.json` (default `w_net` ~0.5, `value_scale` ~ the hp_weight·40 magnitude so the net can move
   the argmax without dominating). A `w_net=0` must exactly reproduce sog2.
3. **Never-TLE:** featurize+forward per leaf adds latency. **Memoize** P(win) by the same per-turn state
   key sog2 already uses for its rollout memo (one net eval per unique resolved leaf state). Keep the
   anytime deadline + alarm reserve. Instrument added latency; **p99 turn < 8s** must hold on the field.
4. Deterministic (fixed seed), never-forfeit. If torch import fails, fall back to pure heuristic
   `ValueFn` (log it) — must never crash the agent.

## Acceptance (the reviewer verifies on the widened 15-bot gate via `tools/run_gate.py strat_zoo/sog2_val`)
- Runs 0 crashes/timeouts, p99 < 8s. Report the added-latency + net-eval-count table.
- **The question: does the learned value beat sog2's 10/15?** Report your own field run, but the reviewer's
  independent gate is authoritative. **Be honest** — the 96.9% val-acc is likely inflated by easy
  late-game states; the net may be miscalibrated for the mid-game states search actually visits. If
  `sog2_val ≤ 10/15`, that's a legitimate finding (the value net needs denser targets / more self-play /
  a per-turn-margin label — note which). Also report a small `w_net` sweep (0, 0.25, 0.5, 1.0) showing
  strength vs w_net.

## Report → `strat_zoo/results/sog2_val_report.md`: the marshaling/blend wiring, the params, the
w_net sweep, added latency, and the honest verdict (does learned value help vs sog2's 10/15?).
## Constraints: write ONLY under `strat_zoo/sog2_val/`, `strat_zoo/results/`. Reuse (don't modify)
`sim/`, `algos/`, `strat_zoo/sog2/`, `pipelines/`.
