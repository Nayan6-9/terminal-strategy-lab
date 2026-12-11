"""Small, pluggable row-domain hook for future MoE gates.

An expert set owns only a domain restriction; the existing enumerator and value function stay
unchanged.  A future gate can register a set or select one per turn without coupling to search.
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
        # Never make a configuration error turn into an empty-domain forfeit.
        return chosen or list(candidates[:1])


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
    "reactive", _has_any("reactive+", "+intercept", "fortress+hold"),
    "Breach response plus interceptor/fortress safety rows.", ("bank", "upgrade"),
))
register_expert_set(ExpertSet(
    "economy", _has_any("+hold", "anchor+intercept", "fortress+intercept"),
    "Bank-and-build rows that preserve a coherent economy plan.", ("bank", "upgrade"),
))
