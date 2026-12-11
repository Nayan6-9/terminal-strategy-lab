"""Expert-iteration loop with selectable opponents:

  1. play N games with the current weights (Rust MCTS, parallel processes)
     against `--opponent` (self | starter | rush | heuristic | mixed | league),
  2. optionally mix in behavior-cloning samples from top-ladder replays
     (--replay-mix) so scripted-opponent stages don't erase the BC prior,
  3. train on the buffer, export new weights, evaluate vs the starter bot,
     repeat -- optionally stopping early once a win-rate gate is reached.

    python selfplay.py --opponent mixed --replay-mix 0.5 --eval-games 16
    python selfplay.py --opponent self --iters 30

Run via pipeline.py for the full BC -> vs-scripted -> self-play curriculum.
Starts from --checkpoint (checkpoints/supervised.pt by default) if present.
"""

import argparse
import json
import multiprocessing as mp
import time
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F
from torch.utils.data import DataLoader

from dataset import (
    QDataset,
    SampleDataset,
    load_replay_dir,
    q_arrays_from_samples,
    samples_to_arrays,
)
from export_weights import export
from model import TerminalNet

ROOT = Path(__file__).resolve().parent
CONFIG_JSON = (ROOT.parent / "game-configs.json").read_text(encoding="utf-8")

# Scripted-opponent rotation for --opponent mixed: the starter (the actual
# local-eval opponent), a mindless rusher (teaches that open boards die),
# and netless heuristic MCTS (a noisier all-rounder).
MIXED_CYCLE = ["starter", "rush", "heuristic"]
# Population training: a frozen ancestor prevents forgetting and cycles are
# broken by self-play plus qualitatively different scripted strategies.  No
# opponent identity is exposed to the model or the deployed bot.
# Give the frozen champion two seats per cycle: direct pressure against the
# promotion target, while self-play and three qualitatively different scripts
# still make a narrow one-opponent exploit an unattractive solution.
LEAGUE_CYCLE = ["reference", "self", "starter", "reference", "rush", "heuristic"]


def play_one(job):
    import terminal_rs  # imported per-process

    (weights, reference_weights, budget_ms, seed, max_turns, opponent,
     root_noise, max_depth, use_q, net_imagines, bank_wave_turns,
     policy_draw_weight, policy_loss_weight) = job
    if opponent == "reference" and reference_weights is None:
        raise ValueError("reference opponent requested without reference weights")
    samples = terminal_rs.selfplay_game(
        CONFIG_JSON,
        weights,
        budget_ms=budget_ms,
        seed=seed,
        max_turns=max_turns,
        root_noise=root_noise,
        opponent=None if opponent in ("self", "reference") else opponent,
        max_depth=max_depth,
        use_q=use_q,
        net_imagines=net_imagines,
        bank_wave_turns=bank_wave_turns,
        reference_weights=reference_weights if opponent == "reference" else None,
    )
    if samples["count"] == 0:
        return None
    f, a, v, _w = samples_to_arrays(samples)
    # Expert iteration should imitate search decisions that proved
    # successful, not clone both sides of a loss at equal strength. Keep a
    # small loser weight for coverage; the value head still sees everything.
    result_p0 = float(samples["result_p0"])
    players = np.frombuffer(samples["players"], dtype=np.uint8)
    sample_outcomes = np.where(players == 0, result_p0, -result_p0)
    policy_w = np.where(
        sample_outcomes > 0,
        1.0,
        np.where(sample_outcomes < 0, policy_loss_weight, policy_draw_weight),
    ).astype(np.float32)
    q = q_arrays_from_samples(samples)  # (qf, qv) or None
    return f, a, v, policy_w, float(samples["net_result"]), q


def opponent_for_game(mode: str, i: int) -> str:
    if mode == "mixed":
        return MIXED_CYCLE[i % len(MIXED_CYCLE)]
    if mode == "league":
        return LEAGUE_CYCLE[i % len(LEAGUE_CYCLE)]
    return mode


