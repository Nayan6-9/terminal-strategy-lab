"""Launch-channel lab: does paving our own edge channel with sink supports hurt?

Engine-faithful (same rust sim as live). For a real extracted board (extract_board.py),
builds OUR-side layout variants and sims OUR N-scout wave from every legal spawn tile,
reporting the best result per variant:

  REAL        : our board exactly as captured
  +SINK_BASE  : + all sp_overflow_plan support tiles, built UN-upgraded (the online
                failure: SP ran out before 'upg' — 2.5 shield range, dead weight)
  +SINK_UP    : + the same tiles fully upgraded (the intended best case)
  +SINK_GUARD : + only the sink tiles that do NOT change the best-lane static path
                (cumulative greedy filter = the proposed launch-channel guard)
  -CHANNEL    : REAL minus our own supports sitting in an edge channel band
                (x+y in 14..16 left / x-y in 11..13 right, y<=8) — 'channel kept open'

For each variant xN scouts: sim from every open MY_EDGE spawn; report top spawns by
enemy hp loss (p2_hp_delta), plus the wave's crossing x (center vs corner route).

Usage: python3 launch_channel_lab.py <board.json> <n_scouts> [variant...]
"""
import json, sys, os

ROOT = "/csl/users/2028tdeng/Documents/TerminalAlgo2026"
sys.path.insert(0, os.path.join(ROOT, "strat_zoo/cfr2_flood"))
sys.path.insert(0, os.path.join(ROOT, "strat_zoo/cfr2_flood/simlib"))
from oracle.adapter import (DF, EF, FF, PI, MSpec, SSpec, Board, MY_EDGE,
                            resolve_my_plan, build_state)
from oracle.enumerator import sp_overflow_plan
from pathfinder import Pathfinder, target_edge_for_spawn, edge_tiles, in_bounds
from compiled_core import simulate_action_phase_rs
from config_sim import SimConfig

cfg = SimConfig(raw=json.load(open(os.path.join(ROOT, "game-configs.json"))))
SH = {'FF': FF, 'EF': EF, 'DF': DF}


def structs_from(rows, player, hint0):
    out = []
    for i, (x, y, sh, up, hp) in enumerate(rows):
        out.append(SSpec(int(x), int(y), SH[sh], bool(up), float(hp),
                         player, False, hint0 + i))
    return out


def static_path(walls, spawn):
    tgt = target_edge_for_spawn(spawn[0], spawn[1])
    p = Pathfinder(set(walls), tgt).full_path(spawn)
    reached = bool(p) and p[-1] in set(edge_tiles(tgt))
    return p, reached


def best_lane_path(walls):
    """Our best (reaching, else longest) static lane over `walls` — guard reference."""
    best, best_key = None, None
    for sp in sorted(MY_EDGE):
        if sp in walls:
            continue
        p, reached = static_path(walls, sp)
        key = (0 if reached else 1, -len(p))
        if best_key is None or key < best_key:
            best_key, best = key, (sp, tuple(p))
    return best


def guard_filter(sink_tiles, our_tiles, opp_tiles):
    """Cumulative greedy: keep a tile only if adding it leaves the best-lane path unchanged."""
    walls = set(our_tiles) | set(opp_tiles)
    ref = best_lane_path(walls)
    kept = []
    for t in sink_tiles:
        if t in walls or t in MY_EDGE or not in_bounds(*t) or t[1] >= 14:
            continue
        trial = walls | {t}
        cur = best_lane_path(trial)
        if ref is not None and cur is not None and cur == ref:
            kept.append(t)
            walls = trial
        # if the path moved, drop the tile (and keep the original reference)
    return kept


def run_wave(our, opp, sc, spawn, n):
    occupied = {(s.x, s.y) for s in our} | {(s.x, s.y) for s in opp}
    board = Board(cfg, sc['turn'], sc['our_hp'], sc['opp_hp'],
                  0.0, float(n) * cfg.stat(PI, False).cost_mp, 0.0, 0.0,
                  our, opp, occupied)
    prep = resolve_my_plan(board, [], [("deploy", PI, spawn[0], spawn[1], n)])
    if prep.n_mobiles <= 0:
        return None
    state = build_state(sc['turn'], prep, sc['our_hp'], sc['opp_hp'],
                        opp, [], 0.0, 0.0)
    _post, summary, _ = simulate_action_phase_rs(state, cfg, max_frames=400, safe=True)
    return summary


def evaluate(name, our_rows, sc, n):
    our = structs_from(our_rows, 1, 1)
    opp = structs_from(sc['opp_structs'], 2, 5000)
    walls = {(s.x, s.y) for s in our} | {(s.x, s.y) for s in opp}
    results = []
    for spawn in sorted(MY_EDGE):
        if spawn in walls:
            continue
        summ = run_wave(our, opp, sc, spawn, n)
        if summ is None:
            continue
        p, reached = static_path(walls, spawn)
        cross = [x for (x, y) in p if y == 14]
        results.append((summ['p2_hp_delta'], len(summ['p1_survivors']),
                        spawn, (cross[0] if cross else None), reached))
    results.sort(key=lambda r: (-r[0], -r[1]))
    n_sup = sum(1 for r in our_rows if r[2] == 'EF')
    n_up = sum(1 for r in our_rows if r[2] == 'EF' and r[3])
    print(f"[{name}] sup={n_sup}(up{n_up})  top spawns "
          f"(enemyHP-, survivors, spawn, crossX, reach):")
    for r in results[:5]:
        print(f"    {r[0]:5.1f}  {r[1]:2d}  {str(r[2]):9s} cross={r[3]} reach={r[4]}")
    if not results:
        print("    (no legal spawn)")
    return results


def main():
    board_path = sys.argv[1]
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 14
    sc = json.load(open(board_path))
    print(f"=== {os.path.basename(board_path)} t{sc['turn']} n={n} "
          f"hp {sc['our_hp']}/{sc['opp_hp']} ===")

    real = [list(r) for r in sc['our_structs']]
    our_tiles = {(int(r[0]), int(r[1])) for r in real}
    opp_tiles = {(int(r[0]), int(r[1])) for r in sc['opp_structs']}

    sink_sup = [(int(op[2]), int(op[3])) for op in sp_overflow_plan()
                if op[0] == "build" and op[1] == EF]
    addable = [t for t in sink_sup
               if t not in our_tiles and t not in opp_tiles
               and in_bounds(*t) and t[1] < 14]

    sink_base = real + [[x, y, 'EF', False, cfg.full_hp(EF, False)] for x, y in addable]
    sink_up = real + [[x, y, 'EF', True, cfg.full_hp(EF, True)] for x, y in addable]
    kept = guard_filter(sink_sup, our_tiles, opp_tiles)
    sink_guard = real + [[x, y, 'EF', True, cfg.full_hp(EF, True)] for x, y in kept]

    def in_channel(x, y):
        return y <= 8 and (14 <= x + y <= 16 or 11 <= x - y <= 13)
    minus_channel = [r for r in real
                     if not (r[2] == 'EF' and in_channel(int(r[0]), int(r[1])))]

    print(f"sink tiles addable: {addable}")
    print(f"guard keeps: {kept}  (dropped {sorted(set(addable) - set(kept))})")
    evaluate("REAL       ", real, sc, n)
    evaluate("+SINK_BASE ", sink_base, sc, n)
    evaluate("+SINK_UP   ", sink_up, sc, n)
    evaluate("+SINK_GUARD", sink_guard, sc, n)
    if len(minus_channel) != len(real):
        evaluate("-CHANNEL   ", minus_channel, sc, n)


if __name__ == "__main__":
    main()
