"""Featurize a self-play record (from pipelines/selfplay/extract.py) into a fixed vector.

Board = 28x28. Per-type presence/HP grids for both players + scalar economy features. Kept simple and
cheap so the resulting value net is sub-ms at inference (it plugs into the 15s-budget search / SoG oracle).
"""
from __future__ import annotations
import numpy as np

N = 28
STRUCT = ["FF", "EF", "DF"]   # walls, supports, turrets (persistent) — use HP
MOBILE = ["PI", "EI", "SI"]   # scouts, demolishers, interceptors (this turn) — use presence
FEAT_DIM = N * N * (len(STRUCT) * 2 + len(MOBILE) * 2) + 5   # my+opp struct(HP) + my+opp mobile(pres) + 5 scalars


def _grid_hp(cells):
    g = np.zeros((N, N), dtype=np.float32)
    for c in cells:
        x, y = int(c[0]), int(c[1])
        if 0 <= x < N and 0 <= y < N:
            g[y, x] = (float(c[2]) if len(c) > 2 else 1.0)
    return g


def featurize(rec) -> np.ndarray:
    st = rec["state"]
    planes = []
    for t in STRUCT:                       # my structures — HP
        planes.append(_grid_hp(st["my"][t]) / 120.0)
    for t in STRUCT:                       # opp structures — presence (opp HP not given)
        planes.append((_grid_hp(st["opp"][t]) > 0).astype(np.float32))
    for t in MOBILE:                       # my mobiles — presence
        planes.append((_grid_hp(st["my"][t]) > 0).astype(np.float32))
    for t in MOBILE:                       # opp mobiles — presence
        planes.append((_grid_hp(st["opp"][t]) > 0).astype(np.float32))
    grid = np.concatenate([p.ravel() for p in planes])
    scal = np.array([
        st["my_hp"] / 40.0, st["opp_hp"] / 40.0,
        st["my_sp"] / 40.0, st["my_mp"] / 40.0,
        min(rec.get("turn", 0), 100) / 100.0,
    ], dtype=np.float32)
    return np.concatenate([grid, scal]).astype(np.float32)


def label_value(rec) -> float:
    """Target = win (0/1) for the acting player. (swap to hp_delta_this_turn for a denser reward.)"""
    return float(rec["value"]["win"])
