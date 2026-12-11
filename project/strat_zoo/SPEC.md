# Shared build contract — Terminal agents in this repo

Read this before any `strat_zoo/wo_*.md`. Working dir: `/Users/your-user/Dev/terminal`.

## The game (facts; NEVER hardcode stats — read from config)
28×28 diamond board, SP(cores)+MP(bits) economy, simultaneous hidden deploys, deterministic action phase.
Units FF=Wall / EF=Support(SHIELDS this config) / DF=Turret / PI=Scout / EI=Demolisher / SI=Interceptor.
Live rules in `configs/competition.json`; each event ships a MODIFIED config, so read every stat from cfg.
15s soft / 35s hard per-turn; a crash or timeout in `on_turn` = forfeit.

## Agent interface (copy `algos/baseline/` as the skeleton)
`algo_strategy.py` subclasses `gamelib.AlgoCore`; implements `on_game_start(config)` and
`on_turn(turn_state)`; deploys via `game_state.attempt_spawn(UNIT, [[x,y],...])` / `attempt_upgrade` /
`attempt_remove`. Ship `run.sh`, `run.ps1`, `algo.json`, and a bundled `gamelib/` (copy from `algos/baseline/gamelib`).

## The fast sim (for any search/CFR/SoG rollouts)
`sim/` resolves ONE action phase, byte-exact vs engine.jar, ~2.7-4.2k rollouts/s:
- `simulate_action_phase(state, cfg, max_frames=200)` — pure-Python reference.
- `compiled_core.simulate_action_phase_rs(state, cfg, safe=True)` — Rust core (3-tier loader; falls back).
- Build a `State` from a board + `configs/*.json` via `sim/{state,config_sim,gameconfig}.py`.
**Reuse `algos/search_v8_l00_hard5/{simlib,oracle}/` as a worked example** of wiring the sim + enumerating
macro-actions (`oracle/enumerator.py`), scoring via the value fn (`oracle/value.py`), opponent threat
columns (`oracle/opponent_model.py`), and the never-forfeit safety wrapper (`oracle/safety.py`,
`algo_strategy.py`). Bundle the sim `.so` (Linux-x86_64 + your platform) so it runs on the server.

## Hard requirements (every agent)
- **Never forfeit**: wrap `on_turn` so any exception/deadline still submits a legal (even empty) turn.
- **Deadline-safe**: a monotonic per-turn watchdog; always finish under 35s even under CPU contention.
- **No hardcoded stats**: read costs/damage/HP/ranges/income from cfg.
- **Deterministic** given a fixed seed (for reproducible eval).

## How your work is graded (reviewer runs this, not you)
```
python3 engine/harness.py rr strat_zoo/<name> algos/<opp> --games 3 --config configs/competition.json
```
vs opp ∈ {algos/baseline, algos/starter, algos/zoo/jpaulson_edge5, algos/search_v8_l00_hard5}, both sides.
Report: win% per opp, worst p99 turn time, 0 crashes/timeouts. Be HONEST if the attempt is weak — a
working, well-documented prototype that loses is a fine result; a hidden crash is a competition loss.

## Report to `strat_zoo/results/<name>_report.md`: design, what you built, the eval table, residual risks.
