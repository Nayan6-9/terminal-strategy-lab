"""defense.py -- priority-queue defense planner (DESIGN2 sections 2-3, LIVE CONFIG).

``DefensePlanner.plan(game_state, board_reader, mode)`` spends SP top-down each deploy
phase until the repair reserve, honoring the live-config geometry:

  * Opening book (T0, 40 SP): a flank-walled CENTRAL FUNNEL. Range is 4.5 now, so a few
    DEEP base turrets in the throat cover x 9..17 of the entry lane while surviving behind
    a wall curtain. The deep-south apex + mid-flank tiles are UNREACHABLE at rng 4.5, so we
    do NOT try to cover the edge -- we WALL the flanks and funnel every attacker into the
    3-turret central throat (DESIGN2 sec 2).
  * Anti-demolisher rule (range parity, DESIGN2 sec 3.1): base turret (rng 4.5) one-shots a
    5-HP demo body the frame it enters range; UPGRADING a turret shrinks range to 3.5 and
    loses that trade. So on demolisher lanes we keep turrets BASE + place an ablative wall
    one tile in front (demolishers target the nearest structure = the wall). NEVER upgrade a
    demolisher-lane turret (params NO_DEMO_UPGRADE).
  * Priority queue (DESIGN2 sec 3.2): repair reserve -> rebuild dead throat/anchor turret ->
    anti-demo screen -> >=2 turrets/lane -> scout-lane upgrades (healthy only, Q5) ->
    funnel/corner walls -> deferred support pair.

All coordinates are literals (allowed); every cost comes from CFG. Removals take
CFG.remove_turns (1) turns; front walls are ABLATIVE (rebuilt fresh, never remove-replace).
"""


