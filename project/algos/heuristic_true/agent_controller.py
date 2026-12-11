"""Offline stateful controller over the audited deterministic tactic tools.

It is intentionally not required by ``algo_strategy.py``.  External debug
agents can instantiate this controller (or use ``offline_tools.py``) without
placing any runtime tool, network, or language-model dependency in the bot.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Deque, Tuple

from heuristic import Decision, Planner, PolicyConfig, PublicBook, TacticTools, ToolReport


@dataclass(frozen=True)
class ControllerRecord:
    turn: int
    tool_labels: Tuple[str, ...]
    decision_label: str
    action_count: int


class StatefulToolController:
    """Selects tools in a fixed order and retains only public in-game outcomes."""
    def __init__(self, config):
        self.cfg = config if isinstance(config, PolicyConfig) else PolicyConfig.from_raw(config)
        self.book = PublicBook()
        self.tools = TacticTools(self.cfg)
        self.records: Deque[ControllerRecord] = deque(maxlen=24)

    def observe_action_frame(self, frame):
        self.book.observe_action_frame(frame, self.cfg)

    def decide(self, snapshot, deadline=None):
        if not self.cfg.valid:
            return Decision("safe-hold", ("invalid-config",), ())
        self.book.observe_board(snapshot)
        planner = Planner(snapshot, self.cfg)
        # The controller calls named tools rather than interpreting natural
        # language; the sequence and all outputs are deterministic/auditable.
        trace = [self.tools.opening(snapshot, planner)]
        trace.append(self.tools.repair(snapshot, self.book, planner))
        trace.append(self.tools.wave_response(snapshot, self.book, planner))
        lane_report, route = self.tools.lane_analysis(snapshot, self.book)
        trace.append(lane_report)
        trace.append(self.tools.attack(snapshot, self.book, planner, route))
        trace.append(self.tools.bank(snapshot, self.book, planner))
        label = "+".join(item.label for item in trace
                         if item.label not in ("opening-skipped", "corner-stable", "no-large-wave"))
        decision = Decision(label or "bank-resources",
                            tuple(reason for item in trace for reason in item.reasons),
                            tuple(planner.actions), tuple(trace))
        self.records.append(ControllerRecord(int(snapshot.turn),
                                             tuple(item.label for item in trace),
                                             decision.label, len(decision.actions)))
        return decision

    def audit_state(self):
        """JSON-friendly bounded state for an external debugging client."""
        return {
            "records": [record.__dict__ for record in self.records],
            "enemy_waves": [item.__dict__ for item in self.book.enemy],
            "incoming_breaches": list(self.book.incoming_breaches),
        }
