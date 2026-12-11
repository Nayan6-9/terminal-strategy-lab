"""attack.py -- attack policy with the Oracle (DESIGN section 4).

``AttackPlanner.plan(game_state, oracle, board_reader, mode)`` decides the deploy
(mobile) stack:

  * candidate set = <=MAX_CANDIDATES on the STATIC board + the NULL candidate:
        for spawn in {primary_corner, secondary_corner}:
          for mix in {scout_only, scout+screened_demolisher}:
            candidate(count = floor(MP/unit_cost))
  * each candidate scored by the Oracle with the +SAFETY_BUFFER_FRAMES hedge; launch
    only if the best candidate nets positive breaches under the buffer, else NULL.
  * 3-turn cadence: after a launch, bank BANK_TURNS turns (never trickle).
  * >=BURST_FLOOR floor enforced (no sub-3 probe).
  * Q-DEF interceptors placed on the enemy's predicted-path chokepoint (INTERCEPTOR_MP_CAP
    unless a lethal-to-us wave is predicted).
  * pre-deploy self-destruct check: if our launch corridor yields a non-edge path, switch
    corridors.
"""

import gamelib

import pathing


class AttackPlanner(object):
    PRIMARY_CORNER_LEFT = [13, 0]
    PRIMARY_CORNER_RIGHT = [14, 0]
    # a screened-demolisher spawns one tile inboard of the scout corner.
    DEMO_SPAWN_LEFT = [13, 0]
    DEMO_SPAWN_RIGHT = [14, 0]
    # our supports that shield the outbound lane (mirror DefensePlanner.SUPPORT_TILES)
    SUPPORT_TILES = [[13, 10], [14, 10]]

    def __init__(self, cfg, params):
        self.cfg = cfg
        self.p = params
        self._last_launch_turn = -999
        self._last_probe_turn = -999  # last sealed-stalemate re-probe (compute-lean cadence)

    # ------------------------------------------------------------------ main
    def plan(self, game_state, oracle, board_reader, mode):
        cfg = self.cfg
        gs = game_state

        # 1) Q-DEF / reactive interceptors first (defensive spend has priority when a
        #    lethal wave is predicted -- DESIGN reactive-D mode).
        self._place_interceptors(gs, oracle, board_reader, mode)

        # 2) anti-turtle mandate (DESIGN2 4.5): once we have gone dry K windows, a forced
        #    EV-positive wave OVERRIDES both the reactive-D skip AND the bank cadence. A bot
        #    that keeps skipping its own attack (reactive_d) while going dry just hoards
        #    interceptors and idles toward the compute tiebreak -- the exact loss pathology
        #    (interceptors spent, HP bled to 0, zero waves). When forced, we still LAND our
        #    own wave this turn (interceptors were already placed above out of the cap).
        dry = getattr(board_reader, "dry_windows", 0)
        forced = dry >= self.p.get("ANTITURTLE_K", 3)

        # reactive-D mode normally skips our own attack this turn (deny > land) -- but NOT
        # when the anti-turtle override is active (we must break the stall, not extend it).
        if mode == "reactive_d" and not forced:
            return

        # 2.5) SEALED-TURTLE STALEMATE (DESIGN2 4.5 compute-lean discipline). If we have gone
        #      deep-dry (>= STALEMATE_DRY windows -- every forced launch dealt ZERO enemy HP)
        #      AND both launch corridors self-destruct (no edge path exists), the enemy is a
        #      sealed, self-healing turret wall we cannot crack (turret_spam: 54 self-healing
        #      turrets, no walls -> scouts die to turret fire before they even SD, 0 enemy HP
        #      all game). Firing a doomed wave EVERY turn then LOSES the equal-HP tiebreak on
        #      COMPUTE TIME (the Oracle sweep + SD wave burned 1848ms vs the turtle's 624ms)
        #      and incinerates MP for nothing. Go compute-lean: skip the whole Oracle sweep and
        #      only RE-PROBE the seal every STALEMATE_PROBE_PERIOD turns (adapts instantly if the
        #      enemy ever opens a gap), banking compute to WIN the tiebreak instead of losing it.
        deep_dry = forced and dry >= self.p.get("STALEMATE_DRY", 8)
        if deep_dry:
            sealed = (self._self_destruct_corridor(gs, self.PRIMARY_CORNER_LEFT)
                      and self._self_destruct_corridor(gs, self.PRIMARY_CORNER_RIGHT))
            if sealed:
                probe_period = self.p.get("STALEMATE_PROBE_PERIOD", 12)
                if gs.turn_number - self._last_probe_turn < probe_period:
                    return  # dormant: hold defense, spend no MP/compute this turn
                self._last_probe_turn = gs.turn_number
                # fall through ONCE to re-probe (cheap: a single certified-SD attempt below).

        # 3) cadence gate: after a launch, bank BANK_TURNS turns. The anti-turtle mandate
        #    OVERRIDES the bank once we have gone dry too long (a coin-flip tiebreak is
        #    strictly worse than a forced EV-positive wave, DESIGN2 4.5) -- EXCEPT when we are
        #    DEEP-dry against an OPEN-corridor defense that is absorbing every wave (the
        #    aegis-mirror stall). There, overriding the bank EVERY turn dribbles sub-critical
        #    7-9 unit waves that can NEVER breach a complete fortress -- which keeps us dry,
        #    which keeps the override on, a self-sustaining stall (mirror: 637 scouts / 14
        #    breaches, all 14 in the EARLY banked-wave phase; 0 breaches T20-100). The cure is
        #    the SAME MP-banking discipline the sealed-turtle path uses: once deep-dry, bank
        #    STALEMATE_BANK_TURNS turns so the wave grows to breach critical mass (early-game
        #    10-13 scout banked waves DID breach this fortress; every-turn dribbles do not),
        #    then fire ONE decisive wave. This is strictly EV-superior to dribbling and is
        #    compute-lean (one Oracle sweep per bank window, not one per turn).
        turns_since = gs.turn_number - self._last_launch_turn
        if deep_dry:
            if turns_since < self.p.get("STALEMATE_BANK_TURNS", 5):
                return  # bank toward a decisive wave instead of dribbling every turn
        elif turns_since < self.p["BANK_TURNS"] and not forced:
            return

        # 4) MP floor gate.
        mp = gs.get_resource(gs.MP, 0)
        scout_cost = cfg.cost[cfg.SCOUT][1]
        if scout_cost <= 0:
            return
        if mp < self.p["BURST_FLOOR"] * scout_cost:
            return

        # 4.5) wall-cycling launch corridor (DESIGN2 4.6): removal is 1 turn (SOLID this
        #      turn, GONE next), wall refund 0.8. If BOTH corners self-destruct on our own
        #      funnel wall AND we are forced to attack, RM a corridor wall now so a path
        #      opens NEXT turn (net ~0.2 SP/cycle). The defense planner rebuilds it after.
        attack_side_pre = self._attack_side(board_reader, mode)
        if forced:
            self._maybe_open_corridor(gs, attack_side_pre, board_reader)

        # 5) build the static-board snapshot ONCE and run candidates under the guard.
        #    Under the anti-turtle override the safety buffer is relaxed to 0 (accept the
        #    naive breach estimate) so a break-even wave is allowed to fire.
        oracle.set_deadline(self.p["WALLCLOCK_MS"])
        blocked, enemy_structs = oracle.snapshot_board(gs)
        supports = self._our_support_list(gs)
        attack_side = attack_side_pre
        buffer_frames = 0 if forced else self.p["SAFETY_BUFFER_FRAMES"]

        best = None       # (score, cand, result) argmax over ALL candidates incl. NULL
        best_nonnull = None  # (score, cand, result) argmax over non-NULL candidates only
        for cand in self._candidates(gs, board_reader, attack_side, dry):
            if oracle.past_deadline():
                gamelib.debug_write("attack: oracle wall-clock guard tripped; using best-so-far")
                break
            result = self._eval_candidate(oracle, blocked, enemy_structs, cand,
                                          supports, buffer_frames)
            score = self._score(result)
            if best is None or score > best[0]:
                best = (score, cand, result)
            if not cand["null"] and (best_nonnull is None or score > best_nonnull[0]):
                best_nonnull = (score, cand, result)

        # 6) launch decision.
        # Under the anti-turtle override we fire the best NON-NULL candidate regardless of
        # whether NULL out-scored it -- forcing an EV-positive-but-uncertain wave is correct
        # when the alternative is a coin-flip compute tiebreak (DESIGN2 4.5). Otherwise we
        # respect NULL and the buffered breach requirement (normal disciplined cadence).
        if forced:
            if best_nonnull is None:
                # Both corners self-destruct AND no corner-plug removal opens an edge path --
                # the enemy has fully walled its own front (verified: 26-28 enemy walls on
                # y=14, ZERO edge reachable). A disciplined "bank" here is the loss pathology
                # (idle to death). Instead fire a CERTIFIED self-destruct wave into the sealed
                # corner: each unit marches to the non-edge endpoint and self-destructs on the
                # adjacent enemy wall (scout SD=15, demo SD=5), chipping the turtle open over
                # cadence (DESIGN2 4.1 SD tool as the anti-turtle last resort, 4.5 mandate --
                # SD damage to the enemy fortress IS progress vs a passive death).
                if self._certified_sd_wave(gs, board_reader, attack_side):
                    self._last_launch_turn = gs.turn_number
                    self._note_launch(board_reader, gs)
                else:
                    self._note_dry(board_reader)  # truly nothing legal (e.g. no MP)
                return
            _score, cand, result = best_nonnull
        else:
            if best is None:
                self._note_dry(board_reader)
                return
            _score, cand, result = best
            if cand["null"]:
                self._note_dry(board_reader)
                return
            if result.breaches <= 0:
                self._note_dry(board_reader)  # buffered sim says no breach -> bank
                return
        self._launch(gs, cand)
        self._last_launch_turn = gs.turn_number
        self._note_launch(board_reader, gs)
        # We have launched through the (possibly) opened corridor -> release the hold so
        # the DefensePlanner rebuilds the corner plug next turn (re-seal the box).
        board_reader.hold_open_tiles = set()

    # --------------------------------------------------------------- dry-window API
    def _note_dry(self, board_reader):
        fn = getattr(board_reader, "note_dry_window", None)
        if callable(fn):
            fn()

    def _note_launch(self, board_reader, game_state=None):
        fn = getattr(board_reader, "note_launch", None)
        if callable(fn):
            try:
                fn(game_state)
            except TypeError:
                fn()

    # ------------------------------------------------------------------ candidates
    def _candidates(self, gs, board_reader, attack_side, dry=0):
        cfg = self.cfg
        primary = self.PRIMARY_CORNER_LEFT if attack_side == "left" else self.PRIMARY_CORNER_RIGHT
        secondary = self.PRIMARY_CORNER_RIGHT if attack_side == "left" else self.PRIMARY_CORNER_LEFT
        spawns = [primary, secondary]
        mp = gs.get_resource(gs.MP, 0)
        scout_cost = cfg.cost[cfg.SCOUT][1]
        demo_cost = cfg.cost[cfg.DEMOLISHER][1]

        # anti-turtle escalation (DESIGN2 4.5): scouts cost 1 MP so a scout-only wave is
        # ALREADY the full banked pool (max size). Escalation past K therefore adds the
        # screened DEMOLISHER mix to crack the turtle's weakest x-band under range parity,
        # and (at dry>=K+2) PRIORITIZES it. The wave never exceeds banked MP.
        k = self.p.get("ANTITURTLE_K", 3)
        force_demo = dry >= (k + 2)

        cands = []
        max_c = self.p["MAX_CANDIDATES"]
        for spawn in spawns:
            # skip a corridor that yields a self-destruct path (non-edge endpoint).
            if self._self_destruct_corridor(gs, spawn):
                continue
            # mix A: scouts only -- all-in the banked MP.
            n_scout = int(mp // scout_cost)
            if n_scout >= self.p["BURST_FLOOR"]:
                cands.append({"null": False, "spawn": list(spawn),
                              "scouts": n_scout, "demos": 0})
            # mix B: scout screen + demolishers (reserve a screen of scouts, rest demo).
            if demo_cost > 0:
                screen = self.p["BURST_FLOOR"]  # small scout screen
                mp_after_screen = mp - screen * scout_cost
                n_demo = int(mp_after_screen // demo_cost) if mp_after_screen > 0 else 0
                if n_demo >= 1:
                    demo_cand = {"null": False, "spawn": list(spawn),
                                 "scouts": screen, "demos": n_demo}
                    if force_demo:
                        cands.insert(0, demo_cand)  # prioritize the turtle-cracker
                    else:
                        cands.append(demo_cand)
            if len(cands) >= max_c:
                break
        cands = cands[:max_c]
        cands.append({"null": True})
        return cands

    def _eval_candidate(self, oracle, blocked, enemy_structs, cand, supports,
                        buffer_frames=None):
        if cand["null"]:
            from oracle import WaveResult
            return WaveResult()
        cfg = self.cfg
        buf = self.p["SAFETY_BUFFER_FRAMES"] if buffer_frames is None else buffer_frames
        # fresh enemy-struct copies so SD in one candidate doesn't leak to the next.
        es = self._fresh_structs(enemy_structs)
        total = _combine_results()
        if cand["scouts"] > 0:
            r = oracle.simulate_wave(blocked, es, cand["spawn"], cfg.SCOUT,
                                     cand["scouts"], our_supports=supports,
                                     safety_buffer=buf)
            _add(total, r)
        if cand["demos"] > 0:
            es2 = self._fresh_structs(enemy_structs)
            r = oracle.simulate_wave(blocked, es2, cand["spawn"], cfg.DEMOLISHER,
                                     cand["demos"], our_supports=supports,
                                     safety_buffer=buf)
            _add(total, r)
        return total

    def _fresh_structs(self, enemy_structs):
        # shallow copies with reset hp/alive so each sim starts from the deploy board.
        out = []
        for s in enemy_structs:
            c = s.__class__.__new__(s.__class__)
            for attr in s.__slots__:
                setattr(c, attr, getattr(s, attr))
            out.append(c)
        return out

    # ------------------------------------------------------------------ scoring
    def _score(self, r):
        p = self.p
        penalty = 0.0
        if r.breaches == 0 and r.units_lost > 0:
            penalty = r.units_lost  # units fed for zero breach
        return (p["W_BREACH"] * r.breaches
                + p["W_HP"] * r.enemy_hp_dealt
                + p["W_SP"] * r.my_sp_gain
                - p["W_MP"] * r.mp_spent
                - penalty)

    # ------------------------------------------------------------------ launch
    def _launch(self, gs, cand):
        cfg = self.cfg
        if cand["scouts"] > 0:
            gs.attempt_spawn(cfg.SCOUT, cand["spawn"], cand["scouts"])
        if cand["demos"] > 0:
            gs.attempt_spawn(cfg.DEMOLISHER, cand["spawn"], cand["demos"])

    def _certified_sd_wave(self, gs, board_reader, attack_side):
        """Last-resort forced launch when the enemy has fully sealed the map (no edge path
        exists from EITHER corner and no plug removal opens one). Fire a scout wave into the
        corner whose sealed path endpoint sits ADJACENT to an enemy structure, so the units
        self-destruct on the enemy's front wall (scout SD=15) and chip the turtle open over
        cadence. Returns True iff a wave was actually spawned.

        This is strictly better than banking to death: it is the only move that damages a
        fully-walled turtle from the ground, and it never fires when a real corridor exists
        (that path is handled by the normal candidate launch above)."""
        cfg = self.cfg
        mp = gs.get_resource(gs.MP, 0)
        scout_cost = cfg.cost[cfg.SCOUT][1]
        if scout_cost <= 0:
            return False
        n = int(mp // scout_cost)
        if n < self.p["BURST_FLOOR"]:
            return False
        primary = self.PRIMARY_CORNER_LEFT if attack_side == "left" else self.PRIMARY_CORNER_RIGHT
        secondary = self.PRIMARY_CORNER_RIGHT if attack_side == "left" else self.PRIMARY_CORNER_LEFT
        # pick the corner whose SD endpoint is nearest an enemy structure (max wall damage).
        best_spawn = None
        best_key = None
        for spawn in (primary, secondary):
            if gs.contains_stationary_unit(spawn):
                continue  # our own wall on the spawn tile -> illegal
            endpoint = self._sd_endpoint(gs, spawn)
            if endpoint is None:
                continue
            d = self._nearest_enemy_dist(gs, endpoint)
            key = (0 if d is not None else 1, d if d is not None else 0.0)
            if best_key is None or key < best_key:
                best_key = key
                best_spawn = spawn
        if best_spawn is None:
            return False
        got = gs.attempt_spawn(cfg.SCOUT, best_spawn, n)
        return bool(got)

    def _sd_endpoint(self, gs, spawn):
        """The (non-edge) tile a unit from ``spawn`` ends its path on the current board."""
        def bf(x, y):
            if not gs.game_map.in_arena_bounds([x, y]):
                return True
            for u in gs.game_map[x, y]:
                if u.stationary:
                    return True
            return False

        te = pathing.target_edge_for(spawn)
        path = pathing.find_path(bf, spawn, te)
        if not path:
            return None
        return path[-1]

    def _nearest_enemy_dist(self, gs, tile):
        """Distance from ``tile`` to the nearest ENEMY structure, or None if none in range
        of an SD (so the wave would waste itself on our own wall / open air)."""
        rng = self.cfg.sd_range + self.cfg.hit_radius
        best = None
        tx, ty = tile
        gm = gs.game_map
        for loc in list(gm):
            x, y = loc
            for u in gm[x, y]:
                if u.stationary and u.player_index == 1:
                    d = ((x - tx) ** 2 + (y - ty) ** 2) ** 0.5
                    if d < rng and (best is None or d < best):
                        best = d
        return best

    # ------------------------------------------------------------------ interceptors
    def _place_interceptors(self, gs, oracle, board_reader, mode):
        """Reactive anti-rush screen (DESIGN 4.4). Interceptors are DEFENSIVE and must
        NEVER cannibalize the scout snowball: we only deploy them when the enemy is
        actually threatening a real burst this cadence, and we HARD-cap spend at
        INTERCEPTOR_MP_CAP -- there is no uncapped "dump the whole bank" path (that was
        the loss pathology: 139 interceptors burned in one game, LOSS_ANALYSIS.md).

        Interceptors are placed on OUR OWN spawn edges (side-aware for p1/p2) nearest the
        predicted enemy chokepoint, so they march UP to meet the incoming wave -- not on
        the wrong player's edge where they would crawl across as feeble attackers."""
        cfg = self.cfg
        mix = board_reader.enemy_last_mix()
        enemy_mobiles = len(mix)

        # THREAT GATE (mirror-stall fix): an interceptor screen only earns its MP against a
        # LIVE breach threat -- the enemy actually broke through RECENTLY (not just once,
        # ever) OR its predicted burst genuinely overwhelms our lane capacity. When our
        # fortress holds cleanly the enemy's waves die in the throat regardless, so every
        # interceptor is pure MP incineration that should have been our own scout/demolisher
        # snowball (the aegis-mirror stall burned 223 SI = 30% of MP for zero value while the
        # fortress ate every enemy wave anyway). Absent a real threat, skip the screen.
        recent_fn = getattr(board_reader, "enemy_breached_recently", None)
        has_live_seam = bool(recent_fn and recent_fn(within=8))
        # reuse the lane capacity update_mode already computed this turn (no 2nd board scan).
        cap = getattr(board_reader, "_cached_lane_capacity", 0.0)
        overwhelms = (cap > 0
                      and board_reader.enemy_next_burst(gs.turn_number) > cap * 1.5)
        if not (has_live_seam or overwhelms):
            return

        # A screen only helps if it is on the field DURING the enemy's action phase -- i.e.
        # placed the SAME deploy turn the wave launches. Reacting one turn LATE (after we
        # observe a wave) meets nothing and wastes MP (the shield_rush pathology: 2 SI/turn
        # placed at the corner one turn after each wave had already breached). So we place a
        # real screen only when a big wave is PREDICTED this turn from the enemy's cadence.
        predict = getattr(board_reader, "predict_wave_this_turn", None)
        predicted, exp_size = (predict() if callable(predict) else (False, 0))

        # cap: normally a tiny bounded screen; on a PREDICTED big wave, scale up (bounded) so
        # a periodic scout-cannon (shield_rush) actually gets blunted. Each interceptor
        # (40 HP, 15 dmg, speed 0.25) bodies + two-shots ~2 shielded scouts, so ~1 per 3.
        base_cap = self.p["INTERCEPTOR_MP_CAP"]
        if predicted and exp_size >= self.p["BURST_FLOOR"]:
            want = max(1, (exp_size + 2) // 3)
            mp_cap = min(want, self.p.get("INTERCEPTOR_MP_CAP_MAX", base_cap))
        else:
            # no predicted wave -> only a minimal reactive screen against a FRESH mix.
            fresh = getattr(board_reader, "enemy_mix_is_fresh", None)
            if callable(fresh) and not fresh(within=0):
                return
            if enemy_mobiles < self.p["BURST_FLOOR"]:
                return
            mp_cap = base_cap

        # aim the screen at the PROVEN breach seam (heat) if we have one, else the predicted
        # chokepoint from the last mix, else the central spine.
        seam = self._proven_seam(board_reader)
        if seam is not None:
            chokepoints = [seam]
        else:
            blocked, _ = oracle.snapshot_board(gs)
            chokepoints = oracle.q_def_predict(blocked, mix) or [[13, 4], [14, 4]]

        intcp_cost = cfg.cost[cfg.INTERCEPTOR][1]
        spent = 0.0
        primary = chokepoints[0]
        edge_tile = self._nearest_friendly_edge(gs, primary)
        while edge_tile is not None and spent + intcp_cost <= mp_cap:
            before = gs.get_resource(gs.MP, 0)
            got = gs.attempt_spawn(cfg.INTERCEPTOR, edge_tile, 1)
            if not got:
                break
            spent += (before - gs.get_resource(gs.MP, 0))

    def _proven_seam(self, board_reader):
        """The tile the enemy has breached us on the most (breach heat). Interceptors placed
        on OUR edge nearest this seam meet the wave where it actually lands."""
        heat = getattr(board_reader, "enemy_breach_heat", None)
        if not heat:
            return None
        best = max(heat.items(), key=lambda kv: kv[1])
        return [best[0][0], best[0][1]]

    def _nearest_friendly_edge(self, gs, tile):
        """Nearest of OUR OWN unoccupied, spawnable deploy-edge tiles to ``tile``.

        gamelib always presents the board from OUR perspective as player 1 (bottom half):
        the only legal mobile-spawn edges are BOTTOM_LEFT and BOTTOM_RIGHT (game_state.py
        can_spawn hardcodes those). So these are correct for both p1 and p2 -- the engine
        mirrors p2's absolute coordinates for us. We also gate on can_spawn so we never
        return an illegal / blocked tile."""
        gm = gs.game_map
        edges = gm.get_edge_locations(gm.BOTTOM_LEFT) + gm.get_edge_locations(gm.BOTTOM_RIGHT)
        best = None
        best_d = float("inf")
        for e in edges:
            if not gs.can_spawn(self.cfg.INTERCEPTOR, e):
                continue
            d = (e[0] - tile[0]) ** 2 + (e[1] - tile[1]) ** 2
            if d < best_d:
                best_d = d
                best = e
        return best

    # ------------------------------------------------------------------ wall-cycling
    # Candidate corner-plug walls whose removal can open an EDGE-reaching launch corridor.
    # These mirror DefensePlanner.CORNER_WALLS on the y=13 front. Which SET actually opens a
    # path depends on the SPAWN's target edge (a [13,0] launch paths TOP_RIGHT -> exits on
    # the RIGHT; a [14,0] launch paths TOP_LEFT -> exits LEFT), so we never key removal on a
    # fixed "attack_side" string (the loss bug: side="left" removed the LEFT plug [0,13]/[1,13]
    # for a [13,0] spawn that exits RIGHT -> opened nothing, box stayed sealed forever). We
    # instead SEARCH, per spawn, for the minimal ordered prefix of the exit-side plug walls
    # that pathing PROVES reaches an edge, and remove exactly that (verified, not assumed).
    CORNER_PLUG_LEFT = [[1, 13], [0, 13], [2, 13]]     # inner->outer on the LEFT front
    CORNER_PLUG_RIGHT = [[26, 13], [27, 13], [25, 13]]  # inner->outer on the RIGHT front

    def _exit_side_plug(self, spawn):
        """The corner-plug wall list on the side a unit from ``spawn`` actually EXITS toward
        (derived from its target edge, not from a caller-chosen attack_side)."""
        te = pathing.target_edge_for(spawn)
        # TOP_RIGHT / BOTTOM_RIGHT endpoints sit on the RIGHT; TOP_LEFT / BOTTOM_LEFT on LEFT.
        if te in (pathing.TOP_RIGHT, pathing.BOTTOM_RIGHT):
            return self.CORNER_PLUG_RIGHT
        return self.CORNER_PLUG_LEFT

    def _corridor_open_plan(self, gs, spawn):
        """Return the minimal list of OUR removable corner-plug walls that pathing proves
        opens an EDGE-reaching corridor for ``spawn``, or None if no prefix opens one.

        Removal is SOLID-this-turn / GONE-next (DESIGN2 4.6), so we model the post-removal
        board by dropping the candidate tiles from the blocked set and re-pathing. We add
        walls in inner->outer order and stop at the first prefix that reaches the edge (the
        cheapest cycle)."""
        blocked = self._blocked_snapshot(gs)
        te = pathing.target_edge_for(spawn)
        removable = []
        for wall in self._exit_side_plug(spawn):
            u = gs.contains_stationary_unit(wall)
            # only OUR own, not-already-pending-removal walls are cycle-able.
            if not (u and u.player_index == 0 and u.unit_type == self.cfg.WALL
                    and not getattr(u, "pending_removal", False)):
                continue
            removable.append(wall)
            test = set(blocked)
            for w in removable:
                test.discard((w[0], w[1]))

            def bf(x, y, bs=test):
                if not gs.game_map.in_arena_bounds([x, y]):
                    return True
                return (x, y) in bs

            path = pathing.find_path(bf, spawn, te)
            if path and pathing.path_reaches_edge(path, te):
                return list(removable)
        return None

    def _blocked_snapshot(self, gs):
        blocked = set()
        gm = gs.game_map
        for loc in list(gm):
            x, y = loc
            for u in gm[x, y]:
                if u.stationary:
                    blocked.add((x, y))
                    break
        return blocked

    def _maybe_open_corridor(self, gs, attack_side, board_reader):
        """If both primary/secondary corners currently self-destruct (our own fortress seals
        every outbound path) and we are forced to attack, RM the minimal PATHING-VERIFIED
        corner-plug set that opens an edge corridor NEXT turn, and tell the DefensePlanner to
        hold those tiles open (defense runs first; without the hold it rebuilds the plug and
        re-seals the box before we launch). Removal is SOLID this turn / GONE next; defense
        rebuilds the plug the turn AFTER we launch.

        The set is chosen per-SPAWN by its target edge (a [13,0] launch exits RIGHT), so we
        pick the corridor that genuinely opens rather than a fixed side (the loss bug)."""
        left = self._self_destruct_corridor(gs, self.PRIMARY_CORNER_LEFT)
        right = self._self_destruct_corridor(gs, self.PRIMARY_CORNER_RIGHT)
        if not (left and right):
            return  # at least one corridor is already open -> nothing to cycle
        # Prefer the spawn on the requested attack side, but fall back to the other corner if
        # only it can be opened -- ANY genuine edge corridor beats a permanently-sealed box.
        primary = self.PRIMARY_CORNER_LEFT if attack_side == "left" else self.PRIMARY_CORNER_RIGHT
        secondary = self.PRIMARY_CORNER_RIGHT if attack_side == "left" else self.PRIMARY_CORNER_LEFT
        for spawn in (primary, secondary):
            walls = self._corridor_open_plan(gs, spawn)
            if walls:
                for wall in walls:
                    gs.attempt_remove(wall)
                # defense (next turn) must NOT rebuild these until we launch through them.
                board_reader.hold_open_tiles = set((w[0], w[1]) for w in walls)
                return

    # ------------------------------------------------------------------ helpers
    def _self_destruct_corridor(self, gs, spawn):
        """True if a unit launched from ``spawn`` would take a self-destruct (non-edge)
        path on the current board -> avoid that corridor."""
        if gs.contains_stationary_unit(spawn):
            return True

        def bf(x, y):
            if not gs.game_map.in_arena_bounds([x, y]):
                return True
            for u in gs.game_map[x, y]:
                if u.stationary:
                    return True
            return False

        te = pathing.target_edge_for(spawn)
        path = pathing.find_path(bf, spawn, te)
        if not path:
            return True
        return not pathing.path_reaches_edge(path, te)

    def _our_support_list(self, gs):
        out = []
        for loc in self.SUPPORT_TILES:
            u = gs.contains_stationary_unit(loc)
            if u and u.player_index == 0 and u.unit_type == self.cfg.SUPPORT:
                out.append((loc[0], loc[1], u.upgraded))
        return out

    def _attack_side(self, board_reader, mode):
        lc = board_reader.layout_class
        if lc == "lopsided_left":   # enemy weaker on left -> attack left
            return "left"
        if lc == "lopsided_right":
            return "right"
        # else aim at the weakest band's side
        return self.p["ATTACK_SIDE_DEFAULT"]


# --- tiny result-combining helpers (avoid importing WaveResult attributes by name) ---
def _combine_results():
    from oracle import WaveResult
    return WaveResult()


def _add(total, r):
    total.breaches += r.breaches
    total.enemy_hp_dealt += r.enemy_hp_dealt
    total.my_sp_gain += r.my_sp_gain
    total.units_lost += r.units_lost
    total.units_spawned += r.units_spawned
    total.mp_spent += r.mp_spent
    total.self_destructs += r.self_destructs
    total.reached_edge_any = total.reached_edge_any or r.reached_edge_any
