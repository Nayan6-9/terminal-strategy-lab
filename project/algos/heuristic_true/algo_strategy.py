"""Direct runtime entrypoint for the pure procedural policy."""
from __future__ import annotations

import json
import time
import traceback

import gamelib

from heuristic import BoardSnapshot, DirectPolicy, PolicyConfig, RouteView, UnitView, finite, lane_of


class _Deadline(Exception):
    pass


class AlgoStrategy(gamelib.AlgoCore):
    def __init__(self):
        super().__init__()
        self.cfg = None
        self.policy = None

    def on_game_start(self, config):
        self.config = config
        self.cfg = PolicyConfig.from_raw(config)
        self.policy = DirectPolicy(self.cfg)

    def _snapshot(self, state):
        units = []
        for location in state.game_map:
            x, y = int(location[0]), int(location[1])
            for unit in state.game_map[x, y]:
                units.append(UnitView(str(getattr(unit, "unit_type", "")),
                                      int(getattr(unit, "player_index", 0)), x, y,
                                      finite(getattr(unit, "health", 0.0), 0.0, lower=0.0),
                                      bool(getattr(unit, "upgraded", False)),
                                      bool(getattr(unit, "stationary", False)),
                                      finite(getattr(unit, "attackRange", 0.0), 0.0, lower=0.0),
                                      finite(getattr(unit, "damage_i", 0.0), 0.0, lower=0.0)))
        return BoardSnapshot(int(getattr(state, "turn_number", 0)),
                             finite(getattr(state, "my_health", 0.0), 0.0, lower=0.0),
                             finite(getattr(state, "enemy_health", 0.0), 0.0, lower=0.0),
                             finite(state.get_resource(state.SP), 0.0, lower=0.0),
                             finite(state.get_resource(state.MP), 0.0, lower=0.0),
                             finite(state.get_resource(state.SP, 1), 0.0, lower=0.0),
                             finite(state.get_resource(state.MP, 1), 0.0, lower=0.0),
                             tuple(units), tuple(self._routes(state)))

    def _routes(self, state):
        enemy_stationary = []
        for location in state.game_map:
            for unit in state.game_map[location[0], location[1]]:
                if getattr(unit, "player_index", 0) == 1 and getattr(unit, "stationary", False):
                    enemy_stationary.append(unit)
        edges = state.game_map.get_edge_locations(state.game_map.BOTTOM_LEFT)
        edges += state.game_map.get_edge_locations(state.game_map.BOTTOM_RIGHT)
        selected = self._route_probe_points(edges)
        for point in selected:
            if state.contains_stationary_unit(point):
                continue
            path = state.find_path_to_edge(point) or []
            if not path:
                continue
            exposure = 0.0
            turrets = set()
            structure_contacts = set()
            for step in path:
                for enemy in enemy_stationary:
                    distance = ((int(getattr(enemy, "x", -99)) - step[0]) ** 2 +
                                (int(getattr(enemy, "y", -99)) - step[1]) ** 2) ** 0.5
                    if distance <= finite(getattr(enemy, "attackRange", 0.0), 0.0, lower=0.0) + self.cfg.hit_radius:
                        exposure += finite(getattr(enemy, "damage_i", 0.0), 0.0, lower=0.0)
                        if getattr(enemy, "unit_type", "") == self.cfg.turret.shorthand:
                            turrets.add((getattr(enemy, "x", -1), getattr(enemy, "y", -1)))
                    if distance <= self.cfg.demolisher.attack_range + self.cfg.hit_radius:
                        structure_contacts.add((getattr(enemy, "x", -1), getattr(enemy, "y", -1)))
            # Lane labels are descriptive only.  The policy uses ``x,y`` as
            # the canonical identity for matching waves to route outcomes.
            yield RouteView(int(point[0]), int(point[1]), lane_of(point), len(path), exposure,
                            len(turrets), len(structure_contacts))

    @staticmethod
    def _route_probe_points(edges):
        """Bounded official-path probes including all audited launch cells."""
        available = {(int(point[0]), int(point[1])) for point in edges}
        required = ((0, 13), (27, 13), (13, 0), (16, 2), (11, 2))
        # Keep a small spread beyond the fixed probes for state-specific route
        # changes.  Membership and insertion order make this deterministic.
        spread = tuple((int(edges[index][0]), int(edges[index][1]))
                       for index in (3, 7, 10, 14, 17, 21, 24) if index < len(edges))
        ordered = required + spread
        seen = set()
        return [point for point in ordered
                if point in available and not (point in seen or seen.add(point))]

    @staticmethod
    def _apply(state, decision):
        for action in decision.actions:
            point = [action.x, action.y]
            if action.kind == "build":
                state.attempt_spawn(action.unit, point)
            elif action.kind == "upgrade":
                state.attempt_upgrade(point)
            elif action.kind == "deploy":
                state.attempt_spawn(action.unit, point, action.count)

    def on_turn(self, turn_state):
        state = gamelib.GameState(self.config, turn_state)
        state.suppress_warnings(True)
        try:
            if self.policy is None or self.cfg is None or not self.cfg.valid:
                state.submit_turn()
                return
            started = time.monotonic()
            snapshot = self._snapshot(state)
            decision = self.policy.decide(snapshot, started + self.cfg.budget_seconds)
            self._apply(state, decision)
            gamelib.debug_write("[heuristic_true] " + decision.telemetry())
        except Exception:
            gamelib.debug_write("[heuristic_true] safe hold:\n" + traceback.format_exc()[:1000])
        finally:
            state.submit_turn()

    def on_action_frame(self, turn_string):
        if self.policy is None:
            return
        try:
            self.policy.observe_action_frame(json.loads(turn_string))
        except Exception:
            pass


if __name__ == "__main__":
    AlgoStrategy().start()
