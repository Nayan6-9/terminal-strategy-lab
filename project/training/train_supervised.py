"""Supervised warm-start: behavior-clone top-player replays.

    python train_supervised.py path/to/replays --epochs 10 --channels 48 --blocks 4

Produces checkpoints/supervised.pt; export with export_weights.py, then
rebuild rust-algo so the new weights are embedded.
"""

import argparse
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F
from torch.utils.data import DataLoader

from dataset import CHANNELS, SampleDataset, StreamingReplayDataset, load_replay_dir
from model import TerminalNet


def train(args):
    torch.manual_seed(args.seed)
    np.random.seed(args.seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(args.seed)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    print(f"device: {device}")
    if device == "cuda":
        torch.backends.cudnn.benchmark = True

    if args.stream:
        # Load-as-you-go: replays parse lazily (cached to .npz on first
        # touch) and stream through DataLoader workers. RAM stays flat no
        # matter how many replays you throw at it.
        files = sorted(Path(args.replays).rglob("*.replay"))
        if args.limit:
            files = files[: args.limit]
        val_files = files[args.val_every - 1 :: args.val_every] if args.val_every else []
        val_set = set(val_files)
        train_files = [f for f in files if f not in val_set]
        cache = Path(args.replays).parent / f"cache-c{CHANNELS}"
        print(f"streaming {len(train_files)} train / {len(val_files)} val replays")
        dl = DataLoader(
            StreamingReplayDataset(train_files, cache, winner_only=args.winner_only),
            batch_size=args.batch_size,
            num_workers=args.workers,
            pin_memory=(device == "cuda"),
            drop_last=True,
        )
        val_dl = (
            DataLoader(
                StreamingReplayDataset(val_files, cache, winner_only=args.winner_only),
                batch_size=args.batch_size,
            )
            if val_files
            else None
        )
    else:
        train_arrays, val_arrays = load_replay_dir(
            Path(args.replays),
            args.limit,
            val_every=args.val_every,
            winner_only=args.winner_only,
            workers=args.workers,
        )
        feats, actions, values, pol_w = train_arrays
        print(
            f"{len(actions):,} train samples ({int(pol_w.sum()):,} policy-weighted)",
            end="",
        )
        val_dl = None
        if val_arrays is not None:
            vf, va, vv, vw = val_arrays
            print(f", {len(va):,} val samples (every {args.val_every}th replay held out)")
            val_dl = DataLoader(
                SampleDataset(vf, va, vv, vw), batch_size=args.batch_size, shuffle=False
            )
        else:
            print()
        ds = SampleDataset(feats, actions, values, pol_w)
        dl = DataLoader(
            ds,
            batch_size=args.batch_size,
            shuffle=True,
            num_workers=args.workers,
            pin_memory=(device == "cuda"),
            drop_last=True,
        )

    start_epoch = 0
    resume_score = None
    if args.resume:
        resume = torch.load(args.resume, map_location="cpu", weights_only=False)
        model = TerminalNet(**resume.get("hparams", {}))
        model.load_state_dict(resume["model"], strict=False)
        start_epoch = int(resume.get("epoch", -1)) + 1
        resume_score = resume.get("val_score")
        print(f"resumed {args.resume} at epoch {start_epoch}")
    else:
        model = TerminalNet(channels=args.channels, blocks=args.blocks)
    model = model.to(device)
    opt = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=1e-4)
    try:
        steps_per_epoch = len(dl)
    except TypeError:
        # IterableDataset (--stream): estimate ~530 samples per replay.
        steps_per_epoch = max(1, len(train_files) * 530 // args.batch_size)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(
        opt, T_max=args.epochs * max(1, steps_per_epoch)
    )
    scaler = torch.amp.GradScaler(enabled=(device == "cuda"))

    step = 0
    if resume_score is not None:
        train._best = resume_score
    for local_epoch in range(args.epochs):
        epoch = start_epoch + local_epoch
        model.train()
        running_p, running_v, running_acc = 0.0, 0.0, 0.0
        seen, seen_w = 0, 0.0
        for x, a, v, w in dl:
            x = x.to(device, non_blocking=True)
            a = a.to(device, non_blocking=True)
            v = v.to(device, non_blocking=True).float()
            w = w.to(device, non_blocking=True).float()
            # Optional tactical reweighting for sparse mobile-unit labels.
            # This changes only imitation emphasis; opponent identity is not
            # an input and validation remains on the natural distribution.
            train_w = w
            if args.demolisher_boost != 1.0 or args.interceptor_boost != 1.0:
                train_w = w.clone()
                plane = a // (28 * 28)
                train_w[plane == 4] *= args.demolisher_boost
                train_w[plane == 5] *= args.interceptor_boost

            with torch.amp.autocast(device_type=device, enabled=(device == "cuda")):
                policy, value, _q = model(x)
                # Policy: per-sample weighted (0 for the losing seat under
                # --winner-only). Value: ALL samples -- the value head must
                # see losing positions.
                ce = F.cross_entropy(policy, a, reduction="none")
                loss_p = (ce * train_w).sum() / train_w.sum().clamp(min=1.0)
                loss_v = F.mse_loss(value, v)
                loss = loss_p + args.value_weight * loss_v

            opt.zero_grad(set_to_none=True)
            scaler.scale(loss).backward()
            scaler.step(opt)
            scaler.update()
            sched.step()

            with torch.no_grad():
                wsum = train_w.sum().item()
                running_p += loss_p.item() * wsum
                running_v += loss_v.item() * len(a)
                running_acc += ((policy.argmax(1) == a).float() * train_w).sum().item()
                seen += len(a)
                seen_w += wsum
            step += 1
            if step % 200 == 0:
                print(
                    f"epoch {epoch} step {step}: policy {running_p/max(seen_w,1):.4f} "
                    f"value {running_v/seen:.4f} top1 {running_acc/max(seen_w,1):.3f}"
                )

        msg = (
            f"== epoch {epoch}: policy {running_p/max(seen_w,1):.4f} "
            f"value {running_v/seen:.4f} top1 {running_acc/max(seen_w,1):.3f}"
        )

        # Validation: track value MSE — it overfits far sooner than the
        # policy (one effective outcome label per game) and a delusional
        # value head is worse for MCTS than a slightly stale policy.
        val_score = None
        if val_dl is not None:
            model.eval()
            vp, vv_loss, vacc = 0.0, 0.0, 0.0
            vn, vn_w = 0, 0.0
            with torch.no_grad():
                for x, a, v, w in val_dl:
                    x = x.to(device)
                    a = a.to(device)
                    v = v.to(device).float()
                    w = w.to(device).float()
                    policy, value, _q = model(x)
                    ce = F.cross_entropy(policy, a, reduction="none")
                    vp += (ce * w).sum().item()
                    vv_loss += F.mse_loss(value, v, reduction="sum").item()
                    vacc += ((policy.argmax(1) == a).float() * w).sum().item()
                    vn += len(a)
                    vn_w += w.sum().item()
            vn_w = max(vn_w, 1.0)
            val_score = vp / vn_w + args.value_weight * (vv_loss / vn)
            msg += (
                f" | VAL policy {vp/vn_w:.4f} value {vv_loss/vn:.4f} top1 {vacc/vn_w:.3f}"
            )
        print(msg)

        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        is_best = val_score is None or val_score <= getattr(train, "_best", float("inf"))
        if val_score is not None and is_best:
            train._best = val_score
        ckpt = {
            "model": model.state_dict(),
            "hparams": {
                "channels": args.channels,
                "blocks": args.blocks,
                "value_hidden": model.value_hidden,
            },
            "epoch": epoch,
            "val_score": val_score,
        }
        torch.save(ckpt, out.with_suffix(".last.pt"))
        if is_best:
            torch.save(ckpt, out)
            print(f"saved {out} (best)" if val_score is not None else f"saved {out}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("replays", help="directory containing .replay files")
    ap.add_argument("--epochs", type=int, default=10)
    ap.add_argument("--batch-size", type=int, default=512)
    ap.add_argument("--lr", type=float, default=3e-4)
    ap.add_argument("--value-weight", type=float, default=1.0)
    ap.add_argument("--channels", type=int, default=48)
    ap.add_argument("--blocks", type=int, default=4)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--limit", type=int, default=None, help="max replay files")
    ap.add_argument("--val-every", type=int, default=8,
                    help="hold out every Nth replay for validation (0 = off)")
    ap.add_argument("--winner-only", action="store_true",
                    help="behavior-clone only the winning seat of each replay")
    ap.add_argument("--stream", action="store_true",
                    help="stream replays lazily instead of loading all into RAM "
                         "(use for large replay sets; caches parses to data/cache)")
    ap.add_argument("--out", default="checkpoints/supervised.pt")
    ap.add_argument("--resume", default=None,
                    help="resume model weights from a prior checkpoint; useful when "
                         "short GPU jobs are preempted between epochs")
    ap.add_argument("--seed", type=int, default=1337)
    ap.add_argument("--demolisher-boost", type=float, default=1.0,
                    help="training-only multiplier for demolisher policy labels")
    ap.add_argument("--interceptor-boost", type=float, default=1.0,
                    help="training-only multiplier for interceptor policy labels")
    train(ap.parse_args())


if __name__ == "__main__":
    main()
