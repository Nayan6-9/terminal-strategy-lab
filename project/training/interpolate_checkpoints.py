"""Interpolate a tuned checkpoint with a protected base checkpoint.

This is a deliberately simple anti-forgetting experiment: ``alpha=0`` is the
base and ``alpha=1`` is the tuned model.  It is useful when a full replay
fine-tune learns new opponents but erases behavior against older gates.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import torch


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("base", type=Path)
    ap.add_argument("tuned", type=Path)
    ap.add_argument("--alpha", type=float, required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    if not 0.0 <= args.alpha <= 1.0:
        ap.error("--alpha must be in [0, 1]")

    base = torch.load(args.base, map_location="cpu", weights_only=False)
    tuned = torch.load(args.tuned, map_location="cpu", weights_only=False)
    bstate = base["model"]
    tstate = tuned["model"]
    if bstate.keys() != tstate.keys():
        missing = sorted(set(bstate) ^ set(tstate))
        raise SystemExit(f"checkpoint parameter sets differ: {missing}")

    alpha = args.alpha
    merged = {}
    for key, bvalue in bstate.items():
        tvalue = tstate[key]
        if bvalue.shape != tvalue.shape:
            raise SystemExit(f"shape mismatch for {key}: {bvalue.shape} != {tvalue.shape}")
        if torch.is_floating_point(bvalue):
            merged[key] = bvalue.mul(1.0 - alpha).add(tvalue, alpha=alpha)
        else:
            merged[key] = bvalue.clone()

    out = {
        "model": merged,
        "hparams": base.get("hparams", tuned.get("hparams", {})),
        "epoch": -1,
        "val_score": None,
        "interpolation": {
            "base": str(args.base),
            "tuned": str(args.tuned),
            "alpha": alpha,
        },
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    torch.save(out, args.out)
    print(f"saved {args.out}: {(1.0 - alpha):.3f} base + {alpha:.3f} tuned")


if __name__ == "__main__":
    main()
