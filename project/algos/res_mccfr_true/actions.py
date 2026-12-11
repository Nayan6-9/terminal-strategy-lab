"""Actor-symmetric, parameterized complete deployment abstraction.

Every support member is a complete stationary-plus-mobile deployment.  The
generator first constructs parameterized build, breach-repair, upgrade,
removal, bank, PI, EI, SI, mixed, lane, and budget variants, then resolves each
through the validated legality/affordability compiler.  An optional support cap
uses coverage-first stratification; it may never collapse to hold/defense/one
attack while another reachable mobile or stationary family exists.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import math
from typing import Any, Iterable, Mapping, Sequence

try:
    from algos.res_cfr.core.candidates.compiler import (
        _REPAIR_LEFT_LOCAL,
        _REPAIR_RIGHT_LOCAL,
        _local_template,
        _rank_lanes,
        _reactive_repair_intent,
    )
    from algos.res_cfr.core.candidates.mechanics import (
        ConfigView,
        actor_xy,
        MOBILE_CAP,
        count,
        local_xy,
        own_territory,
        player_resources,
        PublicStructure,
        spawn_tiles,
        structures_of,
    )
    from algos.res_cfr.core.candidates.model import FullAction, MobileOp, StationaryOp, as_full_action
except ImportError:  # A built submission vendors the validated packages as core.*.
    from core.candidates.compiler import (  # type: ignore[no-redef]
        _REPAIR_LEFT_LOCAL,
        _REPAIR_RIGHT_LOCAL,
        _local_template,
        _rank_lanes,
        _reactive_repair_intent,
    )
    from core.candidates.mechanics import (  # type: ignore[no-redef]
        ConfigView,
        actor_xy,
        MOBILE_CAP,
        count,
        local_xy,
        own_territory,
        player_resources,
        PublicStructure,
        spawn_tiles,
        structures_of,
    )
    from core.candidates.model import FullAction, MobileOp, StationaryOp, as_full_action  # type: ignore[no-redef]

from .util import deadline_expired


WALL, SUPPORT, TURRET = 0, 1, 2
SCOUT, DEMOLISHER, INTERCEPTOR = 3, 4, 5


# Geometry only.  Costs, health, upgrade effects, routes, and affordability all
# come from cfg and the compiler.  Prefix lengths make construction incremental.
_DEFENSE_STREAM_LOCAL: tuple[tuple[str, int | None, int, int], ...] = (
    ("build", WALL, 3, 11), ("build", TURRET, 3, 10),
    ("build", WALL, 24, 11), ("build", TURRET, 24, 10),
    ("build", WALL, 0, 13), ("build", WALL, 1, 12),
    ("build", WALL, 27, 13), ("build", WALL, 26, 12),
    ("build", TURRET, 6, 9), ("build", TURRET, 21, 9),
    ("build", SUPPORT, 10, 5), ("build", SUPPORT, 17, 5),
    ("build", WALL, 8, 9), ("build", WALL, 19, 9),
    ("build", TURRET, 8, 8), ("build", TURRET, 19, 8),
)


def _clean_fractions(values: Iterable[float]) -> tuple[float, ...]:
    result = sorted({float(value) for value in values if math.isfinite(float(value)) and 0.0 < float(value) <= 1.0})
    if not result:
        raise ValueError("at least one mobile budget fraction is required")
    return tuple(result)


@dataclass(frozen=True)
class AbstractionSpec:
    """Versioned knobs for the public restricted action space."""

    incremental_steps: tuple[int, ...] = (1, 2, 4, 8, 16)
    repair_steps: tuple[int, ...] = (1, 2, 4, 8)
    upgrade_steps: tuple[int, ...] = (1, 2, 4, 8)
    removal_steps: tuple[int, ...] = (1, 2, 4)
    mobile_budget_fractions: tuple[float, ...] = (0.25, 0.5, 0.75, 1.0)
    lane_count: int = 3
    include_cross_product: bool = True
    max_actions: int | None = None
    version: int = 6

    def __post_init__(self) -> None:
        for name in ("incremental_steps", "repair_steps", "upgrade_steps", "removal_steps"):
            cleaned = tuple(sorted({max(1, int(value)) for value in getattr(self, name)}))
            object.__setattr__(self, name, cleaned)
        object.__setattr__(self, "mobile_budget_fractions", _clean_fractions(self.mobile_budget_fractions))
        object.__setattr__(self, "lane_count", max(1, min(8, int(self.lane_count))))
        if self.max_actions is not None:
            object.__setattr__(self, "max_actions", max(1, int(self.max_actions)))
        object.__setattr__(self, "version", int(self.version))

    def canonical_dict(self) -> Mapping[str, Any]:
        return {
            "v": self.version,
            "incremental": self.incremental_steps,
            "repair": self.repair_steps,
            "upgrade": self.upgrade_steps,
            "removal": self.removal_steps,
            "mobile_fractions": self.mobile_budget_fractions,
            "lanes": self.lane_count,
            "cross": self.include_cross_product,
            "max_actions": self.max_actions,
        }

    def digest(self) -> str:
        raw = json.dumps(self.canonical_dict(), sort_keys=True, separators=(",", ":"), allow_nan=False)
        return hashlib.sha256(raw.encode("ascii")).hexdigest()

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "AbstractionSpec":
        return cls(
            incremental_steps=tuple(value.get("incremental", (1, 2, 4, 8, 16))),
            repair_steps=tuple(value.get("repair", (1, 2, 4, 8))),
            upgrade_steps=tuple(value.get("upgrade", (1, 2, 4, 8))),
            removal_steps=tuple(value.get("removal", (1, 2, 4))),
            mobile_budget_fractions=tuple(value.get("mobile_fractions", (0.25, 0.5, 0.75, 1.0))),
            lane_count=int(value.get("lanes", 3)),
            include_cross_product=bool(value.get("cross", True)),
            max_actions=value.get("max_actions"),
            version=int(value.get("v", 6)),
        )


@dataclass(frozen=True)
class ActionChoice:
    """One resolved complete action with state-portable semantic aliases."""

    action: FullAction
    player: int
    tokens: tuple[str, ...]
    families: tuple[str, ...]
    action_id: bytes = field(init=False, repr=False)

    def __post_init__(self) -> None:
        tokens = tuple(sorted({str(token) for token in self.tokens}))
        families = tuple(sorted({str(family) for family in self.families}))
        if not tokens:
            raise ValueError("action choice needs a semantic token")
        object.__setattr__(self, "tokens", tokens)
        object.__setattr__(self, "families", families)
        object.__setattr__(self, "action_id", hashlib.sha256(self.action.canonical_bytes(self.player)).digest())

    @property
    def token(self) -> str:
        return self.tokens[0]


@dataclass(frozen=True)
class ActionSupport:
    actions: tuple[ActionChoice, ...]
    player: int
    complete: bool
    abstraction_hash: str
    diagnostics: tuple[str, ...] = ()

    def require_complete(self) -> "ActionSupport":
        if not self.complete:
            raise RuntimeError("action support is incomplete: " + ";".join(self.diagnostics))
        return self

    def family_names(self) -> frozenset[str]:
        return frozenset(family for choice in self.actions for family in choice.families)


@dataclass(frozen=True)
class _Plan:
    token: str
    family: str
    intents: tuple[tuple[Any, ...], ...]


def _resolve_complete_action(
    state: Any,
    player: int,
    view: ConfigView,
    structures: Sequence[Any],
    stationary_intents: Iterable[tuple[Any, ...]],
    mobile_intents: Iterable[tuple[Any, ...]],
    label: str,
) -> FullAction:
    """Resolve a legal full action without treating a sealed route as illegal.

    Terminal permits a mobile spawn on an open edge tile even when the static
    pre-action board has no complete path: combat/removals can open one and the
    engine has defined self-destruct routing otherwise.  The older candidate
    guard intentionally omitted such deployments and also rejected any new
    build once a static board was already sealed.  This resolver retains its
    actor-symmetric cfg/resource/occupancy/upgrade rules but leaves all path
    consequences to the exact transition backend.
    """

    resources = player_resources(state, player)
    remaining_sp, remaining_mp = float(resources.sp), float(resources.mp)
    current = {(int(item.x), int(item.y)): item for item in structures}
    occupied = set(current)
    realized_stationary = []
    for intent in stationary_intents:
        try:
            kind, raw_unit, x, y = intent
            kind = str(kind)
            unit = int(raw_unit) if raw_unit is not None else -1
            x, y = int(x), int(y)
        except (TypeError, ValueError, OverflowError):
            continue
        if kind == "build":
            if unit not in view.units:
                continue
            spec = view.unit(unit)
            if (not spec.stationary or not own_territory(x, y, player, view.board_size)
                    or (x, y) in occupied or spec.cost_sp <= 1.0e-9
                    or remaining_sp + 1.0e-9 < spec.cost_sp):
                continue
            remaining_sp -= spec.cost_sp
            current[(x, y)] = PublicStructure(x, y, unit, player)
            occupied.add((x, y))
            realized_stationary.append(StationaryOp("build", unit, x, y))
        elif kind == "upgrade":
            existing = current.get((x, y))
            if (existing is None or int(existing.player) != player
                    or bool(existing.pending_removal) or bool(existing.upgraded)):
                continue
            spec = view.unit(int(existing.unit))
            if (not spec.stationary or not spec.upgrade_meaningful() or spec.upgrade_sp <= 1.0e-9
                    or remaining_sp + 1.0e-9 < spec.upgrade_sp
                    or remaining_mp + 1.0e-9 < spec.upgrade_mp):
                continue
            remaining_sp -= spec.upgrade_sp
            remaining_mp -= spec.upgrade_mp
            current[(x, y)] = PublicStructure(
                x, y, int(existing.unit), player, True, bool(existing.pending_removal), float(existing.hp),
            )
            realized_stationary.append(StationaryOp("upgrade", int(existing.unit), x, y))
        elif kind == "remove":
            existing = current.get((x, y))
            if existing is None or int(existing.player) != player or bool(existing.pending_removal):
                continue
            current[(x, y)] = PublicStructure(
                x, y, int(existing.unit), player, bool(existing.upgraded), True, float(existing.hp),
            )
            realized_stationary.append(StationaryOp("remove", int(existing.unit), x, y))

    realized = []
    deployed_total = 0
    legal_spawns = set(spawn_tiles(player, view.board_size))
    for intent in mobile_intents:
        try:
            raw_unit, x, y, requested = intent
            unit, x, y = int(raw_unit), int(x), int(y)
        except (TypeError, ValueError, OverflowError):
            continue
        spec = view.unit(unit)
        room = MOBILE_CAP - deployed_total
        if unit not in view.units or spec.stationary or room <= 0:
            continue
        if (x, y) not in legal_spawns or (x, y) in occupied or spec.cost_mp <= 1.0e-9:
            continue
        affordable = max(0, int((remaining_mp + 1.0e-9) // spec.cost_mp))
        deployed = min(max(0, count(requested, 0, lower=0, upper=MOBILE_CAP)), room, affordable)
        if deployed <= 0:
            continue
        remaining_mp -= deployed * spec.cost_mp
        deployed_total += deployed
        realized.append(MobileOp(unit, x, y, deployed))
    return as_full_action(
        realized_stationary,
        realized,
        label=label,
        board_size=view.board_size,
    )


class CompleteActionGenerator:
    """Compile public-information-only complete actions for either actor."""

    def __init__(self, spec: AbstractionSpec | None = None) -> None:
        self.spec = spec or AbstractionSpec()

    @staticmethod
    def _token(stationary: str, mobile: str) -> str:
        return json.dumps({"s": stationary, "m": mobile}, sort_keys=True, separators=(",", ":"))

    def _stationary_plans(self, state: Any, player: int, view: ConfigView, structures: Sequence[Any]) -> tuple[_Plan, ...]:
        plans: list[_Plan] = [_Plan("bank", "bank", ())]
        defense = _local_template(_DEFENSE_STREAM_LOCAL, player, view.board_size)
        occupied = {(int(item.x), int(item.y)) for item in structures}
        safe_reserve = tuple(
            intent for intent in defense
            if (int(intent[2]), int(intent[3])) not in occupied
        )[:2]
        if safe_reserve:
            # Unlike a fixed prefix, this exact fallback advances to the next
            # unoccupied defensive cells on descendants of an earlier reserve.
            plans.append(_Plan("reserve:safe", "build", safe_reserve))
        for step in self.spec.incremental_steps:
            plans.append(_Plan(f"build:prefix:{step}", "build", tuple(defense[:step])))

        # Generic left/right repairs remain available before the first breach;
        # exact public breach locations add a third, state-specific repair stream.
        for side, template in (("left", _REPAIR_LEFT_LOCAL), ("right", _REPAIR_RIGHT_LOCAL)):
            intents = _local_template(template, player, view.board_size)
            for step in self.spec.repair_steps:
                plans.append(_Plan(f"repair:{side}:{step}", "repair", tuple(intents[:step])))
        reactive = tuple(_reactive_repair_intent(state, player, view))
        if reactive:
            for step in self.spec.repair_steps:
                plans.append(_Plan(f"repair:breach:{step}", "repair", reactive[:step]))

        upgradeable = []
        removable = []
        for structure in structures:
            if int(structure.player) != player or bool(structure.pending_removal):
                continue
            lx, ly = local_xy(int(structure.x), int(structure.y), player, view.board_size)
            if not bool(structure.upgraded) and view.unit(int(structure.unit)).upgrade_meaningful():
                upgradeable.append((ly, lx, ("upgrade", None, int(structure.x), int(structure.y))))
            removable.append((float(structure.hp), ly, lx, ("remove", None, int(structure.x), int(structure.y))))
        upgradeable.sort()
        if not upgradeable:
            x, y = actor_xy(13, 9, player, view.board_size)
            upgradeable = [(9, 13, ("build", TURRET, x, y)), (9, 13, ("upgrade", None, x, y))]
        upgrade_stream = tuple(item[-1] for item in upgradeable)
        for step in self.spec.upgrade_steps:
            plans.append(_Plan(f"upgrade:prefix:{step}", "upgrade", upgrade_stream[:step]))

        # Removal is a reachable repair/re-route decision, not silently omitted.
        removable.sort()
        removal_stream = tuple(item[-1] for item in removable)
        for step in self.spec.removal_steps:
            if removal_stream:
                plans.append(_Plan(f"remove:damaged:{step}", "remove", removal_stream[:step]))
        return tuple(plans)

    @staticmethod
    def _allocate_mix(view: ConfigView, mp: float, fraction: float, units: tuple[int, ...]) -> tuple[int, ...]:
        budget = max(0.0, float(mp) * float(fraction))
        share = budget / max(1, len(units))
        counts = []
        spent = 0.0
        for unit in units:
            cost = float(view.unit(unit).cost_mp)
            count = 0 if cost <= 1.0e-9 else max(0, int((share + 1.0e-9) // cost))
            counts.append(count)
            spent += count * max(0.0, cost)
        # Deterministically spend a remainder on the cheapest listed unit.
        ranked = sorted(range(len(units)), key=lambda index: (view.unit(units[index]).cost_mp, units[index]))
        for index in ranked:
            cost = float(view.unit(units[index]).cost_mp)
            if cost > 1.0e-9:
                counts[index] += max(0, int((budget - spent + 1.0e-9) // cost))
                break
        return tuple(counts)

    def _mobile_plans(self, state: Any, player: int, view: ConfigView, structures: Sequence[Any]) -> tuple[_Plan, ...]:
        plans: list[_Plan] = [_Plan("none", "mobile_none", ())]
        lanes = tuple(_rank_lanes(state, player, view, tuple(structures)))[: self.spec.lane_count]
        if not lanes:
            occupied = {(int(item.x), int(item.y)) for item in structures}
            legal = [xy for xy in spawn_tiles(player, view.board_size) if xy not in occupied]
            targets = tuple(actor_xy(x, y, player, view.board_size) for x, y in (
                (11, 2), (16, 2), (13, 0), (0, 13), (27, 13),
            ))
            fallback = []
            for target in targets:
                candidates = [xy for xy in legal if xy not in fallback]
                if not candidates:
                    break
                fallback.append(min(candidates, key=lambda xy: (
                    abs(xy[0] - target[0]) + abs(xy[1] - target[1]),
                    local_xy(xy[0], xy[1], player, view.board_size)[1],
                    local_xy(xy[0], xy[1], player, view.board_size)[0],
                )))
                if len(fallback) >= self.spec.lane_count:
                    break
            lanes = tuple(fallback)
        if not lanes:
            return tuple(plans)
        mp = float(player_resources(state, player).mp)
        for lane_index, lane in enumerate(lanes):
            for fraction in self.spec.mobile_budget_fractions:
                fraction_token = format(fraction, ".6g")
                for unit, family in ((SCOUT, "mobile_pi"), (DEMOLISHER, "mobile_ei"), (INTERCEPTOR, "mobile_si")):
                    cost = float(view.unit(unit).cost_mp)
                    count = 0 if cost <= 1.0e-9 else int((mp * fraction + 1.0e-9) // cost)
                    if count > 0:
                        plans.append(_Plan(
                            f"{family}:lane:{lane_index}:budget:{fraction_token}", family,
                            ((unit, lane[0], lane[1], count),),
                        ))
                for mix in ((SCOUT, DEMOLISHER), (SCOUT, INTERCEPTOR),
                            (DEMOLISHER, INTERCEPTOR), (SCOUT, DEMOLISHER, INTERCEPTOR)):
                    counts = self._allocate_mix(view, mp, fraction, mix)
                    intents = tuple((unit, lane[0], lane[1], count) for unit, count in zip(mix, counts) if count > 0)
                    if len(intents) >= 2:
                        code = "-".join(str(unit) for unit in mix)
                        plans.append(_Plan(
                            f"mobile_mixed:{code}:lane:{lane_index}:budget:{fraction_token}",
                            "mobile_mixed", intents,
                        ))

        if len(lanes) >= 2:
            for fraction in self.spec.mobile_budget_fractions:
                for unit, family in ((SCOUT, "mobile_pi"), (DEMOLISHER, "mobile_ei"), (INTERCEPTOR, "mobile_si")):
                    cost = float(view.unit(unit).cost_mp)
                    total = 0 if cost <= 1.0e-9 else int((mp * fraction + 1.0e-9) // cost)
                    left, right = total // 2, total - total // 2
                    if left > 0 and right > 0:
                        plans.append(_Plan(
                            f"{family}:split:0-1:budget:{format(fraction, '.6g')}", family,
                            ((unit, lanes[0][0], lanes[0][1], left),
                             (unit, lanes[1][0], lanes[1][1], right)),
                        ))
        return tuple(plans)

    @staticmethod
    def _coverage_cap(choices: Sequence[ActionChoice], cap: int) -> tuple[ActionChoice, ...]:
        for choice in choices:
            kinds = {operation.kind for operation in choice.action.stationary}
            if "upgrade" in choice.families and "upgrade" not in kinds:
                raise ValueError("upgrade family lacks a realized upgrade operation")
            if "remove" in choice.families and "remove" not in kinds:
                raise ValueError("remove family lacks a realized remove operation")
        hold = next((choice for choice in choices if choice.action.is_hold), None)
        safe_token = CompleteActionGenerator._token("reserve:safe", "none")
        safe = next((
            choice for choice in choices
            if safe_token in choice.tokens
            and bool(choice.action.stationary)
            and not choice.action.mobile
            and all(operation.kind == "build" for operation in choice.action.stationary)
        ), None)
        if hold is None:
            raise ValueError("resolved support has no exact hold action")
        # Some evolved public states have no affordable, empty structure
        # location.  Exact hold is then the only truthful no-mobile reserve;
        # requiring an imaginary build would make a valid H3 node incomplete.
        # If a reserve build does exist, retain that concrete action before
        # the family set-cover pass.
        mandatory = [hold] + ([safe] if safe is not None else [])
        if cap < len(mandatory):
            raise ValueError(f"max_actions={cap} cannot retain hold and safe reserve")

        available = {family for choice in choices for family in choice.families if family != "mobile_none"}
        required = {family for family in (
            "bank", "build", "repair", "upgrade", "remove",
            "mobile_pi", "mobile_ei", "mobile_si", "mobile_mixed", "combined",
        ) if family in available}
        if cap < len(required):
            raise ValueError(
                f"max_actions={cap} cannot retain {len(required)} reachable abstraction families"
            )
        remaining = [
            choice for choice in sorted(choices, key=lambda choice: (choice.token, choice.action_id))
            if choice not in mandatory
        ]
        selected: list[ActionChoice] = list(mandatory)
        uncovered = set(required).difference(
            family for choice in selected for family in choice.families
        )
        while uncovered:
            if len(selected) >= cap:
                raise ValueError(f"max_actions={cap} cannot retain mandatory actions and family coverage")
            best = max(
                remaining,
                key=lambda choice: (len(uncovered.intersection(choice.families)),
                                    tuple(-byte for byte in choice.action_id)),
            )
            if not uncovered.intersection(best.families):
                raise ValueError("reachable family has no resolved action")
            selected.append(best)
            remaining.remove(best)
            uncovered.difference_update(best.families)
        # Round-robin by primary family retains parameter diversity before token fill.
        family_buckets: dict[str, list[ActionChoice]] = {}
        for choice in remaining:
            primary = next((family for family in choice.families if family != "combined"), "other")
            family_buckets.setdefault(primary, []).append(choice)
        names = sorted(family_buckets)
        while len(selected) < cap and names:
            next_names = []
            for name in names:
                bucket = family_buckets[name]
                if bucket and len(selected) < cap:
                    selected.append(bucket.pop(0))
                if bucket:
                    next_names.append(name)
            names = next_names
        return tuple(sorted(selected, key=lambda choice: choice.action_id))

    def generate(self, state: Any, player: int, cfg: Any, *, deadline: Any = None) -> ActionSupport:
        player = 2 if int(player) == 2 else 1
        abstraction_hash = self.spec.digest()
        if deadline_expired(deadline):
            return ActionSupport((), player, False, abstraction_hash, ("deadline-before-support",))
        try:
            view = ConfigView(cfg)
            structures = structures_of(state)
            stationary = self._stationary_plans(state, player, view, structures)
            mobile = self._mobile_plans(state, player, view, structures)
        except (KeyboardInterrupt, SystemExit):
            raise
        except Exception as exc:
            return ActionSupport((), player, False, abstraction_hash,
                                 ("state-or-config-unavailable:" + type(exc).__name__,))

        pairs: list[tuple[_Plan, _Plan]] = []
        none = mobile[0]
        bank = stationary[0]
        pairs.extend((plan, none) for plan in stationary)
        pairs.extend((bank, plan) for plan in mobile[1:])
        if self.spec.include_cross_product:
            pairs.extend((left, right) for left in stationary[1:] for right in mobile[1:])

        merged: dict[bytes, dict[str, Any]] = {}
        for left, right in pairs:
            if deadline_expired(deadline):
                return ActionSupport((), player, False, abstraction_hash, ("deadline-during-support",))
            action = _resolve_complete_action(
                state, player, view, structures, left.intents, right.intents,
                f"{left.token}+{right.token}",
            )
            # Do not let an unaffordable/occupied intent masquerade as family
            # coverage or as a portable semantic alias.  Its actually realized
            # stationary-only/mobile-only action is already generated by the
            # bank/none axes above.
            if left.family != "bank" and not action.stationary:
                continue
            if right.family != "mobile_none" and not action.mobile:
                continue
            action_id = hashlib.sha256(action.canonical_bytes(player)).digest()
            token = self._token(left.token, right.token)
            stationary_kinds = {operation.kind for operation in action.stationary}
            families = {right.family}
            if left.family == "upgrade":
                # The empty-board upgrade stream starts with a prerequisite
                # build. Prefix 1 therefore realizes only a build and must not
                # masquerade as upgrade coverage.
                if "build" in stationary_kinds:
                    families.add("build")
                if "upgrade" in stationary_kinds:
                    families.add("upgrade")
            elif left.family == "remove":
                if "remove" in stationary_kinds:
                    families.add("remove")
            else:
                families.add(left.family)
            if left.family != "bank" and right.family != "mobile_none":
                families.add("combined")
            entry = merged.setdefault(action_id, {"action": action, "tokens": set(), "families": set()})
            entry["tokens"].add(token)
            entry["families"].update(families)

        choices = tuple(sorted((
            ActionChoice(entry["action"], player, tuple(entry["tokens"]), tuple(entry["families"]))
            for entry in merged.values()
        ), key=lambda choice: choice.action_id))
        if not choices:
            return ActionSupport((), player, False, abstraction_hash, ("empty-resolved-support",))
        try:
            if self.spec.max_actions is not None and len(choices) > self.spec.max_actions:
                choices = self._coverage_cap(choices, self.spec.max_actions)
        except ValueError as exc:
            return ActionSupport((), player, False, abstraction_hash, ("coverage-cap:" + str(exc),))
        if deadline_expired(deadline):
            return ActionSupport((), player, False, abstraction_hash, ("deadline-after-support",))
        return ActionSupport(choices, player, True, abstraction_hash,
                             (f"resolved-actions={len(choices)}",))


__all__ = ["AbstractionSpec", "ActionChoice", "ActionSupport", "CompleteActionGenerator"]
