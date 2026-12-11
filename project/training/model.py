"""Policy/value network. This architecture MUST stay in exact lockstep with
rust-algo/crates/nn/src/model.rs -- the Rust code does raw-loop inference on
the weights exported by export_weights.py (batchnorm folded).

Input:  (B, 25, 28, 28) feature planes, encoded by the Rust engine
        (search/src/features.rs is the single source of truth).
Policy: (B, 8*784 + 1) logits -- 8 action planes + END_TURN.
Value:  (B,) in [-1, 1] -- expected game outcome from this position.
Q:      (B,) in [-1, 1] -- candidate-value head. When the input's pending
        planes hold a full candidate deployment, Q estimates the one-step
        value of committing it, so the search can rank candidates with a
        single forward pass instead of a full turn simulation each. Trained
        only on self-play/scripted data (the search supplies per-candidate
        value targets); untrained after pure supervised BC.
"""

import torch
import torch.nn as nn
import torch.nn.functional as F

FEATURE_CHANNELS = 25
POLICY_PLANES = 8
POLICY_SIZE = POLICY_PLANES * 784 + 1
END_TURN_INDEX = POLICY_PLANES * 784


class ResBlock(nn.Module):
    def __init__(self, channels: int):
        super().__init__()
        self.conv1 = nn.Conv2d(channels, channels, 3, padding=1, bias=False)
        self.bn1 = nn.BatchNorm2d(channels)
        self.conv2 = nn.Conv2d(channels, channels, 3, padding=1, bias=False)
        self.bn2 = nn.BatchNorm2d(channels)

    def forward(self, x):
        y = F.relu(self.bn1(self.conv1(x)))
        y = self.bn2(self.conv2(y))
        return F.relu(x + y)


class TerminalNet(nn.Module):
    def __init__(
        self,
        in_channels: int = FEATURE_CHANNELS,
        channels: int = 48,
        blocks: int = 4,
        value_hidden: int = 64,
    ):
        super().__init__()
        self.in_channels = in_channels
        self.channels = channels
        self.blocks = blocks
        self.value_hidden = value_hidden

        self.stem = nn.Conv2d(in_channels, channels, 3, padding=1, bias=False)
        self.stem_bn = nn.BatchNorm2d(channels)
        self.tower = nn.ModuleList(ResBlock(channels) for _ in range(blocks))

        self.policy_conv = nn.Conv2d(channels, POLICY_PLANES, 1, bias=True)
        self.end_turn_fc = nn.Linear(channels, 1)

        self.value_conv = nn.Conv2d(channels, 2, 1, bias=True)
        self.value_fc1 = nn.Linear(2 * 784, value_hidden)
        self.value_fc2 = nn.Linear(value_hidden, 1)

        # Candidate-value (Q) head: same shape as the value head, separate
        # params and target (one-step candidate value, not game outcome), so
        # the two never conflate. Reuses value_hidden for its hidden width so
        # the export header stays 5 ints.
        self.q_conv = nn.Conv2d(channels, 2, 1, bias=True)
        self.q_fc1 = nn.Linear(2 * 784, value_hidden)
        self.q_fc2 = nn.Linear(value_hidden, 1)

    def forward(self, x):
        t = F.relu(self.stem_bn(self.stem(x)))
        for block in self.tower:
            t = block(t)

        # Policy head: spatial logits + END_TURN from global average pooling.
        spatial = self.policy_conv(t).flatten(1)          # (B, 8*784)
        pooled = t.mean(dim=(2, 3))                       # (B, C)
        end_turn = self.end_turn_fc(pooled)               # (B, 1)
        policy = torch.cat([spatial, end_turn], dim=1)    # (B, POLICY_SIZE)

        v = F.relu(self.value_conv(t)).flatten(1)
        v = F.relu(self.value_fc1(v))
        v = torch.tanh(self.value_fc2(v)).squeeze(-1)

        q = F.relu(self.q_conv(t)).flatten(1)
        q = F.relu(self.q_fc1(q))
        q = torch.tanh(self.q_fc2(q)).squeeze(-1)
        return policy, v, q
