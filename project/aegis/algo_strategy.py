"""algo_strategy.py -- AEGIS lifecycle glue + crash-safety (DESIGN section 6).

Responsibilities (glue ONLY -- strategy lives in the planner modules):
  * on_game_start: build the CFG stat cache + load params + construct planners.
  * on_turn: compute the turn via DefensePlanner + AttackPlanner, wrapped in a
    try/except with `finally: submit_turn()` so ANY exception still emits a legal
    build+deploy stack and submits EXACTLY ONCE. On exception we fall back to the pure
    heuristic; a fallback exception is itself swallowed so submit_turn still runs.
  * on_action_frame: O(1) bookkeeping only (BoardReader.note_frame_event).

MANDATORY filename: algo_strategy.py. Never print() to stdout (protocol corruption);
all diagnostics go to stderr via gamelib.debug_write.
"""

import json
import traceback

import gamelib

from config_cache import build_cfg
from params import load_params
from board_reader import BoardReader
from oracle import Oracle
from defense import DefensePlanner
from attack import AttackPlanner
import fallback


class AlgoStrategy(gamelib.AlgoCore):
    def __init__(self):
        super().__init__()
        self.cfg = None
        self.params = None
        self.board_reader = None
        self.oracle = None
        self.defense = None
        self.attack = None
        self._ready = False
        # self-heal state: consecutive on_turn exceptions (crash-guard trips). After
        # DEGRADE_AFTER consecutive trips we switch to DEGRADED mode -- the FULL defense
        # priority queue + a certified (sim-free) attack routine -- instead of running the
        # do-almost-nothing fallback for the rest of the game. A clean turn resets it.
        self._guard_trips = 0
        self._degraded = False
        self.DEGRADE_AFTER = 2

    # ------------------------------------------------------------------ start
    def on_game_start(self, config):
        gamelib.debug_write("AEGIS: on_game_start")
        self.config = config
        try:
            self.cfg = build_cfg(config)
            self.params = load_params()
            self.board_reader = BoardReader(self.cfg, self.params)
            self.oracle = Oracle(self.cfg, self.params)
            self.defense = DefensePlanner(self.cfg, self.params)
            self.attack = AttackPlanner(self.cfg, self.params)
            self._ready = True
            gamelib.debug_write("AEGIS: setup complete")
        except Exception as e:
            # setup failure must not crash the process; we degrade to a minimal
            # fallback that still needs a cfg. Re-raise-free: log and mark not-ready.
            self._ready = False
            gamelib.debug_write("AEGIS: on_game_start FAILED: {}".format(e))

    # ------------------------------------------------------------------ turn
    def on_turn(self, turn_state):
        game_state = gamelib.GameState(self.config, turn_state)
        game_state.suppress_warnings(True)
        # Once DEGRADED, stay degraded: the full-strategy path already proved it throws on
        # this board shape, so we run the robust degraded turn (full defense PQ + certified
        # attack) directly rather than trip the guard again every turn.
        if self._degraded:
            self._degraded_turn(game_state)
            self._submit(game_state)
            return
        try:
            self._run_turn(game_state)
            self._guard_trips = 0  # clean turn -> reset the self-heal counter
        except Exception as e:
            # LOG THE FULL TRACEBACK (the server hides stderr, so this is our only record).
            self._guard_trips += 1
            gamelib.debug_write(
                "AEGIS: on_turn EXCEPTION #{} (trip {}/{}) -> guarded: {}\n{}".format(
                    self._guard_trips, self._guard_trips, self.DEGRADE_AFTER, e,
                    traceback.format_exc()))
            if self._guard_trips >= self.DEGRADE_AFTER:
                self._degraded = True
                gamelib.debug_write(
                    "AEGIS: {} consecutive guard trips -> switching to DEGRADED mode "
                    "(full defense PQ + certified attack) for the rest of the game."
                    .format(self._guard_trips))
                self._degraded_turn(game_state)
            else:
                self._safe_fallback(game_state)
        finally:
            self._submit(game_state)

    def _submit(self, game_state):
        # GUARANTEED exactly-once submit. submit_turn itself must not raise given a legal
        # (possibly empty) stack.
        try:
            game_state.submit_turn()
        except Exception as e:
            gamelib.debug_write("AEGIS: submit_turn raised (unexpected): {}".format(e))

    def _degraded_turn(self, game_state):
        """DEGRADED mode (self-heal after repeated guard trips): run the FULL defense
        priority queue (not the skeleton-only fallback) plus a certified sim-free attack,
        so aegis keeps building a real fortress AND keeps attacking on cadence for the rest
        of the game -- never the do-almost-nothing fallback for a whole game. Never raises."""
        try:
            if not self._ready or self.cfg is None:
                # setup itself failed -> the heuristic fallback is all we have.
                self._safe_fallback(game_state)
                return
            br = self.board_reader
            try:
                br.start_turn(game_state)
                br.classify_layout(game_state)
                mode = br.update_mode(game_state, game_state.turn_number,
                                      game_state.my_health, game_state.enemy_health)
            except Exception as e:
                gamelib.debug_write("AEGIS: degraded board-read failed: {}".format(e))
                mode = "snowball"
            try:
                self.defense.plan(game_state, br, mode)  # FULL priority queue
            except Exception as e:
                gamelib.debug_write("AEGIS: degraded defense failed, skeleton: {}".format(e))
                self._safe_fallback(game_state)
                return
            try:
                import fallback
                side = self.params["ATTACK_SIDE_DEFAULT"] if self.params else "left"
                fallback.certified_attack(game_state, self.cfg, self.params or {},
                                          side, br)  # sim-free launch on cadence
            except Exception as e:
                gamelib.debug_write("AEGIS: degraded attack failed (ignored): {}".format(e))
        except Exception as e:
            gamelib.debug_write("AEGIS: degraded_turn outer failure (minimal): {}".format(e))

    def _run_turn(self, game_state):
        if not self._ready:
            self._safe_fallback(game_state)
            return

        br = self.board_reader
        br.start_turn(game_state)

        # opponent reads + mode (hysteretic)
        br.classify_layout(game_state)
        mode = br.update_mode(game_state, game_state.turn_number,
                              game_state.my_health, game_state.enemy_health)

        # defense first (priority queue spends SP top-down)
        self.defense.plan(game_state, br, mode)

        # attack (Oracle-gated); its own wall-clock guard + try/except below.
        try:
            self.attack.plan(game_state, self.oracle, br, mode)
        except Exception as e:
            gamelib.debug_write("AEGIS: attack.plan failed, skipping attack: {}".format(e))

    def _safe_fallback(self, game_state):
        """Run the pure heuristic; never raise."""
        try:
            if self.cfg is not None:
                side = self.params["ATTACK_SIDE_DEFAULT"] if self.params else "left"
                p = self.params if self.params else {"BURST_FLOOR": 3}
                fallback.heuristic_turn(game_state, self.cfg, p, side, self.board_reader)
        except Exception as e:
            gamelib.debug_write("AEGIS: fallback itself failed (submitting minimal): {}".format(e))

    # ------------------------------------------------------------------ frame
    def on_action_frame(self, turn_string):
        """O(1) bookkeeping only. Must be cheap -- called hundreds of times/turn."""
        if not self._ready:
            return
        try:
            state = json.loads(turn_string)
            events = state.get("events", {})
            self.board_reader.note_frame_event(events)
        except Exception as e:
            gamelib.debug_write("AEGIS: on_action_frame error (ignored): {}".format(e))


if __name__ == "__main__":
    algo = AlgoStrategy()
    algo.start()
