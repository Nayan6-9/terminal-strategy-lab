# Community Tools & OSS Simulators — C1 / Citadel Terminal

> `[UNVERIFIED]` = primary content could not be fetched (`forum.c1games.com` refused all connections this session; forum tools cited by title/URL from search only).

## A. Engine / action-phase simulators (highest-value)
See the dedicated `simulatorRefs` for cross-validation targets. Summary:
- **TahaKhanM/CitadelTerminal** — https://github.com/TahaKhanM/CitadelTerminal — Python+Rust full action-phase + pathfinder reimplementation on the **2026 Citadel ruleset**, replay-parity verified (19 metrics @ 0 error / 87,677 frames / 23 replays vs engine.jar). The single best oracle to diff our simulator against, plus a decompiled `PathFinder.java` spec. **PRIMARY.**
- **PForet/TC1** — https://github.com/PForet/TC1 — Python native engine (RL-oriented), structural reference only; **stale numbers** (2019, pre-season-5).
- **C1GamesStarterKit gamelib** — https://github.com/correlation-one/C1GamesStarterKit — client-side pathing *estimate* + state parser; **no action-phase resolver**; KNOWN to mismatch the engine on wall-death-mid-turn. Parser reference, NOT a pathing oracle.
- **wz-ml/termite** — https://github.com/wz-ml/termite — RL agent; the Java->Python env port is an unfinished TODO. No working sim yet.
- (Ignore) **calum/terminal_game_engine** — https://github.com/calum/terminal_game_engine — a generic Rust terminal-graphics engine, unrelated to C1 Terminal despite the name.

## B. Map makers
- **kevinbai0/terminal-map-maker** — https://github.com/kevinbai0/terminal-map-maker (live: https://www.kevinbai.design/terminal-map-maker/; forum: https://forum.c1games.com/t/map-maker/742 `[UNVERIFIED]`). React/Next.js board-layout editor. Moderate use for manual defense sketching; not simulation.

## C. Replay viewers / parsers / analyzers
- **CitadelTerminal `tools/`** — https://github.com/TahaKhanM/CitadelTerminal/tree/HEAD/tools — the most complete open replay toolkit on the current ruleset: `analyze_replay.py`, `detailed_replay.py`, `batch_replays.py`, `extract_replay_features.py`, `replay_to_actions.py`, `replay_bridge.py`, `scrape_ranked_replays.py`, `bulk_download_my_replays.py`, plus agent skills (`analyze-replay`, `batch-replays`, `detailed-replay`). **Most useful.**
- **demorf/terminal_replay_parser** — https://github.com/demorf/terminal_replay_parser — Python. Flips P1/P2 (`--flip`), strips frames for small test files, extracts specific turns (`-t 6 -t 10`) for debugging. Builds on community "@Isaac" work. Moderate use for turn-level debugging.
- **demorf/cross_check** — https://github.com/demorf/cross_check — JS "tool for analyzing resources on terminal.c1games.com." `[UNVERIFIED]` resource/econ analysis.
- **RyanDraves `watch_replay.py`** — starter-kit contributions script; CLI replay watcher. Mirror: https://gitlab.si.umich.edu/dravesr/C1GamesStarterKit/-/blob/53578ca9/scripts/contributions/watch_replay.py (also vendored inside CitadelTerminal).
- Forum tools `[UNVERIFIED — server offline]`: [Playground like testing tool](https://forum.c1games.com/t/playground-like-testing-tool/1714) (recreates the playground + a "Matchviewer" gamestate visualizer, per snippet); [Season 5 Finale Visualization of top 10 players](https://forum.c1games.com/t/season-5-finale-visualization-of-top-10-players/1625); [Advanced leaderboard / better match overview](https://forum.c1games.com/t/advanced-leaderboard-and-better-overview-over-matches-played/1454).

## D. API / scraping (how replays & ladder data are obtained)
- **RyanDraves/terminal_svr** — https://github.com/RyanDraves/terminal_svr — Python "script to interact with the terminal api." Moderate use for programmatic ladder/replay pulls.
- **CitadelTerminal `scrape_ranked_replays.py` + `docs/workflow/OBTAINING_REPLAYS.md`** — https://github.com/TahaKhanM/CitadelTerminal/blob/HEAD/docs/workflow/OBTAINING_REPLAYS.md — documents that there is **no open API**: replays are pulled from the authenticated C1 REST API by driving the site's endpoints with **browser cookies**.
- Forum: [Using the Terminal API](https://forum.c1games.com/t/using-the-terminal-api/806) `[UNVERIFIED]` — community doc on the site's endpoints.

## E. Local arena / Elo / tournament harness
- **None purpose-built for C1 Terminal exists publicly.** Match-running is done via official `engine.jar` + starter-kit scripts (`scripts/run_match.py`, `test_algo_[OS]`, https://github.com/correlation-one/C1GamesStarterKit/blob/master/scripts/README.md). CitadelTerminal ran a bespoke 12-win/0-loss local benchmark against reconstructed opponents using its own Rust sim. Generic (non-C1) Elo tools (e.g. steelfire81/EloRater) exist but are unintegrated. `[UNVERIFIED]` that any shared C1 arena exists — **we'd build our own harness** (round-robin over cloned sparring partners via `run_match.py`, Elo/win-rate bookkeeping on top).

## F. Utility / reference libraries
- Official `gamelib/util.py` + `advanced.py` — https://github.com/correlation-one/C1GamesStarterKit/tree/master/python-algo/gamelib.
- **MarcoC81/python_docs** — https://github.com/MarcoC81/python_docs — "Open-source python docs from terminal.c1games.com" (API docs mirror; reference, not a lib).

## G. Replays / datasets — availability
**No public bulk replay dataset exists.** Replays are obtained per-account three ways: (1) download from `terminal.c1games.com` "My Global Replays" (⬇ button / DevTools Network -> `.replay`); (2) **scrape the authenticated REST API with your own browser cookies** (RyanDraves/terminal_svr; CitadelTerminal `scrape_ranked_replays.py`); (3) generate locally with `engine.jar` -> `.replay`. **Key fact:** line 1 of every `.replay` is the full live server config JSON — the authoritative unit values for whatever competition you're targeting. CitadelTerminal built its opponent model from **427 ranked replays** (parity-checked against 23) but does not redistribute them.