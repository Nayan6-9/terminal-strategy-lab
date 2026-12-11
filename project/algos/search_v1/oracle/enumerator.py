"""Candidate generation (citadel_reference_spec.md §7.2, technique_catalog B/C atoms).

Emits candidate plans = (defense_ops, offense_ops) where each op list is PRIORITY-ORDERED and
placed greedily-while-affordable by adapter.resolve_my_plan. Costs/affordability are read from
the live config there; geometry (tile coordinates) is the strategy surface. hold-all-MP and
do-nothing-defense are always present so bank-vs-commit is emergent (no hardcoded EV threshold).

Board geometry is written bottom-player-relative (the engine presents us as bottom); it transfers
geometrically across configs. Unit indices: FF=0 wall, EF=1 support, DF=2 turret, PI=3 scout,
EI=4 demolisher, SI=5 interceptor.
"""
from __future__ import annotations
from .adapter import FF, EF, DF, PI, EI, SI


class Candidate:
    __slots__ = ("defense_ops", "offense_ops", "label")

    def __init__(self, defense_ops, offense_ops, label):
        self.defense_ops = defense_ops
        self.offense_ops = offense_ops
        self.label = label


# ---- defense atoms (ordered SP op lists) ----------------------------------
def _skeleton():
    return [
        ("build", DF, 3, 12), ("build", DF, 24, 12),
        ("build", DF, 13, 11), ("build", DF, 14, 11),
        ("build", FF, 0, 13), ("build", FF, 27, 13),
        ("build", FF, 3, 13), ("build", FF, 24, 13),
        ("build", FF, 13, 12), ("build", FF, 14, 12),
        ("upg", None, 3, 12), ("upg", None, 24, 12),
        ("build", DF, 8, 11), ("build", DF, 19, 11),
        ("upg", None, 13, 11), ("upg", None, 14, 11),
        ("upg", None, 0, 13), ("upg", None, 27, 13),
    ]


def _anchor_only():
    return [
        ("build", DF, 3, 12), ("build", DF, 24, 12),
        ("build", FF, 0, 13), ("build", FF, 27, 13),
        ("upg", None, 3, 12), ("upg", None, 24, 12),
        ("build", DF, 13, 11), ("build", DF, 14, 11),
    ]


def _walls_front():
    ops = []
    for x in (0, 27, 3, 24, 13, 14, 6, 21, 10, 17):
        ops.append(("build", FF, x, 13 if x in (0, 27, 3, 24) else 12))
    ops += [("build", DF, 3, 12), ("build", DF, 24, 12),
            ("upg", None, 3, 12), ("upg", None, 24, 12)]
    return ops


def _side_heavy(left):
    xs = [(3, 12), (5, 11), (8, 11), (1, 12)] if left else [(24, 12), (22, 11), (19, 11), (26, 12)]
    ops = [("build", DF, x, y) for (x, y) in xs]
    ops += [("upg", None, xs[0][0], xs[0][1])]
    # keep the other corner alive too
    other = (24, 12) if left else (3, 12)
    ops += [("build", DF, other[0], other[1]), ("upg", None, other[0], other[1]),
            ("build", FF, 0, 13), ("build", FF, 27, 13)]
    return ops


def _reactive(breaches):
    ops = [("build", DF, 3, 12), ("build", DF, 24, 12),
           ("upg", None, 3, 12), ("upg", None, 24, 12)]
    seen = set()
    for (bx, by) in breaches:
        for (px, py) in ((bx, min(by + 1, 12)), (bx - 1, min(by + 1, 12)), (bx + 1, min(by + 1, 12))):
            if 0 <= px <= 27 and (px, py) not in seen and py <= 12:
                seen.add((px, py))
                ops.append(("build", DF, px, py))
                ops.append(("upg", None, px, py))
    return ops


def _supports_back():
    ops = _skeleton()
    for (x, y) in ((11, 10), (12, 10), (15, 10), (16, 10)):
        ops.append(("build", EF, x, y))
    for (x, y) in ((11, 10), (12, 10), (15, 10), (16, 10)):
        ops.append(("upg", None, x, y))
    return ops


