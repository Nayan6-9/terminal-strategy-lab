#!/usr/bin/env python3
"""v5.1 plus a narrowly latched, public-evidence edge-cannon hybrid."""
from __future__ import annotations

import importlib.util
import json
import math
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def _load_strategy(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load {}".format(path))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module.AlgoStrategy


V51Strategy = _load_strategy(
    "rescue_v54_frozen_v51",
    ROOT / "algos" / "rescue_strat_adversarial_v51" / "algo_strategy.py",
)
V52Strategy = _load_strategy(
    "rescue_v54_selected_v52",
    ROOT / "algos" / "rescue_strat_adversarial_v52" / "algo_strategy.py",
)


class AlgoStrategy(V51Strategy):
    """Keep v5.1 exact unless a highly specific public signature latches."""

    EDGE_CANNON_ROUTE_OFFENSE = True
    EDGE_CANNON_LATCH_DEADLINE = 12
    EDGE_CANNON_DISARM_THROUGH = 28
    EDGE_CANNON_MIN_WALLS = 24
    EDGE_CANNON_MIN_TURRETS = 10
    EDGE_CANNON_MIN_SUPPORTS = 2
    EDGE_CANNON_MIN_SCOUTS = 10

    def on_game_start(self, config):
        super().on_game_start(config)
        units = config["unitInformation"]

        # Only the state required by the selected v5.2 regional rail and
        # no-range-loss upgrade guard is initialized here.  None of v5.2's
        # siege, route-blacklist, or general offense policy is imported.
        self.mobile_stats = {
            unit["shorthand"]: {
                "health": float(unit.get("startHealth", 1) or 1),
                "speed": float(unit.get("speed", 1) or 1),
                "range": float(unit.get("attackRange", 0) or 0),
                "tower_damage": float(unit.get("attackDamageTower", 0) or 0),
            }
            for unit in units if int(unit.get("unitCategory", 0)) == 1
        }
        self.turret_upgrade_range = float(
            units[2].get("upgrade", {}).get("attackRange", self.turret_range)
            or self.turret_range)
        base_turret_damage = float(units[2].get("attackDamageWalker", 1) or 1)
        self.persistent_leak_trigger = max(
            2, int(math.ceil(self.scout_health / base_turret_damage)))
        self.breach_region_counts = {"left": 0, "right": 0}
        self.predictive_region_reinforced = {"left": 0, "right": 0}
        self.predictive_region_placements = {"left": 0, "right": 0}
        self._enemy_route_cache = {}
        self.predictive_path_recomputations = 0
        self.predictive_path_transitions = []

        # The detector consumes only public action spawns, next-deploy MP, and
        # the live enemy board.  IDs merely deduplicate repeated action frames.
        self.edge_cannon_mode = False
        self.edge_cannon_ever_latched = False
        self.edge_cannon_invalidated = False
        self.edge_cannon_latched_turn = None
        self.edge_cannon_disarmed_turn = None
        self.edge_cannon_disarm_reason = None
        self.edge_cannon_spawn = None
        self.edge_cannon_mobile_waves = {}
        self.edge_cannon_finalized_turns = set()
        self.edge_cannon_evidence = []
        self.edge_cannon_seen_non_scout = False

    @staticmethod
    def mirror_normalized_spawn(point):
        x, y = int(point[0]), int(point[1])
        return (min(x, 27 - x), y)

    @classmethod
    def center_adjacent_spawn(cls, point):
        return cls.mirror_normalized_spawn(point) == (13, 27)

    def _edge_wave(self, turn):
        return self.edge_cannon_mobile_waves.setdefault(int(turn), {
            "units": {},
        })

    def _observe_edge_cannon_frame(self, turn_string):
        try:
            frame = json.loads(turn_string)
            events = frame.get("events", {})
        except (TypeError, ValueError):
            return
        info = frame.get("turnInfo", ())
        action_turn = int(info[1]) if len(info) >= 2 else -1
        if action_turn < 0:
            return
        for spawn in events.get("spawn", ()):
            if len(spawn) < 4 or int(spawn[3]) != 2:
                continue
            unit_index = int(spawn[1])
            if unit_index not in (3, 4, 5):
                continue
            point = (int(spawn[0][0]), int(spawn[0][1]))
            uid = str(spawn[2])
            wave = self._edge_wave(action_turn)
            by_point = wave["units"].setdefault(unit_index, {})
            by_point.setdefault(point, set()).add(uid)
            if unit_index != 3:
                self.edge_cannon_seen_non_scout = True

        if not self.edge_cannon_mode or action_turn > self.EDGE_CANNON_DISARM_THROUGH:
            return
        wave = self.edge_cannon_mobile_waves.get(action_turn, {"units": {}})
        units = wave["units"]
        if any(unit_index != 3 for unit_index in units):
            self._disarm_edge_cannon(action_turn, "non_scout_wave")
            return
        scout_points = set(units.get(3, {}))
        if len(scout_points) > 1:
            self._disarm_edge_cannon(action_turn, "split_wave")
            return
        if scout_points:
            normalized = self.mirror_normalized_spawn(next(iter(scout_points)))
            if normalized != self.edge_cannon_spawn:
                self._disarm_edge_cannon(action_turn, "launch_change")

    def _disarm_edge_cannon(self, turn, reason):
        if not self.edge_cannon_mode:
            return
        self.edge_cannon_mode = False
        self.edge_cannon_invalidated = True
        self.edge_cannon_disarmed_turn = int(turn)
        self.edge_cannon_disarm_reason = str(reason)

    def _finalize_edge_wave(self, state, wave_turn, deploy_turn):
        wave = self.edge_cannon_mobile_waves[wave_turn]
        units = wave["units"]
        scout_points = set(units.get(3, {}))
        scout_count = sum(len(ids) for ids in units.get(3, {}).values())
        normalized = (self.mirror_normalized_spawn(next(iter(scout_points)))
                      if len(scout_points) == 1 else None)
        scout_only = bool(units) and set(units) == {3}
        next_deploy = int(deploy_turn) == int(wave_turn) + 1
        # Deploy frames are observed after the engine decays carried MP and
        # grants the new turn's public income.  Compare the reconstructed
        # post-wave carry, not the income-inflated deploy balance.  For the
        # frozen config, 5.5/5.6/5.7 at T3/T6/T9 means only 0.67/0.8/0.93 MP
        # survived the prior 11-scout waves.
        deploy_mp = float(state.get_resource(self.MP, 1))
        resources = self.config.get("resources", {})
        interval = max(1, int(resources.get("turnIntervalForBitSchedule", 10)))
        income = (float(resources.get("bitsPerRound", 0) or 0)
                  + float(resources.get("bitGrowthRate", 0) or 0)
                  * (int(deploy_turn) // interval))
        decay = float(resources.get("bitDecayPerRound", 0) or 0)
        retained_fraction = max(1e-9, 1.0 - decay)
        post_wave_mp = max(0.0, (deploy_mp - income) / retained_fraction)
        drained = next_deploy and post_wave_mp <= self.scout_mp_cost + 1e-9
        valid = (scout_only and len(scout_points) == 1
                 and scout_count >= self.EDGE_CANNON_MIN_SCOUTS
                 and normalized == (13, 27) and drained)
        observation = {
            "turn": int(wave_turn), "count": int(scout_count),
            "spawn": normalized, "scout_only": scout_only,
            "drained": drained, "next_deploy_mp": deploy_mp,
            "post_wave_mp": post_wave_mp,
        }
        if valid:
            previous = self.edge_cannon_evidence[-1] if self.edge_cannon_evidence else None
            continues = bool(
                previous and 2 <= wave_turn - previous["turn"] <= 4
                and previous["spawn"] == normalized)
            self.edge_cannon_evidence = (
                self.edge_cannon_evidence + [observation]
                if continues else [observation])
        else:
            self.edge_cannon_evidence = []

    def _edge_cannon_board_ready(self, state):
        return (
            self.enemy_unit_count(state, self.WALL) >= self.EDGE_CANNON_MIN_WALLS
            and self.enemy_unit_count(state, self.TURRET) >= self.EDGE_CANNON_MIN_TURRETS
            and self.enemy_unit_count(state, self.SUPPORT) >= self.EDGE_CANNON_MIN_SUPPORTS
        )

    def update_edge_cannon_mode(self, state):
        turn = int(state.turn_number)
        for wave_turn in sorted(self.edge_cannon_mobile_waves):
            if wave_turn >= turn or wave_turn in self.edge_cannon_finalized_turns:
                continue
            self._finalize_edge_wave(state, wave_turn, turn)
            self.edge_cannon_finalized_turns.add(wave_turn)

        if (self.edge_cannon_mode or self.edge_cannon_ever_latched
                or self.edge_cannon_invalidated
                or self.edge_cannon_seen_non_scout
                or turn > self.EDGE_CANNON_LATCH_DEADLINE
                or len(self.edge_cannon_evidence) < 3):
            return self.edge_cannon_mode
        if not self._edge_cannon_board_ready(state):
            return False
        recent = self.edge_cannon_evidence[-3:]
        if not all(2 <= recent[index]["turn"] - recent[index - 1]["turn"] <= 4
                   for index in (1, 2)):
            return False
        self.edge_cannon_mode = True
        self.edge_cannon_ever_latched = True
        self.edge_cannon_latched_turn = turn
        self.edge_cannon_spawn = recent[-1]["spawn"]
        return True

    def on_action_frame(self, turn_string):
        super().on_action_frame(turn_string)
        self._observe_edge_cannon_frame(turn_string)

    def play_turn(self, state):
        self.update_edge_cannon_mode(state)
        return super().play_turn(state)

    # Selected v5.2 defensive behavior, dynamically active only after latch.
    @staticmethod
    def breach_region(point):
        return "left" if int(point[0]) < 14 else "right"

    @staticmethod
    def required_scouts_for_route(exposure, attacker_count, scout_health):
        return V52Strategy.required_scouts_for_route(
            exposure, attacker_count, scout_health)

    def read_corner_pressure(self):
        if self.edge_cannon_mode:
            return V52Strategy.read_corner_pressure(self)
        return V51Strategy.read_corner_pressure(self)

    def enemy_routes(self, state):
        return V52Strategy.enemy_routes(self, state)

    def enemy_route(self, state, point=None, region=None):
        if self.edge_cannon_mode:
            return V52Strategy.enemy_route(self, state, point, region)
        return V51Strategy.enemy_route(self, state, point)

    def predictive_family_bounded(self, state, opponent_mp, region=None, routes=None):
        return V52Strategy.predictive_family_bounded(
            self, state, opponent_mp, region, routes)

    def predictive_defense_due(self, state, prediction):
        if self.edge_cannon_mode:
            return V52Strategy.predictive_defense_due(self, state, prediction)
        opponent_mp = state.get_resource(self.MP, 1)
        pattern_due = bool(prediction and prediction.get("stationary_due"))
        bank_due = opponent_mp >= self.predictive_bank_mp and self.opponent_bank_armed
        return pattern_due or bank_due

    def build_predictive_route_trap(self, state, turn, prediction):
        if self.edge_cannon_mode:
            return V52Strategy.build_predictive_route_trap(
                self, state, turn, prediction)
        return V51Strategy.build_predictive_route_trap(
            self, state, turn, prediction)

    def turret_upgrade_preserves_coverage(self, state, point, routes=None):
        return V52Strategy.turret_upgrade_preserves_coverage(
            self, state, point, routes)

    def harden_breached_route(self, state):
        if self.edge_cannon_mode:
            return V52Strategy.harden_breached_route(self, state)
        return V51Strategy.harden_breached_route(self, state)

    # The offense ablation changes only v5.1's otherwise hard 24-scout cap.
    def plan_offense(self, state, turn):
        plan = V51Strategy.plan_offense(self, state, turn)
        if (plan is not None or not self.edge_cannon_mode
                or not self.EDGE_CANNON_ROUTE_OFFENSE
                or turn - self.last_attack_turn < 6):
            return plan
        option = self.choose_route(state, self.SCOUT)
        if option is None or not option["reaches_edge"]:
            return None
        needed = int(option["required_scouts"])
        if needed <= 24:
            return None
        scout_cost = max(1.0, float(self.cost[self.SCOUT][self.MP] or 1))
        affordable = int(state.get_resource(self.MP) // scout_cost)
        if affordable < needed:
            return None
        return {
            "unit": self.SCOUT, "option": option, "count": needed,
            "edge_cannon_route_sized": True,
        }

    def hedge_path_manipulation(self, state, turn, plan):
        if (self.edge_cannon_mode and plan is not None
                and plan.get("edge_cannon_route_sized")):
            return plan
        return V51Strategy.hedge_path_manipulation(self, state, turn, plan)


if __name__ == "__main__":
    AlgoStrategy().start()
