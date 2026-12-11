"""Engine-faithful action-phase simulator for Terminal (spec Sections 2-3, 5).

Runs the exact per-frame loop against a pre-action `State` (sim/state.py) using the validated
engine pathfinder (sim/pathfinder.py). Absolute coordinates. All combat arithmetic in float32.

Per-frame order (spec 2.2): move -> collision(noop) -> shield_decay(noop) -> shield_give ->
breach -> self_destruct -> attack -> clear_destroyed -> remove_own_unit. Termination gates are
checked AFTER the full frame: a player at hp<=0, or no mobiles remaining.
"""
from __future__ import annotations
import sys
from math import fabs
from pathlib import Path

import struct

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
from pathfinder import (  # noqa: E402
    Pathfinder, edge_tiles, in_bounds, SPAWNED, HORIZONTAL, VERTICAL,
    TR, TL, BL, BR,
)
from state import State, Structure, Mobile, STRUCTURE_IDXS, MOBILE_IDXS, EF, DF  # noqa: E402

DEATH_EPS = 0.001
MOVE_THRESHOLD = 0.9999
RANGE_EPS = 1e-9
CENTER = 13.5


def f32(v) -> float:
    return struct.unpack('f', struct.pack('f', float(v)))[0]


def round01(v) -> float:
    """round01(x) = f32(round(x*10)/10). Resource mutations route through here."""
    return f32(round(float(v) * 10.0) / 10.0)


def _edge_set(target):
    return set(edge_tiles(target))


_EDGE_SETS = {e: _edge_set(e) for e in (TR, TL, BL, BR)}


