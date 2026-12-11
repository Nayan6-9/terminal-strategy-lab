# Baseline heuristic boundary + optimization patterns (base template guide)

What a *hand-heuristic* (no search) can and can't do in Terminal, and how to push one to its ceiling —
the guide for forking `strat_zoo/template/` (and understanding where search/CFR/SoG take over).

> **Evidence status (2026-07-15):** Algorithm names and headline scores in this guide are historical
> working labels, not certification of implementation, parity, robustness, or competitive rank. The
> cleanup audit found missing result artifacts for several related strat-zoo claims; re-run and retain a
> command/config/result manifest before promoting any number below.

## The boundary (measured, our data)

| tier | what it beats | what it loses to | example |
|---|---|---|---|
| **Floor** | the pristine starter, unadaptive rushers | any competent funnel/cannon, anything adaptive | `algos/baseline` — **beats starter 12-0**, but folds to snorkeldink / lostkids_2l / the elite |
| **Strong heuristic** | most of the mid-field, weak past-winners | search agents, the top past-winners, its hard-counters | `strat_zoo/frankenstein` (composite) — the practical ceiling of no-search |
| **Search / CFR / SoG** | the strong heuristics | (much narrower) | `search_v8_l00_hard5` — 14/15 on the widened gate |

**The boundary in one line:** a good heuristic wins on *breadth vs weak-to-mid opponents and config
robustness*, but a fixed policy is **exploitable** — it can't react to a specific opponent's plan within
the turn, so any adaptive/search opponent that finds its blind spot beats it (see the snorkeldink
hard-counter analysis, STRATEGY_LOG #23h). That reactivity is exactly what search buys.

## Optimization patterns for a base template

The `strat_zoo/template/` skeleton exposes phases as `params.json` knobs. Optimize in this order:

1. **Fix correctness first** — never-forfeit wrapper, deadline watchdog, read every stat from `cfg`
   (never hardcode). A crash/timeout is a competition loss; get this to 0 before tuning strength.
2. **Geometry before economy** — a config-relative, *symmetric* fortress (both flanks equal — asymmetry
   is the #1 exploited weakness, cf. the corner-seal work). Tune wall/turret placement + upgrade timing
   as a block; the leftmost/rightmost turret must cover its corner (turret range does NOT grow on upgrade).
3. **Offense as a threshold, not a schedule** — "bank MP until a shielded-scout cannon simulates a breach,
   then commit `commit_frac`" beats fixed-turn attacks. Expose the bank threshold + commit fraction + shield
   corridor as knobs.
4. **A few reactive triggers** — interceptor screen when a rush is detected; breach-reactive turret patch
   on the scored-on lane. Keep triggers *config-relative* (thresholds scale with income), or they misfire
   off-config.
5. **Sweep, don't hand-pick** — once the structure is right, tune the ~15-25 scalar knobs with **CMA-ES on
   the CPU cluster** against a *diverse* opponent pool + the config distribution (`pipelines/selfplay/` +
   `engine/arena.py`). Optimize **maximin/breadth** (beat everyone a bit), not peak vs one bot — the
   win-count format rewards breadth (see `docs/competition_format.md`).

### Common failure modes
- **Asymmetric flank** → adaptive bots attack the weak side (the snorkeldink/lostkids pattern). Mirror it.
- **Overfitting to a narrow tuning pool** → looks great, secretly loses to dropped opponents. Keep the pool wide.
- **Hardcoded stats** → silent misbehavior when the event config changes. Everything from `cfg`.
- **Fixed-schedule offense** → wastes MP into a defended lane. Gate on a simulated breach instead.

## When to graduate off heuristics
When a fixed policy keeps getting *exploited* by specific opponents (not just out-scaled), you've hit the
boundary — move to **per-turn search** (our `search_v*` line), which enumerates macro-actions and picks by
simulated EV, or **CFR/SoG** (`strat_zoo/{cfr,sog}/`) for a mixed, less-exploitable policy. The heuristic
stays valuable as the search's fast prior / fallback and as a sparring floor.
