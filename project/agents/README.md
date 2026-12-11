# `agents/` — our reference algos

- `baseline`   — hardened floor bot (corner turrets + reactive defense + MP-banked offense).
- `starter`    — pristine starter algo, for sparring.
- `search_v8_l00_hard5` — our current search-driven agent (matrix-game plan search over a
  vendored fast sim core; uses `sim/`). Ships a Linux-x86_64 `.so`; falls back to pure-Python.
- `rail_handplay` — elite front-rail hand-play agent (turret rail + door lease).

Run e.g. `python3 engine/harness.py rr agents/search_v8_l00_hard5 zoo/jpaulson_edge5 --games 3`.
