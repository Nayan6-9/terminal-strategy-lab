"""Bulk action-phase simulation driver — run 1e6-1e8 rollouts across cores/nodes.

The compiled core (sim/sim_rs, ~4,200 sims/s single-core, parity-exact) is the engine; this
parallelizes it across a ProcessPool (and, on the cluster, across a full node). It's the offline
workhorse for: macro-action payoff-matrix precompute, stochastic optimization of the planner, and
opponent-model training — the "bulk sim at 1e7 runs" a past winner flagged as the key unlock.

API:  bulk_evaluate(states, cfg) -> [score,...]   (parallel sim of many pre-action states)
CLI:  python engine/bulk_sim.py --n 10000000 --workers 64 --mode summary
"""
from __future__ import annotations
import sys
import time
import argparse
import random
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "sim"))
sys.path.insert(0, str(ROOT / "tools" / "experiments" / "compiled"))


def _score(post, summ):
    """Cheap scalar outcome (HP differential) — placeholder; the planner supplies its own value fn."""
    try:
        return (post.p1.hp - post.p2.hp)
    except Exception:
        return 0.0


def _score_raw(sim_return):
    """Score directly from the raw Rust return tuple: (frames, players, ...)."""
    try:
        pl = sim_return[1]
        return pl[0] - pl[3]
    except Exception:
        return 0.0


def _score_summary(row):
    """Score from compact summary row. Fields match compiled_core.SUMMARY_FIELDS."""
    try:
        return row[9] - row[10]  # p1_hp_end - p2_hp_end
    except Exception:
        return 0.0


def _worker(args):
    """Run `n` rollouts; build a small pool of random pre-action states and sim clones of them."""
    n, seed, cfg_path, pool = args
    from compiled_core import simulate_action_phase_rs
    from config_sim import SimConfig
    import parity_bench
    cfg = SimConfig(cfg_path)
    rng = random.Random(seed)
    states = [parity_bench._rand_state(rng, cfg) for _ in range(pool)]
    done = 0
    acc = 0.0
    while done < n:
        st = states[done % len(states)].clone()
        post, summ, _ = simulate_action_phase_rs(st, cfg, safe=False)
        acc += _score(post, summ)
        done += 1
    return done, acc


def _eval_chunk(args):
    cfg_path, chunk = args
    from compiled_core import simulate_action_phase_rs as sim
    from config_sim import SimConfig
    cfg = SimConfig(cfg_path)
    out = []
    for st in chunk:
        post, summ, _ = sim(st, cfg, safe=True)
        out.append(_score(post, summ))
    return out


def bulk_run_process(total, workers, cfg_path=str(ROOT / "configs" / "competition.json"), pool=40):
    per = total // workers
    rem = total - per * workers
    tasks = [(per + (1 if i < rem else 0), 10_000 + i, cfg_path, pool) for i in range(workers)]
    t0 = time.time()
    with ProcessPoolExecutor(max_workers=workers) as ex:
        results = list(ex.map(_worker, tasks))
    dt = time.time() - t0
    done = sum(r[0] for r in results)
    return done, dt


def bulk_run_batch(total, workers, cfg_path=str(ROOT / "configs" / "competition.json"),
                   pool=256, batch_size=512):
    """In-process Rayon batch path. Reuses pre-action states without Python State.clone() cost."""
    import os
    os.environ.setdefault("RAYON_NUM_THREADS", str(max(1, int(workers))))
    from compiled_core import config_rows, load_core, marshal_state
    from config_sim import SimConfig
    import parity_bench
    core = load_core()
    if core is None or not hasattr(core, "simulate_batch"):
        return bulk_run_process(total, workers, cfg_path, pool)
    cfg = SimConfig(cfg_path)
    cfgrows = config_rows(cfg)
    rng = random.Random(10_000)
    states = [parity_bench._rand_state(rng, cfg) for _ in range(max(1, pool))]
    payloads = []
    for st in states:
        structs, mobiles, players = marshal_state(st)
        payloads.append((structs, mobiles, players, int(st.turn)))
    done = 0
    acc = 0.0
    t0 = time.time()
    while done < total:
        n = min(batch_size, total - done)
        chunk = [payloads[(done + i) % len(payloads)] for i in range(n)]
        for raw in core.simulate_batch(chunk, cfgrows, 200, False):
            acc += _score_raw(raw)
        done += n
    dt = time.time() - t0
    return done, dt


