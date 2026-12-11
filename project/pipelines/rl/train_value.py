"""Train a small, CPU-cheap value net on self-play data — the learned oracle for SoG/search.

Pipeline: selfplay.py -> extract.py (jsonl) -> [this] -> value_net.pt, consumed by strat_zoo/sog/'s
CVPN-lite. Small MLP so inference is sub-ms inside the 15s turn budget. Heavy runs go to the cluster
(pipelines/rl/rl.sbatch); this smoke-trains locally too.

EA-SEED lesson: per-config models don't transfer -> train one net per config (or on the config
distribution). MimicBot lesson: bootstrap from imitation of a strong agent (feed search_v8_l00_hard5
self-play into extract.py first).

Usage:
  python3 pipelines/rl/train_value.py --data results/selfplay_data.jsonl --out results/value_net.pt --epochs 20
"""
from __future__ import annotations
import sys, json, argparse
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipelines" / "rl"))
from features import featurize, label_value, FEAT_DIM  # noqa: E402

import torch
import torch.nn as nn


class ValueNet(nn.Module):
    def __init__(self, d_in=FEAT_DIM, h=256):
        super().__init__()
        self.net = nn.Sequential(
            nn.Linear(d_in, h), nn.ReLU(),
            nn.Linear(h, h // 2), nn.ReLU(),
            nn.Linear(h // 2, 1),
        )

    def forward(self, x):
        return self.net(x).squeeze(-1)   # logit; sigmoid = P(win)


def load(data_path):
    X, y = [], []
    for line in open(data_path):
        line = line.strip()
        if not line:
            continue
        rec = json.loads(line)
        X.append(featurize(rec)); y.append(label_value(rec))
    return np.stack(X), np.array(y, dtype=np.float32)


def main():
    ap = argparse.ArgumentParser(description="Train the self-play value net")
    ap.add_argument("--data", default="results/selfplay_data.jsonl")
    ap.add_argument("--out", default="results/value_net.pt")
    ap.add_argument("--epochs", type=int, default=20)
    ap.add_argument("--bs", type=int, default=256)
    ap.add_argument("--lr", type=float, default=1e-3)
    a = ap.parse_args()

    dev = "cuda" if torch.cuda.is_available() else "cpu"
    X, y = load(ROOT / a.data)
    print(f"data: {X.shape[0]} samples, dim {X.shape[1]}, win-rate {y.mean():.3f}, device {dev}", flush=True)
    n = X.shape[0]
    idx = np.random.RandomState(0).permutation(n)
    cut = max(1, int(0.85 * n))
    tr, va = idx[:cut], idx[cut:]
    Xt = torch.tensor(X[tr], device=dev); yt = torch.tensor(y[tr], device=dev)
    Xv = torch.tensor(X[va], device=dev); yv = torch.tensor(y[va], device=dev)

    net = ValueNet().to(dev)
    opt = torch.optim.Adam(net.parameters(), lr=a.lr)
    lossf = nn.BCEWithLogitsLoss()
    for ep in range(a.epochs):
        net.train()
        perm = torch.randperm(Xt.shape[0], device=dev)
        for i in range(0, Xt.shape[0], a.bs):
            b = perm[i:i + a.bs]
            opt.zero_grad()
            loss = lossf(net(Xt[b]), yt[b]); loss.backward(); opt.step()
        if ep % 5 == 0 or ep == a.epochs - 1:
            net.eval()
            with torch.no_grad():
                if Xv.shape[0]:
                    acc = ((torch.sigmoid(net(Xv)) > 0.5).float() == yv).float().mean().item()
                else:
                    acc = float("nan")
            print(f"  ep{ep}: train_loss {loss.item():.3f}  val_acc {acc:.3f}", flush=True)

    out = ROOT / a.out
    out.parent.mkdir(parents=True, exist_ok=True)
    torch.save({"state_dict": net.state_dict(), "feat_dim": FEAT_DIM}, out)
    print(f"saved value net -> {a.out}  (CPU-cheap; load in the SoG CVPN oracle)")


if __name__ == "__main__":
    main()