def defense_atoms(board, breaches, support_shields):
    left_w = sum(1 for s in board.opp_structs if s.t == DF and s.x < 14)
    right_w = sum(1 for s in board.opp_structs if s.t == DF and s.x >= 14)
    weak_left = left_w <= right_w  # attack the weaker enemy side; harden ours accordingly
    atoms = [
        ("skeleton", _skeleton()),
        ("anchor", _anchor_only()),
    ]
    if breaches:
        atoms.append(("reactive", _reactive(breaches)))
    else:
        atoms.append(("side_heavy", _side_heavy(not weak_left)))
    atoms.append(("walls_front", _walls_front()))
    if support_shields:
        atoms.append(("supports_back", _supports_back()))
    atoms.append(("empty", []))
    return atoms


# ---- offense atoms (ordered MP deploy op lists) ---------------------------
def offense_atoms(board, params):
    cfg = board.cfg
    e = params.enumeration
    mp = board.my_mp
    sc = cfg.stat(PI, False).cost_mp
    dc = cfg.stat(EI, False).cost_mp
    ic = cfg.stat(SI, False).cost_mp
    aff_sc = int(mp // sc) if sc > 0 else 0
    aff_dc = int(mp // dc) if dc > 0 else 0
    aff_ic = int(mp // ic) if ic > 0 else 0

    atoms = [("hold", [])]
    if mp < e["min_attack_mp"]:
        return atoms  # bank; hold is the only offense worth simming this cheap

    # decide the weaker enemy side -> aim the main rush there
    left_w = sum(1 for s in board.opp_structs if s.t == DF and s.x < 14)
    right_w = sum(1 for s in board.opp_structs if s.t == DF and s.x >= 14)
    # [13,0]->TR breaches right; [14,0]->TL breaches left. Aim at the weaker side.
    main = [14, 0] if left_w <= right_w else [13, 0]
    alt = [13, 0] if main == [14, 0] else [14, 0]

    if aff_sc >= 1:
        atoms.append(("scout_max", [("deploy", PI, main[0], main[1], aff_sc)]))
        atoms.append(("scout_alt", [("deploy", PI, alt[0], alt[1], aff_sc)]))
        if aff_sc >= 4:
            atoms.append(("scout_half", [("deploy", PI, main[0], main[1], max(1, aff_sc // 2))]))
            half = max(1, aff_sc // 2)
            atoms.append(("twoprong", [("deploy", PI, e["twoprong"][0][0], e["twoprong"][0][1], half),
                                       ("deploy", PI, e["twoprong"][1][0], e["twoprong"][1][1], half)]))
    if aff_dc >= 2:
        atoms.append(("demo_max", [("deploy", EI, main[0], main[1], aff_dc)]))
    if aff_dc >= 1 and aff_sc >= 1:
        nd = min(e["mixed_demo_count"], aff_dc)
        rest = int((mp - nd * dc) // sc)
        if rest >= 1:
            atoms.append(("mixed", [("deploy", EI, main[0], main[1], nd),
                                    ("deploy", PI, main[0], main[1], rest)]))
    if aff_ic >= 2:
        lw = params.enumeration["launchers_wide"]
        atoms.append(("screen", [("deploy", SI, lw[0][0], lw[0][1], max(1, aff_ic // 2)),
                                 ("deploy", SI, lw[1][0], lw[1][1], max(1, aff_ic // 2))]))
    return atoms


# ---- product ---------------------------------------------------------------
_DEF_PRIO = {"skeleton": 0, "reactive": 1, "supports_back": 2, "side_heavy": 3,
             "anchor": 4, "walls_front": 5, "empty": 6}
_OFF_PRIO = {"hold": 0, "scout_max": 1, "demo_max": 2, "mixed": 3, "scout_alt": 4,
             "twoprong": 5, "scout_half": 6, "screen": 7}


def enumerate_candidates(board, params, breaches, support_shields):
    defs = defense_atoms(board, breaches, support_shields)
    offs = offense_atoms(board, params)
    cands = []
    seen = set()
    for dname, dops in defs:
        for oname, oops in offs:
            key = (tuple(dops), tuple(oops))
            if key in seen:
                continue
            seen.add(key)
            prio = (_DEF_PRIO.get(dname, 9), _OFF_PRIO.get(oname, 9))
            cands.append((prio, Candidate(dops, oops, f"{dname}+{oname}")))
    cands.sort(key=lambda z: z[0])
    cands = [c for _, c in cands]
    cap = params.enumeration["max_candidates"]
    return cands[:cap]
