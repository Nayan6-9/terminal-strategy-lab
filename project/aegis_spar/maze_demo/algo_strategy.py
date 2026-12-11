"""
Sparring partner 4: maze_demo -- STRONG static-maze siege archetype.

Purpose: exercise AEGIS's anti-siege / convert-mode logic (aegis/defense.py +
DESIGN.md sec.3-5).  Aegis funnels with upgraded shoulder turrets [3,12]/[24,12]
and a central spine, and its Oracle vetoes losing attacks -- so a static maze
that never yields a soft lane forces aegis into siege mode, where we out-siege it.

Behaviour (all stats from config; only coordinates + integer counts are literals):
  1. PATH-LENGTHENING MAZE on our own half.  Because idealness weights y 28x over
     x (GAME_SPEC sec.1.4), a wall one row toward the enemy reliably redirects
     enemy mobiles sideways.  A serpentine wall wall front drags them across the
     full width of our upgraded-turret face -> many turret-frames on target.
  2. UPGRADED TURRETS BEHIND 200-HP SCREENS.  Turrets sit set back at y=10/11;
     upgraded (200HP) walls screen them at y=11/12.  Nearest-structure targeting
     means an enemy demolisher chews the 200HP screen, not the turret.
  3. OUTRANGED DEMOLISHER LINE every SIEGE_CADENCE turns (when MP funds a 4+ line):
     fired from a deep set-back lane so demolishers (range 4.5) outrange aegis's
     upgraded turrets (range 3.5), aimed at the x-band with the LEAST enemy turret
     coverage (scanned live from the board).
  4. SCOUT CHASERS behind the demolishers to convert the opened breach into HP+SP.
  5. Our own central launch corridor (x in {13,14}) is kept OPEN at all times.

Crash-guarded: on_turn is wrapped in try/except with a guaranteed submit_turn().
No stdout prints (debug_write -> stderr only).  Stdlib only.
"""

import gamelib