class Simulator:
    def __init__(self, state: State, cfg, max_frames: int = 200, trace: bool = False):
        self.st = state
        self.cfg = cfg
        self.max_frames = max_frames
        self.trace_on = trace
        self.trace = []            # per-frame snapshots when trace_on

        # walls = all structure tiles (every structure blocks movement)
        self.walls = set(s.xy for s in state.structures)
        self.board_version = 0
        self.pf = {e: Pathfinder(self.walls, e) for e in (TR, TL, BL, BR)}
        self._gfield = {}          # (edge, board_version) -> global edge-distance field
        self._lfield = []          # list of (edge, board_version, field) for walled-off pockets
        self.frame = 0

    # ---- pathfinding fields ------------------------------------------------
    def _refresh_walls(self):
        self.board_version += 1
        for pf in self.pf.values():
            pf.set_walls(self.walls)

    def _global_field(self, edge):
        key = (edge, self.board_version)
        f = self._gfield.get(key)
        if f is None:
            f = {}
            for e in edge_tiles(edge):
                if e not in self.walls and in_bounds(*e):
                    f = self.pf[edge].compute_field(e)
                    break
            self._gfield[key] = f
        return f

    def _field_for(self, m: Mobile):
        gf = self._global_field(m.target_edge)
        if m.xy in gf:
            return gf
        # walled-off pocket: engine routes by idealness within the pocket
        for (edge, bv, field) in self._lfield:
            if edge == m.target_edge and bv == self.board_version and m.xy in field:
                return field
        field = self.pf[m.target_edge].compute_field(m.xy)
        self._lfield.append((m.target_edge, self.board_version, field))
        return field

    # ---- systems -----------------------------------------------------------
    def system_move(self):
        for m in self.st.mobiles:
            if m.hp <= DEATH_EPS or m.finished_navigating:
                continue
            m.move_buildup += self._speed(m)
            if m.move_buildup < MOVE_THRESHOLD:
                continue
            m.move_buildup -= 1.0
            field = self._field_for(m)
            x, y = m.xy
            nx, ny = self.pf[m.target_edge].get_step(x, y, m.last_move, field)
            m.last_move = HORIZONTAL if ny == y else VERTICAL
            if (nx, ny) == (x, y):
                m.finished_navigating = True
                m.reached_target = (x, y) in _EDGE_SETS[m.target_edge]
                continue
            m.xy = (nx, ny)
            m.steps_taken += 1

    def system_shield_give(self):
        for s in self.st.structures:
            if s.type_idx != EF or s.hp <= DEATH_EPS:
                continue
            stat = self.cfg.stat(EF, s.upgraded)
            if stat.shield_per_unit <= 0 or stat.shield_range <= 0:
                continue
            rng = stat.shield_range
            rng2 = rng * rng + RANGE_EPS
            sx, sy = s.xy
            amount = f32(stat.shield_per_unit
                         + (CENTER - fabs(CENTER - sy)) * stat.shield_bonus_per_y)
            for m in self.st.mobiles:
                if m.player != s.player or m.hp <= DEATH_EPS or m.breached:
                    continue
                if m.uid in s.shielded_already:
                    continue
                dx = m.xy[0] - sx
                dy = m.xy[1] - sy
                if dx * dx + dy * dy <= rng2:
                    m.shield = f32(m.shield + amount)
                    s.shielded_already.add(m.uid)

    def system_breach(self):
        for m in self.st.mobiles:
            if m.breached or m.hp <= DEATH_EPS:
                continue
            if m.finished_navigating and m.reached_target:
                enemy = self.st.enemy(m.player)
                owner = self.st.player(m.player)
                stat = self.cfg.stat(m.type_idx, False)
                enemy.hp = enemy.hp - stat.breach_damage
                owner.sp = round01(owner.sp + stat.metal_for_breach)
                m.breached = True
                m.hp = 0.0

    def system_self_destruct(self):
        # snapshot qualifying mobiles first (deaths inside the loop don't rescind an SD)
        qualifiers = [m for m in self.st.mobiles
                      if m.finished_navigating and not m.reached_target
                      and not m.breached and m.hp > DEATH_EPS]
        for m in qualifiers:
            stat = self.cfg.stat(m.type_idx, False)
            if m.steps_taken >= stat.self_destruct_steps:
                rng2 = stat.self_destruct_range ** 2 + RANGE_EPS
                mx, my = m.xy
                # enemy mobiles then enemy structures, insertion order
                for t in self.st.mobiles:
                    if t.player == m.player or t.hp <= DEATH_EPS or t is m:
                        continue
                    dx = t.xy[0] - mx
                    dy = t.xy[1] - my
                    if dx * dx + dy * dy <= rng2:
                        self._damage_mobile(t, stat.self_destruct_mobile)
                for t in self.st.structures:
                    if t.player == m.player or t.hp <= DEATH_EPS:
                        continue
                    dx = t.xy[0] - mx
                    dy = t.xy[1] - my
                    if dx * dx + dy * dy <= rng2:
                        self._damage_structure(t, stat.self_destruct_struct)
            m.hp = 0.0  # always destroyed (still fires in attack: not breached)

    def system_attack(self):
        # freeze attacker order: all turrets (insertion order) then all non-breached mobiles.
        # a unit killed earlier this frame still fires (only breached mobiles are excluded).
        turrets = [s for s in self.st.structures if s.type_idx == DF]
        mobiles = [m for m in self.st.mobiles if not m.breached]
        for a in turrets:
            self._fire_structure(a)
        for a in mobiles:
            self._fire_mobile(a)

    # ---- combat helpers ----------------------------------------------------
    def _fire_structure(self, a: Structure):
        stat = self.cfg.stat(a.type_idx, a.upgraded)
        if stat.dmg_mobile <= 0 and stat.dmg_struct <= 0:
            return
        tgt = self._pick_target(a.xy, a.player, stat.attack_range,
                                can_hit_struct=stat.dmg_struct > 0)
        if tgt is None:
            return
        if isinstance(tgt, Mobile):
            self._damage_mobile(tgt, stat.dmg_mobile)
        else:
            self._damage_structure(tgt, stat.dmg_struct)

    def _fire_mobile(self, a: Mobile):
        stat = self.cfg.stat(a.type_idx, False)
        if stat.dmg_mobile <= 0 and stat.dmg_struct <= 0:
            return
        tgt = self._pick_target(a.xy, a.player, stat.attack_range,
                                can_hit_struct=stat.dmg_struct > 0)
        if tgt is None:
            return
        if isinstance(tgt, Mobile):
            self._damage_mobile(tgt, stat.dmg_mobile)
        else:
            self._damage_structure(tgt, stat.dmg_struct)

    def _pick_target(self, axy, aplayer, arange, can_hit_struct):
        ax, ay = axy
        rng2 = arange * arange + RANGE_EPS
        start_y = 0.0 if aplayer == 1 else 28.0
        # gather enemy mobiles in range
        best = None
        best_key = None
        # HIGH priority: enemy mobiles
        for t in self.st.mobiles:
            if t.player == aplayer or t.hp <= DEATH_EPS or t.breached:
                continue
            dx = t.xy[0] - ax
            dy = t.xy[1] - ay
            d2 = dx * dx + dy * dy
            if d2 > rng2:
                continue
            key = (d2, t.hp + t.shield, fabs(t.xy[1] - start_y),
                   -fabs(t.xy[0] - CENTER), -t.iuid)
            if best_key is None or key < best_key:
                best_key = key
                best = t
        if best is not None:
            return best
        if not can_hit_struct:
            return None
        # LOW priority: enemy structures
        for t in self.st.structures:
            if t.player == aplayer or t.hp <= DEATH_EPS:
                continue
            dx = t.xy[0] - ax
            dy = t.xy[1] - ay
            d2 = dx * dx + dy * dy
            if d2 > rng2:
                continue
            key = (d2, t.hp, fabs(t.xy[1] - start_y),
                   -fabs(t.xy[0] - CENTER), -t.iuid)
            if best_key is None or key < best_key:
                best_key = key
                best = t
        return best

    def _damage_mobile(self, t: Mobile, dmg):
        hp, shield, _ = self._apply_damage(t.hp, t.shield, dmg)
        t.hp, t.shield = hp, shield

    def _damage_structure(self, t: Structure, dmg):
        hp, _, _ = self._apply_damage(t.hp, 0.0, dmg)
        t.hp = hp

    @staticmethod
    def _apply_damage(hp, shield, dmg):
        dmg = f32(dmg)
        if dmg <= 0:
            return hp, shield, False
        old_hp = hp
        if shield >= dmg:
            return hp, f32(shield - dmg), False
        new_hp = f32(hp - f32(dmg - shield))
        died = (new_hp <= DEATH_EPS) and (old_hp > 0.0)
        return new_hp, 0.0, died

    # ---- cleanup -----------------------------------------------------------
    def clear_destroyed(self):
        dead_struct = [s for s in self.st.structures if s.hp <= DEATH_EPS]
        if dead_struct:
            for s in dead_struct:
                self.walls.discard(s.xy)
            self.st.structures = [s for s in self.st.structures if s.hp > DEATH_EPS]
            self._refresh_walls()
        self.st.mobiles = [m for m in self.st.mobiles if m.hp > DEATH_EPS]

    def system_remove_own_unit(self):
        removed = []
        for s in self.st.structures:
            if s.turn_start_removal is None:
                continue
            stat = self.cfg.stat(s.type_idx, s.upgraded)
            if s.turn_start_removal + stat.turns_to_remove <= self.st.turn:
                total_cost = stat.cost_sp
                max_hp = self.cfg.full_hp(s.type_idx, s.upgraded)
                hp_pct = s.hp / max_hp if max_hp > 0 else 0.0
                refund = round01(total_cost * hp_pct * stat.refund_pct)
                self.st.player(s.player).sp = round01(self.st.player(s.player).sp + refund)
                removed.append(s)
        if removed:
            for s in removed:
                self.walls.discard(s.xy)
            rm = set(id(s) for s in removed)
            self.st.structures = [s for s in self.st.structures if id(s) not in rm]
            self._refresh_walls()

    # ---- misc --------------------------------------------------------------
    def _speed(self, m: Mobile):
        return self.cfg.stat(m.type_idx, False).speed

    # ---- driver ------------------------------------------------------------
    def run(self):
        st = self.st
        while self.frame < self.max_frames:
            self.system_move()
            # collision + shield_decay are no-ops in this config
            self.system_shield_give()
            self.system_breach()
            self.system_self_destruct()
            self.system_attack()
            self.clear_destroyed()
            self.system_remove_own_unit()
            if self.trace_on:
                self.trace.append(self.snapshot())
            self.frame += 1
            if st.p1.hp <= 0 or st.p2.hp <= 0:
                break
            if not st.mobiles:
                break
        return st

    def snapshot(self):
        """Compact per-frame snapshot for validation (positions + hp, structure hp)."""
        return {
            "frame": self.frame,
            "p1": (round(self.st.p1.hp, 4), round(self.st.p1.sp, 4), round(self.st.p1.mp, 4)),
            "p2": (round(self.st.p2.hp, 4), round(self.st.p2.sp, 4), round(self.st.p2.mp, 4)),
            "mobiles": [(m.uid, m.xy, round(m.hp + m.shield, 4), m.player)
                        for m in self.st.mobiles],
            "structures": [(s.uid, s.xy, round(s.hp, 4), s.player)
                           for s in self.st.structures],
        }


