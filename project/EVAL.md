# Eval kit — quickstart

A fast, parity-exact simulation engine + tooling to **test algos against each other, across configs,
and against a zoo of past winners** — locally, without waiting on the Java engine per game.

## Prereqs

- **Java** (runs `engine.jar`) and **Python 3.9+** with **numpy** (`pip install numpy`).
- The Rust sim core ships prebuilt for **Linux x86_64** and **macOS arm64** — no build step. Other
  platforms fall back to pure-Python automatically.

## Run a match (any two algos, both sides)

```bash
# rr = N games each side; run = single game
python3 engine/harness.py rr agents/search_v8_l00_hard5 zoo/jpaulson_edge5 --games 3
python3 engine/harness.py rr agents/baseline agents/starter --games 2 --config configs/competition.json
```

Any algo folder works as an argument — your own, `agents/`, or anything in `zoo/`.

## Test across configs (does a strategy transfer?)

```bash
for cfg in competition pc_defense pc_noshield pc_richecon starter; do
  python3 engine/harness.py rr agents/search_v8_l00_hard5 zoo/jpaulson_edge5 \
    --games 2 --config configs/$cfg.json
done
```

`configs/` also has 10 adversarial rule-sets (zero/huge income, no/all shields, turret-range-0, …).

## Rank a field (Elo / Nash)

```bash
python3 engine/arena.py       # Elo round-robin + win matrix over a set of algos
python3 engine/nash_eval.py   # Nash-averaged skill (fairer than win% for a non-transitive metagame)
```

## The zoo

40 past-winner sparring bots in `zoo/` — full list with source links in **[`zoo/zoo.md`](zoo/zoo.md)**.

## What's where

| path | what |
|---|---|
| `sim/` | fast parity-exact action-phase engine (Rust core + pure-Python fallback) — see `sim/README.md` |
| `engine/` | `harness` (matches), `arena` (Elo), `nash_eval`, `replay` parser, `bulk_sim` |
| `configs/` | competition + transfer + adversarial rule-sets |
| `zoo/` | 40 past-winner bots (`zoo.md` for the list) |
| `agents/` | our reference algos: `baseline`, `starter`, `search_v8_l00_hard5` |

## Notes

- `harness` finds `engine.jar` / `game-configs.json` at the repo root automatically; override with
  `TERMINAL_ENGINE_JAR` / `TERMINAL_GAME_CONFIG`.
- Match output goes to `results/` (safe to delete; consider adding it to `.gitignore`).
- **`zoo/` bots are third-party** (public OSS repos, provenance in `zoo/manifest.json`) — review their
  licenses before any public release.