class AlgoStrategy(gamelib.AlgoCore):

    def on_game_start(self, config):
        self._config = config
        ui = config["unitInformation"]

        # --- unit shorthands (from config, never literals) ---
        self.WALL = ui[0]["shorthand"]
        self.SUPPORT = ui[1]["shorthand"]
        self.TURRET = ui[2]["shorthand"]
        self.SCOUT = ui[3]["shorthand"]
        self.DEMOLISHER = ui[4]["shorthand"]
        self.INTERCEPTOR = ui[5]["shorthand"]

        # --- costs (from config) ---
        self.wall_cost = ui[0].get("cost1", 1)
        self.wall_upg_cost = ui[0]["upgrade"].get("cost1", 2)
        self.turret_cost = ui[2].get("cost1", 2)
        self.turret_upg_cost = ui[2]["upgrade"].get("cost1", 4)
        self.demo_cost = ui[4].get("cost2", 2)
        self.scout_cost = ui[3].get("cost2", 1)

        # SP we must bank to rebuild+upgrade the single most valuable turret in one turn.
        self.repair_reserve = self.turret_cost + self.turret_upg_cost

        # --- behavioural knobs (counts/coords only) ---
        self.SIEGE_CADENCE = 4          # fire a demolisher line every N turns
        self.MIN_DEMO_LINE = 4          # need >=4 demolishers for a worthwhile line
        self.LAUNCH_COLS = (13, 14)     # keep this central corridor open for us

        # ============================================================
        # GEOMETRY (our half, y<=13).  Serpentine maze that drags enemy
        # mobiles laterally across an upgraded-turret face, with a set-back
        # demolisher lane down the middle.
        # ============================================================

        # Set-back upgraded turrets (behind screens).  Two shoulder anchors deep
        # in the corners, plus a second ring that focus-fires the maze mouths.
        self.TURRETS = [
            [1, 12], [26, 12],          # corner shoulders (edge coverage)
            [4, 11], [23, 11],          # outer ring
            [8, 10], [19, 10],          # mid ring (cover the serpentine bends)
            [11, 9], [16, 9],           # inner ring flanking the launch corridor
        ]
        # Upgrade priority: outermost shoulders first (they see the longest path),
        # then inward.  Same order as TURRETS is fine.

        # 200-HP screen walls: one tile toward the enemy (y+1) in front of each
        # set-back turret, so a demolisher's nearest-structure target is the wall.
        self.SCREENS = [
            [1, 13], [26, 13],
            [4, 12], [23, 12],
            [8, 11], [19, 11],
            [11, 10], [16, 10],
        ]

        # Serpentine funnel walls on y=13 (the enemy's entry row into our half).
        # Left half pushes traffic rightward, right half pushes leftward, so an
        # enemy wave zig-zags across the whole turret face instead of dropping
        # straight down a corner.  The launch columns (13,14) are LEFT OPEN.
        self.MAZE_WALLS = [
            # left comb: gaps stagger inward -> lateral drag toward center
            [0, 13], [2, 13], [3, 13], [5, 13], [6, 13], [7, 13],
            [9, 13], [10, 13], [12, 13],
            # right comb (mirror)
            [27, 13], [25, 13], [24, 13], [22, 13], [21, 13], [20, 13],
            [18, 13], [17, 13], [15, 13],
            # inner baffles one row deeper to force a second zig (still not the
            # launch cols): these lengthen the path across the mid/inner turrets.
            [6, 12], [21, 12], [9, 11], [18, 11],
        ]

        # Deep set-back demolisher launch tiles: as far back as possible so the
        # 4.5-range demolishers can shell aegis's front turrets from outside their
        # 3.5 range.  Center-most spawn tiles feed the open launch corridor.
        self.DEMO_TILES = [[13, 0], [14, 1], [12, 1], [15, 2]]
        # Scout chaser tiles (behind the demolishers, same corridor).
        self.SCOUT_TILES = [[13, 0], [14, 0]]

    def on_action_frame(self, turn_string):
        pass  # O(1) -- no per-frame work

    def on_turn(self, turn_state):
        gs = None
        try:
            gs = gamelib.GameState(self._config, turn_state)
            gs.suppress_warnings(True)
            self._build_maze(gs)
            self._siege(gs)
        except Exception as e:  # never crash -> never forfeit
            gamelib.debug_write("[maze_demo] on_turn exception: {}".format(e))
        finally:
            if gs is not None:
                gs.submit_turn()
            else:
                # last-ditch legal empty turn if construction itself failed
                try:
                    gamelib.GameState(self._config, turn_state).submit_turn()
                except Exception:
                    pass

    # ------------------------------------------------------------------
    # SP-budget helpers
    def _sp(self, gs):
        return gs.get_resource(gs.SP, 0)

    def _afford_keep_reserve(self, gs, cost):
        return (self._sp(gs) - cost) >= self.repair_reserve

    def _friendly(self, gs, loc):
        u = gs.contains_stationary_unit(loc)
        if u and u.player_index == 0:
            return u
        return None

    def _spawn_wall(self, gs, loc, guard=True):
        if self._friendly(gs, loc):
            return
        if not gs.can_spawn(self.WALL, loc):
            return
        if guard and not self._afford_keep_reserve(gs, self.wall_cost):
            return
        gs.attempt_spawn(self.WALL, loc)

    def _spawn_turret(self, gs, loc, guard=True):
        if self._friendly(gs, loc):
            return
        if not gs.can_spawn(self.TURRET, loc):
            return
        if guard and not self._afford_keep_reserve(gs, self.turret_cost):
            return
        gs.attempt_spawn(self.TURRET, loc)

    def _upgrade(self, gs, loc, cost):
        u = self._friendly(gs, loc)
        if not u or u.upgraded:
            return
        if self._afford_keep_reserve(gs, cost):
            gs.attempt_upgrade(loc)

    # ------------------------------------------------------------------
    def _build_maze(self, gs):
        """Priority: core turrets up -> 200HP screens -> maze walls ->
        upgrade turrets -> upgrade screens.  Repair-reserve enforced throughout;
        early game we skip the reserve so a base actually exists."""
        early = gs.turn_number < 2

        # 1. Set-back turrets (must exist before their screens matter).
        for loc in self.TURRETS:
            self._spawn_turret(gs, loc, guard=not early)

        # 2. Rebuild any DEAD turret tile immediately (siege attrition recovery).
        for loc in self.TURRETS:
            if not self._friendly(gs, loc):
                self._spawn_turret(gs, loc, guard=not early)

        # 3. 200-HP screen walls in FRONT of set-back turrets.
        for loc in self.SCREENS:
            self._spawn_wall(gs, loc, guard=not early)

        # 4. Serpentine maze walls (path-lengthening).
        for loc in self.MAZE_WALLS:
            if loc[0] in self.LAUNCH_COLS and loc[1] <= 2:
                continue  # never wall our own launch corridor mouth
            self._spawn_wall(gs, loc, guard=not early)

        # 5. Upgrade turrets (outermost first -> longest exposure path).
        for loc in self.TURRETS:
            self._upgrade(gs, loc, self.turret_upg_cost)

        # 6. Upgrade screens to 200 HP (front-most / shoulder screens first).
        for loc in self.SCREENS:
            self._upgrade(gs, loc, self.wall_upg_cost)

    # ------------------------------------------------------------------
    def _weakest_band_spawn(self, gs):
        """Pick the demolisher spawn tile whose lane crosses the fewest enemy
        turrets.  We bucket enemy turrets by x into left / center / right thirds
        and aim the line at the emptiest third."""
        left = center = right = 0
        for y in range(14, 28):
            for x in range(0, 28):
                if not gs.game_map.in_arena_bounds([x, y]):
                    continue
                u = gs.contains_stationary_unit([x, y])
                if u and u.player_index == 1 and u.unit_type == self.TURRET:
                    if x < 9:
                        left += 1
                    elif x >= 19:
                        right += 1
                    else:
                        center += 1
        # Fewest-coverage third -> corresponding launch tile.  Center corridor is
        # our open lane, so prefer it when it is the emptiest (straightest shot).
        buckets = [("center", center, [14, 1]),
                   ("left", left, [12, 1]),
                   ("right", right, [15, 2])]
        buckets.sort(key=lambda b: b[1])
        return buckets[0][2]

    def _siege(self, gs):
        """Every SIEGE_CADENCE turns fire an outranged demolisher line + scout
        chasers at the least-covered enemy x-band.  Off-cadence we bank MP so the
        next line is >= MIN_DEMO_LINE (never trickle)."""
        mp = gs.get_resource(gs.MP)
        on_cadence = (gs.turn_number % self.SIEGE_CADENCE == 0)
        n_demo = int(mp // self.demo_cost)

        if not on_cadence or n_demo < self.MIN_DEMO_LINE:
            return  # bank -- a sub-4 line just feeds aegis breach-SP

        spawn = self._weakest_band_spawn(gs)
        # Spend ~75% of the line on demolishers, keep the rest for scout chasers.
        demo_n = max(self.MIN_DEMO_LINE, int(n_demo * 3 // 4))
        placed = 0
        for tile in [spawn] + self.DEMO_TILES:
            if placed >= demo_n:
                break
            if gs.can_spawn(self.DEMOLISHER, tile):
                got = gs.attempt_spawn(self.DEMOLISHER, tile, demo_n - placed)
                placed += got if got else 0

        # Scout chasers with whatever MP remains, behind the demolishers.
        mp_left = gs.get_resource(gs.MP)
        scout_n = int(mp_left // self.scout_cost)
        placed_s = 0
        for tile in self.SCOUT_TILES:
            if placed_s >= scout_n:
                break
            if gs.can_spawn(self.SCOUT, tile):
                got = gs.attempt_spawn(self.SCOUT, tile, scout_n - placed_s)
                placed_s += got if got else 0


if __name__ == "__main__":
    algo = AlgoStrategy()
    algo.start()
