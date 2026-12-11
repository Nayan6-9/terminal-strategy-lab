"""Deterministic masked Deep CFR network training and resume plumbing."""
from __future__ import annotations

import hashlib
import random
from typing import Any, Dict, Mapping, Sequence

from .checkpoint import load_checkpoint, save_checkpoint
from .contracts import ContractError, sha256_json
from .networks import candidate_network, masked_advantage_loss, masked_strategy_loss, padded_batch, torch_module


def corpus_identity(buffers: Mapping[int, Any]) -> str:
    return sha256_json({str(player): buffer.snapshot() for player, buffer in sorted(buffers.items())})


def configure_determinism(seed: int) -> None:
    torch, _nn = torch_module()
    if type(seed) is not int:
        raise ContractError("seed must be integer")
    random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)
    torch.use_deterministic_algorithms(True, warn_only=False)
    if hasattr(torch.backends, "cudnn"):
        torch.backends.cudnn.benchmark = False
        torch.backends.cudnn.deterministic = True


def _ordered(rows: Sequence[Mapping[str, Any]], seed: int, epoch: int) -> list:
    order = list(range(len(rows)))
    random.Random("%d:%d" % (seed, epoch)).shuffle(order)
    return [rows[index] for index in order]


def _train_one(model: Any, rows: Sequence[Mapping[str, Any]], target_key: str, loss_fn: Any,
               optimizer: Any, seed: int, initial_epoch: int, epochs: int, batch_size: int,
               device: str) -> tuple:
    torch, _nn = torch_module()
    if not rows:
        raise ContractError("cannot train an empty Deep CFR reservoir")
    losses = []
    for epoch in range(initial_epoch, initial_epoch + epochs):
        model.train()
        shuffled = _ordered(rows, seed, epoch)
        for start in range(0, len(shuffled), batch_size):
            state, actions, targets, mask, weights = padded_batch(shuffled[start:start + batch_size], target_key, device)
            optimizer.zero_grad(set_to_none=True)
            loss = loss_fn(model(state, actions), targets, mask, weights)
            if not bool(torch.isfinite(loss)):
                raise ContractError("non-finite Deep CFR training loss")
            loss.backward()
            optimizer.step()
            losses.append(float(loss.detach().cpu()))
    return model, (sum(losses) / max(1, len(losses)))


def train_all(advantage_buffers: Mapping[int, Any], strategy_buffers: Mapping[int, Any], *,
              seed: int, epochs: int, batch_size: int, learning_rate: float,
              device: str = "cpu", resume_path: str = None) -> tuple:
    """Train separate P1/P2 advantage and strategy networks from reservoirs."""
    torch, _nn = torch_module()
    if epochs < 1 or batch_size < 1 or learning_rate <= 0.0:
        raise ValueError("epochs, batch_size, and learning_rate must be positive")
    configure_determinism(seed)
    identity = {
        "variant": "terminal.deep_cfr.v1",
        "seed": seed,
        "advantage_corpus_sha256": corpus_identity(advantage_buffers),
        "strategy_corpus_sha256": corpus_identity(strategy_buffers),
        "architecture": "candidate_mlp_32_24_h64",
        "batch_size": batch_size,
        "learning_rate": learning_rate,
    }
    models = {"advantage_p1": candidate_network(), "advantage_p2": candidate_network(),
              "strategy_p1": candidate_network(), "strategy_p2": candidate_network()}
    optimizers = {name: torch.optim.Adam(model.parameters(), lr=learning_rate) for name, model in models.items()}
    initial_epoch = 0
    if resume_path:
        restored = load_checkpoint(resume_path, identity)
        for name, model in models.items():
            model.load_state_dict(restored["models"][name], strict=True)
            optimizers[name].load_state_dict(restored["optimizers"][name])
        initial_epoch = int(restored.get("progress", {}).get("epoch", 0))
    for model in models.values():
        model.to(device)
    metrics = {}
    for player in (1, 2):
        key = "advantage_p%d" % player
        models[key], metrics[key] = _train_one(
            models[key], advantage_buffers[player].rows(), "instantaneous_advantages", masked_advantage_loss,
            optimizers[key], seed + player, initial_epoch, epochs, batch_size, device,
        )
        key = "strategy_p%d" % player
        models[key], metrics[key] = _train_one(
            models[key], strategy_buffers[player].rows(), "average_strategy_target", masked_strategy_loss,
            optimizers[key], seed + 10 + player, initial_epoch, epochs, batch_size, device,
        )
    return models, optimizers, identity, {"epoch": initial_epoch + epochs, "metrics": metrics}


def save_training(path: str, models: Mapping[str, Any], optimizers: Mapping[str, Any],
                  identity: Mapping[str, Any], progress: Mapping[str, Any]) -> dict:
    payload = {
        "models": {name: model.cpu().state_dict() for name, model in models.items()},
        "optimizers": {name: optimizer.state_dict() for name, optimizer in optimizers.items()},
        "progress": dict(progress),
    }
    return save_checkpoint(path, payload, identity)
