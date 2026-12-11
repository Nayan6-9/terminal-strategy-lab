"""board_reader.py -- opponent-reading & bookkeeping (DESIGN section 5).

Two responsibilities:

  1. ``note_frame_event`` -- O(1) work per action frame ONLY. It appends breach/spawn/
     death tiles into per-turn counters and updates the running enemy-MP estimate.
     No pathing, no range scans, no board iteration here (DESIGN "on_action_frame is
     O(1) only").

  2. Per-turn deploy-phase reads (called once from on_turn): cheap board scans that
     produce ``turret_density_by_band``, ``layout_class``, weakest/strongest lanes, and
     a hysteretic mode classification that needs HYSTERESIS_TURNS confirming turns to
     flip.

Frame-event player convention (GAME_SPEC section 1.3): in action-frame events ``1`` = self,
``2`` = opponent -- distinct from GameState's 0/1.
"""


class BoardReader(object):
    def __init__(self, cfg, params):
        self.cfg = cfg
        self.p = params
        # --- per-turn frame accumulators (reset each deploy phase) ---
        self._our_breach_tiles = []
        self._enemy_breach_tiles = []
        self._enemy_spawn_tiles = []
        self._enemy_death_tiles = []
        self._enemy_spawn_types = {}     # shorthand -> count seen this turn
        # --- cross-turn state ---
        self.enemy_breach_heat = {}      # (x,y) -> cumulative breaches against us
        self._last_enemy_breach_turn = -999  # last turn the enemy actually breached us
        self._pending_mode = None
        self._pending_mode_count = 0
        self.mode = "snowball"
        self._enemy_mp_estimate = None
        self._last_enemy_mix = []        # list of (shorthand, [x,y]) from last active turn
        self._cur_enemy_mix = []
        self._last_mix_turn = -999       # turn we last observed a real enemy mobile mix
        self._turn = 0                   # current turn number (set each start_turn)
        # wave-cadence prediction: turns on which the enemy launched a BIG scout wave, so
        # we can place an interceptor screen ON the predicted next wave turn (a screen placed
        # AFTER a wave already resolved meets nothing -- the shield_rush pathology).
        self._wave_turns = []            # deploy-turns on which the enemy fired a big wave
        self._last_wave_size = 0
        # layout classification hysteresis
        self._pending_layout = None
        self._pending_layout_count = 0
        self.layout_class = "balanced"
        # reactive_d is a BOUNDED response, not a permanent state: track how many turns
        # in a row we have been in it so we can force ourselves back to snowball.
        self._reactive_streak = 0
        # anti-turtle mandate (DESIGN 4.5): consecutive attack windows the Oracle
        # certified NULL (nothing breaches even with the buffer). The AttackPlanner
        # reads/updates this to force EV-positive escalation before the compute tiebreak.
        self.dry_windows = 0
        # OBSERVED-breach anti-stall (mirror/strong-defense stall fix): the Oracle can
        # over-predict breaches vs a full fortress (it is a single-lane sim), so aegis
        # would launch every cadence "confident" of 7-16 breaches while the real engine
        # absorbs ALL of them (the aegis-mirror 100-turn stall: 531 scouts, 0 breaches
        # T16-85). `note_launch` used to reset dry on EVERY launch, so the anti-turtle
        # escalation never fired. We instead judge a launch by the enemy's ACTUAL HP loss
        # (ground truth from the deploy snapshot), and count a wave that dealt no HP as a
        # de-facto dry window so the escalation ladder (bigger waves -> demolishers) fires.
        self._enemy_health_prev = None      # enemy HP at the previous deploy phase
        self._enemy_health_at_launch = None  # enemy HP snapshot when we last launched
        self._awaiting_launch_result = False  # a launched wave's outcome is not yet scored
        # lane capacity computed once per turn in update_mode; reused by _place_interceptors.
        self._cached_lane_capacity = 0.0
        # launch-corridor coordination (DESIGN2 4.6): tiles the AttackPlanner has RM'd to
        # open an outbound corridor; the DefensePlanner must NOT rebuild these until the
        # attack has launched through them (defense runs first each turn). Set by attack,
        # read by defense, cleared by attack once it launches.
        self.hold_open_tiles = set()

    # ---------------------------------------------------------- anti-turtle counter
    def note_dry_window(self):
        """Record that this attack window produced no launch (NULL-certified)."""
        self.dry_windows += 1

    def note_launch(self, game_state=None):
        """A wave went out this turn. Do NOT reset the stall streak yet: the wave has not
        resolved (it acts during the NEXT action phase). We snapshot the enemy HP now and
        judge the launch by the enemy's REAL HP loss at the next deploy phase (see
        `_score_last_wave`). This makes the anti-turtle escalation immune to the Oracle's
        breach over-prediction against a full fortress (the mirror-stall pathology)."""
        self._awaiting_launch_result = True
        if game_state is not None:
            self._enemy_health_at_launch = game_state.enemy_health

    def _score_last_wave(self, game_state):
        """Called at the start of each deploy phase. If a wave was launched last turn,
        compare the enemy HP now vs at launch: any HP loss => the wave landed (reset the
        stall streak); zero HP loss => a de-facto dry window (escalate). Ground truth from
        the engine, not the Oracle's guess."""
        if not self._awaiting_launch_result:
            return
        self._awaiting_launch_result = False
        prev = self._enemy_health_at_launch
        if prev is None:
            self.dry_windows = 0
            return
        if game_state.enemy_health < prev - 1e-9:
            self.dry_windows = 0          # the wave actually breached -> progress
        else:
            self.dry_windows += 1         # launched but dealt NO damage -> stalling

    # ------------------------------------------------------------------ frames
    def start_turn(self, game_state):
        """Reset per-turn frame accumulators; snapshot the enemy MP for the estimate."""
        self._turn = game_state.turn_number
        # score the PREVIOUS wave by the enemy's real HP loss (anti-stall ground truth).
        self._score_last_wave(game_state)
        self._enemy_health_prev = game_state.enemy_health
        # roll last-turn's observed enemy mix forward only if we saw spawns this turn, and
        # remember WHEN we last saw a real mobile mix so interceptor placement can react to
        # a FRESH wave only -- not re-fire every turn against a mix that resolved long ago
        # (the meta_rush pathology: 2 SI/turn burned for 98 turns vs a stale 15-scout read).
        if self._cur_enemy_mix:
            self._last_enemy_mix = self._cur_enemy_mix
            self._last_mix_turn = game_state.turn_number
            # the wave was DEPLOYED on the previous turn (we observe it at this deploy). Record
            # big scout waves so we can predict the enemy's launch cadence.
            n_scout = sum(1 for sh, _ in self._cur_enemy_mix if sh == self.cfg.SCOUT)
            if n_scout >= self.p["BURST_FLOOR"]:
                wave_turn = game_state.turn_number - 1
                if not self._wave_turns or self._wave_turns[-1] != wave_turn:
                    self._wave_turns.append(wave_turn)
                    self._last_wave_size = n_scout
        self._cur_enemy_mix = []
        self._our_breach_tiles = []
        self._enemy_breach_tiles = []
        self._enemy_spawn_tiles = []
        self._enemy_death_tiles = []
        self._enemy_spawn_types = {}
        # live enemy MP from the deploy-phase snapshot (authoritative)
        self._enemy_mp_estimate = game_state.get_resource(game_state.MP, 1)

    def note_frame_event(self, events):
        """O(1)-per-event bookkeeping. ``events`` is state['events'] for one frame."""
        # breaches: [location, ?, ?, ?, unit_owner(1=self,2=enemy), ...]
        for b in events.get("breach", ()):
            loc = b[0]
            owner_self = (b[4] == 1)
            if owner_self:
                self._our_breach_tiles.append(loc)
            else:
                self._enemy_breach_tiles.append(loc)
                key = (int(loc[0]), int(loc[1]))
                self.enemy_breach_heat[key] = self.enemy_breach_heat.get(key, 0) + 1
                self._last_enemy_breach_turn = self._turn
        # spawns: [location, unit_type_index, unit_id, owner(1/2)]
        for s in events.get("spawn", ()):
            if len(s) >= 4 and s[3] == 2:
                loc = s[0]
                self._enemy_spawn_tiles.append(loc)
                type_idx = s[1]
                sh = self._shorthand_for_index(type_idx)
                if sh is not None:
                    self._enemy_spawn_types[sh] = self._enemy_spawn_types.get(sh, 0) + 1
                    if sh in self.cfg.MOBILE_TYPES:
                        self._cur_enemy_mix.append((sh, [int(loc[0]), int(loc[1])]))
        # deaths: [location, unit_type_index, unit_id, owner(1/2)]
        for d in events.get("death", ()):
            if len(d) >= 4 and d[3] == 2:
                self._enemy_death_tiles.append(d[0])

    def _shorthand_for_index(self, type_idx):
        try:
            ui = self.cfg
            # map protocol index -> shorthand via cfg.unit_index inverse
            for sh, i in ui.unit_index.items():
                if i == type_idx:
                    return sh
        except Exception:
            return None
        return None

    # ------------------------------------------------------------- per-turn reads
    def our_breach_tiles(self):
        return list(self._our_breach_tiles)

    def enemy_breach_tiles(self):
        return list(self._enemy_breach_tiles)

    def enemy_last_mix(self):
        """Last-observed enemy mobile mix: list of (shorthand, [x,y] spawn tile)."""
        return list(self._cur_enemy_mix) if self._cur_enemy_mix else list(self._last_enemy_mix)

    def enemy_breached_recently(self, within=8):
        """True iff the enemy actually broke through our defense within the last ``within``
        turns. An interceptor screen only earns its MP against a LIVE breach threat -- a
        single early breach (that we then sealed) must NOT keep the screen firing for the
        rest of the game (the turtle_demo leak: 48 SI fired 2/turn for 100 turns off one
        turn-5 breach while aegis idled). Absent a recent breach, that MP goes to offense."""
        return (self._turn - self._last_enemy_breach_turn) <= within

    def enemy_mix_is_fresh(self, within=1):
        """True iff the last real enemy mobile mix was observed within ``within`` turns.
        Interceptors are a REACTIVE screen -- they must only fire against a wave that is
        actually incoming now, never against a stale read of a wave that resolved turns
        ago (that burned aegis's whole MP trickle for a full game vs meta_rush)."""
        return (self._turn - self._last_mix_turn) <= within

    def predict_wave_this_turn(self):
        """Predict whether the enemy will launch a big scout wave on THIS deploy turn, from
        its observed launch cadence. Returns (predicted: bool, expected_size: int).

        A screen must be on the field DURING the enemy's action phase, i.e. placed on the
        SAME deploy turn the wave launches. Reacting one turn late (after we observe the
        wave) meets nothing -- the shield_rush loss. We need >=2 past waves to infer a
        period; if the period is stable and this turn is a multiple of it past the last
        wave, a wave is due now."""
        if len(self._wave_turns) < 2:
            return False, 0
        last = self._wave_turns[-1]
        period = self._wave_turns[-1] - self._wave_turns[-2]
        if period <= 0:
            return False, 0
        # a wave is due this turn if we are exactly `period` turns past the last one.
        due = (self._turn - last) >= period
        return (due, self._last_wave_size)

    def enemy_mp_estimate(self):
        """Predicted enemy max next burst = (1-decay)*MP + income (DESIGN section 5)."""
        if self._enemy_mp_estimate is None:
            return 0.0
        return round(self._enemy_mp_estimate, 1)

    def enemy_next_burst(self, turn_number):
        """(1-decay)*enemyMP + enemy_income(next turn)."""
        mp = self.enemy_mp_estimate()
        inc = self._income_at(turn_number + 1)
        return (1.0 - self.cfg.mp_decay) * mp + inc

    def _income_at(self, turn):
        # single source of truth: CFG derives income from config keys (5+floor(t/10)).
        return self.cfg.income_at(turn)

    def turret_density_by_band(self, game_state, bands=None):
        """Count ENEMY turrets per x-band. Returns list of (band_range, count).

        Bands default to four vertical strips: [0-6],[7-13],[14-20],[21-27].
        Materializes the map iterator to a list first (GameMap iterator is not
        re-entrant, GAME_SPEC section 3.3)."""
        if bands is None:
            bands = [(0, 6), (7, 13), (14, 20), (21, 27)]
        counts = [0] * len(bands)
        gm = game_state.game_map
        locs = list(gm)  # materialize -- do NOT nest-iterate the map
        for loc in locs:
            x, y = loc
            for unit in gm[x, y]:
                if unit.player_index == 1 and unit.unit_type == self.cfg.TURRET:
                    for bi, (lo, hi) in enumerate(bands):
                        if lo <= x <= hi:
                            counts[bi] += 1
                            break
        return list(zip(bands, counts))

    def weakest_enemy_band(self, game_state):
        """x-band with the fewest enemy turrets (our next burst aims there).

        Prefer a band our own units actually breached last turn if any (proven weak)."""
        density = self.turret_density_by_band(game_state)
        # bias toward an observed breach band
        if self._our_breach_tiles:
            xs = [int(t[0]) for t in self._our_breach_tiles]
            mean_x = sum(xs) / len(xs)
            for (lo, hi), _cnt in density:
                if lo <= mean_x <= hi:
                    return (lo, hi)
        best = min(density, key=lambda bc: bc[1])
        return best[0]

    def demolisher_line_detected(self, game_state):
        """True only for a genuine demolisher siege: the enemy has fired a real demolisher
        LINE this turn (>= BURST_FLOOR demolishers). A wall-heavy but passive opponent (many
        front walls, occasional 1-demo pokes) must NOT read as a siege -- that mis-fire
        diverted SP into anti-siege screens and churned mode against `balanced`
        (LOSS_ANALYSIS.md, root cause 3). We key siege off observed demolisher VOLUME only."""
        cnt = self._enemy_spawn_types.get(self.cfg.DEMOLISHER, 0)
        return cnt >= self.p["BURST_FLOOR"]

    def classify_layout(self, game_state):
        """Hysteretic layout classification (needs HYSTERESIS_TURNS confirming turns)."""
        density = self.turret_density_by_band(game_state)
        total = sum(c for _, c in density)
        if total == 0:
            candidate = "open"
        else:
            # is coverage lopsided? left half vs right half turret counts
            left = density[0][1] + density[1][1]
            right = density[2][1] + density[3][1]
            if left + right >= 12 and min(c for _, c in density) >= 2:
                candidate = "turtle"
            elif abs(left - right) >= max(3, (left + right) // 3):
                candidate = "lopsided_left" if left < right else "lopsided_right"
            else:
                candidate = "balanced"
        self.layout_class = self._hysteretic(candidate, "_pending_layout",
                                              "_pending_layout_count", self.layout_class)
        return self.layout_class

    def update_mode(self, game_state, turn_number, my_health, enemy_health):
        """Hysteretic mode selection (DESIGN section 5 modes table).

        reactive_d is a BOUNDED emergency: it is only entered when the enemy's next burst
        genuinely OVERWHELMS our lane capacity by a real margin, and it self-terminates
        after MAX_REACTIVE_TURNS consecutive turns so aegis always returns to the snowball
        loop instead of dumping its whole MP bank into interceptors forever (the loss
        pathology in LOSS_ANALYSIS.md)."""
        siege = self.demolisher_line_detected(game_state)
        # reactive_d only when a REAL enemy mobile threat is observed AND our defended
        # lane genuinely can't eat their predicted burst. A zero capacity (early game /
        # no turrets yet) must NOT force reactive_d -- that would lock us out of
        # attacking; the defense planner is responsible for building the turret line.
        capacity = self._our_lane_capacity(game_state)
        self._cached_lane_capacity = capacity  # reused by _place_interceptors (avoid 2nd scan)
        enemy_mobiles = len(self.enemy_last_mix())
        # require the burst to exceed capacity by a clear margin (not merely tie it), so a
        # steady-state opponent whose burst hovers near capacity does not pin us in
        # reactive_d every turn.
        overwhelmed = (enemy_mobiles >= self.p["BURST_FLOOR"]
                       and capacity > 0
                       and self.enemy_next_burst(turn_number) > capacity * 1.5)
        # hard bound: if we have already spent MAX_REACTIVE_TURNS in a row reacting, stop
        # reacting and get back to snowballing -- a permanent reactive_d loses on econ.
        if self._reactive_streak >= self.p["MAX_REACTIVE_TURNS"]:
            overwhelmed = False
        hp_ahead = (my_health - enemy_health) >= self.p["CONVERT_HP_MARGIN"] \
            and turn_number >= self.p["SUPPORT_MIN_PHASE"] * 2

        if overwhelmed:
            candidate = "reactive_d"
        elif siege:
            candidate = "siege"
        elif hp_ahead:
            candidate = "convert"
        else:
            candidate = "snowball"

        self.mode = self._hysteretic(candidate, "_pending_mode",
                                     "_pending_mode_count", self.mode)
        # track the consecutive-reactive streak on the ACTUAL mode we end up in.
        if self.mode == "reactive_d":
            self._reactive_streak += 1
        else:
            self._reactive_streak = 0
        return self.mode

    def _our_lane_capacity(self, game_state):
        """Rough kill-capacity of our busiest defended lane: sum of our turret
        damage-per-frame reaching the entry funnel, expressed in scouts/frame-equiv.
        Cheap heuristic used only for the reactive-D trigger."""
        gm = game_state.game_map
        our_turret_dmg = 0
        for loc in list(gm):
            x, y = loc
            for unit in gm[x, y]:
                if unit.player_index == 0 and unit.unit_type == self.cfg.TURRET:
                    our_turret_dmg += (self.cfg.turret_dmg_up if unit.upgraded
                                       else self.cfg.turret_dmg)
        # capacity in "scouts absorbable" ~ total dmg / scout hp, floored
        if self.cfg.scout_hp <= 0:
            return 0
        return our_turret_dmg / float(self.cfg.scout_hp)

    def _hysteretic(self, candidate, pending_attr, count_attr, current):
        """Only flip to ``candidate`` after HYSTERESIS_TURNS consecutive confirmations."""
        if candidate == current:
            setattr(self, pending_attr, None)
            setattr(self, count_attr, 0)
            return current
        pending = getattr(self, pending_attr)
        if pending == candidate:
            cnt = getattr(self, count_attr) + 1
            setattr(self, count_attr, cnt)
            if cnt >= self.p["HYSTERESIS_TURNS"]:
                setattr(self, pending_attr, None)
                setattr(self, count_attr, 0)
                return candidate
            return current
        setattr(self, pending_attr, candidate)
        setattr(self, count_attr, 1)
        return current
