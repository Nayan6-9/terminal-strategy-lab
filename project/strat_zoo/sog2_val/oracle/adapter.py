"""Live GameState <-> sim State bridge (config-relative, zero hardcoded stats).

The engine always presents the acting bot as the BOTTOM player (its own units at y<14,
player_index 0). We map that onto the sim's absolute frame: sim player 1 == me (bottom,
live player_index 0), sim player 2 == enemy (top, live player_index 1). Coordinates pass
through unchanged.

A turn's work: read the current board once (`read_board`), then for each candidate plan
resolve it greedily against SP/MP into (sim structure specs, sim mobile specs, resources
left, ordered ops-to-replay). The SAME ordered op list is replayed on the live game_state
via attempt_* so what we simulate is what we commit.
"""
from __future__ import annotations
import sys
from pathlib import Path

_SIMDIR = Path(__file__).resolve().parent.parent / "simlib"
sys.path.insert(0, str(_SIMDIR))
from state import State, Player, Structure, Mobile  # noqa: E402
from pathfinder import target_edge_for_spawn, edge_tiles, in_bounds, BL, BR  # noqa: E402
from .safety import (DEFAULT_MOBILE_CAP, DEFAULT_NUMERIC_ABS, bounded_count,
                     finite_number)

# fixed engine/gamelib type-index order
FF, EF, DF, PI, EI, SI = 0, 1, 2, 3, 4, 5
STRUCTS = (FF, EF, DF)
MOBILES = (PI, EI, SI)
_NEW_BASE = 100000  # uid_hint base for structures/mobiles created THIS turn (built last)

_SH_TO_IDX_CACHE = {}
_IDX_TO_SH_CACHE = {}

# my spawn-edge tiles (bottom half) — absolute
MY_EDGE = set(edge_tiles(BL)) | set(edge_tiles(BR))


class SSpec:
    __slots__ = ("x", "y", "t", "up", "hp", "pl", "rm", "hint")

    def __init__(self, x, y, t, up, hp, pl, rm, hint):
        self.x, self.y, self.t, self.up, self.hp = x, y, t, up, hp
        self.pl, self.rm, self.hint = pl, rm, hint


class MSpec:
    __slots__ = ("x", "y", "t", "hp", "pl", "hint", "shield")

    def __init__(self, x, y, t, hp, pl, hint, shield=0.0):
        self.x, self.y, self.t, self.hp, self.pl, self.hint = x, y, t, hp, pl, hint
        self.shield = float(shield)


class Board:
    """Immutable per-turn snapshot read from the live GameState."""

    def __init__(self, cfg, turn, my_hp, opp_hp, my_sp, my_mp, opp_sp, opp_mp,
                 my_structs, opp_structs, occupied):
        self.cfg = cfg
        self.turn = turn
        self.my_hp, self.opp_hp = my_hp, opp_hp
        self.my_sp, self.my_mp = my_sp, my_mp
        self.opp_sp, self.opp_mp = opp_sp, opp_mp
        self.my_structs = my_structs      # list[SSpec] player 1
        self.opp_structs = opp_structs    # list[SSpec] player 2
        self.occupied = occupied          # set of (x,y) with any structure


def _sh_to_idx(config):
    cached = _SH_TO_IDX_CACHE.get(id(config))
    if cached is not None:
        return cached
    m = {}
    for i, u in enumerate(config["unitInformation"]):
        sh = u.get("shorthand")
        if sh:
            m[sh] = i
    _SH_TO_IDX_CACHE[id(config)] = m
    return m


def _idx_to_sh(config):
    cached = _IDX_TO_SH_CACHE.get(id(config))
    if cached is not None:
        return cached
    cached = {i: u.get("shorthand") for i, u in enumerate(config["unitInformation"])}
    _IDX_TO_SH_CACHE[id(config)] = cached
    return cached


def read_board(game_state, cfg):
    """Read structures + resources + hp from the live GameState into a Board."""
    sh_to_idx = _sh_to_idx(game_state.config)
    gm = game_state.game_map
    my_structs, opp_structs = [], []
    occupied = set()
    hint = 0
    for loc in gm:
        units = gm[loc[0], loc[1]]
        for u in units:
            if not getattr(u, "stationary", False):
                continue
            t = sh_to_idx.get(u.unit_type)
            if t is None or t not in STRUCTS:
                continue
            pl = u.player_index + 1
            spec = SSpec(u.x, u.y, t, bool(u.upgraded),
                         finite_number(u.health, 0.0, lower=0.0), pl,
                         bool(getattr(u, "pending_removal", False)), hint)
            hint += 1
            occupied.add((u.x, u.y))
            (my_structs if pl == 1 else opp_structs).append(spec)
    SP, MP = game_state.SP, game_state.MP
    return Board(
        cfg=cfg, turn=game_state.turn_number,
        my_hp=finite_number(game_state.my_health, 0.0, lower=-DEFAULT_NUMERIC_ABS),
        opp_hp=finite_number(game_state.enemy_health, 0.0, lower=-DEFAULT_NUMERIC_ABS),
        my_sp=finite_number(game_state.get_resource(SP, 0), 0.0, lower=0.0),
        my_mp=finite_number(game_state.get_resource(MP, 0), 0.0, lower=0.0),
        opp_sp=finite_number(game_state.get_resource(SP, 1), 0.0, lower=0.0),
        opp_mp=finite_number(game_state.get_resource(MP, 1), 0.0, lower=0.0),
        my_structs=my_structs, opp_structs=opp_structs, occupied=occupied)


