"""Rescue Balanced: a deterministic, config-aware Terminal strategy.

The policy is intentionally procedural.  It builds a fixed priority opening,
measures official paths before every attack, learns only simple observed wave
rates, and reacts to public breach events.  There is no search, rollout, CFR,
or trained model in this package.
"""

from __future__ import division

import collections
import json
import math
import time
import traceback

import gamelib


class AlgoStrategy(gamelib.AlgoCore):
    # Coordinates are always in the starter kit's canonical "my side is low-y"
    # view, so the same policy works in either engine seat.
    OPENING_TURRETS = (
        (2, 12), (25, 12),       # upgraded corner anchors
        (3, 10), (24, 10),       # long-range corner depth
        (7, 10), (20, 10),       # shoulder coverage
        (11, 9), (16, 9),        # interior coverage
    )
    OPENING_WALLS = (
        (0, 13), (27, 13),       # corner caps
        (3, 13), (24, 13),
        (6, 11), (21, 11),
        (10, 10), (17, 10),
    )
    OPENING_UPGRADES = ((0, 13), (27, 13), (2, 12), (25, 12))
    OPENING_SUPPORTS = ((13, 7),)

    # Later additions are ordered from the vulnerable shoulders inward.
    EXPANSION = (
        ((5, 9), (4, 10)), ((22, 9), (23, 10)),
        ((9, 8), (8, 9)), ((18, 8), (19, 9)),
        ((13, 8), (12, 9)), ((14, 8), (15, 9)),
    )

    REACTIVE = {
        "L": {
            "walls": ((1, 13), (2, 13), (3, 12)),
            "turrets": ((1, 12), (2, 11), (4, 9)),
        },
        "R": {
            "walls": ((26, 13), (25, 13), (24, 12)),
            "turrets": ((26, 12), (25, 11), (23, 9)),
        },
    }

    # Exact apex cells are deliberately absent for scouts.  Repeated scout
    # dribbles through the center were a major failure in the supplied games.
    SCOUT_LAUNCHES = (
        (11, 2), (16, 2), (9, 4), (18, 4),
        (7, 6), (20, 6), (5, 8), (22, 8),
    )
    DEMO_LAUNCHES = (
        (13, 0), (14, 0), (11, 2), (16, 2),
        (9, 4), (18, 4), (7, 6), (20, 6),
    )
    INTERCEPTOR_LAUNCHES = {"L": ((7, 6), (9, 4), (11, 2)),
                            "R": ((20, 6), (18, 4), (16, 2))}

    def __init__(self):
        super().__init__()
        self.config = None
        self.WALL = self.SUPPORT = self.TURRET = None
        self.SCOUT = self.DEMOLISHER = self.INTERCEPTOR = None
        self.MP, self.SP = 1, 0

        self.incoming_breaches = collections.deque(maxlen=96)
        self.seen_breaches = set()
        self.enemy_mobile_by_turn = collections.Counter()
        self.waves = {}
        self.uid_to_wave = {}
        self.wave_history = collections.deque(maxlen=16)
        self.last_attack_turn = -100
        self.consecutive_failures = collections.Counter()

    def on_game_start(self, config):
        self.config = config
        units = config["unitInformation"]
        self.WALL = units[0]["shorthand"]
        self.SUPPORT = units[1]["shorthand"]
        self.TURRET = units[2]["shorthand"]
        self.SCOUT = units[3]["shorthand"]
        self.DEMOLISHER = units[4]["shorthand"]
        self.INTERCEPTOR = units[5]["shorthand"]
        self.mobile_index = {3: self.SCOUT, 4: self.DEMOLISHER,
                             5: self.INTERCEPTOR}

        # All numeric choices below are derived from the live config rather
        # than assuming the competition or starter-kit economy.
        resources = config.get("resources", {})
        self.starting_sp = self._number(resources.get("startingCores"), 40.0)
        self.sp_per_turn = self._number(resources.get("coresPerRound"), 5.0)
        self.mp_per_turn = self._number(resources.get("bitsPerRound"), 5.0)
        self.scout_cost = max(0.1, self._unit_number(3, "cost2", 1.0))
        self.demo_cost = max(0.1, self._unit_number(4, "cost2", 2.0))
        self.interceptor_cost = max(0.1, self._unit_number(5, "cost2", 1.0))
        self.scout_health = max(1.0, self._unit_number(3, "startHealth", 15.0))
        self.demo_range = max(0.0, self._unit_number(4, "attackRange", 4.5))
        self.hit_radius = max(0.0, self._unit_number(0, "getHitRadius", 0.01))
        self.turret_base_damage = max(0.0, self._unit_number(2, "attackDamageWalker", 5.0))

        # Approximately 2.4 normal turns of income makes a real wave on the
        # supplied 5-MP economy while scaling down on smaller configs.
        income_bank = max(6.0, 2.4 * self.mp_per_turn)
        self.base_scout_bank = max(income_bank, 10.0 * self.scout_cost)
        self.base_demo_bank = max(income_bank, 5.0 * self.demo_cost)

        gamelib.debug_write(
            "[rescue] configured sp0={:.1f} mp/turn={:.1f} banks={:.1f}/{:.1f}".format(
                self.starting_sp, self.mp_per_turn,
                self.base_scout_bank, self.base_demo_bank))

    @staticmethod
    def _number(value, default):
        try:
            value = float(value)
            return value if math.isfinite(value) else float(default)
        except (TypeError, ValueError, OverflowError):
            return float(default)

    def _unit_number(self, index, key, default):
        try:
            return self._number(self.config["unitInformation"][index].get(key), default)
        except (IndexError, KeyError, TypeError):
            return float(default)

    @staticmethod
    def _spawn(state, unit, locations, count=1):
        """Best-effort spawn wrapper accepting tuples without API surprises."""
        if not locations:
            return 0
        if isinstance(locations[0], int):
            locations = [list(locations)]
        else:
            locations = [list(point) for point in locations]
        return state.attempt_spawn(unit, locations, count) or 0

    @staticmethod
    def _upgrade(state, locations):
        if not locations:
            return 0
        return state.attempt_upgrade([list(point) for point in locations]) or 0

    def on_turn(self, turn_state):
        state = None
        started = time.monotonic()
        try:
            state = gamelib.GameState(self.config, turn_state)
            state.suppress_warnings(True)
            self._finalize_waves(state.turn_number)
            self._build_defense(state)
            attacked = self._launch_offense(state)
            self._bounded_interceptors(state, attacked)
            gamelib.debug_write(
                "[rescue] t={} sp={:.1f} mp={:.1f} attack={} ms={:.1f}".format(
                    state.turn_number, state.get_resource(self.SP),
                    state.get_resource(self.MP), attacked,
                    (time.monotonic() - started) * 1000.0))
        except Exception:
            gamelib.debug_write("[rescue] safe hold:\n" + traceback.format_exc()[:1800])
        finally:
            # Exactly one submission, including every policy exception path.
            if state is not None:
                try:
                    state.submit_turn()
                except Exception:
                    gamelib.debug_write("[rescue] submit failure:\n" + traceback.format_exc()[:800])

    # ------------------------------------------------------------------
    # Defense

    def _build_defense(self, state):
        # Explicit, deterministic opening.  attempt_spawn makes this naturally
        # portable to lower-resource configs by honoring the priority order.
        self._spawn(state, self.TURRET, self.OPENING_TURRETS)
        self._spawn(state, self.WALL, self.OPENING_WALLS)
        self._upgrade(state, self.OPENING_UPGRADES)
        self._spawn(state, self.SUPPORT, self.OPENING_SUPPORTS)

        left = self._breach_pressure(state.turn_number, "L")
        right = self._breach_pressure(state.turn_number, "R")
        for side, pressure in sorted((("L", left), ("R", right)),
                                     key=lambda item: (-item[1][0], item[0])):
            hits, strike_turns = pressure
            if hits <= 0:
                continue
            spec = self.REACTIVE[side]
            # One hit gets a covered extra turret.  A large wave or repeated
            # breach turn unlocks the second and third layers.
            layers = 1
            if hits >= 5 or strike_turns >= 2:
                layers = 2
            if hits >= 10 or strike_turns >= 3:
                layers = 3
            self._spawn(state, self.WALL, spec["walls"][:layers])
            self._spawn(state, self.TURRET, spec["turrets"][:layers])
            if layers >= 2:
                self._upgrade(state, spec["turrets"][:1])

        # Controlled interior growth: at most one wall/turret pair per turn,
        # after the opening and any observed breach response.
        if state.turn_number >= 1:
            pair = self.EXPANSION[min(state.turn_number - 1,
                                      len(self.EXPANSION) - 1)]
            self._spawn(state, self.TURRET, pair[0])
            self._spawn(state, self.WALL, pair[1])

        # Upgrade only anchors whose shorter upgraded range still covers their
        # assigned lane.  This avoids blindly shortening every turret's range.
        if state.turn_number >= 3:
            self._upgrade(state, ((7, 10), (20, 10), (11, 9), (16, 9)))

    def _breach_pressure(self, turn, side):
        recent = [(t, s) for t, s in self.incoming_breaches
                  if s == side and t >= turn - 7]
        return len(recent), len(set(t for t, _ in recent))

    # ------------------------------------------------------------------
    # Offense

    def _attack_bank(self, unit, turn):
        base = self.base_demo_bank if unit == self.DEMOLISHER else self.base_scout_bank
        # Later defenses need a slightly larger synchronized wave.
        if turn >= 20:
            base *= 1.30
        elif turn >= 10:
            base *= 1.15
        return base

    def _launch_offense(self, state):
        turn = state.turn_number
        mp = self._number(state.get_resource(self.MP), 0.0)
        if turn < 3 or turn - self.last_attack_turn < 2:
            return False

        enemy = self._enemy_structures(state)
        scout_routes = self._measure_routes(state, self.SCOUT_LAUNCHES, enemy)
        demo_routes = self._measure_routes(state, self.DEMO_LAUNCHES, enemy)
        if not scout_routes and not demo_routes:
            return False

        front_targets = sum(1 for unit in enemy if unit.y <= 18)
        enemy_turrets = sum(1 for unit in enemy if unit.unit_type == self.TURRET)
        scout_fail = self.consecutive_failures[self.SCOUT]
        demo_fail = self.consecutive_failures[self.DEMOLISHER]

        # Structure density proposes EMPs; actual observed results can veto
        # either type.  This is a small transparent switch, not a model.
        use_demo = front_targets >= 8 or enemy_turrets >= 10 or scout_fail >= 2
        if demo_fail >= 2 and scout_fail == 0:
            use_demo = False
        # A successful clearing wave earns one immediate ping probe through
        # the newly opened board.  If that probe fails, density selects EMPs
        # again.  This prevents endless EMP grinding that never converts the
        # destroyed structures into points.
        if self.wave_history:
            previous = self.wave_history[-1]
            if (previous["unit"] == self.DEMOLISHER and
                    (previous["kills"] > 0 or previous["breaches"] > 0) and
                    scout_fail < 2):
                use_demo = False
        if not demo_routes:
            use_demo = False
        if not scout_routes:
            use_demo = True
        unit = self.DEMOLISHER if use_demo else self.SCOUT
        routes = demo_routes if use_demo else scout_routes
        cost = self.demo_cost if use_demo else self.scout_cost
        bank = self._attack_bank(unit, turn)

        # If EMPs are unaffordable but a full ping wave is banked, switch now
        # rather than leak a few expensive units.
        if mp + 1e-6 < bank and use_demo and scout_routes:
            scout_bank = self._attack_bank(self.SCOUT, turn)
            if mp + 1e-6 >= scout_bank and demo_fail > 0:
                unit, routes, cost, bank = (self.SCOUT, scout_routes,
                                            self.scout_cost, scout_bank)
        if mp + 1e-6 < bank:
            return False

        route = self._choose_route(unit, routes)
        if route is None:
            return False
        pressure = (self._breach_pressure(turn, "L")[0] +
                    self._breach_pressure(turn, "R")[0])
        mobile_reserve = self.interceptor_cost if pressure >= 5 else 0.0
        usable_mp = mp - mobile_reserve
        count = int(max(0.0, usable_mp) // cost)
        minimum = 5 if unit == self.DEMOLISHER else 10
        if count < minimum:
            return False

        sent = self._spawn(state, unit, route["start"], count)
        if sent <= 0:
            return False
        self.waves[turn] = {
            "turn": turn, "unit": unit, "route": tuple(route["start"]),
            "side": route["side"], "sent": int(sent), "breaches": 0,
            "kills": 0, "finalized": False,
        }
        self.last_attack_turn = turn
        gamelib.debug_write(
            "[rescue] wave t={} {}x{} from={} exposure={:.1f} turrets={} contacts={}".format(
                turn, sent, unit, route["start"], route["exposure"],
                route["turrets"], route["contacts"]))
        return True

    def _enemy_structures(self, state):
        found = []
        for location in state.game_map:
            for unit in state.game_map[location[0], location[1]]:
                if unit.player_index == 1 and unit.stationary:
                    found.append(unit)
        return found

    def _measure_routes(self, state, starts, enemy):
        measured = []
        for start in starts:
            point = list(start)
            if state.contains_stationary_unit(point):
                continue
            path = state.find_path_to_edge(point) or []
            if not path:
                continue
            exposure = 0.0
            turret_ids = set()
            contacts = set()
            for step in path:
                # The official path plus live turret objects provides an
                # engine-consistent exposure measure after our builds.
                for attacker in state.get_attackers(step, 0):
                    if not getattr(attacker, "stationary", False):
                        continue
                    damage = max(0.0, self._number(getattr(attacker, "damage_i", 0), 0))
                    exposure += damage
                    if getattr(attacker, "unit_type", None) == self.TURRET:
                        turret_ids.add((attacker.x, attacker.y))
                for target in enemy:
                    dx, dy = target.x - step[0], target.y - step[1]
                    if dx * dx + dy * dy < (self.demo_range + self.hit_radius) ** 2:
                        contacts.add((target.x, target.y))
            measured.append({
                "start": tuple(start), "side": "L" if start[0] < 14 else "R",
                "path_len": len(path), "exposure": exposure,
                "turrets": len(turret_ids), "contacts": len(contacts),
            })
        return measured

    def _route_history(self, unit, start):
        samples = [wave for wave in self.wave_history
                   if wave["unit"] == unit and wave["route"] == tuple(start)]
        sent = sum(wave["sent"] for wave in samples)
        value = sum((wave["kills"] if unit == self.DEMOLISHER else wave["breaches"])
                    for wave in samples)
        return sent, value, len(samples)

    def _choose_route(self, unit, routes):
        scored = []
        for route in routes:
            sent, value, trials = self._route_history(unit, route["start"])
            if unit == self.DEMOLISHER:
                # EMPs are chosen for accessible structures, with observed
                # structure kills rewarding a lane and zero-result repeats
                # strongly discouraged.
                score = route["exposure"] - 12.0 * route["contacts"]
                if sent:
                    score -= 35.0 * value / max(1.0, sent)
                if trials and value == 0:
                    score += 25.0 * trials
            else:
                score = route["exposure"] + 2.0 * route["turrets"]
                if sent:
                    score -= 80.0 * value / max(1.0, sent)
                if trials and value == 0:
                    score += 30.0 * trials
            # Stable coordinate tie-break makes every match deterministic.
            scored.append((score, route["start"][0], route["start"][1], route))
        return min(scored, key=lambda item: item[:3])[3] if scored else None

    def _finalize_waves(self, current_turn):
        for turn in sorted(self.waves):
            wave = self.waves[turn]
            if wave["finalized"] or turn >= current_turn:
                continue
            wave["finalized"] = True
            self.wave_history.append(dict(wave))
            if wave["unit"] == self.DEMOLISHER:
                success = wave["kills"] > 0 or wave["breaches"] > 0
            else:
                success = wave["breaches"] >= max(1, int(0.08 * wave["sent"]))
            if success:
                self.consecutive_failures[wave["unit"]] = 0
            else:
                self.consecutive_failures[wave["unit"]] += 1
            gamelib.debug_write(
                "[rescue] result t={} unit={} sent={} breaches={} kills={} ok={}".format(
                    turn, wave["unit"], wave["sent"], wave["breaches"],
                    wave["kills"], success))

        # Bound UID memory independently of match length.
        self.uid_to_wave = {uid: turn for uid, turn in self.uid_to_wave.items()
                            if turn >= current_turn - 2}
        self.seen_breaches = {(turn, uid) for turn, uid in self.seen_breaches
                              if turn >= current_turn - 8}

    # ------------------------------------------------------------------
    # Bounded mobile defense

    def _bounded_interceptors(self, state, attacked=False):
        turn = state.turn_number
        left = self._breach_pressure(turn, "L")
        right = self._breach_pressure(turn, "R")
        last_enemy_wave = self.enemy_mobile_by_turn.get(turn - 1, 0)
        hits = left[0] + right[0]
        if hits == 0 and last_enemy_wave < 6:
            return 0

        mp = self._number(state.get_resource(self.MP), 0.0)
        # Between attacks preserve at least 75% of the next scout bank.  On a
        # pressured attack turn offense already reserved one MP explicitly,
        # so that remainder may be used without delaying the next wave.
        reserve = 0.0 if attacked and hits >= 5 else 0.75 * self._attack_bank(self.SCOUT, turn)
        affordable_spare = int(max(0.0, mp - reserve) // self.interceptor_cost)
        limit = 2 if hits >= 5 or max(left[1], right[1]) >= 2 else 1
        count = min(limit, affordable_spare)
        if count <= 0:
            return 0
        side = "L" if left > right else "R"
        for start in self.INTERCEPTOR_LAUNCHES[side]:
            if not state.contains_stationary_unit(list(start)):
                return self._spawn(state, self.INTERCEPTOR, start, count)
        return 0

    # ------------------------------------------------------------------
    # Public action-frame observations

    def on_action_frame(self, turn_string):
        try:
            frame = json.loads(turn_string)
            info = frame.get("turnInfo", ())
            if len(info) < 2:
                return
            turn = int(info[1])
            events = frame.get("events", {})

            for event in events.get("spawn", ()):
                if len(event) < 4:
                    continue
                _xy, kind, uid, owner = event[:4]
                kind, owner = int(kind), int(owner)
                if owner == 2 and kind in self.mobile_index:
                    self.enemy_mobile_by_turn[turn] += 1
                wave = self.waves.get(turn)
                if (owner == 1 and wave is not None and
                        self.mobile_index.get(kind) == wave["unit"]):
                    self.uid_to_wave[str(uid)] = turn

            for event in events.get("breach", ()):
                if len(event) < 5:
                    continue
                location, _damage, _unused, uid, owner = event[:5]
                owner, uid = int(owner), str(uid)
                marker = (turn, uid)
                if marker in self.seen_breaches:
                    continue
                self.seen_breaches.add(marker)
                if owner == 2:
                    side = "L" if int(location[0]) < 14 else "R"
                    self.incoming_breaches.append((turn, side))
                elif owner == 1:
                    wave_turn = self.uid_to_wave.get(uid, turn)
                    wave = self.waves.get(wave_turn)
                    if wave is not None:
                        wave["breaches"] += 1

            # Opponent stationary deaths during our wave are the transparent
            # efficacy signal for demolishers.  Self-destruct removals are not
            # credited as offensive success.
            wave = self.waves.get(turn)
            if wave is not None:
                for event in events.get("death", ()):
                    if len(event) < 5:
                        continue
                    _xy, kind, _uid, owner, self_destruct = event[:5]
                    if int(owner) == 2 and int(kind) < 3 and not bool(self_destruct):
                        wave["kills"] += 1
        except Exception:
            # Action frames can be numerous and malformed input must never
            # jeopardize the next deploy phase.
            return


if __name__ == "__main__":
    AlgoStrategy().start()