def bulk_run_summary(total, workers, cfg_path=str(ROOT / "configs" / "competition.json"),
                     pool=256, batch_size=512):
    """In-process Rust summary-kernel path: no full post-state return across PyO3."""
    import os
    os.environ.setdefault("RAYON_NUM_THREADS", str(max(1, int(workers))))
    from compiled_core import config_rows, load_core, marshal_state
    from config_sim import SimConfig
    import parity_bench
    core = load_core()
    if core is None or not hasattr(core, "simulate_batch_summary"):
        return bulk_run_batch(total, workers, cfg_path, pool, batch_size)
    cfg = SimConfig(cfg_path)
    cfgrows = config_rows(cfg)
    rng = random.Random(10_000)
    states = [parity_bench._rand_state(rng, cfg) for _ in range(max(1, pool))]
    payloads = []
    for st in states:
        structs, mobiles, players = marshal_state(st)
        payloads.append((structs, mobiles, players, int(st.turn)))
    done = 0
    acc = 0.0
    t0 = time.time()
    while done < total:
        n = min(batch_size, total - done)
        chunk = [payloads[(done + i) % len(payloads)] for i in range(n)]
        for row in core.simulate_batch_summary(chunk, cfgrows, 200):
            acc += _score_summary(row)
        done += n
    dt = time.time() - t0
    return done, dt


def bulk_run(total, workers, cfg_path=str(ROOT / "configs" / "competition.json"), pool=256,
             batch_size=512, mode="batch"):
    if mode == "process":
        return bulk_run_process(total, workers, cfg_path, pool)
    if mode == "summary":
        return bulk_run_summary(total, workers, cfg_path, pool, batch_size)
    return bulk_run_batch(total, workers, cfg_path, pool, batch_size)


def bulk_summarize(states, cfg_path, workers=None, batch_size=512):
    """Return compact numeric summaries for pre-action states using the Rust summary kernel."""
    import os
    workers = workers or max(1, (os.cpu_count() or 2) - 1)
    os.environ.setdefault("RAYON_NUM_THREADS", str(max(1, int(workers))))
    from compiled_core import simulate_action_phase_batch_summary_rs
    from config_sim import SimConfig
    cfg = SimConfig(cfg_path)
    out = []
    for i in range(0, len(states), batch_size):
        out.extend(simulate_action_phase_batch_summary_rs(states[i:i + batch_size], cfg, safe=True))
    return out


def bulk_evaluate(states, cfg_path, workers=None, batch_size=512, use_batch=True):
    """Parallel-sim a list of pre-action states → list of scores. The offline planner/optimizer API.
    (For same-state/many-plans, the caller applies plans then passes the resulting states here.)"""
    import os
    workers = workers or max(1, (os.cpu_count() or 2) - 1)
    os.environ.setdefault("RAYON_NUM_THREADS", str(max(1, int(workers))))
    if use_batch:
        from compiled_core import config_rows, load_core, marshal_state
        from config_sim import SimConfig
        core = load_core()
        if core is not None and hasattr(core, "simulate_batch"):
            cfg = SimConfig(cfg_path)
            cfgrows = config_rows(cfg)
            scored = []
            for i in range(0, len(states), batch_size):
                payload = []
                for st in states[i:i + batch_size]:
                    structs, mobiles, players = marshal_state(st)
                    payload.append((structs, mobiles, players, int(st.turn)))
                try:
                    if hasattr(core, "simulate_batch_summary"):
                        raw = core.simulate_batch_summary(payload, cfgrows, 200)
                        scored.extend(_score_summary(r) for r in raw)
                    else:
                        raw = core.simulate_batch(payload, cfgrows, 200, False)
                        scored.extend(_score_raw(r) for r in raw)
                except Exception:
                    from compiled_core import simulate_action_phase_batch_rs
                    chunk = states[i:i + batch_size]
                    for post, summ, _ in simulate_action_phase_batch_rs(chunk, cfg, safe=True):
                        scored.append(_score(post, summ))
            return scored

    from compiled_core import simulate_action_phase_rs  # noqa: F401  (ensures core loads)
    # chunk states across workers; each worker sims its chunk
    chunks = [states[i::workers] for i in range(workers)]

    with ProcessPoolExecutor(max_workers=workers) as ex:
        parts = list(ex.map(_eval_chunk, [(cfg_path, c) for c in chunks]))
    # reassemble in original order
    scored = [None] * len(states)
    for wi, part in enumerate(parts):
        for k, v in enumerate(part):
            scored[wi + k * workers] = v
    return scored


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=1_000_000, help="total rollouts")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--config", default=str(ROOT / "configs" / "competition.json"))
    ap.add_argument("--mode", choices=("batch", "process", "summary"), default="summary")
    ap.add_argument("--batch-size", type=int, default=512)
    ap.add_argument("--pool", type=int, default=256)
    args = ap.parse_args()
    from compiled_core import backend
    print(f"backend: {backend()}  |  mode: {args.mode}  |  "
          f"{args.n:,} rollouts on {args.workers} workers")
    done, dt = bulk_run(args.n, args.workers, args.config,
                        pool=args.pool, batch_size=args.batch_size, mode=args.mode)
    print(f"done: {done:,} rollouts in {dt:.1f}s  =  {done/dt:,.0f} sims/s aggregate "
          f"({done/dt/args.workers:,.0f}/core)")
    print(f"→ projected 1e7 at this rate: {1e7/(done/dt):.0f}s")


if __name__ == "__main__":
    main()
