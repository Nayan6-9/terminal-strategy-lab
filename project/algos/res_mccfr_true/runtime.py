"""Cheap deterministic deployment lookup for an offline average-policy artifact."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import random
from pathlib import Path
from typing import Any, Mapping

try:
    from algos.res_cfr.core.candidates.model import FullAction
except ImportError:
    from core.candidates.model import FullAction  # type: ignore[no-redef]

from .actions import AbstractionSpec, ActionChoice, CompleteActionGenerator
from .artifact import AveragePolicyArtifact
from .util import deadline_expired, normalize_config


@dataclass(frozen=True)
class RuntimeDecision:
    action: FullAction
    used_average_policy: bool
    reason: str
    exact_state: bool
    lookup_distance: float | None
    probabilities: tuple[tuple[str, float], ...] = ()


class AveragePolicyRuntime:
    """Validate, intersect, and seed-sample a stored behavioral policy."""

    def __init__(
        self,
        artifact: AveragePolicyArtifact | None,
        *,
        generator: CompleteActionGenerator | None = None,
        max_lookup_distance: float = 0.0,
    ) -> None:
        self.artifact = artifact
        self.generator = generator or CompleteActionGenerator()
        # Promotion is exact-only until replay/live history and creation-id
        # canonicalization are proven identical.  Keep the argument solely for
        # source compatibility; a caller cannot opt back into nearest lookup.
        del max_lookup_distance
        self.max_lookup_distance = 0.0

    @classmethod
    def from_path(
        cls,
        path: str | Path,
        *,
        generator: CompleteActionGenerator | None = None,
        max_lookup_distance: float = 0.0,
    ) -> "AveragePolicyRuntime":
        try:
            artifact = AveragePolicyArtifact.load(path)
        except Exception:
            artifact = None
        if generator is None and artifact is not None:
            raw_spec = artifact.metadata.get("abstraction_spec")
            if isinstance(raw_spec, Mapping):
                try:
                    generator = CompleteActionGenerator(AbstractionSpec.from_dict(raw_spec))
                except Exception:
                    # Validation below will reject a mismatched default rather
                    # than accepting a malformed embedded abstraction.
                    generator = None
        return cls(artifact, generator=generator, max_lookup_distance=max_lookup_distance)

    @staticmethod
    def _hold() -> FullAction:
        return FullAction(label="identity/deadline-hold")

    @staticmethod
    def _safe_choice(choices: tuple[ActionChoice, ...]) -> FullAction:
        # A two-command dynamic reserve layout is preferred after a clean
        # artifact miss. Exact identity/deadline failures never reach here.
        for choice in choices:
            if any('"s":"reserve:safe"' in token and '"m":"none"' in token for token in choice.tokens):
                return choice.action
        for choice in choices:
            if any("build:prefix:2" in token and '"m":"none"' in token for token in choice.tokens):
                return choice.action
        for choice in choices:
            if "bank" in choice.families and "mobile_none" in choice.families:
                return choice.action
        return choices[0].action if choices else AveragePolicyRuntime._hold()

    @staticmethod
    def _seed(state: Any, seed: int, config_hash: str) -> int:
        payload = bytes(state.canonical_bytes()) + int(seed).to_bytes(16, "big", signed=True) + bytes.fromhex(config_hash)
        return int.from_bytes(hashlib.sha256(payload).digest()[:8], "big")

    def _fallback(
        self,
        action: FullAction,
        reason: str,
        *,
        exact: bool = False,
        distance: float | None = None,
    ) -> RuntimeDecision:
        return RuntimeDecision(action, False, reason, exact, distance, ())

    def plan(self, state: Any, cfg: Any, *, deadline: Any = None, seed: int = 0) -> RuntimeDecision:
        # Structure identity affects target/insertion ties.  No artifact or
        # generator output is authorized when the exact server IDs are absent.
        if getattr(state, "identity_complete", False) is not True:
            return self._fallback(self._hold(), "identity-unavailable")
        if deadline_expired(deadline):
            return self._fallback(self._hold(), "deadline-before-lookup")
        normalized_cfg = normalize_config(cfg)
        if self.artifact is None:
            return self._fallback(self._hold(), "artifact-unavailable")
        try:
            self.artifact.validate_runtime(normalized_cfg, self.generator)
        except Exception as exc:
            return self._fallback(self._hold(), "artifact-mismatch:" + type(exc).__name__)

        support = self.generator.generate(state, 1, normalized_cfg, deadline=deadline)
        if not support.complete or not support.actions:
            return self._fallback(self._hold(), "support-incomplete")
        choices = tuple(support.actions)
        if deadline_expired(deadline):
            return self._fallback(self._hold(), "deadline-after-support")
        lookup = self.artifact.lookup(
            state, 1, max_distance=self.max_lookup_distance,
        )
        if lookup is None or not lookup.exact:
            return self._fallback(self._safe_choice(choices), "policy-state-miss")

        by_id = {choice.action_id.hex(): choice for choice in choices}
        weights: dict[bytes, float] = {}
        labels: dict[bytes, str] = {}
        for stored in lookup.entry.actions:
            choice = by_id.get(stored.action_id)
            if choice is None:
                continue
            weights[choice.action_id] = weights.get(choice.action_id, 0.0) + stored.probability
            labels.setdefault(choice.action_id, choice.token)
        total = sum(weights.values())
        if total <= 0.0:
            return self._fallback(
                self._safe_choice(choices), "policy-support-disjoint",
                exact=lookup.exact, distance=lookup.distance,
            )
        probabilities = {key: value / total for key, value in weights.items()}
        ordered = tuple(sorted((key, probabilities[key]) for key in probabilities))
        if deadline_expired(deadline):
            return self._fallback(self._hold(), "deadline-before-selection")
        rng = random.Random(self._seed(state, seed, self.artifact.config_hash))
        target = rng.random()
        cumulative = 0.0
        selected_id = ordered[-1][0]
        for action_id, probability in ordered:
            cumulative += probability
            if target < cumulative:
                selected_id = action_id
                break
        if deadline_expired(deadline):
            return self._fallback(self._hold(), "deadline-after-selection")
        selected = next(choice for choice in choices if choice.action_id == selected_id)
        public_probabilities = tuple((labels[action_id], probability) for action_id, probability in ordered)
        return RuntimeDecision(
            selected.action,
            True,
            "offline-average-policy-exact",
            True,
            lookup.distance,
            public_probabilities,
        )


__all__ = ["AveragePolicyRuntime", "RuntimeDecision"]