class DefensePlanner(object):
    # --- opening-book geometry (DESIGN2 sec 2; coordinates are allowed literals) ---
    # Central kill-corridor turrets (BASE, rng 4.5) -- own the y=13 throat x 9..17.
    THROAT_TURRETS = [[11, 11], [13, 11], [16, 11]]
    # Flank anchor turrets (BASE) -- cover the corners the throat cannot reach.
    FLANK_TURRETS = [[3, 12], [24, 12]]
    # Shoulder turrets (BASE, rng 4.5) -- cover the x=5/x=22 DESCENT lane down to the
    # bottom corner. WITHOUT these a shielded scout wave hugs the left/right wall, descends
    # [5,11]->[5,10]->[4,10] and breaches [4,9]/[3,10] against the lone flank turret (the
    # shield_rush loss: aegis dead -6 by T11; the meta_rush T1 double-breach at [4,9]).
    # Built proactively on BOTH sides so the corner seam has >=2 turrets from the opening.
    SHOULDER_TURRETS = [[4, 11], [23, 11]]
    # Corner-plug + funnel WALL curtain on the y=13 front (steer attackers to the throat).
    # The [5,13]/[6,13] (and mirror) tiles close the near-corner descent gap so scouts get
    # dragged across the shoulder+throat turrets instead of sliding straight to the corner.
    CORNER_WALLS = [[0, 13], [1, 13], [2, 13], [25, 13], [26, 13], [27, 13]]
    FUNNEL_WALLS = [[5, 13], [6, 13], [7, 13], [8, 13],
                    [19, 13], [20, 13], [21, 13], [22, 13]]
    # Central corridor-mouth walls (y=12) -- leave the gaps the throat turrets cover.
    MOUTH_WALLS = [[10, 12], [12, 12], [14, 12], [17, 12]]
    # Corner walls to upgrade to 120 HP (behind the plugged corners).
    UPGRADE_CORNER_WALLS = [[0, 13], [27, 13]]
    # Deferred support pair (behind the curtain, y<=10) -- shields the launch lane.
    SUPPORT_TILES = [[13, 10], [14, 10]]

    def __init__(self, cfg, params):
        self.cfg = cfg
        self.p = params

    # ------------------------------------------------------------------ helpers
    def _repair_reserve(self, game_state):
        c = self.cfg.cost[self.cfg.TURRET]
        u = self.cfg.upg_cost[self.cfg.TURRET]
        return c[0] + u[0]

    def _sp(self, game_state):
        return game_state.get_resource(game_state.SP, 0)

    def _can_afford_keeping_reserve(self, game_state, sp_cost, reserve):
        return (self._sp(game_state) - sp_cost) >= reserve

    def _friendly_turret_at(self, game_state, loc):
        u = game_state.contains_stationary_unit(loc)
        if u and u.player_index == 0 and u.unit_type == self.cfg.TURRET:
            return u
        return None

    def _occupied(self, game_state, loc):
        return bool(game_state.contains_stationary_unit(loc))

    # ------------------------------------------------------------------ main
    def plan(self, game_state, board_reader, mode):
        cfg = self.cfg
        gs = game_state
        reserve = self._repair_reserve(gs)

        threatened_side = self._threatened_side(board_reader)  # 'left'|'right'
        siege = (mode == "siege") or board_reader.demolisher_line_detected(gs)

        # launch-corridor hold: tiles the AttackPlanner RM'd last turn to open an outbound
        # corridor. We must NOT rebuild them this turn (attack launches through them AFTER
        # us) or we re-seal the box and the wave self-destructs (DESIGN2 4.6). Attack
        # clears the hold once it has launched, so we rebuild the plug the turn after.
        self._hold_open = getattr(board_reader, "hold_open_tiles", set()) or set()

        # ---- opening fortress (T0 spends the 40 SP; idempotent on later turns) ----
        self._build_fortress(gs, reserve)

        # ---- (2) rebuild any DEAD throat/anchor/shoulder turret (tile now empty) ----
        for loc in self.THROAT_TURRETS + self.FLANK_TURRETS + self.SHOULDER_TURRETS:
            if not self._occupied(gs, loc):
                self._spend_spawn(gs, cfg.TURRET, loc, reserve)

        # ---- (3) anti-demo ablative screen (base turret + fronting wall; DESIGN2 3.1) ----
        # A demolisher targets the NEAREST structure, so a wall one tile in front of a base
        # turret eats the shells while the base turret one-shots each demo body. Never
        # upgrade the turret itself (loses rng parity) -- only the fronting wall is armored.
        if siege:
            for tloc in self.FLANK_TURRETS + self.THROAT_TURRETS:
                front = [tloc[0], tloc[1] + 1]
                if gs.game_map.in_arena_bounds(front):
                    if not self._occupied(gs, front):
                        self._spend_spawn(gs, cfg.WALL, front, reserve)
                    self._spend_upgrade(gs, front, reserve)  # armor the screen -> 120 HP

        # ---- (4) reinforce the threatened corner: add a 3rd, DEEPER turret there so the
        #      descent lane still has >=2 live turrets after a shielded wave trades one down.
        #      (The shoulder turrets [4,11]/[23,11] are already built in the opening; this
        #      adds depth on whichever side the enemy is actually massing toward.)
        extra = [5, 10] if threatened_side == "left" else [22, 10]
        if not self._occupied(gs, extra):
            self._spend_spawn(gs, cfg.TURRET, extra, reserve)

        # ---- (5) scout-lane turret upgrades (healthy only; NEVER on a demo lane) ----
        # Upgrading shrinks range 4.5->3.5: a scout-killer, but it BREAKS demo parity. We
        # only upgrade throat turrets when NO demolisher line is present (params gate).
        if not (self.p.get("NO_DEMO_UPGRADE", True) and siege):
            for loc in self.THROAT_TURRETS:
                self._upgrade_if_healthy(gs, loc, reserve)

        # ---- (6) funnel / corner walls (keep the throat the only viable path) ----
        for loc in self.CORNER_WALLS + self.FUNNEL_WALLS + self.MOUTH_WALLS:
            if (loc[0], loc[1]) in self._hold_open:
                continue  # attack is launching through this tile this turn
            if not self._occupied(gs, loc):
                self._spend_spawn(gs, cfg.WALL, loc, reserve)
        for loc in self.UPGRADE_CORNER_WALLS:
            if (loc[0], loc[1]) in self._hold_open:
                continue
            self._spend_upgrade(gs, loc, reserve)  # 120-HP corner walls

        # ---- (7) support pair (late, only once attacking & defense stable) ----
        if (game_state.turn_number >= self.p["SUPPORT_MIN_PHASE"]
                and mode in ("snowball", "convert")):
            for loc in self.SUPPORT_TILES:
                if not self._occupied(gs, loc):
                    self._spend_spawn(gs, cfg.SUPPORT, loc, reserve)
                self._spend_upgrade(gs, loc, reserve)

    # ------------------------------------------------------------------ fortress
    def _build_fortress(self, gs, reserve):
        """Turn-0 fortress (DESIGN2 sec 2). Idempotent: attempt_spawn skips occupied /
        unaffordable tiles, so calling it every turn just tops up the frame. The T0
        essentials (throat + flank turrets, front curtain) get NO reserve guard so the
        fortress actually goes up on turn 0; attempt_spawn already gates on affordability."""
        cfg = self.cfg
        hold = getattr(self, "_hold_open", set())
        # 3 throat + 2 flank + 2 shoulder turrets (7 turrets @ 2 SP = 14 SP). Shoulders are
        # placed AFTER throat/flank so a tight opening still lands the core 5 first.
        for loc in self.THROAT_TURRETS + self.FLANK_TURRETS + self.SHOULDER_TURRETS:
            gs.attempt_spawn(cfg.TURRET, loc)
        # corner-plug + funnel wall curtain (10 walls @ 1 SP = 10 SP).
        for loc in self.CORNER_WALLS + self.FUNNEL_WALLS:
            if (loc[0], loc[1]) in hold:
                continue  # attack is launching through this corner-plug tile this turn
            gs.attempt_spawn(cfg.WALL, loc)
        # central corridor-mouth walls (4 @ 1 SP = 4 SP).
        for loc in self.MOUTH_WALLS:
            gs.attempt_spawn(cfg.WALL, loc)
        # upgrade the 2 corner walls to 120 HP (2 @ +1 SP = 2 SP). Reserve-guarded so we
        # never spend the last SP on cosmetic armor before the rebuild reserve is safe.
        for loc in self.UPGRADE_CORNER_WALLS:
            if (loc[0], loc[1]) in hold:
                continue
            self._spend_upgrade(gs, loc, reserve)

    # ------------------------------------------------------------------ spend guards
    def _spend_spawn(self, gs, unit_type, loc, reserve):
        cost = self.cfg.cost[unit_type][0]
        if self._can_afford_keeping_reserve(gs, cost, reserve):
            return gs.attempt_spawn(unit_type, loc)
        return 0

    def _spend_upgrade(self, gs, loc, reserve):
        u = gs.contains_stationary_unit(loc)
        if not u or u.player_index != 0 or u.upgraded:
            return 0
        cost = self.cfg.upg_cost.get(u.unit_type, [0, 0])[0]
        if self._can_afford_keeping_reserve(gs, cost, reserve):
            return gs.attempt_upgrade(loc)
        return 0

    def _upgrade_if_healthy(self, gs, loc, reserve):
        """Upgrade a turret only if it is at (near) full HP -- upgrading a damaged
        turret wastes the +HP headroom (Q5: upgrade does not heal). Note: on live config
        the turret upgrade does NOT change HP (75->75), so 'headroom' means we only pay
        for the dmg/range change on a turret still worth keeping."""
        t = self._friendly_turret_at(gs, loc)
        if t is None or t.upgraded:
            return 0
        if t.health < self.cfg.turret_hp:  # damaged base turret -> skip
            return 0
        cost = self.cfg.upg_cost[self.cfg.TURRET][0]
        if self._can_afford_keeping_reserve(gs, cost, reserve):
            return gs.attempt_upgrade(loc)
        return 0

    # ------------------------------------------------------------------ reads
    def _threatened_side(self, board_reader):
        """Which shoulder the enemy is massing toward (from breach heat); default left."""
        heat = getattr(board_reader, "enemy_breach_heat", None)
        if not heat:
            return "left"
        left = sum(c for (x, y), c in heat.items() if x < 14)
        right = sum(c for (x, y), c in heat.items() if x >= 14)
        if right > left:
            return "right"
        return "left"
