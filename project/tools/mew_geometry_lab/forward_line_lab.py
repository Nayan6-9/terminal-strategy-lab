"""Forward-line lab (v94): wall-like front + clustered deep supports vs demo cannons.

Compares OUR candidate layouts against the opponent's REAL recorded demo wave
(engine-faithful sim):
  L0  baseline: our real board from the replay turn
  L1  forward line: castle corner core + BASE turrets across y=12 behind a y=13
      wall screen + supports CLUSTERED deep (out of demolisher stand-off reach)
  L2  L1 with a sparser (every-other-column) line — cheaper
Metrics per layout: our hp loss, our structures lost, their demos killed, and
the SP cost of the layout.  Then fires OUR 33-MP scout wave from the best lane
with the layout's supports to check achievable shield/unit (the >=22 rail bar).

Usage: python3 forward_line_lab.py <board.json> [n_wave_demos]
"""
import json, sys, os

ROOT = "/csl/users/2028tdeng/Documents/TerminalAlgo2026"
sys.path.insert(0, os.path.join(ROOT, "strat_zoo/cfr2_flood"))
sys.path.insert(0, os.path.join(ROOT, "strat_zoo/cfr2_flood/simlib"))
from oracle.adapter import (DF, EF, FF, PI, EI, MSpec, SSpec, Board, MY_EDGE,
                            resolve_my_plan, build_state)
from compiled_core import simulate_action_phase_rs
from config_sim import SimConfig

cfg = SimConfig(raw=json.load(open(os.path.join(ROOT, "game-configs.json"))))
SH = {'FF': FF, 'EF': EF, 'DF': DF}

sc = json.load(open(sys.argv[1]))
n_demo = int(sys.argv[2]) if len(sys.argv) > 2 else 11

opp = [SSpec(int(x), int(y), SH[sh], bool(up), float(hp), 2, False, 5000 + i)
       for i, (x, y, sh, up, hp) in enumerate(sc['opp_structs'])]
wave = [MSpec(23, 18, EI, cfg.full_hp(EI, False), 2, 220000 + i)
        for i in range(n_demo)]


def specs(ops):
    tiles = {}
    for op in ops:
        if op[0] == "build":
            tiles[(op[2], op[3])] = [op[1], False]
        elif op[0] == "upg" and (op[2], op[3]) in tiles:
            tiles[(op[2], op[3])][1] = True
    out, cost = [], 0.0
    for i, ((x, y), (t, up)) in enumerate(tiles.items()):
        out.append(SSpec(x, y, t, up, cfg.full_hp(t, up), 1, False, 1 + i))
        cost += cfg.stat(t, False).cost_sp
        if up:
            cost += cfg.stat(t, False).upgrade_cost()
    return out, cost


CORE = [
    ("build", FF, 0, 13), ("build", FF, 1, 13), ("build", FF, 1, 12),
    ("build", FF, 27, 13), ("build", FF, 26, 13), ("build", FF, 26, 12),
    ("build", DF, 2, 13), ("build", DF, 3, 13), ("build", DF, 4, 13),
    ("build", DF, 23, 13), ("build", DF, 24, 13), ("build", DF, 25, 13),
    ("upg", None, 2, 13), ("upg", None, 3, 13), ("upg", None, 4, 13),
    ("upg", None, 23, 13), ("upg", None, 24, 13), ("upg", None, 25, 13),
]
CLUSTER = []
for (x, y) in ((12, 3), (13, 3), (14, 3), (15, 3), (13, 4), (14, 4)):
    CLUSTER += [("build", EF, x, y), ("upg", None, x, y)]


def forward_line(xs):
    ops = []
    for x in xs:
        ops.append(("build", FF, x, 13))
        ops.append(("build", DF, x, 12))
    return ops


LAYOUTS = {
    "L0 baseline(real board)": None,
    "L1 line dense x6..21": CORE + forward_line(range(6, 22)) + CLUSTER,
    "L2 line sparse x6..21:2": CORE + forward_line(range(6, 22, 2)) + CLUSTER,
    "L3 line dense, no wall screen": CORE + [("build", DF, x, 12)
                                             for x in range(6, 22)] + CLUSTER,
}

for name, ops in LAYOUTS.items():
    if ops is None:
        our = [SSpec(int(x), int(y), SH[sh], bool(up), float(hp), 1, False,
                     1 + i) for i, (x, y, sh, up, hp)
               in enumerate(sc['our_structs'])]
        cost = float('nan')
    else:
        our, cost = specs(ops)
    occ = {(s.x, s.y) for s in our} | {(s.x, s.y) for s in opp}
    board = Board(cfg, sc['turn'], sc['our_hp'], sc['opp_hp'], 0.0, 0.0,
                  0.0, 0.0, our, opp, occ)
    prep = resolve_my_plan(board, [], [])
    n0 = len(prep.structs)
    state = build_state(sc['turn'], prep, sc['our_hp'], sc['opp_hp'], opp,
                        wave, 0.0, 0.0)
    post, summ, _ = simulate_action_phase_rs(state, cfg, max_frames=400,
                                             safe=True)
    lost = n0 - sum(1 for st in post.structures if st.player == 1)
    killed = n_demo - len(summ['p2_survivors']) - summ['p1_hp_delta']
    print(f"{name:30s} sp~{cost:5.0f} | our hp-{summ['p1_hp_delta']:4.1f} "
          f"structs-{lost:2d} | demos killed {n_demo - len(summ['p2_survivors']):2d}/{n_demo}")

# offense check with the clustered supports (L1): shield/unit + wave result
our, _ = specs(LAYOUTS["L1 line dense x6..21"])
occ = {(s.x, s.y) for s in our} | {(s.x, s.y) for s in opp}
n_sc = int(33 // cfg.stat(PI, False).cost_mp)
best = None
for spawn in sorted(MY_EDGE):
    if spawn in occ:
        continue
    board = Board(cfg, sc['turn'], sc['our_hp'], sc['opp_hp'], 0.0, 33.0,
                  0.0, 0.0, our, opp, occ)
    prep = resolve_my_plan(board, [], [("deploy", PI, spawn[0], spawn[1], n_sc)])
    if prep.n_mobiles <= 0:
        continue
    state = build_state(sc['turn'], prep, sc['our_hp'], sc['opp_hp'], opp,
                        [], 0.0, 0.0)
    post, summ, _ = simulate_action_phase_rs(state, cfg, max_frames=400,
                                             safe=True)
    if best is None or summ['p2_hp_delta'] > best[0]:
        best = (summ['p2_hp_delta'], spawn)
print(f"\nL1 offense: best {n_sc}-scout wave vs their wall: "
      f"hp-{best[0]:.1f} from {best[1]}" if best else "no legal wave")
