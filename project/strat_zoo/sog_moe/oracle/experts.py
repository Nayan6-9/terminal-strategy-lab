"""Registered macro-action domains for SoG-MoE.

An expert is deliberately a small, inspectable domain contract: concrete rows are emitted by
``moe_experts.expert_rows`` and these matchers say exactly which rows the bounded rollout may use.
Unknown or empty restricted domains fail closed to the fortress hold domain; no configuration typo
can widen search or produce an empty turn.
"""
from __future__ import annotations


class ExpertSet:
    def __init__(self, name, matcher, description, forward_modes=("bank", "upgrade", "retaliate")):
        self.name = name
        self._matcher = matcher
        self.description = description
        self.forward_modes = tuple(forward_modes)

    def allows(self, label):
        return bool(self._matcher(label))

    def restrict(self, candidates, enabled):
        if not enabled or self.name == "all":
            return list(candidates)
        chosen = [candidate for candidate in candidates if self.allows(candidate.label)]
        return chosen


_REGISTRY = {}


def register_expert_set(expert_set):
    """Register/replace an expert domain. Intended extension point for an MoE gate."""
    _REGISTRY[expert_set.name] = expert_set


def available_expert_sets():
    return tuple(sorted(_REGISTRY))


def resolve_expert_set(name, restricted=False):
    requested = str(name or "all")
    expert = _REGISTRY.get(requested)
    if expert is not None:
        return expert
    # An invalid bounded-domain request must not silently re-expand the game.  Fortress is the
    # deterministic safe domain: it always has a hold row and remains coherent under fallback.
    return _REGISTRY["fortress"] if restricted else _REGISTRY["all"]


def restrict_candidates(candidates, strategy_set="all", restricted=False):
    expert = resolve_expert_set(strategy_set, restricted)
    chosen = expert.restrict(candidates, bool(restricted))
    if restricted and not chosen:
        # A specialist can be unavailable on a live configuration (Factory absent, maze fast-sim
        # rejected, no legal launch).  That must become the known fortress domain, never an
        # arbitrary first row or a no-op forfeit.
        fortress = _REGISTRY["fortress"]
        fallback = [candidate for candidate in candidates if fortress.allows(candidate.label)]
        if fallback:
            return fallback, fortress
        return list(candidates[:1]), fortress
    return chosen, expert


def _has_any(*tokens):
    return lambda label: any(token in label for token in tokens)


register_expert_set(ExpertSet("all", lambda _label: True, "Unrestricted union of all macro actions."))
register_expert_set(ExpertSet(
    "fortress", _has_any("fortress+hold", "fortress+intercept", "fortress+cannon", "anchor+hold"),
    "Coherent fortress/bank plan with only defensive or committed cannon rows.", ("bank", "upgrade"),
))
register_expert_set(ExpertSet(
    "aggressive", _has_any("+cannon", "+scout_", "+mixed", "+demo_", "+twoprong"),
    "Attack-first cannon, scout, demolisher and two-prong rows.", ("bank", "retaliate"),
))
register_expert_set(ExpertSet(
    "reactive", _has_any("reactive+"),
    "D3 path-traced breach reinforcement and defensive interceptor row.", ("bank", "upgrade"),
))
register_expert_set(ExpertSet(
    "economy", _has_any("economy+"),
    "E1 Factory economic domain; unavailable/no-op when the live cfg has no Factory.", ("bank", "upgrade"),
))
register_expert_set(ExpertSet(
    "siege", _has_any("siege+", "fortress+demo", "anchor+demo", "reactive+demo"),
    "O1 legal rear wall line plus one full affordable demolisher stack.", ("bank", "upgrade"),
))
register_expert_set(ExpertSet(
    "scout_rush", _has_any("scout_rush+", "fortress+scout", "anchor+scout", "reactive+scout"),
    "O2 least-turret-damage center launch with full config-affordable scout wave.", ("bank", "retaliate"),
))
register_expert_set(ExpertSet(
    "siege_flanked", _has_any("siege_flanked+"),
    "O3 demolisher stack from the side opposite D4's currently opened funnel.", ("bank", "upgrade"),
))
register_expert_set(ExpertSet(
    "maze", _has_any("maze+"),
    "D1 fast-simulator-validated serpentine walls with an all-in demolisher row.", ("bank", "upgrade"),
))
register_expert_set(ExpertSet(
    "funnel_v", _has_any("funnel_v+", "fortress+", "anchor+"),
    "D2 corner-anchored V perimeter, hold/scout variants.", ("bank", "upgrade"),
))
register_expert_set(ExpertSet(
    "adaptive_gap", _has_any("adaptive_gap+"),
    "D4 weaker-enemy-flank opening with coupled opposite-side demolisher variant.", ("bank", "upgrade"),
))
register_expert_set(ExpertSet(
    "moe", lambda label: any(_REGISTRY[name].allows(label) for name in (
        "siege", "scout_rush", "siege_flanked", "maze", "funnel_v", "reactive",
        "adaptive_gap", "economy", "fortress")),
    "Union of named MoE portfolio domains; individual rows stay expert-restricted.",
    ("bank", "upgrade"),
))
