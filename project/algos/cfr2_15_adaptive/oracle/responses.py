"""Config-relative opponent stationary response projections for matrix columns."""
from __future__ import annotations

from dataclasses import dataclass

from .adapter import SSpec, DF, EF, FF, _NEW_BASE
from .safety import finite_number


@dataclass(frozen=True)
class StationaryResponse:
    structures: tuple
    sp_left: float
    label: str
    motif: str
    belief_weight: float


def _absolute(local_x, local_y):
    return 27 - int(local_x), 27 - int(local_y)


def turret_carpet_plan():
    """Pantheon replay opening in bottom-relative coordinates."""
    turrets = [(x, 13) for x in range(2, 13)] + [(x, 13) for x in range(24, 27)]
    turrets += [(3, 12), (24, 12), (25, 12), (26, 12)]
    return ([('build', FF, 0, 13), ('upg', None, 0, 13),
             ('build', FF, 27, 13), ('upg', None, 27, 13)]
            + [('build', DF, x, y) for x, y in turrets])


def turret_band_plan():
    """The repeated twenty-turret two-wing family from promoted replays."""
    return [('build', DF, x, 13) for x in list(range(1, 11)) + list(range(17, 27))]


def wall_closure_plan():
    """Affordable full forward wall followed by cfg-affordable rear turrets."""
    walls = [('build', FF, x, 13) for x in range(28)]
    rear = [('build', DF, x, 12) for x in (2, 5, 8, 11, 16, 19, 22, 25)]
    return walls + rear


def upgrade_plan(board):
    """Upgrade observed turrets first, then walls/supports, in opponent-local order."""
    ordered = sorted(board.opp_structs,
                     key=lambda s: (0 if s.t == DF else 1, 27 - s.y, 27 - s.x))
    return [('upg', None, 27 - s.x, 27 - s.y) for s in ordered if not s.up]


def project_opponent(board, local_ops):
    """Greedily resolve local stationary ops for player 2 without mutating ``board``."""
    cfg = board.cfg
    by_pos = {}
    structures = []
    for s in board.opp_structs:
        copy = SSpec(s.x, s.y, s.t, s.up, s.hp, 2, s.rm, s.hint)
        by_pos[(copy.x, copy.y)] = copy
        structures.append(copy)
    occupied = set(board.occupied)
    sp = finite_number(board.opp_sp, 0.0, lower=0.0)
    hint = _NEW_BASE
    for op in local_ops:
        kind = op[0]
        if kind == 'build':
            _, unit, local_x, local_y = op
            x, y = _absolute(local_x, local_y)
            if y < 14 or (x, y) in occupied:
                continue
            cost = finite_number(cfg.stat(unit, False).cost_sp, 0.0, lower=0.0)
            if cost <= 0.0 or sp + 1e-9 < cost:
                continue
            sp -= cost
            spec = SSpec(x, y, unit, False, cfg.full_hp(unit, False), 2, False, hint)
            hint += 1
            by_pos[(x, y)] = spec
            structures.append(spec)
            occupied.add((x, y))
        elif kind == 'upg':
            _, _, local_x, local_y = op
            x, y = _absolute(local_x, local_y)
            spec = by_pos.get((x, y))
            if spec is None or spec.up:
                continue
            base, upgraded = cfg.stat(spec.t, False), cfg.stat(spec.t, True)
            cost = finite_number(base.upgrade_cost(), 0.0, lower=0.0)
            meaningful = (upgraded.health > base.health
                          or upgraded.attack_range > base.attack_range
                          or upgraded.shield_per_unit > base.shield_per_unit)
            if not meaningful or cost <= 0.0 or sp + 1e-9 < cost:
                continue
            sp -= cost
            spec.up = True
            spec.hp = float(spec.hp + upgraded.health - base.health)
    return tuple(structures), round(sp, 4)


def stationary_responses(board, expected_structs, expected_sp, intelligence, params):
    cfg = dict(params or {})
    specs = [
        ('stationary_bank', 'stationary_bank', (), cfg.get('bank_weight', 0.10)),
        ('stationary_wall_closure', 'stationary_wall', wall_closure_plan(),
         cfg.get('wall_weight', 0.12)),
        ('stationary_turret_carpet', 'stationary_carpet', turret_carpet_plan(),
         cfg.get('carpet_weight', 0.14)),
        ('stationary_upgrade', 'stationary_upgrade', upgrade_plan(board),
         cfg.get('upgrade_weight', 0.07)),
    ]
    out = [StationaryResponse(tuple(expected_structs), float(expected_sp),
                              'stationary_expected', 'stationary_expected',
                              float(cfg.get('expected_weight', 0.20)))]
    for label, motif, ops, weight in specs:
        structures, sp_left = project_opponent(board, ops)
        attention = intelligence.attention(motif) if intelligence is not None else 1.0
        out.append(StationaryResponse(structures, sp_left, label, motif,
                                      float(weight) * attention))
    return out