def generate_games(weights, n_games, budget_ms, procs, seed0, opponent,
                   root_noise=0.25, max_depth=1, use_q=True, net_imagines="mixed",
                   bank_wave_turns=2, reference_weights=None, max_turns=100,
                   policy_draw_weight=0.25, policy_loss_weight=0.05):
    jobs = [
        (weights, reference_weights, budget_ms, seed0 + i, max_turns,
         opponent_for_game(opponent, i), root_noise, max_depth, use_q,
         net_imagines, bank_wave_turns, policy_draw_weight, policy_loss_weight)
        for i in range(n_games)
    ]
    results = []
    with mp.Pool(procs) as pool:
        for r in pool.imap_unordered(play_one, jobs):
            if r is not None:
                results.append(r)
    if not results:
        raise RuntimeError("all games failed to produce samples")
    feats = np.concatenate([r[0] for r in results])
    actions = np.concatenate([r[1] for r in results])
    values = np.concatenate([r[2] for r in results])
    policy_w = np.concatenate([r[3] for r in results])
    net_results = [r[4] for r in results]
    q_parts = [r[5] for r in results if r[5] is not None]
    if q_parts:
        q_feats = np.concatenate([q[0] for q in q_parts])
        q_values = np.concatenate([q[1] for q in q_parts])
    else:
        q_feats, q_values = None, None
    return feats, actions, values, policy_w, net_results, q_feats, q_values


def evaluate_vs(weights, opponent, n_games, budget_ms, procs, seed0=900_000,
                max_depth=1, use_q=True, net_imagines="mixed", bank_wave_turns=2):
    """Win rate of the current weights vs a scripted opponent (no root
    noise; draws count half). Deployment-faithful: the net imagines the SAME
    opponent the shipped bot does (net_imagines, default 'mixed'), so the
    number reflects real strength. This is the pipeline's progress gate."""
    jobs = [
        (weights, None, budget_ms, seed0 + i, 100, opponent, 0.0, max_depth, use_q,
         net_imagines, bank_wave_turns, 0.25, 0.05)
        for i in range(n_games)
    ]
    score = 0.0
    with mp.Pool(procs) as pool:
        for r in pool.imap_unordered(play_one, jobs):
            if r is None:
                continue
            score += (r[4] + 1.0) / 2.0  # -1/0/+1 -> 0/0.5/1
    return score / n_games


def train_on_arrays(model, device, opt, scaler, feats, actions, values, policy_w,
                    q_feats, q_values, epochs, batch_size):
    """Runs `epochs` passes over the given samples using a PERSISTENT
    optimizer/scaler (kept across chunks and iterations, so Adam moment
    estimates and the LR aren't reset every call). Trains the policy+value
    heads on the main stream and the candidate-value (Q) head on its own
    stream (both backprop through the shared trunk)."""
    if len(actions) < batch_size:
        return  # too small to form a batch; skip (streaming leftover)
    ds = SampleDataset(feats, actions, values, policy_w)
    dl = DataLoader(ds, batch_size=batch_size, shuffle=True, drop_last=True,
                    pin_memory=(device == "cuda"))
    q_dl = None
    if q_feats is not None and len(q_feats) >= batch_size:
        q_dl = DataLoader(QDataset(q_feats, q_values), batch_size=batch_size,
                          shuffle=True, drop_last=True, pin_memory=(device == "cuda"))
    model.train()
    for _ in range(epochs):
        for x, a, v, w in dl:
            x = x.to(device, non_blocking=True)
            a = a.to(device, non_blocking=True)
            v = v.to(device, non_blocking=True).float()
            w = w.to(device, non_blocking=True).float()
            with torch.amp.autocast(device_type=device, enabled=(device == "cuda")):
                policy, value, _q = model(x)
                # Weighted policy CE (0 for held-out seats, e.g. losing side
                # of winner-only replay samples); value trains on everything.
                ce = F.cross_entropy(policy, a, reduction="none")
                loss = (ce * w).sum() / w.sum().clamp(min=1.0) + F.mse_loss(value, v)
            opt.zero_grad(set_to_none=True)
            scaler.scale(loss).backward()
            scaler.step(opt)
            scaler.update()

        if q_dl is not None:
            for qx, qt in q_dl:
                qx = qx.to(device, non_blocking=True)
                qt = qt.to(device, non_blocking=True).float()
                with torch.amp.autocast(device_type=device, enabled=(device == "cuda")):
                    _p, _v, q = model(qx)
                    q_loss = F.mse_loss(q, qt)
                opt.zero_grad(set_to_none=True)
                scaler.scale(q_loss).backward()
                scaler.step(opt)
                scaler.update()


def _mix_replay(f, a, v, w, replay_pool, ratio, rng, emp_interceptor_boost=1.0):
    """Appends `ratio`*len BC replay samples (anti-forgetting).

    EMP and Scrambler/interceptor labels are sparse in top-replay BC data.
    A boost applies only to those replay labels, never to a named opponent or
    to a live-match feature.
    """
    if replay_pool is None or ratio <= 0:
        return f, a, v, w
    rf, ra, rv, rw = replay_pool
    k = min(int(ratio * len(a)), len(ra))
    if k <= 0:
        return f, a, v, w
    pick = rng.choice(len(ra), size=k, replace=False)
    replay_w = rw[pick].copy()
    if emp_interceptor_boost > 1.0:
        # Policy planes 4 and 5 are EMP/demolisher and
        # Scrambler/interceptor; see search/actions.rs.
        plane = ra[pick] // 784
        replay_w[(plane == 4) | (plane == 5)] *= emp_interceptor_boost
    return (
        np.concatenate([f, rf[pick]]),
        np.concatenate([a, ra[pick]]),
        np.concatenate([v, rv[pick]]),
        np.concatenate([w, replay_w]),
    )


