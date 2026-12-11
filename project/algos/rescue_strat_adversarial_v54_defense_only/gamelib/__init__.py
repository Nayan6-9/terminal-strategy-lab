"""Expose the frozen v5.1 starter-kit gamelib without duplicating it."""
from pathlib import Path

__path__ = [str(Path(__file__).resolve().parents[2]
                / "rescue_strat_adversarial_v51" / "gamelib")]

from .algocore import AlgoCore  # noqa: E402,F401
from .game_map import GameMap  # noqa: E402,F401
from .game_state import GameState  # noqa: E402,F401
from .unit import GameUnit  # noqa: E402,F401
from .util import debug_write  # noqa: E402,F401

__all__ = ["algocore", "game_state", "game_map", "navigation", "unit", "util"]
