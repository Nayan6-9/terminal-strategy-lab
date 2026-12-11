#!/usr/bin/env python3
"""Line-oriented JSON facade for exercising the same deterministic toolkit."""
from __future__ import annotations

import json
import sys

from agent_controller import StatefulToolController
from heuristic import BoardSnapshot, RouteView, UnitView


def _snapshot(raw):
    raw = raw if isinstance(raw, dict) else {}
    units = tuple(UnitView(str(item.get("unit", "")), int(item.get("owner", 0)),
                           int(item.get("x", 0)), int(item.get("y", 0)),
                           float(item.get("hp", 0.0)), bool(item.get("upgraded", False)),
                           bool(item.get("stationary", False)), float(item.get("attack_range", 0.0)),
                           float(item.get("damage_mobile", 0.0)))
                  for item in raw.get("units", []) if isinstance(item, dict))
    routes = tuple(RouteView(int(item.get("x", 0)), int(item.get("y", 0)),
                             str(item.get("lane", "center")), int(item.get("path_length", 0)),
                             float(item.get("damage_exposure", 0.0)), int(item.get("enemy_turrets", 0)),
                             int(item.get("reachable_structures", 0)))
                   for item in raw.get("routes", []) if isinstance(item, dict))
    return BoardSnapshot(int(raw.get("turn", 0)), float(raw.get("my_hp", 0.0)),
                         float(raw.get("enemy_hp", 0.0)), float(raw.get("my_sp", 0.0)),
                         float(raw.get("my_mp", 0.0)), float(raw.get("enemy_sp", 0.0)),
                         float(raw.get("enemy_mp", 0.0)), units, routes)


def main():
    request = json.load(sys.stdin)
    controller = StatefulToolController(request.get("config", {}))
    for frame in request.get("action_frames", []):
        controller.observe_action_frame(frame)
    decision = controller.decide(_snapshot(request.get("snapshot", {})))
    print(json.dumps({"label": decision.label,
                      "reasons": decision.reasons,
                      "actions": [item.__dict__ for item in decision.actions],
                      "tool_trace": [item.__dict__ for item in decision.tool_trace],
                      "audit": controller.audit_state()}, sort_keys=True))


if __name__ == "__main__":
    main()
