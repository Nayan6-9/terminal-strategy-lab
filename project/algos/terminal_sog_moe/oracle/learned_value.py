"""Optional torch-backed CVPN leaf value for the offline ``sog2_val`` variant.

The training pipeline owns both the feature encoding and the MLP architecture.  This module only
adapts a simulator ``State`` to that pipeline's replay-record schema, then delegates to those
sources of truth.  A missing/incompatible torch installation or checkpoint is deliberately a
non-fatal condition: callers receive ``None`` and retain their heuristic value.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path


_ROOT = Path(__file__).resolve().parents[3]
_CHECKPOINT = Path(__file__).resolve().parents[1] / "value_net.pt"
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))


# The simulator uses these fixed engine indices.  Keeping this mapping here makes the wire
# conversion explicit while ``features.featurize`` remains the sole owner of plane order and
# normalization.
_TYPE_NAMES = ("FF", "EF", "DF", "PI", "EI", "SI")
_STRUCTURE_TYPES = frozenset((0, 1, 2))
_MOBILE_TYPES = frozenset((3, 4, 5))


def featurize_state(post_state, cfg, my_player=1):
    """Return the training feature vector for a simulator post-action state.

    ``cfg`` is accepted intentionally so the adapter's inference signature stays config-aware;
    the checked-in training featurizer has fixed feature normalization and consumes no config
    fields.  Coordinates are not mirrored: replay extraction kept the engine's absolute board
    coordinates even for P2-perspective records.
    """
    del cfg
    if my_player not in (1, 2):
        raise ValueError("my_player must be 1 or 2")

    # Import lazily so an unavailable numpy/torch training environment cannot prevent the agent
    # from starting its pure-heuristic fallback.
    from pipelines.rl.features import featurize

    mine = {name: [] for name in _TYPE_NAMES}
    opp = {name: [] for name in _TYPE_NAMES}
    for structure in getattr(post_state, "structures", ()):
        type_idx = int(getattr(structure, "type_idx", -1))
        if type_idx not in _STRUCTURE_TYPES:
            continue
        name = _TYPE_NAMES[type_idx]
        x, y = structure.xy
        if int(structure.player) == my_player:
            mine[name].append([int(x), int(y), float(structure.hp)])
        else:
            # This exactly mirrors extract.py: opponent units carry no HP feature.
            opp[name].append([int(x), int(y)])
    for mobile in getattr(post_state, "mobiles", ()):
        type_idx = int(getattr(mobile, "type_idx", -1))
        if type_idx not in _MOBILE_TYPES:
            continue
        name = _TYPE_NAMES[type_idx]
        x, y = mobile.xy
        target = mine if int(mobile.player) == my_player else opp
        # Mobile planes are presence-only on both sides, so omit HP/shield deliberately.
        target[name].append([int(x), int(y)])

    me = post_state.player(my_player)
    enemy = post_state.enemy(my_player)
    record = {
        "turn": int(post_state.turn),
        "state": {
            "my": mine,
            "opp": opp,
            "my_hp": float(me.hp),
            "opp_hp": float(enemy.hp),
            "my_sp": float(me.sp),
            "my_mp": float(me.mp),
        },
    }
    return featurize(record)


class LearnedValue:
    """One startup-loaded ValueNet plus a per-search-turn resolved-leaf cache."""

    def __init__(self, checkpoint_path=None):
        self.model = None
        self.torch = None
        self.enabled = False
        self.status = "disabled: not initialized"
        self._cache = {}
        self._metrics = None
        self._load(checkpoint_path or _CHECKPOINT)

    def _disable(self, reason):
        self.model = None
        self.enabled = False
        self.status = f"disabled: {reason}"

    def _load(self, checkpoint_path):
        """Load once on CPU and pre-warm outside the per-turn deadline."""
        try:
            import torch
            from pipelines.rl.features import FEAT_DIM
            from pipelines.rl.train_value import ValueNet

            # Search is scalar and serial inside each agent process.  A single CPU thread avoids
            # thread-pool oversubscription when the field runner hosts several games at once.
            try:
                torch.set_num_threads(1)
            except Exception:
                pass
            try:
                checkpoint = torch.load(str(checkpoint_path), map_location="cpu", weights_only=True)
            except TypeError:  # older torch without the safer weights_only switch
                checkpoint = torch.load(str(checkpoint_path), map_location="cpu")
            if not isinstance(checkpoint, dict) or int(checkpoint.get("feat_dim", -1)) != int(FEAT_DIM):
                raise ValueError("checkpoint feature dimension does not match FEAT_DIM")
            model = ValueNet()
            model.load_state_dict(checkpoint["state_dict"], strict=True)
            model.to("cpu")
            model.eval()
            with torch.no_grad():
                # Move allocator/thread-pool setup out of turn zero; this is not a leaf eval.
                model(torch.zeros((1, int(FEAT_DIM)), dtype=torch.float32))
            self.torch, self.model, self.enabled = torch, model, True
            self.status = f"enabled: {Path(checkpoint_path).name}"
        except Exception as exc:
            self._disable(f"{type(exc).__name__}: {exc}")

    def begin_turn(self, metrics=None):
        """Reset cache at the same boundary as ``TurnRolloutMemo`` in ``choose``."""
        self._cache = {}
        self._metrics = metrics
        if metrics is not None:
            metrics.net_enabled = int(self.enabled)

    def probability(self, post_state, cfg, my_player=1):
        """Return P(win) or ``None`` on any optional-inference failure."""
        if not self.enabled or self.model is None or self.torch is None:
            return None
        try:
            # Same canonical semantic key as the per-turn rollout cache, applied to resolved
            # leaves so equal post-action states have exactly one network forward per turn.
            from .precompute import state_hash
            key = state_hash(post_state)
            cached = self._cache.get(key)
            if cached is not None:
                if self._metrics is not None:
                    self._metrics.net_cache_hits += 1
                return cached
            t0 = time.monotonic()
            features = featurize_state(post_state, cfg, my_player=my_player)
            x = self.torch.as_tensor(features, dtype=self.torch.float32, device="cpu").unsqueeze(0)
            with self.torch.no_grad():
                probability = float(self.torch.sigmoid(self.model(x)).item())
            probability = min(1.0, max(0.0, probability))
            self._cache[key] = probability
            if self._metrics is not None:
                self._metrics.net_evals += 1
                self._metrics.net_ms += (time.monotonic() - t0) * 1000.0
            return probability
        except Exception as exc:
            # A learned-value failure must never turn a legal heuristic decision into a forfeit.
            self._disable(f"runtime {type(exc).__name__}: {exc}")
            if self._metrics is not None:
                self._metrics.net_enabled = 0
            return None