def simulate_action_phase(state: State, cfg, max_frames: int = 200, trace: bool = False):
    """Run the action phase. Returns (final_state, summary). summary carries HP deltas,
    breach counts each way, survivors, and SP gained. With trace=True, sim.trace holds the
    per-frame snapshots and sim.events the per-frame event dicts."""
    p1_hp0, p2_hp0 = state.p1.hp, state.p2.hp
    p1_sp0, p2_sp0 = state.p1.sp, state.p2.sp
    sim = _CountingSimulator(state, cfg, max_frames=max_frames, trace=trace)
    post = sim.run()
    summary = {
        "frames": sim.frame,
        "p1_hp_delta": round(p1_hp0 - post.p1.hp, 4),   # damage taken by p1
        "p2_hp_delta": round(p2_hp0 - post.p2.hp, 4),
        "p1_breaches": sim.breach_count[1],             # p1 mobiles that breached
        "p2_breaches": sim.breach_count[2],
        "p1_sp_gained": round(post.p1.sp - p1_sp0, 4),
        "p2_sp_gained": round(post.p2.sp - p2_sp0, 4),
        "p1_survivors": [m.uid for m in post.mobiles if m.player == 1],
        "p2_survivors": [m.uid for m in post.mobiles if m.player == 2],
        "p1_hp_end": post.p1.hp, "p2_hp_end": post.p2.hp,
        "p1_sp_end": post.p1.sp, "p2_sp_end": post.p2.sp,
        "p1_mp_end": post.p1.mp, "p2_mp_end": post.p2.mp,
    }
    return post, summary, sim


class _CountingSimulator(Simulator):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.breach_count = {1: 0, 2: 0}

    def system_breach(self):
        for m in self.st.mobiles:
            if m.breached or m.hp <= DEATH_EPS:
                continue
            if m.finished_navigating and m.reached_target:
                enemy = self.st.enemy(m.player)
                owner = self.st.player(m.player)
                stat = self.cfg.stat(m.type_idx, False)
                enemy.hp = enemy.hp - stat.breach_damage
                owner.sp = round01(owner.sp + stat.metal_for_breach)
                m.breached = True
                m.hp = 0.0
                self.breach_count[m.player] += 1