# ---------------------------------------------------------------------------
# Plan resolution (greedy, mirrors gamelib attempt_* affordability + legality)
# ---------------------------------------------------------------------------
class Prepared:
    """A candidate plan resolved against SP/MP: sim specs + resources + ops-to-replay."""

    def __init__(self, structs, mobiles, sp_left, mp_left, ops, n_mobiles, sig):
        self.structs = structs        # list[SSpec] (player 1, existing+built, upg/rm applied)
        self.mobiles = mobiles        # list[MSpec] (player 1)
        self.sp_left, self.mp_left = sp_left, mp_left
        self.ops = ops                # ordered [(kind, unit_idx, x, y, count)]
        self.n_mobiles = n_mobiles
        self.sig = sig


def _affordable_pair(sp, mp, cost_sp, cost_mp, cap):
    """Return the config-priced count affordable from both engine resource pools.

    The stock game uses SP for structures and MP for mobiles, but a modified event
    configuration may charge either resource (or both).  This is the same pairwise
    affordability check that ``GameState.can_spawn`` performs before it debits a unit.
    """
    cap = max(0, bounded_count(cap, 4096))
    cost_sp = finite_number(cost_sp, 0.0, lower=0.0)
    cost_mp = finite_number(cost_mp, 0.0, lower=0.0)
    if cap <= 0 or (cost_sp <= 0.0 and cost_mp <= 0.0):
        return 0
    limits = [cap]
    if cost_sp > 0.0:
        limits.append(int((sp + 1e-9) // cost_sp))
    if cost_mp > 0.0:
        limits.append(int((mp + 1e-9) // cost_mp))
    return max(0, min(limits))


def _upgrade_costs(base):
    """Read both upgrade resource costs with GameState.type_cost fallback semantics."""
    raw = base.upgrade if isinstance(getattr(base, "upgrade", None), dict) else {}
    return (
        finite_number(base.upgrade_cost(), 0.0, lower=0.0),
        finite_number(raw.get("cost2", base.cost_mp), base.cost_mp, lower=0.0),
    )


def resolve_my_plan(board, defense_ops, offense_ops, max_mobiles=DEFAULT_MOBILE_CAP):
    """Greedily apply a candidate's defense (SP) then offense (MP) ops to MY side.

    defense_ops: list of ("build", t, x, y) / ("upg", None, x, y) / ("rm", None, x, y)
    offense_ops: list of ("deploy", t, x, y, count)
    Returns a Prepared (never mutates the board's own spec objects).
    """
    cfg = board.cfg
    # working copy of my structures keyed by tile
    by_pos = {}
    structs = []
    for s in board.my_structs:
        c = SSpec(s.x, s.y, s.t, s.up, s.hp, 1, s.rm, s.hint)
        by_pos[(s.x, s.y)] = c
        structs.append(c)
    occ = set(board.occupied)  # tiles blocked (mine + enemy)
    sp = finite_number(board.my_sp, 0.0, lower=0.0)
    mp = finite_number(board.my_mp, 0.0, lower=0.0)
    applied = []
    hint = _NEW_BASE
    for op in defense_ops:
        kind = op[0]
        if kind == "build":
            _, t, x, y = op
            if y >= 14 or not in_bounds(x, y) or (x, y) in occ:
                continue
            stats = cfg.stat(t, False)
            cost_sp = finite_number(stats.cost_sp, 0.0, lower=0.0)
            cost_mp = finite_number(stats.cost_mp, 0.0, lower=0.0)
            if _affordable_pair(sp, mp, cost_sp, cost_mp, 1) <= 0:
                continue
            sp -= cost_sp
            mp -= cost_mp
            c = SSpec(x, y, t, False, cfg.full_hp(t, False), 1, False, hint)
            hint += 1
            by_pos[(x, y)] = c
            structs.append(c)
            occ.add((x, y))
            applied.append(("build", t, x, y, 1))
        elif kind == "upg":
            _, _, x, y = op
            c = by_pos.get((x, y))
            if c is None or c.up:
                continue
            base = cfg.stat(c.t, False)
            up = cfg.stat(c.t, True)
            if up.health <= base.health and up.attack_range <= base.attack_range \
                    and up.shield_per_unit <= base.shield_per_unit:
                continue  # no meaningful upgrade
            cost_sp, cost_mp = _upgrade_costs(base)
            if _affordable_pair(sp, mp, cost_sp, cost_mp, 1) <= 0:
                continue
            sp -= cost_sp
            mp -= cost_mp
            c.up = True
            c.hp = float(c.hp + (up.health - base.health))
            applied.append(("upg", c.t, x, y, 1))
        elif kind == "rm":
            _, _, x, y = op
            c = by_pos.get((x, y))
            if c is None:
                continue
            c.rm = True
            applied.append(("rm", c.t, x, y, 1))

    # Offense follows the defense operations, so either-resource defense costs have already
    # been debited from both pools exactly as the live GameState will debit them.
    mobiles = []
    n_mob = 0
    max_mobiles = max(1, bounded_count(max_mobiles, 4096))
    for op in offense_ops:
        _, t, x, y, count = op
        room = max_mobiles - n_mob
        if room <= 0:
            break
        if (x, y) not in MY_EDGE or (x, y) in occ:
            continue
        stats = cfg.stat(t, False)
        cost_sp = finite_number(stats.cost_sp, 0.0, lower=0.0)
        cost_mp = finite_number(stats.cost_mp, 0.0, lower=0.0)
        aff = _affordable_pair(sp, mp, cost_sp, cost_mp, room)
        n = min(bounded_count(count, room), aff)
        if n <= 0:
            continue
        sp -= n * cost_sp
        mp -= n * cost_mp
        for _ in range(n):
            mobiles.append(MSpec(x, y, t, cfg.full_hp(t, False), 1, hint))
            hint += 1
        n_mob += n
        applied.append(("deploy", t, x, y, n))

    sig = tuple(applied)
    return Prepared(structs, mobiles, round(sp, 4), round(mp, 4), applied, n_mob, sig)


# ---------------------------------------------------------------------------
# Sim State construction for one rollout
# ---------------------------------------------------------------------------
def build_state(turn, my_prep, my_hp, opp_hp,
                opp_structs, opp_mobiles, opp_sp, opp_mp):
    """Construct a fresh sim State for (my prepared plan) x (one opponent sample)."""
    all_s = []
    for s in my_prep.structs:
        all_s.append((s.hint, s.x, s.y, s.t, s.up, s.hp, 1, s.rm))
    for s in opp_structs:
        all_s.append((s.hint + 500, s.x, s.y, s.t, s.up, s.hp, 2, s.rm))
    all_s.sort(key=lambda z: z[0])
    structures = []
    for i, (_, x, y, t, up, hp, pl, rm) in enumerate(all_s):
        structures.append(Structure(
            xy=(x, y), type_idx=t, upgraded=up, hp=hp, uid=str(i + 1), player=pl,
            turn_start_removal=(turn if rm else None)))

    all_m = []
    for m in my_prep.mobiles:
        all_m.append((m.hint, m.x, m.y, m.t, m.hp, 1, getattr(m, "shield", 0.0)))
    for m in opp_mobiles:
        all_m.append((m.hint + 500, m.x, m.y, m.t, m.hp, 2, getattr(m, "shield", 0.0)))
    all_m.sort(key=lambda z: z[0])
    mobiles = []
    for i, (_, x, y, t, hp, pl, shd) in enumerate(all_m):
        mobiles.append(Mobile(
            xy=(x, y), type_idx=t, hp=hp, shield=float(shd), uid=str(10000 + i), player=pl,
            spawn_xy=(x, y), target_edge=target_edge_for_spawn(x, y)))

    st = State(
        turn=turn,
        p1=Player(hp=my_hp, sp=my_prep.sp_left, mp=my_prep.mp_left),
        p2=Player(hp=opp_hp, sp=opp_sp, mp=opp_mp),
        structures=structures, mobiles=mobiles)
    st._trusted_core_input = True
    return st


def apply_ops_live(game_state, ops):
    """Replay a Prepared plan's ordered ops on the live game_state (same greedy the sim assumed)."""
    config = game_state.config
    idx_to_sh = _idx_to_sh(config)
    for op in ops:
        kind = op[0]
        try:
            if kind == "build":
                _, t, x, y, _ = op
                game_state.attempt_spawn(idx_to_sh[t], [x, y])
            elif kind == "upg":
                _, _, x, y, _ = op
                game_state.attempt_upgrade([x, y])
            elif kind == "rm":
                _, _, x, y, _ = op
                game_state.attempt_remove([x, y])
            elif kind == "deploy":
                _, t, x, y, n = op
                if n > 0:
                    game_state.attempt_spawn(idx_to_sh[t], [x, y], n)
        except Exception:
            continue
