"""Exports a trained TerminalNet checkpoint to the flat binary format the
Rust nn crate reads (rust-algo/crates/nn/src/model.rs), folding batchnorm
into the preceding convolution.

Usage:
    python export_weights.py checkpoint.pt [-o ../rust-algo/crates/nn/weights.bin]

After exporting, rebuild the bot (weights are embedded via include_bytes!).
"""

import argparse
import struct
from pathlib import Path

import torch

from model import TerminalNet, POLICY_PLANES


def fold_bn(conv: torch.nn.Conv2d, bn: torch.nn.BatchNorm2d):
    """Returns (weight, bias) of the equivalent conv with BN folded in."""
    w = conv.weight.detach().clone()
    gamma = bn.weight.detach()
    beta = bn.bias.detach()
    mean = bn.running_mean.detach()
    var = bn.running_var.detach()
    scale = gamma / torch.sqrt(var + bn.eps)
    w = w * scale.view(-1, 1, 1, 1)
    b = beta - mean * scale
    if conv.bias is not None:
        b = b + conv.bias.detach() * scale
    return w, b


def write_tensor(out: bytearray, t: torch.Tensor):
    out.extend(t.detach().float().contiguous().view(-1).numpy().tobytes())


def export(model: TerminalNet, path: Path):
    model.eval()
    out = bytearray()
    # TNW2 adds the candidate-value (Q) head after the value head; the Rust
    # reader still accepts TNW1 (Q-less) weights for baseline comparison.
    out.extend(b"TNW2")
    out.extend(
        struct.pack(
            "<5I",
            model.in_channels,
            model.channels,
            model.blocks,
            POLICY_PLANES,
            model.value_hidden,
        )
    )

    w, b = fold_bn(model.stem, model.stem_bn)
    write_tensor(out, w)
    write_tensor(out, b)

    for block in model.tower:
        w1, b1 = fold_bn(block.conv1, block.bn1)
        w2, b2 = fold_bn(block.conv2, block.bn2)
        for t in (w1, b1, w2, b2):
            write_tensor(out, t)

    write_tensor(out, model.policy_conv.weight)   # (8, C, 1, 1) -> 8*C floats
    write_tensor(out, model.policy_conv.bias)
    write_tensor(out, model.end_turn_fc.weight)   # (1, C)
    write_tensor(out, model.end_turn_fc.bias)

    write_tensor(out, model.value_conv.weight)    # (2, C, 1, 1)
    write_tensor(out, model.value_conv.bias)
    write_tensor(out, model.value_fc1.weight)     # (vh, 2*784)
    write_tensor(out, model.value_fc1.bias)
    write_tensor(out, model.value_fc2.weight)     # (1, vh)
    write_tensor(out, model.value_fc2.bias)

    # Q-head (same layout as the value head).
    write_tensor(out, model.q_conv.weight)        # (2, C, 1, 1)
    write_tensor(out, model.q_conv.bias)
    write_tensor(out, model.q_fc1.weight)         # (vh, 2*784)
    write_tensor(out, model.q_fc1.bias)
    write_tensor(out, model.q_fc2.weight)         # (1, vh)
    write_tensor(out, model.q_fc2.bias)

    path.write_bytes(bytes(out))
    print(f"wrote {len(out)/1e6:.2f} MB to {path}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("checkpoint", type=Path)
    ap.add_argument(
        "-o",
        "--out",
        type=Path,
        default=Path(__file__).resolve().parent.parent
        / "rust-algo/crates/nn/weights.bin",
    )
    args = ap.parse_args()

    ckpt = torch.load(args.checkpoint, map_location="cpu", weights_only=False)
    hp = ckpt.get("hparams", {})
    model = TerminalNet(**hp)
    # strict=False so pre-Q-head checkpoints still export (fresh Q-head).
    model.load_state_dict(ckpt["model"], strict=False)
    export(model, args.out)


if __name__ == "__main__":
    main()
