"""Turns .replay files / self-play sample dicts (from the terminal_rs Rust
bindings) into torch tensors.

Sample semantics: each sample is one atomic decision -- the feature planes
include the partial deployment built so far, and the target is the next
action index (a placement, upgrade, remove, spawn, or END_TURN).
Value target: game result from the sample player's perspective.
"""

import os
from pathlib import Path

import numpy as np
import torch
from torch.utils.data import Dataset, IterableDataset, get_worker_info

import terminal_rs

CHANNELS = terminal_rs.feature_channels()
SPATIAL = 784


def samples_to_arrays(samples: dict, winner_only: bool = False):
    n = samples["count"]
    # float16 in RAM (features are small-magnitude): ~37KB/sample instead of
    # 75KB. Converted back to float32 per batch in __getitem__.
    # NOTE: even so, ~1000+ replays (~500k samples, ~20GB) will not fit on a
    # small box -- for full-scale runs, shard parsed samples to disk (npz or
    # memmap) and stream them; see training/README.md.
    feats = np.frombuffer(samples["features"], dtype=np.float32).reshape(
        n, CHANNELS, 28, 28
    ).astype(np.float16)
    actions = np.frombuffer(samples["actions"], dtype=np.uint32).astype(np.int64)
    # Per-sample value targets computed Rust-side: discounted shaped returns
    # (hp/structure swings) blended with the final result, already in the
    # sample player's perspective.
    values = np.frombuffer(samples["values"], dtype=np.float32).copy()

    # Per-sample POLICY loss weight. With winner_only, the loser's samples
    # keep weight 0 for the policy head (don't imitate losing play) but are
    # KEPT for the value head -- dropping them entirely would mean the value
    # net never sees a losing position and learns "everything is winning",
    # which is precisely the delusion that sank the first evaluation.
    policy_w = np.ones(n, dtype=np.float32)
    result = float(samples["result_p0"])
    if winner_only and result != 0.0:
        players = np.frombuffer(samples["players"], dtype=np.uint8)
        winner = 0 if result > 0 else 1
        policy_w = (players == winner).astype(np.float32)
    return feats, actions, values, policy_w


def q_arrays_from_samples(samples: dict):
    """Extracts the candidate-value (Q) head training data emitted by
    selfplay_game: (features_f16, q_values) or None when absent (e.g. the
    game produced no candidate evaluations). Q features already hold each
    candidate deployment in the pending planes; the target is the search's
    mean backed-up value for that candidate."""
    n = samples.get("q_count", 0)
    if not n:
        return None
    qf = (
        np.frombuffer(samples["q_features"], dtype=np.float32)
        .reshape(n, CHANNELS, 28, 28)
        .astype(np.float16)
    )
    qv = np.frombuffer(samples["q_values"], dtype=np.float32).copy()
    return qf, qv


class QDataset(Dataset):
    """(state+candidate feature planes) -> scalar candidate value."""

    def __init__(self, feats: np.ndarray, values: np.ndarray):
        self.feats = feats
        self.values = values

    def __len__(self):
        return len(self.values)

    def __getitem__(self, i):
        return (
            torch.from_numpy(np.ascontiguousarray(self.feats[i], dtype=np.float32)),
            float(self.values[i]),
        )


def load_or_parse_replay(path: Path, cache_dir: Path | None):
    """Parses one replay (Rust) with an .npz disk cache; used by both the
    in-RAM loader and the streaming dataset. Returns
    (feats_f16, actions, values, players, result) or None for corrupt/empty
    replays."""
    cache = (cache_dir / (path.stem + ".npz")) if cache_dir else None
    if cache is not None and cache.exists():
        z = np.load(cache)
        return z["f"], z["a"], z["v"], z["p"], float(z["r"])
    try:
        samples = terminal_rs.replay_to_samples(path.read_text(encoding="utf-8"))
    except Exception:
        # Corrupt/truncated replay (e.g. an interrupted download): skip it
        # rather than killing the whole run.
        return None
    n = samples["count"]
    if n == 0:
        return None
    f = (
        np.frombuffer(samples["features"], dtype=np.float32)
        .reshape(n, CHANNELS, 28, 28)
        .astype(np.float16)
    )
    a = np.frombuffer(samples["actions"], dtype=np.uint32).astype(np.int64)
    v = np.frombuffer(samples["values"], dtype=np.float32).copy()
    players = np.frombuffer(samples["players"], dtype=np.uint8).copy()
    result = float(samples["result_p0"])
    if cache is not None:
        # pid-unique tmp + atomic rename; if a concurrent worker cached this
        # replay first, losing the race is fine.
        tmp = cache.with_name(f"{cache.stem}.{os.getpid()}.tmp.npz")
        try:
            np.savez_compressed(tmp, f=f, a=a, v=v, p=players, r=result)
            os.replace(tmp, cache)
        except OSError:
            tmp.unlink(missing_ok=True)
    return f, a, v, players, result


def policy_weights_for(players, result: float, winner_only: bool):
    """Policy-head loss weights: 1 everywhere, or winner-seat-only when
    winner_only (value head always sees every sample either way)."""
    w = np.ones(len(players), dtype=np.float32)
    if winner_only and result != 0.0:
        w = (players == (0 if result > 0 else 1)).astype(np.float32)
    return w


