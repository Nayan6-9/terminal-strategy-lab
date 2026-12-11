"""Constrained, deterministic action decoder for factorised policy logits.

This is a legality layer, not an action-quality model.  It recomputes
config-derived costs, ownership, occupancy, upgrade status, spawn edges, and
resource balance after every emitted operation.  Its only preference ordering
is the learned policy logit (with index tie breaks), never a hand macro or a
matrix value.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any, Mapping, Optional, Sequence

try:
    from .contract import (
        BOARD_SIZE, BUDGET_BINS, INTENTS, MOBILE_UNITS, STATIONARY_OPS, ContractError,
        in_bounds, own_spawn, shorthand_map, sorted_argmax, unit_cost,
    )
    from .network import PolicyLogits
except ImportError:  # pragma: no cover - extracted python-algo layout
    from contract import (  # type: ignore
        BOARD_SIZE, BUDGET_BINS, INTENTS, MOBILE_UNITS, STATIONARY_OPS, ContractError,
        in_bounds, own_spawn, shorthand_map, sorted_argmax, unit_cost,
    )
    from network import PolicyLogits  # type: ignore


@dataclass(frozen=True)
class StationaryAction:
    operation: str
    xy: tuple[int, int]
    shorthand: Optional[str] = None


@dataclass(frozen=True)
class MobileAction:
    shorthand: str
    xy: tuple[int, int]
    count: int


@dataclass(frozen=True)
class ActionPlan:
    intent: str
    stationary: tuple[StationaryAction, ...]
    mobile: tuple[MobileAction, ...]
    checkpoint_id: str

    @property
    def is_hold(self) -> bool:
        return not self.stationary and not self.mobile


def _resource(game_state: Any, resource: str) -> float:
    token = getattr(game_state, resource)
    value = game_state.get_resource(token, 0)
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        return 0.0


def _cell_index(x: int, y: int) -> int:
    return y * BOARD_SIZE + x


def _score_cell(scores: Sequence[float], cells: Sequence[tuple[int, int]]) -> Optional[tuple[int, int]]:
    return min(cells, key=lambda xy: (-float(scores[_cell_index(*xy)]), _cell_index(*xy))) if cells else None


class _PlanningBoard:
    """Tiny transactional public board used only to construct one legal sequence."""

    def __init__(self, game_state: Any, config: Mapping[str, Any]) -> None:
        self.game_state = game_state
        self.config = config
        self.sh = shorthand_map(config)
        self.sp = _resource(game_state, "SP")
        self.mp = _resource(game_state, "MP")
        self.structures: dict[tuple[int, int], Any] = {}
        for xy in game_state.game_map:
            for unit in game_state.game_map[xy]:
                if int(getattr(unit, "player_index", 1)) == 0 and bool(getattr(unit, "stationary", False)):
                    self.structures[(int(xy[0]), int(xy[1]))] = unit

    def _home(self, xy: tuple[int, int]) -> bool:
        return in_bounds(*xy) and xy[1] < 14

    def build_cells(self) -> list[tuple[int, int]]:
        return [(x, y) for y in range(14) for x in range(BOARD_SIZE)
                if self._home((x, y)) and (x, y) not in self.structures]

    def upgrade_cells(self) -> list[tuple[int, int]]:
        result: list[tuple[int, int]] = []
        for xy, unit in self.structures.items():
            if bool(getattr(unit, "upgraded", False)) or bool(getattr(unit, "pending_removal", False)):
                continue
            shorthand = str(getattr(unit, "unit_type", ""))
            try:
                cost = unit_cost(self.config, shorthand, upgrade=True)
            except ContractError:
                continue
            if math.isfinite(cost[0]) and cost[0] <= self.sp and cost[1] <= self.mp:
                result.append(xy)
        return result

    def remove_cells(self) -> list[tuple[int, int]]:
        return [xy for xy, unit in self.structures.items() if not bool(getattr(unit, "pending_removal", False))]

    def can_build(self, shorthand: str, cap: float) -> bool:
        try:
            sp, mp = unit_cost(self.config, shorthand)
        except ContractError:
            return False
        return bool(self.build_cells()) and sp <= self.sp and mp <= self.mp and sp <= cap

    def apply_stationary(self, operation: str, xy: tuple[int, int], shorthand: Optional[str], cap: float) -> bool:
        if operation in ("wall", "turret", "support"):
            if shorthand is None or xy not in self.build_cells():
                return False
            sp, mp = unit_cost(self.config, shorthand)
            if sp > self.sp or mp > self.mp or sp > cap:
                return False
            # A minimal synthetic object keeps subsequent occupancy correct without
            # mutating the live GameState before execution.
            self.structures[xy] = type("PlannedUnit", (), {
                "unit_type": shorthand, "upgraded": False, "pending_removal": False,
            })()
            self.sp -= sp
            self.mp -= mp
            return True
        if operation == "upgrade":
            if xy not in self.upgrade_cells():
                return False
            unit = self.structures[xy]
            sp, mp = unit_cost(self.config, str(unit.unit_type), upgrade=True)
            if sp > self.sp or mp > self.mp or sp > cap:
                return False
            unit.upgraded = True
            self.sp -= sp
            self.mp -= mp
            return True
        if operation == "remove":
            if xy not in self.remove_cells():
                return False
            self.structures[xy].pending_removal = True
            return True
        return False

    def spawn_cells(self) -> list[tuple[int, int]]:
        return [(x, y) for y in range(14) for x in range(BOARD_SIZE)
                if own_spawn(x, y) and (x, y) not in self.structures]

    def affordable_mobile(self, shorthand: str, cap: float) -> int:
        try:
            _sp, mp = unit_cost(self.config, shorthand)
        except ContractError:
            return 0
        if mp <= 0.0 or cap <= 0.0:
            return 0
        return max(0, min(int(self.mp // mp), int(cap // mp)))

    def apply_mobile(self, shorthand: str, xy: tuple[int, int], count: int, cap: float) -> bool:
        if xy not in self.spawn_cells() or count < 1 or count > self.affordable_mobile(shorthand, cap):
            return False
        _sp, mp = unit_cost(self.config, shorthand)
        self.mp -= count * mp
        return True


class LegalDecoder:
    """Maps one policy forward pass to one ordered legal action stream."""

    def __init__(self, config: Mapping[str, Any]) -> None:
        self.config = config
        self.sh = shorthand_map(config)

    @staticmethod
    def _budget(logits: Sequence[float], available: float) -> float:
        choice = sorted_argmax(logits, range(len(BUDGET_BINS)))
        return available * BUDGET_BINS[choice if choice is not None else 0]

    @staticmethod
    def _count(logits: Sequence[float], affordable: int) -> int:
        choice = sorted_argmax(logits, range(len(BUDGET_BINS)))
        if choice is None or affordable < 1:
            return 0
        fraction = BUDGET_BINS[choice]
        return max(1, min(affordable, int(math.ceil(affordable * fraction))))

    def _stationary_possible(self, board: _PlanningBoard, sp_cap: float, allowed: Sequence[str]) -> bool:
        for operation in allowed:
            if operation in ("wall", "turret", "support"):
                if board.can_build(self.sh[operation], sp_cap):
                    return True
            elif operation == "upgrade":
                for xy in board.upgrade_cells():
                    unit = board.structures[xy]
                    cost_sp, _cost_mp = unit_cost(self.config, str(unit.unit_type), upgrade=True)
                    if cost_sp <= sp_cap:
                        return True
            elif operation == "remove" and board.remove_cells():
                return True
        return False

    def _mobile_possible(self, board: _PlanningBoard, mp_cap: float) -> bool:
        return bool(board.spawn_cells()) and any(board.affordable_mobile(self.sh[unit], mp_cap) > 0 for unit in MOBILE_UNITS)

    def _intent_mask(self, board: _PlanningBoard, sp_cap: float, mp_cap: float, packet_count: int) -> list[int]:
        stationary = self._stationary_possible(board, sp_cap, STATIONARY_OPS)
        mobile = packet_count > 0 and self._mobile_possible(board, mp_cap)
        allowed = [0]  # Bank/hold is a genuine policy action, not a fallback macro.
        if self._stationary_possible(board, sp_cap, ("wall", "turret", "support")):
            allowed.append(INTENTS.index("build"))
        if self._stationary_possible(board, sp_cap, ("upgrade",)):
            allowed.append(INTENTS.index("upgrade"))
        if self._stationary_possible(board, sp_cap, ("remove",)):
            allowed.append(INTENTS.index("remove"))
        if mobile:
            allowed.append(INTENTS.index("attack"))
        if stationary:
            allowed.append(INTENTS.index("defend"))
        if stationary or mobile:
            allowed.append(INTENTS.index("mixed"))
        return allowed

    def _allowed_operations(self, intent: str) -> tuple[str, ...]:
        if intent == "build":
            return ("wall", "turret", "support")
        if intent == "upgrade":
            return ("upgrade",)
        if intent == "remove":
            return ("remove",)
        if intent == "defend":
            return ("wall", "turret", "support", "upgrade", "remove")
        if intent == "mixed":
            return ("wall", "turret", "support", "upgrade", "remove")
        return ()

    def _select_stationary(self, board: _PlanningBoard, logits: PolicyLogits, intent: str, sp_cap: float) -> list[StationaryAction]:
        allowed = self._allowed_operations(intent)
        if not allowed:
            return []
        steps_index = sorted_argmax(logits.stationary_steps, range(len(logits.stationary_steps)))
        requested = 1 + (steps_index if steps_index is not None else 0)
        result: list[StationaryAction] = []
        remaining_cap = sp_cap
        for _unused in range(requested):
            legal_ops = [STATIONARY_OPS.index(op) for op in allowed if self._stationary_possible(board, remaining_cap, (op,))]
            selected = sorted_argmax(logits.stationary_op, legal_ops)
            if selected is None:
                break
            operation = STATIONARY_OPS[selected]
            if operation in ("wall", "turret", "support"):
                cells = board.build_cells()
                shorthand = self.sh[operation]
            elif operation == "upgrade":
                cells, shorthand = board.upgrade_cells(), None
            else:
                cells, shorthand = board.remove_cells(), None
            xy = _score_cell(logits.stationary_cell[selected], cells)
            if xy is None or not board.apply_stationary(operation, xy, shorthand, remaining_cap):
                break
            if operation in ("wall", "turret", "support"):
                cost_sp, _cost_mp = unit_cost(self.config, shorthand or "")
                remaining_cap -= cost_sp
            elif operation == "upgrade":
                # Cost has already been applied to the board; keep the cap in lockstep.
                unit = board.structures[xy]
                cost_sp, _cost_mp = unit_cost(self.config, str(unit.unit_type), upgrade=True)
                remaining_cap -= cost_sp
            result.append(StationaryAction(operation, xy, shorthand))
        return result

    def _select_mobile(self, board: _PlanningBoard, logits: PolicyLogits, intent: str, mp_cap: float) -> list[MobileAction]:
        if intent not in ("attack", "mixed"):
            return []
        packets_index = sorted_argmax(logits.mobile_packets, range(len(logits.mobile_packets)))
        requested = packets_index if packets_index is not None else 0
        result: list[MobileAction] = []
        remaining_cap = mp_cap
        for packet in range(min(2, requested)):
            legal_units = [index for index, unit in enumerate(MOBILE_UNITS)
                           if board.affordable_mobile(self.sh[unit], remaining_cap) > 0 and board.spawn_cells()]
            unit_index = sorted_argmax(logits.mobile_unit[packet], legal_units)
            if unit_index is None:
                break
            shorthand = self.sh[MOBILE_UNITS[unit_index]]
            xy = _score_cell(logits.mobile_cell[packet], board.spawn_cells())
            affordable = board.affordable_mobile(shorthand, remaining_cap)
            count = self._count(logits.mobile_count[packet], affordable)
            if xy is None or not board.apply_mobile(shorthand, xy, count, remaining_cap):
                break
            _sp, cost_mp = unit_cost(self.config, shorthand)
            remaining_cap -= cost_mp * count
            result.append(MobileAction(shorthand, xy, count))
        return result

    def decode(self, game_state: Any, logits: PolicyLogits, checkpoint_id: str) -> ActionPlan:
        board = _PlanningBoard(game_state, self.config)
        sp_cap = self._budget(logits.sp_budget, board.sp)
        mp_cap = self._budget(logits.mp_budget, board.mp)
        packet_index = sorted_argmax(logits.mobile_packets, range(len(logits.mobile_packets)))
        packet_count = packet_index if packet_index is not None else 0
        choice = sorted_argmax(logits.intent, self._intent_mask(board, sp_cap, mp_cap, packet_count))
        intent = INTENTS[choice if choice is not None else 0]
        stationary = self._select_stationary(board, logits, intent, sp_cap)
        mobile = self._select_mobile(board, logits, intent, mp_cap)
        # A valid checkpoint may intentionally select bank, or have every spending
        # factor masked.  Preserve that network-selected hold without substitution.
        return ActionPlan(intent, tuple(stationary), tuple(mobile), checkpoint_id)

    @staticmethod
    def execute(game_state: Any, plan: ActionPlan) -> tuple[int, int]:
        """Replay the already-masked stream and report exact engine acceptance."""
        stationary_done = 0
        mobile_done = 0
        for action in plan.stationary:
            xy = list(action.xy)
            if action.operation in ("wall", "turret", "support"):
                stationary_done += int(game_state.attempt_spawn(action.shorthand, xy, 1) or 0)
            elif action.operation == "upgrade":
                stationary_done += int(game_state.attempt_upgrade(xy) or 0)
            elif action.operation == "remove":
                stationary_done += int(game_state.attempt_remove(xy) or 0)
        for action in plan.mobile:
            mobile_done += int(game_state.attempt_spawn(action.shorthand, list(action.xy), action.count) or 0)
        return stationary_done, mobile_done
