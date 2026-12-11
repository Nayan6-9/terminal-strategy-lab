"""Expand a TerminalNet checkpoint by one input feature plane.

Used for the breach-heat upgrade (24 -> 25 channels). All existing learned
weights, including the Q head, are preserved exactly. The new stem-channel
kernel is initialized to zero, so inference is bit-for-bit equivalent to the
source model whenever the new plane is all zero; subsequent fine-tuning is
the only thing that teaches the model to use it.
"""

import argparse
from pathlib import Path

import torch

from model import FEATURE_CHANNELS, TerminalNet


def expand(source: Path, out: Path):
    ckpt = torch.load(source, map_location="cpu", weights_only=False)
    old_hp = ckpt.get("hparams", {})
    old_channels = old_hp.get("in_channels", 24)
    if old_channels >= FEATURE_CHANNELS:
        raise ValueError(
            f"{source} already has {old_channels} input channels; "
            f"expected a checkpoint older than {FEATURE_CHANNELS}"
        )

    hp = {
        "in_channels": FEATURE_CHANNELS,
        "channels": old_hp.get("channels", 48),
        "blocks": old_hp.get("blocks", 4),
        "value_hidden": old_hp.get("value_hidden", 64),
    }
    model = TerminalNet(**hp)
    expanded = model.state_dict()
    old = ckpt["model"]
    for key, value in old.items():
        if key == "stem.weight":
            expanded[key].zero_()
            expanded[key][:, :old_channels].copy_(value)
            # New-channel weights remain exactly zero.
        elif key in expanded and expanded[key].shape == value.shape:
            expanded[key].copy_(value)
    model.load_state_dict(expanded)
    out.parent.mkdir(parents=True, exist_ok=True)
    torch.save(
        {
            "model": model.state_dict(),
            "hparams": hp,
            "expanded_from": str(source),
            "epoch": -1,
            "val_score": None,
        },
        out,
    )
    print(f"expanded {source} ({old_channels} -> {FEATURE_CHANNELS}) to {out}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("source", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    expand(args.source, args.out)