def load_replay_dir(
    replay_dir: Path,
    limit: int | None = None,
    val_every: int = 0,
    winner_only: bool = False,
    cache_dir: Path | None = None,
    workers: int = 0,
):
    """Parses every .replay file under replay_dir into stacked arrays.

    With workers > 1, files are parsed in parallel across processes (the
    Rust parse holds the GIL, so threads wouldn't help). First run fills the
    per-file .npz cache; later runs are cache reads and parallelism barely
    matters.

    With val_every=N > 0, every Nth replay FILE is held out (splitting by
    file, not by sample: samples within one game are heavily correlated and
    a sample-level split leaks — the value head especially, since its label
    is per-game).
    Returns (train_arrays, val_arrays); val_arrays is None when val_every=0.
    """
    if cache_dir is None:
        # Feature layout is part of the serialized array schema. Never reuse
        # a 24-channel replay cache after adding a plane: numpy will happily
        # load it and fail later (or, worse, be reshaped incorrectly).
        cache_dir = replay_dir.parent / f"cache-c{CHANNELS}"
    cache_dir.mkdir(parents=True, exist_ok=True)

    train, val = [], []
    files = sorted(replay_dir.rglob("*.replay"))
    if limit:
        files = files[:limit]

    if workers and workers > 1 and len(files) > 1:
        import functools
        import multiprocessing as mp

        with mp.Pool(workers) as pool:
            parsed_all = pool.map(
                functools.partial(load_or_parse_replay, cache_dir=cache_dir), files
            )
    else:
        parsed_all = [load_or_parse_replay(p, cache_dir) for p in files]

    skipped = 0
    for i, parsed in enumerate(parsed_all):
        if parsed is None:
            skipped += 1
            continue
        f, a, v, players, result = parsed
        w = policy_weights_for(players, result, winner_only)
        dest = val if (val_every and i % val_every == val_every - 1) else train
        dest.append((f, a, v, w))
    if skipped:
        print(f"skipped {skipped} unparseable/empty replays")
    if not train:
        raise SystemExit(f"no usable replays found in {replay_dir}")

    def stack(parts):
        if not parts:
            return None
        return tuple(np.concatenate([p[i] for p in parts]) for i in range(4))

    return stack(train), stack(val)


class StreamingReplayDataset(IterableDataset):
    """Streams samples replay-by-replay instead of materializing the whole
    dataset in RAM -- use for large replay sets (--stream in the trainer).

    First touch of each replay parses it (Rust) and caches the arrays as a
    compressed .npz next to the cache_dir; later epochs stream from cache.
    Shuffling is approximate: replay order is shuffled per epoch and samples
    are shuffled within each replay (fine in practice -- games are already
    i.i.d.-ish units). With num_workers > 0, workers shard the file list.
    """

    def __init__(self, files, cache_dir: Path, winner_only: bool = False):
        self.files = sorted(files)
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.winner_only = winner_only

    def _arrays_for(self, path: Path):
        parsed = load_or_parse_replay(path, self.cache_dir)
        if parsed is None:
            return None
        f, a, v, players, result = parsed
        # Policy weights depend on winner_only, so they are derived here
        # rather than cached.
        return f, a, v, policy_weights_for(players, result, self.winner_only)

    def __iter__(self):
        info = get_worker_info()
        # File-order permutation MUST be identical across workers of one
        # epoch (each takes a disjoint slice of the same ordering). The
        # DataLoader hands every worker `base_seed + worker_id`, so
        # subtracting the id recovers a shared per-epoch seed. Per-worker
        # rng (for within-replay shuffling) can stay unique.
        if info is not None:
            shared_seed = info.seed - info.id
            rng = np.random.default_rng(info.seed)
        else:
            shared_seed = int.from_bytes(os.urandom(8), "little")
            rng = np.random.default_rng(shared_seed)
        order = np.random.default_rng(shared_seed).permutation(len(self.files))
        if info is not None:
            order = order[info.id :: info.num_workers]
        for fi in order:
            arrays = self._arrays_for(self.files[fi])
            if arrays is None:
                continue
            f, a, v, w = arrays
            for i in rng.permutation(len(a)):
                yield (
                    torch.from_numpy(np.ascontiguousarray(f[i], dtype=np.float32)),
                    int(a[i]),
                    float(v[i]),
                    float(w[i]),
                )


class SampleDataset(Dataset):
    def __init__(
        self,
        feats: np.ndarray,
        actions: np.ndarray,
        values: np.ndarray,
        policy_weights: np.ndarray | None = None,
    ):
        self.feats = feats
        self.actions = actions
        self.values = values
        self.policy_weights = (
            policy_weights
            if policy_weights is not None
            else np.ones(len(actions), dtype=np.float32)
        )

    def __len__(self):
        return len(self.actions)

    def __getitem__(self, i):
        return (
            torch.from_numpy(
                np.ascontiguousarray(self.feats[i], dtype=np.float32)
            ),
            int(self.actions[i]),
            float(self.values[i]),
            float(self.policy_weights[i]),
        )