def stream_generate_and_train(model, device, opt, scaler, weights, args,
                              seed0, replay_pool, rng, reference_weights):
    """Streams games from a worker pool and trains as they arrive, so the CPU
    workers keep generating while the (GPU) trainer digests completed games
    instead of idling behind a barrier. Weights are held fixed for the whole
    call -- workers run slightly off-policy, which is fine for this. Returns
    the list of net_results (for the generation win-rate)."""
    jobs = [
        (weights, reference_weights, args.budget_ms, seed0 + i, args.max_turns,
         opponent_for_game(args.opponent, i), 0.25, args.max_depth,
         not args.no_q, args.net_imagines, args.bank_wave_turns,
         args.policy_draw_weight, args.policy_loss_weight)
        for i in range(args.games_per_iter)
    ]
    # Flush by accumulated sample count (not game count) so every chunk has
    # enough samples for full batches regardless of --procs.
    flush_samples = max(4 * args.batch_size, 2048)
    net_results = []
    pend_f, pend_a, pend_v, pend_w, pend_qf, pend_qv = [], [], [], [], [], []
    pend_n = 0

    def flush():
        nonlocal pend_n
        if not pend_f:
            return
        f = np.concatenate(pend_f)
        a = np.concatenate(pend_a)
        v = np.concatenate(pend_v)
        w = np.concatenate(pend_w)
        qf = np.concatenate(pend_qf) if pend_qf else None
        qv = np.concatenate(pend_qv) if pend_qv else None
        f, a, v, w = _mix_replay(
            f, a, v, w, replay_pool, args.replay_mix, rng,
            args.emp_interceptor_replay_boost,
        )
        train_on_arrays(model, device, opt, scaler, f, a, v, w, qf, qv,
                        args.epochs, args.batch_size)
        pend_f.clear(); pend_a.clear(); pend_v.clear(); pend_w.clear()
        pend_qf.clear(); pend_qv.clear()
        pend_n = 0

    with mp.Pool(args.procs) as pool:
        for r in pool.imap_unordered(play_one, jobs):
            if r is None:
                continue
            f, a, v, w, nr, q = r
            net_results.append(nr)
            pend_f.append(f); pend_a.append(a); pend_v.append(v); pend_w.append(w)
            pend_n += len(a)
            if q is not None:
                pend_qf.append(q[0]); pend_qv.append(q[1])
            if pend_n >= flush_samples:
                flush()
    flush()  # leftover
    return net_results


