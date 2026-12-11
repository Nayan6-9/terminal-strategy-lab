"""Per-(type, upgraded) stat lookup for the simulator (spec Section 6.3).

Thin wrapper over engine/gameconfig.py. Upgrade inheritance is copy-then-patch: the upgraded
variant clones the fully-populated base and overlays only the keys present in the `upgrade` dict
(missing keys inherit the base value). That semantics lives in gameconfig.UnitStats.upgraded();
we reuse it here so there is a single source of truth for stats.
"""
from __future__ import annotations
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
from gameconfig import GameConfig, UnitStats, UNIT_INDEX  # noqa: E402

IDX_TO_SH = {0: "FF", 1: "EF", 2: "DF", 3: "PI", 4: "EI", 5: "SI"}


class SimConfig:
    """Stat lookup keyed by (type_idx, upgraded). Caches the two variants per type."""

    def __init__(self, path=None, raw=None):
        self.cfg = GameConfig(path, raw=raw) if raw is not None else GameConfig(path)
        self._cache = {}
        for idx, sh in IDX_TO_SH.items():
            base = self.cfg.units[sh]
            self._cache[(idx, False)] = base
            self._cache[(idx, True)] = base.upgraded()

    def stat(self, type_idx: int, upgraded: bool) -> UnitStats:
        return self._cache[(type_idx, bool(upgraded))]

    def full_hp(self, type_idx: int, upgraded: bool) -> float:
        return float(self.stat(type_idx, upgraded).health)

    # resource / income passthroughs
    @property
    def starting_hp(self):
        return self.cfg.starting_hp

    @property
    def sp_per_round(self):
        return self.cfg.sp_per_round

    def mp_income(self, turn):
        return self.cfg.mp_income(turn)

    def project_mp(self, current_mp, from_turn, turns_ahead):
        return self.cfg.project_mp(current_mp, from_turn, turns_ahead)
