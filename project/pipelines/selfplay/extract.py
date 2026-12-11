"""Extract training data from self-play replays.

Turns the `.replay` files kept by `selfplay.py` into per-turn (state, deploys, outcome) records — the
substrate for imitation (state->action) and value learning (state->win / HP-delta) in `pipelines/rl/`.

Each record (one per turn, per acting player):
  state  : board (units by type, both players) + stats (hp/sp/mp) at the turn's deploy frame
  action : the units that player newly placed this turn (id-diff vs the previous deploy frame)
  value  : win (0/1 for this player), final_hp_diff, hp_delta_this_turn

Usage:
  python3 pipelines/selfplay/extract.py --glob "results/selfplay_*/**/*.replay" --out results/selfplay_data.jsonl
"""
from __future__ import annotations
import sys, json, argparse, glob as globmod
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# p1Units / p2Units group order (engine): FF EF DF PI EI SI RM (+ upgrade markers)
UNIT_TYPES = ["FF", "EF", "DF", "PI", "EI", "SI"]


def _deploy_frames(path):
    """Yield the deploy frames (turn boundaries, turnInfo[0]==0) of a replay, plus the winner."""
    frames = []
    winner = None
    for line in open(path):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            d = json.loads(line)
        except Exception:
            continue
        ti = d.get("turnInfo", [])
        if len(ti) >= 2 and int(ti[0]) == 0:
            frames.append(d)
        es = d.get("endStats")
        if es:
            winner = es.get("winner")
    return frames, winner


def _units_by_type(units_groups):
    """{FF:[(x,y,hp,id)...], ...} from a pNUnits list of groups."""
    out = {}
    for gi, t in enumerate(UNIT_TYPES):
        grp = units_groups[gi] if gi < len(units_groups) else []
        out[t] = [(int(u[0]), int(u[1]), float(u[2]), str(u[3])) for u in grp
                  if isinstance(u, list) and len(u) >= 4]
    return out


def _ids(units_by_type):
    return {u[3] for lst in units_by_type.values() for u in lst}


def extract_replay(path):
    frames, winner = _deploy_frames(path)
    if winner is None or len(frames) < 2:
        return []
    recs = []
    prev = {1: set(), 2: set()}
    for fi, fr in enumerate(frames):
        turn = int(fr.get("turnInfo", [0, fi])[1])
        p1 = _units_by_type(fr.get("p1Units", []))
        p2 = _units_by_type(fr.get("p2Units", []))
        s1 = fr.get("p1Stats", [0, 0, 0, 0]); s2 = fr.get("p2Stats", [0, 0, 0, 0])
        # HP delta over the coming turn (needs the next deploy frame)
        nxt = frames[fi + 1] if fi + 1 < len(frames) else None
        n1 = nxt.get("p1Stats", s1) if nxt else s1
        n2 = nxt.get("p2Stats", s2) if nxt else s2
        for pl, (mine, opp, sm, so, nm, no) in {
            1: (p1, p2, s1, s2, n1, n2),
            2: (p2, p1, s2, s1, n2, n1),
        }.items():
            cur_ids = _ids(mine)
            deploys = sorted(cur_ids - prev[pl])          # newly-placed this turn (id-diff)
            recs.append({
                "replay": Path(path).name,
                "turn": turn, "player": pl,
                "state": {
                    "my": {t: [[x, y, round(hp, 1)] for (x, y, hp, _id) in mine[t]] for t in UNIT_TYPES},
                    "opp": {t: [[x, y] for (x, y, _hp, _id) in opp[t]] for t in UNIT_TYPES},
                    "my_hp": sm[0], "opp_hp": so[0], "my_sp": sm[1], "my_mp": sm[2],
                },
                "action": {"n_deploys": len(deploys)},   # count of new units placed this turn
                "value": {
                    "win": 1 if winner == pl else 0,
                    "final_hp_diff": round(sm[0] - so[0], 1),
                    "hp_delta_this_turn": round((nm[0] - sm[0]) - (no[0] - so[0]), 1),
                },
            })
        prev[1] = _ids(p1); prev[2] = _ids(p2)
    return recs


def main():
    ap = argparse.ArgumentParser(description="Extract training data from self-play replays")
    ap.add_argument("--glob", required=True, help="replay glob, e.g. 'results/selfplay_*/**/*.replay'")
    ap.add_argument("--out", default="results/selfplay_data.jsonl")
    a = ap.parse_args()
    paths = sorted(globmod.glob(str(ROOT / a.glob), recursive=True))
    print(f"extracting from {len(paths)} replays ...", flush=True)
    out = ROOT / a.out
    out.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with open(out, "w") as f:
        for p in paths:
            for rec in extract_replay(p):
                f.write(json.dumps(rec) + "\n"); n += 1
    print(f"wrote {n} (state, action, outcome) records → {a.out}")


if __name__ == "__main__":
    main()
