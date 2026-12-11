"""Geometry lab: test OUR corner-defense layouts vs a REAL mew crunch (engine-faithful).

Reconstructs the mew crunch scenario extracted from the p4-mew replay (mew structs +
crunch wave), substitutes candidate OUR defense layouts, and reports our hp loss.
Validates against the real outcome first (baseline layout must reproduce it).
"""
import json, sys, os
ROOT = "/csl/users/2028tdeng/Documents/TerminalAlgo2026"
sys.path.insert(0, os.path.join(ROOT, "strat_zoo/cfr2_flood"))
sys.path.insert(0, os.path.join(ROOT, "strat_zoo/cfr2_flood/simlib"))
from oracle.adapter import (DF, EF, FF, PI, MSpec, SSpec, Board,
                            resolve_my_plan, build_state)
from compiled_core import simulate_action_phase_rs
from config_sim import SimConfig

cfg = SimConfig(raw=json.load(open(os.path.join(ROOT, "game-configs.json"))))
SH = {'FF': FF, 'EF': EF, 'DF': DF}
SCRATCH = os.path.dirname(os.path.abspath(__file__))


def load(turn):
    return json.load(open(os.path.join(SCRATCH, "crunch_%d.json" % turn)))


def structs_from(rows, player, hint0):
    out = []
    for i, (x, y, sh, up, hp) in enumerate(rows):
        out.append(SSpec(int(x), int(y), SH[sh], bool(up), float(hp),
                         player, False, hint0 + i))
    return out


def layout_to_sspecs(ops, hint0=0):
    """Turn a fortress-style op list into full-hp SSpecs (upgrades applied)."""
    tiles = {}
    for op in ops:
        if op[0] == "build":
            _, t, x, y = op[:4]
            tiles[(int(x), int(y))] = [t, False]
        elif op[0] == "upg":
            key = (int(op[2]), int(op[3]))
            if key in tiles:
                tiles[key][1] = True
    out = []
    for i, ((x, y), (t, up)) in enumerate(tiles.items()):
        out.append(SSpec(x, y, t, up, cfg.full_hp(t, up), 1, False, hint0 + i))
    return out


def run(our_sspecs, sc):
    mew = structs_from(sc['mew_structs'], 2, 1)
    wave = [MSpec(int(x), int(y), PI, float(hp), 2, 220000 + i)
            for i, (x, y, hp) in enumerate(sc['wave_spawns'])]
    occupied = {(s.x, s.y) for s in our_sspecs} | {(s.x, s.y) for s in mew}
    board = Board(cfg, sc['turn'], sc['our_hp'] or 30.0, sc['mew_hp'] or 30.0,
                  999.0, 0.0, 0.0, 0.0, our_sspecs, mew, occupied)
    prep = resolve_my_plan(board, [], [])
    state = build_state(sc['turn'], prep, sc['our_hp'] or 30.0, sc['mew_hp'] or 30.0,
                        mew, wave, 0.0, 0.0)
    _post, summary, _meta = simulate_action_phase_rs(state, cfg, max_frames=400, safe=True)
    return summary.get('p1_hp_delta', 0.0), summary


if __name__ == "__main__":
    turn = int(sys.argv[1]) if len(sys.argv) > 1 else 18
    sc = load(turn)
    # VALIDATION: our real layout that turn must reproduce a real breach.
    base = structs_from(sc['our_structs'], 1, 1)
    dmg, summ = run(base, sc)
    n_turr = sum(1 for r in sc['our_structs'] if r[2] == 'DF')
    n_wall = sum(1 for r in sc['our_structs'] if r[2] == 'FF')
    print(f"[validate] t{turn} REAL layout ({n_turr}DF {n_wall}FF): our hp_delta={dmg:.1f}"
          f"  (real our_hp was {sc['our_hp']})")
