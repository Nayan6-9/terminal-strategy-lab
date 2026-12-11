"""Torch-only legal-action-masked networks for Deep CFR training.

This module is intentionally never imported by the live runtime.  The runtime
consumes the validated stdlib artifact from :mod:`deep_cfr.artifacts` instead.
"""
from __future__ import annotations

from typing import Any, Iterable, Mapping, Sequence, Tuple

from .contracts import ACTION_FEATURE_DIM, STATE_FEATURE_DIM, ContractError


def torch_module() -> Any:
    try:
        import torch
        from torch import nn
    except ImportError as exc:
        raise RuntimeError("torch is required for Deep CFR training only") from exc
    return torch, nn


def candidate_network(hidden: int = 64) -> Any:
    """Build one scalar-per-legal-candidate MLP with no action decoder."""
    torch, nn = torch_module()

    class CandidateNetwork(nn.Module):
        def __init__(self) -> None:
            super().__init__()
            self.hidden = int(hidden)
            self.state_encoder = nn.Sequential(
                nn.Linear(STATE_FEATURE_DIM, self.hidden), nn.ReLU(),
                nn.Linear(self.hidden, self.hidden), nn.ReLU(),
            )
            self.action_encoder = nn.Sequential(
                nn.Linear(ACTION_FEATURE_DIM, self.hidden), nn.ReLU(),
                nn.Linear(self.hidden, self.hidden), nn.ReLU(),
            )
            self.head = nn.Sequential(
                nn.Linear(self.hidden * 2, self.hidden), nn.ReLU(), nn.Linear(self.hidden, 1),
            )

        def forward(self, state: Any, actions: Any) -> Any:
            if state.ndim != 2 or tuple(state.shape[1:]) != (STATE_FEATURE_DIM,):
                raise ContractError("state tensor shape must be [B,%d]" % STATE_FEATURE_DIM)
            if actions.ndim != 3 or tuple(actions.shape[2:]) != (ACTION_FEATURE_DIM,):
                raise ContractError("action tensor shape must be [B,N,%d]" % ACTION_FEATURE_DIM)
            if actions.shape[0] != state.shape[0]:
                raise ContractError("state/action batch sizes differ")
            b, n, _ = actions.shape
            state_embedding = self.state_encoder(state).unsqueeze(1).expand(b, n, self.hidden)
            action_embedding = self.action_encoder(actions.reshape(b * n, ACTION_FEATURE_DIM)).reshape(b, n, self.hidden)
            return self.head(torch.cat((state_embedding, action_embedding), dim=-1)).squeeze(-1)

    return CandidateNetwork()


def padded_batch(rows: Sequence[Mapping[str, Any]], target_key: str, device: str = "cpu") -> Tuple[Any, Any, Any, Any, Any]:
    """Pad variable legal supports; False padding is never a candidate action."""
    torch, _nn = torch_module()
    if not rows:
        raise ContractError("cannot train from an empty Deep CFR reservoir")
    width = max(len(row["action_features"]) for row in rows)
    state = torch.tensor([row["state_features"] for row in rows], dtype=torch.float32, device=device)
    actions = torch.zeros((len(rows), width, ACTION_FEATURE_DIM), dtype=torch.float32, device=device)
    target = torch.zeros((len(rows), width), dtype=torch.float32, device=device)
    mask = torch.zeros((len(rows), width), dtype=torch.bool, device=device)
    weights = torch.tensor([float(row["iteration_weight"]) for row in rows], dtype=torch.float32, device=device)
    for batch_index, row in enumerate(rows):
        values = row["action_features"]
        labels = row[target_key]
        if len(values) != len(labels):
            raise ContractError("feature/target candidate lengths differ")
        width_here = len(values)
        actions[batch_index, :width_here] = torch.tensor(values, dtype=torch.float32, device=device)
        target[batch_index, :width_here] = torch.tensor(labels, dtype=torch.float32, device=device)
        mask[batch_index, :width_here] = True
    if not bool(mask.any(dim=1).all()):
        raise ContractError("every training root needs a legal action")
    return state, actions, target, mask, weights


def masked_advantage_loss(scores: Any, target: Any, legal_mask: Any, sample_weights: Any) -> Any:
    """Weighted MSE over exactly legal actions, excluding padding from gradients."""
    torch, _nn = torch_module()
    if legal_mask.dtype != torch.bool or legal_mask.shape != scores.shape or target.shape != scores.shape:
        raise ContractError("advantage loss masks/scores/targets must align")
    if sample_weights.ndim != 1 or sample_weights.shape[0] != scores.shape[0]:
        raise ContractError("advantage loss sample weights are invalid")
    per_row = ((scores - target).square() * legal_mask.to(dtype=scores.dtype)).sum(dim=1)
    counts = legal_mask.sum(dim=1).to(dtype=scores.dtype)
    normalized = per_row / counts
    weights = sample_weights / sample_weights.sum().clamp_min(torch.finfo(scores.dtype).eps)
    return (normalized * weights).sum()


def masked_strategy_loss(logits: Any, target: Any, legal_mask: Any, sample_weights: Any) -> Any:
    """Cross entropy for average-strategy targets with explicit legal masking."""
    torch, _nn = torch_module()
    if legal_mask.dtype != torch.bool or legal_mask.shape != logits.shape or target.shape != logits.shape:
        raise ContractError("strategy loss masks/logits/targets must align")
    if not bool(legal_mask.any(dim=1).all()):
        raise ContractError("strategy loss requires at least one legal candidate")
    if bool((target.masked_select(~legal_mask) != 0).any()):
        raise ContractError("strategy targets cannot assign padding mass")
    target_sum = (target * legal_mask.to(dtype=target.dtype)).sum(dim=1)
    if not bool(torch.allclose(target_sum, torch.ones_like(target_sum), atol=1.0e-5, rtol=0.0)):
        raise ContractError("each legal strategy target must sum to one")
    masked = logits.masked_fill(~legal_mask, torch.finfo(logits.dtype).min)
    per_row = -(target * torch.log_softmax(masked, dim=-1)).sum(dim=-1)
    weights = sample_weights / sample_weights.sum().clamp_min(torch.finfo(logits.dtype).eps)
    return (per_row * weights).sum()


def network_scores(model: Any, state_features: Sequence[float], action_features: Sequence[Sequence[float]]) -> list[float]:
    """Inference bridge used by later traversals after an advantage training pass."""
    torch, _nn = torch_module()
    model.eval()
    with torch.no_grad():
        state = torch.tensor([list(state_features)], dtype=torch.float32)
        actions = torch.tensor([[list(value) for value in action_features]], dtype=torch.float32)
        return [float(value) for value in model(state, actions)[0].tolist()]


class TorchAdvantagePredictor(object):
    """Use one trained advantage network in a later Deep CFR traversal pass."""

    def __init__(self, model: Any) -> None:
        self.model = model

    def scores(self, state: Sequence[float], actions: Sequence[Sequence[float]]) -> list[float]:
        return network_scores(self.model, state, actions)