def load_replay_pool(replay_dir: Path, limit, winner_only=True):
    """BC samples from top-ladder replays, mixed into scripted-opponent
    iterations so the net doesn't catastrophically forget the human prior
    while it learns to beat scripted bots."""
    train, _ = load_replay_dir(replay_dir, limit=limit, val_every=0, winner_only=winner_only)
    f, a, v, w = train
    print(f"replay pool: {len(a):,} samples from {replay_dir}")
    return f, a, v, w


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--iters", type=int, default=20)
    ap.add_argument("--games-per-iter", type=int, default=200)
    ap.add_argument("--seed-base", type=int, default=1,
                    help="first self-play seed (set per experiment restart)")
    ap.add_argument("--budget-ms", type=int, default=2000,
                    help="ms/move; candidate search needs ~1s+ mid-game "
                         "(one full turn sim per simulation)")
    ap.add_argument("--max-turns", type=int, default=100,
                    help="maximum turns for training generation only; promotion "
                         "evaluation remains full-length")
    ap.add_argument("--sync", action="store_true",
                    help="disable streaming overlap: generate ALL games, then "
                         "train (simpler, slower; useful for debugging)")
    ap.add_argument("--max-depth", type=int, default=1,
                    help="candidate-search lookahead depth in our turns "
                         "(1 = flat one-ply bandit; >1 = multi-turn MCTS-style "
                         "lookahead, much slower)")
    ap.add_argument("--no-q", action="store_true",
                    help="disable the Q-head in the search prior AND skip "
                         "emitting/training Q data (the no-Q A/B arm)")
    ap.add_argument("--net-imagines", default="mixed",
                    choices=["mixed", "meta", "starter", "rush", "netsample", "match"],
                    help="what the net's search imagines the opponent will do "
                         "(MUST match the deployed bot for transfer). "
                         "'mixed' = a distribution of foes, robust for an "
                         "unknown-opponent contest (default); 'starter' = a "
                         "competent attacker+defender; 'rush' = all-in "
                         "attacker; 'netsample' = a copy of our own policy "
                         "(only once strong); 'match' = best-response to the "
                         "scripted foe (does NOT transfer to deployment)")
    ap.add_argument("--bank-wave-turns", type=int, default=2,
                    help="turns in a banking candidate's rollout: hold for "
                         "(n-1) turns then all-in (2 = bank one turn, wave "
                         "next). Higher values value longer MP saves.")
    ap.add_argument("--procs", type=int, default=max(1, mp.cpu_count() - 2))
    ap.add_argument("--epochs", type=int, default=2)
    ap.add_argument("--batch-size", type=int, default=512)
    ap.add_argument("--lr", type=float, default=1e-4)
    ap.add_argument("--policy-draw-weight", type=float, default=0.25,
                    help="policy-loss weight for actions from drawn games; "
                         "the value head still trains on every sample")
    ap.add_argument("--policy-loss-weight", type=float, default=0.05,
                    help="policy-loss weight for actions from the losing seat; "
                         "small but non-zero preserves action coverage")
    ap.add_argument("--opponent", default="self",
                    choices=["self", "starter", "rush", "heuristic", "mixed",
                             "reference", "league"],
                    help="who the net plays against during generation")
    ap.add_argument("--reference-weights", default=None,
                    help="frozen Rust weight binary used by --opponent reference/league")
    ap.add_argument("--replay-dir", default=str(ROOT / "data/replays"),
                    help="top-ladder replays for --replay-mix")
    ap.add_argument("--replay-mix", type=float, default=0.0,
                    help="ratio of BC replay samples mixed into each "
                         "iteration's training set (e.g. 0.5 = one replay "
                         "sample per two fresh samples)")
    ap.add_argument("--emp-interceptor-replay-boost", type=float, default=1.0,
                    help="policy-loss multiplier for EMP/Scrambler labels in "
                         "the replay portion of a batch (default: 1 = off)")
    ap.add_argument("--replay-limit", type=int, default=300,
                    help="max replay files for the mix pool")
    ap.add_argument("--eval-games", type=int, default=0,
                    help="after each iteration, play N no-noise games vs "
                         "--eval-opponent and log the win rate")
    ap.add_argument("--eval-opponent", default="starter",
                    choices=["starter", "rush", "heuristic"])
    ap.add_argument("--stop-at-winrate", type=float, default=None,
                    help="stop early once the eval win rate reaches this "
                         "for 2 consecutive iterations")
    ap.add_argument("--checkpoint", default="checkpoints/supervised.pt",
                    help="warm-start checkpoint")
    ap.add_argument("--out-checkpoint", default="checkpoints/selfplay.pt",
                    help="final (and per-iteration latest) checkpoint path")
    ap.add_argument("--work-weights", default=None,
                    help="temporary exported weight file used by generators/eval; "
                         "set this for isolated experiments so checkpoints/current.bin "
                         "is never overwritten")
    ap.add_argument("--log", default=None,
                    help="optional explicit JSONL results path for an isolated experiment")
    ap.add_argument("--tag", default=None,
                    help="label for per-iteration snapshots and the log "
                         "file (defaults to --opponent)")
    ap.add_argument("--export-bot", action="store_true",
                    help="on completion, export weights into "
                         "rust-algo/crates/nn/weights.bin")
    args = ap.parse_args()
    tag = args.tag or args.opponent
    reference_weights = None
    if args.reference_weights:
        reference_weights = Path(args.reference_weights).read_bytes()
    if args.opponent in ("reference", "league") and reference_weights is None:
        ap.error("--opponent reference/league requires --reference-weights")

    device = "cuda" if torch.cuda.is_available() else "cpu"
    ckpt_path = Path(args.checkpoint)
    if ckpt_path.exists():
        ckpt = torch.load(ckpt_path, map_location="cpu", weights_only=False)
        model = TerminalNet(**ckpt.get("hparams", {}))
        # strict=False: pre-Q-head (TNW1-era) checkpoints lack q_* keys; the
        # Q-head then starts fresh and trains from self-play/scripted data.
        missing, _ = model.load_state_dict(ckpt["model"], strict=False)
        if missing:
            print(f"resumed from {ckpt_path} (fresh Q-head: {len(missing)} new params)")
        else:
            print(f"resumed from {ckpt_path}")
    else:
        model = TerminalNet()
        print("starting from scratch (first iteration uses heuristic MCTS)")
    model.to(device)

    replay_pool = None
    if args.replay_mix > 0:
        replay_pool = load_replay_pool(Path(args.replay_dir), args.replay_limit)
    rng = np.random.default_rng(0)

    ckpt_dir = ROOT / "checkpoints"
    ckpt_dir.mkdir(exist_ok=True)
    weights_path = Path(args.work_weights) if args.work_weights else ckpt_dir / "current.bin"
    weights_path.parent.mkdir(parents=True, exist_ok=True)
    export(model.cpu(), weights_path)
    model.to(device)
    log_path = Path(args.log) if args.log else ckpt_dir / f"selfplay_log_{tag}.jsonl"
    log_path.parent.mkdir(parents=True, exist_ok=True)

    def save(path: Path):
        torch.save(
            {"model": model.state_dict(),
             "hparams": {"channels": model.channels, "blocks": model.blocks,
                         "value_hidden": model.value_hidden}},
            path,
        )

    # Persistent optimizer/scaler: kept across iterations so Adam state and
    # the LR schedule aren't reset every iteration.
    opt = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=1e-4)
    scaler = torch.amp.GradScaler(enabled=(device == "cuda"))

    win_streak = 0
    for it in range(args.iters):
        t0 = time.time()
        weights = weights_path.read_bytes()
        mode = "sync" if args.sync else "streaming"
        print(f"iter {it}: {args.games_per_iter} games vs {args.opponent} ({mode}) ...")
        if args.sync:
            feats, actions, values, policy_w, net_results, qf, qv = generate_games(
                weights, args.games_per_iter, args.budget_ms, args.procs,
                seed0=args.seed_base + it * 100_000, opponent=args.opponent,
                max_depth=args.max_depth, use_q=not args.no_q,
                net_imagines=args.net_imagines,
                bank_wave_turns=args.bank_wave_turns,
                reference_weights=reference_weights,
                max_turns=args.max_turns,
                policy_draw_weight=args.policy_draw_weight,
                policy_loss_weight=args.policy_loss_weight,
            )
            f, a, v = feats, actions, values
            w = policy_w
            f, a, v, w = _mix_replay(
                f, a, v, w, replay_pool, args.replay_mix, rng,
                args.emp_interceptor_replay_boost,
            )
            train_on_arrays(model, device, opt, scaler, f, a, v, w, qf, qv,
                            args.epochs, args.batch_size)
        else:
            # Streaming: workers keep generating while we train on completed
            # games (weights fixed for the iteration -- workers run slightly
            # off-policy, which is fine).
            net_results = stream_generate_and_train(
                model, device, opt, scaler, weights, args,
                seed0=args.seed_base + it * 100_000,
                replay_pool=replay_pool, rng=rng,
                reference_weights=reference_weights,
            )
        gen_winrate = float(np.mean([(r + 1.0) / 2.0 for r in net_results])) if net_results else 0.0
        print(f"iter {it}: trained on {len(net_results)} games "
              f"(gen winrate {gen_winrate:.2f})")

        save(ckpt_dir / f"selfplay_{tag}_{it:03d}.pt")
        save(Path(args.out_checkpoint))
        export(model.cpu(), weights_path)
        model.to(device)

        eval_winrate = None
        if args.eval_games > 0:
            eval_winrate = evaluate_vs(
                weights_path.read_bytes(), args.eval_opponent,
                args.eval_games, args.budget_ms, args.procs,
                seed0=900_000 + it, max_depth=args.max_depth, use_q=not args.no_q,
                net_imagines=args.net_imagines, bank_wave_turns=args.bank_wave_turns,
            )
            print(f"iter {it}: eval vs {args.eval_opponent}: {eval_winrate:.2f}")

        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({
                "iter": it, "opponent": args.opponent,
                "gen_winrate": gen_winrate, "eval_winrate": eval_winrate,
                "games": len(net_results), "seconds": round(time.time() - t0, 1),
                "seed_base": args.seed_base,
            }) + "\n")

        if args.stop_at_winrate is not None and eval_winrate is not None:
            win_streak = win_streak + 1 if eval_winrate >= args.stop_at_winrate else 0
            if win_streak >= 2:
                print(f"win-rate gate {args.stop_at_winrate} held for 2 iters; stopping")
                break

    save(Path(args.out_checkpoint))
    if args.export_bot:
        export(model.cpu(), ROOT.parent / "rust-algo/crates/nn/weights.bin")
        print("exported final weights into rust-algo -- rebuild to embed them")


if __name__ == "__main__":
    main()
