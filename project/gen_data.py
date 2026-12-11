#!/usr/bin/env python3
"""Odd-direction agent generator + bulk replay collector for MoE training data.

Creates N behaviorally-extreme mutants of the cfr2 base by pushing strategy params to
corners of the space (rusher / turtle / griner-ish / cannon-max / feint / chaotic), then
round-robins them against each other + a sparring list, harvesting every replay into one
directory for training.

Run on WSL from the repo root (~/terminal):
  python3 eval/tuner/gen_data.py --base agents/var_v --mutants 12 --games-per-pair 1 \
      --workers 6 --out data/moe_replays
Overnight yield at 6 workers: roughly 1,500-3,000 replays.
Every replay lands in --out as <a>__vs__<b>__<seed>.replay
"""
import argparse, itertools, json, os, random, shutil, subprocess, sys
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor, as_completed

ROOT = Path(__file__).resolve().parents[2]

# each profile = a personality corner; values deliberately extreme = "odd directions"
PROFILES = {
    "rusher":   {"offense.cannon_base_income_mult": 1.2, "offense.cannon_commit_frac": 1.0,
                 "offense.cannon_min_scouts": 3, "enumeration.min_attack_mp": 3},
    "megabank": {"offense.cannon_base_income_mult": 3.8, "offense.cannon_max_income_mult": 4.2,
                 "offense.cannon_commit_frac": 1.0},
    "dribbler": {"offense.cannon_commit_frac": 0.25, "offense.bank_suppress_pokes": False},
    "turtle":   {"enumeration.min_attack_mp": 40, "value.resource_weight": 2.5},
    "spender":  {"value.resource_weight": 0.0, "offense.bank_suppress_pokes": False},
    "shielder": {"offense.cannon_corridor": 5, "offense.cannon_upgraded": True},
    "naked":    {"offense.cannon_corridor": 0},
    "hairtrig": {"jpaulson.prearm_min_upgraded": 1, "jpaulson.prearm_min_dumps": 1,
                 "jpaulson.intercept_per_mp": 1.0},
    "pacifist": {"jpaulson.enable": False, "enumeration.min_attack_mp": 25},
    "greedy":   {"value.struct_weight": 3.0},
    "hpmax":    {"value.hp_weight": 300.0, "value.breach_weight": 80.0},
    "racer":    {"value.race_weight": 40.0, "offense.cannon_base_income_mult": 1.8},
}

def set_knob(d, dotted, val):
    cur = d
    parts = dotted.split(".")
    for k in parts[:-1]: cur = cur.setdefault(k, {})
    cur[parts[-1]] = val

def materialize(base, name, tweaks):
    dst = ROOT / "agents" / f"mut_{name}"
    if dst.exists(): shutil.rmtree(dst)
    shutil.copytree(ROOT / base, dst)
    pj = dst / "oracle/params.json"
    d = json.load(open(pj))
    for k, v in tweaks.items(): set_knob(d, k, v)
    json.dump(d, open(pj, "w"), indent=1)
    aj = dst / "algo.json"
    a = json.load(open(aj)); a["name"] = f"mut_{name}"
    json.dump(a, open(aj, "w"))
    return f"agents/mut_{name}"

def one_game(a1, a2, seed, outdir):
    env = dict(os.environ, TERMINAL_SEED=str(seed))
    try:
        pr = subprocess.run([sys.executable, "engine/harness.py", "run", a1, a2,
                             "--config", "configs/competition.json"],
                            cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=300)
        out = pr.stdout
        i, j = out.find("{"), out.rfind("}")
        d = json.loads(out[i:j+1])
        rep = d.get("replay")
        if rep and Path(rep).exists():
            n1 = a1.split("/")[-1]; n2 = a2.split("/")[-1]
            shutil.copy(rep, Path(outdir) / f"{n1}__vs__{n2}__{seed}.replay")
            return 1
    except Exception:
        pass
    return 0

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="agents/var_v")
    ap.add_argument("--mutants", type=int, default=12)
    ap.add_argument("--games-per-pair", type=int, default=1)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--out", default="data/moe_replays")
    ap.add_argument("--spar", nargs="*", default=[
        "zoo/jpaulson_edge5", "zoo/snorkeldink_v3_3", "zoo/ericxin_rim7",
        "zoo/frumblesnatch", "zoo/lostkids_2l", "zoo/cit_v13_secondring",
        "agents/sub_1c", "agents/var_v"])
    args = ap.parse_args()
    outdir = ROOT / args.out
    outdir.mkdir(parents=True, exist_ok=True)
    names = list(PROFILES)[:args.mutants]
    agents = [materialize(args.base, n, PROFILES[n]) for n in names]
    print(f"materialized {len(agents)} mutants: {names}")
    pool = agents + args.spar
    jobs = []
    seed = 5000
    for a, b in itertools.combinations(pool, 2):
        for g in range(args.games_per_pair):
            jobs.append((a, b, seed)); seed += 1
    random.shuffle(jobs)
    print(f"{len(jobs)} games queued -> {outdir}")
    done = 0
    with ProcessPoolExecutor(max_workers=args.workers) as ex:
        futs = [ex.submit(one_game, a, b, s, outdir) for (a, b, s) in jobs]
        for fu in as_completed(futs):
            done += fu.result()
            if done % 25 == 0: print(f"  {done} replays collected")
    print(f"DONE: {done} replays in {outdir}")

if __name__ == "__main__":
    main()
