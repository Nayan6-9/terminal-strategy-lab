"""Model-independent live boundary for the shared ML2 state/action ABI.

This module deliberately does not load a model or choose an action.  It only:

* turns an already-public pre-deploy state into the exact ML2 feature state
  and deterministic candidate support;
* binds a later candidate index to that compilation's immutable provenance;
* converts the bound actor-bottom action back to the existing absolute
  ``core.candidates`` action type before an optional mutation callback runs.

No API in this module accepts a current action, transition, reward, successor,
or outcome.  The shared compiler remains the authority for public-state
validation, legality, catalog semantics, candidate order, and action hashes.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import time
from typing import Any, Callable, Mapping, Sequence, TypeVar

try:  # Repository layout: algos.hybrid_clean.runtime
    from ..core.candidates.model import (
        FullAction as CandidateFullAction,
        MobileOp,
        StationaryOp,
    )
    from ..core.game.model import PublicState, thaw_value
except (ImportError, ValueError):  # Flat upload layout: runtime + core
    import core.game as _flat_core_game

    from core.candidates.model import (  # type: ignore[no-redef]
        FullAction as CandidateFullAction,
        MobileOp,
        StationaryOp,
    )
    from core.game.model import PublicState, thaw_value  # type: ignore[no-redef]

    # The deployed ML2 ABI owns semantic action hashes and imports the same
    # game core by its repository-qualified name.  Bind that name to the
    # already-imported flat package; this is an import-layout alias, not a
    # second implementation of action identity or geometry.
    sys.modules.setdefault("algos.hybrid_clean.core.game", _flat_core_game)
    for _module_name, _module in tuple(sys.modules.items()):
        if _module_name.startswith("core.game."):
            sys.modules.setdefault(f"algos.hybrid_clean.{_module_name}", _module)

try:
    from .live_adapter import LivePublicState
except (ImportError, ValueError):  # pragma: no cover - direct flat import fallback
    from runtime.live_adapter import LivePublicState  # type: ignore[no-redef]

from tools.ml2.data.candidate_compiler import (
    CandidateCatalog,
    CompiledCandidateSupport,
    compile_candidate_support,
)
from tools.ml2.data.contract import PUBLIC_STATE_VERSION
from tools.ml2.data.util import sha256_json
from tools.ml2.modeling.abi import (
    FullAction as ML2FullAction,
    absolute_xy,
    canonical_state,
    validate_feature_state,
)


ML2_LIVE_CAP = 64
ML2_LIVE_BASE_WIDTH = 12
ML2_LIVE_SOURCE = "public_predeploy"
_BOARD_SIZE = 28
_CATALOG_MAX_BYTES = 4 * 1024 * 1024
_STRUCTURE_UNITS = {"wall": 0, "support": 1, "turret": 2}
_MOBILE_UNITS = {"PI": 3, "EI": 4, "SI": 5}
_HISTORY_KEYS = frozenset(("spawns", "breaches", "placements", "resources"))
_T = TypeVar("_T")


class ML2LiveAdapterError(RuntimeError):
    """The live input or selected candidate cannot safely cross the boundary."""


class ML2LiveDeadlineExceeded(ML2LiveAdapterError):
    """A tagged deadline error that existing runtime guards must not swallow."""

    _terminal_deadline = True


def _actor(value: Any) -> int:
    if type(value) is not int or value not in (1, 2):
        raise ML2LiveAdapterError("actor must be integer player 1 or 2")
    return value


def _mirror(value: Any) -> bool:
    if not isinstance(value, bool):
        raise ML2LiveAdapterError("mirror must be boolean")
    return value


def _check_deadline(deadline: float | None, clock: Callable[[], float] = time.monotonic) -> None:
    if deadline is None:
        return
    if isinstance(deadline, bool) or not isinstance(deadline, (int, float)):
        raise ML2LiveAdapterError("deadline must be a finite monotonic timestamp")
    absolute = float(deadline)
    if not math.isfinite(absolute):
        raise ML2LiveAdapterError("deadline must be a finite monotonic timestamp")
    if clock() >= absolute:
        raise ML2LiveDeadlineExceeded("ML2 live boundary deadline exceeded")


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _json_without_duplicate_keys(raw: bytes, label: str) -> Mapping[str, Any]:
    def object_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate object key {key!r}")
            result[key] = value
        return result

    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=object_pairs)
    except (UnicodeError, json.JSONDecodeError, ValueError) as exc:
        raise ML2LiveAdapterError(f"{label} is not strict UTF-8 JSON: {exc}") from exc
    if not isinstance(value, Mapping):
        raise ML2LiveAdapterError(f"{label} root must be an object")
    return value


def load_frozen_catalog(
    catalog: CandidateCatalog | Mapping[str, Any] | str | os.PathLike[str],
    *,
    expected_catalog_sha256: str | None = None,
    expected_file_sha256: str | None = None,
    deadline: float | None = None,
) -> CandidateCatalog:
    """Load and validate one TRAIN-frozen catalog mapping or local JSON asset.

    ``expected_catalog_sha256`` binds the canonical parsed contents, while
    ``expected_file_sha256`` optionally binds the exact bytes of a path asset.
    """

    _check_deadline(deadline)
    file_digest: str | None = None
    try:
        if isinstance(catalog, CandidateCatalog):
            parsed = catalog
        elif isinstance(catalog, Mapping):
            parsed = CandidateCatalog.from_mapping(copy.deepcopy(dict(catalog)))
        elif isinstance(catalog, (str, os.PathLike)):
            path = Path(catalog)
            try:
                size = path.stat().st_size
                if not path.is_file() or size > _CATALOG_MAX_BYTES:
                    raise ML2LiveAdapterError(
                        f"catalog path must be a file of at most {_CATALOG_MAX_BYTES} bytes"
                    )
                raw = path.read_bytes()
            except ML2LiveAdapterError:
                raise
            except OSError as exc:
                raise ML2LiveAdapterError(f"catalog path cannot be read: {exc}") from exc
            file_digest = _sha256_bytes(raw)
            parsed = CandidateCatalog.from_mapping(_json_without_duplicate_keys(raw, "catalog"))
        else:
            raise ML2LiveAdapterError("catalog must be a frozen catalog, mapping, or filesystem path")
    except ML2LiveAdapterError:
        raise
    except (TypeError, ValueError) as exc:
        raise ML2LiveAdapterError(f"invalid frozen candidate catalog: {exc}") from exc
    _check_deadline(deadline)
    if expected_catalog_sha256 is not None and parsed.sha256 != expected_catalog_sha256:
        raise ML2LiveAdapterError("candidate catalog content hash mismatch")
    if expected_file_sha256 is not None:
        if file_digest is None:
            raise ML2LiveAdapterError("a catalog file hash requires a path catalog")
        if file_digest != expected_file_sha256:
            raise ML2LiveAdapterError("candidate catalog file hash mismatch")
    return parsed


def _player_mapping(player: Any) -> dict[str, Any]:
    return {
        "hp": getattr(player, "hp"),
        "sp": getattr(player, "sp"),
        "mp": getattr(player, "mp"),
    }


def _structure_mapping(structure: Any, *, live: bool) -> dict[str, Any]:
    if live:
        xy = [getattr(structure, "x"), getattr(structure, "y")]
        unit_type = getattr(structure, "unit")
        pending = getattr(structure, "pending_removal")
        removal_turn = None
    else:
        xy = list(getattr(structure, "xy"))
        unit_type = getattr(structure, "unit_type")
        removal_turn = getattr(structure, "removal_turn")
        pending = removal_turn is not None
    return {
        "player": getattr(structure, "player"),
        "type": unit_type,
        "xy": xy,
        "hp": getattr(structure, "hp"),
        "upgraded": getattr(structure, "upgraded"),
        "pending_removal": pending,
        "age": getattr(structure, "age"),
        "turn_start_removal": removal_turn,
    }


def public_state_mapping(state: LivePublicState | PublicState | Mapping[str, Any]) -> dict[str, Any]:
    """Return the neutral absolute public-state mapping consumed by ML2.

    Mapping inputs are copied without filtering.  This is intentional: the
    shared compiler must see and reject any unsupported/current-action field
    rather than having this adapter accidentally erase evidence of leakage.
    """

    if isinstance(state, Mapping):
        return copy.deepcopy(dict(state))
    if isinstance(state, LivePublicState):
        if getattr(state, "board_size") != _BOARD_SIZE:
            raise ML2LiveAdapterError("ML2 requires the 28x28 Terminal board")
        return {
            "schema_version": PUBLIC_STATE_VERSION,
            "turn": state.turn,
            "players": {1: _player_mapping(state.p1), 2: _player_mapping(state.p2)},
            "structures": [_structure_mapping(item, live=True) for item in state.structures],
            "mobiles": [],
            "identity_complete": state.identity_complete,
        }
    if isinstance(state, PublicState):
        return {
            "schema_version": PUBLIC_STATE_VERSION,
            "turn": state.turn,
            "players": {1: _player_mapping(state.p1), 2: _player_mapping(state.p2)},
            "structures": [_structure_mapping(item, live=False) for item in state.structures],
            "mobiles": [],
            "history_limit": state.history_limit,
            "next_uid": state.next_uid,
            "identity_complete": state.identity_complete,
            "version": state.version,
        }
    raise ML2LiveAdapterError("state must be LivePublicState, PublicState, or a public-state mapping")


def _event_payload(event: Any) -> Mapping[str, Any]:
    if hasattr(event, "payload_dict"):
        payload = event.payload_dict()
    else:
        payload = getattr(event, "payload", {})
        try:
            payload = thaw_value(payload)
        except (TypeError, ValueError):
            pass
    return payload if isinstance(payload, Mapping) else {}


def _append_core_history(
    result: dict[str, dict[int, list[dict[str, Any]]]], event: Any, current_turn: int
) -> None:
    turn = getattr(event, "turn", None)
    if type(turn) is not int or not 0 <= turn < current_turn:
        raise ML2LiveAdapterError("core history must be strictly prior to the live pre-deploy turn")
    age = max(1, current_turn - turn)
    if age > 4:
        return
    kind = str(getattr(event, "kind", "")).lower()
    player = getattr(event, "player", None)
    payload = _event_payload(event)
    if "breach" in kind:
        if type(player) is not int or player not in (1, 2):
            raise ML2LiveAdapterError("breach history requires the breaching player")
        raw_xy = payload.get("xy", payload.get("location"))
        entry: dict[str, Any] = {"age": age, "count": payload.get("count", 1)}
        if raw_xy is not None:
            entry["xy"] = list(raw_xy)
        result["breaches"][player].append(entry)
        return
    if kind == "joint_action_resolved":
        summary = payload.get("summary", {})
        if not isinstance(summary, Mapping):
            raise ML2LiveAdapterError("joint history summary must be an object")
        for owner, key in ((1, "p1_breaches"), (2, "p2_breaches")):
            count = summary.get(key, 0)
            if count:
                result["breaches"][owner].append({"age": age, "count": count})


def history_mapping(
    state: LivePublicState | PublicState | Mapping[str, Any],
    public_history: Mapping[str, Any] | Sequence[Any] | None,
) -> dict[str, Any]:
    """Normalize already-public, bounded history without accepting a transition."""

    source: Any = public_history
    if source is None:
        source = state.get("history", {}) if isinstance(state, Mapping) else getattr(state, "history", ())
    if isinstance(source, Mapping):
        return copy.deepcopy(dict(source))
    if not isinstance(source, Sequence) or isinstance(source, (str, bytes, bytearray)):
        raise ML2LiveAdapterError("public_history must be an ML2 mapping or bounded public sequence")
    if not source:
        return {}

    current_turn = state.get("turn") if isinstance(state, Mapping) else getattr(state, "turn", None)
    if type(current_turn) is not int or current_turn < 0:
        raise ML2LiveAdapterError("state turn must be a non-negative integer")
    grouped = {
        key: {1: [], 2: []}
        for key in _HISTORY_KEYS
    }
    for item in source:
        # The legacy LivePublicState stores only already-observed breach cells.
        # The breached half determines the attacking player unambiguously.
        if isinstance(item, Sequence) and not isinstance(item, (str, bytes, bytearray)):
            if len(item) != 2:
                raise ML2LiveAdapterError("legacy live breach history entries must be coordinates")
            try:
                x, y = item
            except (TypeError, ValueError) as exc:
                raise ML2LiveAdapterError("invalid legacy live breach coordinate") from exc
            if type(x) is not int or type(y) is not int:
                raise ML2LiveAdapterError("legacy live breach coordinates must contain integers")
            breacher = 2 if y < _BOARD_SIZE // 2 else 1
            grouped["breaches"][breacher].append({"xy": [x, y], "count": 1, "age": 1})
        elif hasattr(item, "kind") and hasattr(item, "turn"):
            _append_core_history(grouped, item, current_turn)
        else:
            raise ML2LiveAdapterError("unsupported public history entry")
    return {key: by_player for key, by_player in grouped.items() if any(by_player.values())}


@dataclass(frozen=True, slots=True)
class ML2CandidateSelection:
    """One index cryptographically bound to its exact compilation batch."""

    index: int
    action_hash: str
    actor: int
    mirror: bool
    feature_sha256: str
    order_sha256: str
    state_context_sha256: str
    catalog_sha256: str | None


@dataclass(frozen=True, slots=True)
class ML2LiveBatch:
    """Exact feature/support pair prepared before model-independent selection."""

    canonical_state: dict[str, Any]
    support: CompiledCandidateSupport
    public_state: dict[str, Any]
    history: dict[str, Any]
    catalog: CandidateCatalog
    feature_sha256: str

    @property
    def actor(self) -> int:
        return self.support.actor

    @property
    def mirror(self) -> bool:
        return self.support.mirror

    def selection(self, index: int, *, deadline: float | None = None) -> ML2CandidateSelection:
        _check_deadline(deadline)
        _validate_batch(self)
        if type(index) is not int or not 0 <= index < len(self.support.candidates):
            raise ML2LiveAdapterError("selected candidate index is outside the compiled support")
        return ML2CandidateSelection(
            index=index,
            action_hash=self.support.hashes[index],
            actor=self.actor,
            mirror=self.mirror,
            feature_sha256=self.feature_sha256,
            order_sha256=self.support.order_sha256,
            state_context_sha256=self.support.state_context_sha256,
            catalog_sha256=self.support.catalog_sha256,
        )


def prepare_ml2_live_batch(
    state: LivePublicState | PublicState | Mapping[str, Any],
    public_history: Mapping[str, Any] | Sequence[Any] | None,
    actor: int,
    mirror: bool,
    cfg: Mapping[str, Any],
    catalog: CandidateCatalog | Mapping[str, Any] | str | os.PathLike[str],
    *,
    expected_catalog_sha256: str | None = None,
    expected_catalog_file_sha256: str | None = None,
    deadline: float | None = None,
) -> ML2LiveBatch:
    """Build exact ML2 state features and cap-64/base-12 candidate support."""

    actor = _actor(actor)
    mirror = _mirror(mirror)
    _check_deadline(deadline)
    if not isinstance(cfg, Mapping):
        raise ML2LiveAdapterError("cfg must be a mapping")
    parsed_catalog = load_frozen_catalog(
        catalog,
        expected_catalog_sha256=expected_catalog_sha256,
        expected_file_sha256=expected_catalog_file_sha256,
        deadline=deadline,
    )
    public = public_state_mapping(state)
    history = history_mapping(state, public_history)
    context = {
        "public_state": public,
        "history": history,
        "state_source": ML2_LIVE_SOURCE,
        "public_state_sha256": sha256_json(public),
        "history_sha256": sha256_json(history),
    }
    _check_deadline(deadline)
    try:
        feature = canonical_state(
            public,
            actor,
            config=copy.deepcopy(dict(cfg)),
            history=history,
            mirror=mirror,
            state_source=ML2_LIVE_SOURCE,
        )
        support = compile_candidate_support(
            context,
            cfg,
            actor,
            mirror=mirror,
            cap=ML2_LIVE_CAP,
            base_width=ML2_LIVE_BASE_WIDTH,
            catalog=parsed_catalog,
        )
    except ML2LiveDeadlineExceeded:
        raise
    except (TypeError, ValueError, ArithmeticError) as exc:
        raise ML2LiveAdapterError(f"ML2 live compilation failed closed: {exc}") from exc
    _check_deadline(deadline)
    batch = ML2LiveBatch(feature, support, public, history, parsed_catalog, sha256_json(feature))
    _validate_batch(batch)
    return batch


def _validate_batch(batch: ML2LiveBatch) -> None:
    try:
        validate_feature_state(batch.canonical_state)
        if batch.canonical_state.get("state_source") != ML2_LIVE_SOURCE:
            raise ML2LiveAdapterError("feature source is not public_predeploy")
        if batch.canonical_state.get("actor") != batch.actor:
            raise ML2LiveAdapterError("feature/support actor mismatch")
        if batch.canonical_state.get("mirror") is not batch.mirror:
            raise ML2LiveAdapterError("feature/support mirror mismatch")
        if sha256_json(batch.canonical_state) != batch.feature_sha256:
            raise ML2LiveAdapterError("live feature hash mismatch")
        if batch.support.cap != ML2_LIVE_CAP or batch.support.base_width != ML2_LIVE_BASE_WIDTH:
            raise ML2LiveAdapterError("live support cap/base width mismatch")
        if sha256_json(batch.public_state) != batch.support.public_state_sha256:
            raise ML2LiveAdapterError("live public-state hash mismatch")
        if sha256_json(batch.history) != batch.support.history_sha256:
            raise ML2LiveAdapterError("live public-history hash mismatch")
        expected_context = sha256_json({
            "public_state": batch.public_state,
            "history": batch.history,
            "state_source": ML2_LIVE_SOURCE,
        })
        if expected_context != batch.support.state_context_sha256:
            raise ML2LiveAdapterError("live state-context hash mismatch")
        if batch.catalog.sha256 != batch.support.catalog_sha256:
            raise ML2LiveAdapterError("live catalog/support hash mismatch")
        hashes = batch.support.hashes
        if len(hashes) != len(set(hashes)):
            raise ML2LiveAdapterError("live support contains duplicate action hashes")
        if batch.support.order_sha256 != sha256_json(list(hashes)):
            raise ML2LiveAdapterError("live candidate order hash mismatch")
        if not (0 <= batch.support.bank_index < len(hashes)):
            raise ML2LiveAdapterError("live support bank index is invalid")
        if not (0 <= batch.support.safe_index < len(hashes)):
            raise ML2LiveAdapterError("live support safe index is invalid")
    except ML2LiveAdapterError:
        raise
    except (TypeError, ValueError, ArithmeticError) as exc:
        raise ML2LiveAdapterError(f"invalid ML2 live batch: {exc}") from exc


def selected_action_to_core(
    action: ML2FullAction,
    *,
    actor: int,
    mirror: bool,
    expected_action_hash: str | None = None,
) -> CandidateFullAction:
    """Convert a validated actor-bottom ML2 action to absolute coordinates."""

    actor = _actor(actor)
    mirror = _mirror(mirror)
    if not isinstance(action, ML2FullAction):
        raise ML2LiveAdapterError("selected action must be an ML2 FullAction")
    if action.actor != actor:
        raise ML2LiveAdapterError("selected action actor mismatch")
    if action.mirror is not mirror:
        raise ML2LiveAdapterError("selected action mirror mismatch")
    try:
        action_hash = action.action_hash
    except (TypeError, ValueError, ArithmeticError) as exc:
        raise ML2LiveAdapterError(f"selected action hash is invalid: {exc}") from exc
    if expected_action_hash is not None and action_hash != expected_action_hash:
        raise ML2LiveAdapterError("selected action hash mismatch")

    stationary: list[StationaryOp] = []
    mobile: list[MobileOp] = []
    try:
        for operation in action.stationary_ops:
            x, y = absolute_xy(operation.xy, actor, mirror)
            if operation.op in _STRUCTURE_UNITS:
                stationary.append(StationaryOp("build", _STRUCTURE_UNITS[operation.op], x, y))
            elif operation.op in ("upgrade", "remove"):
                stationary.append(StationaryOp(operation.op, None, x, y))
            else:  # FullAction validation should make this unreachable.
                raise ML2LiveAdapterError(f"unsupported stationary operation {operation.op!r}")
        for packet in action.mobile_packets:
            x, y = absolute_xy(packet.spawn, actor, mirror)
            mobile.append(MobileOp(_MOBILE_UNITS[packet.unit], x, y, packet.count))
    except ML2LiveAdapterError:
        raise
    except (KeyError, TypeError, ValueError, ArithmeticError) as exc:
        raise ML2LiveAdapterError(f"selected action conversion failed closed: {exc}") from exc
    return CandidateFullAction(
        stationary=tuple(stationary),
        mobile=tuple(mobile),
        board_size=_BOARD_SIZE,
    )


def resolve_ml2_selection(
    batch: ML2LiveBatch,
    selection: ML2CandidateSelection,
    *,
    deadline: float | None = None,
) -> CandidateFullAction:
    """Validate all batch/selection bindings, then return one absolute action."""

    _check_deadline(deadline)
    if not isinstance(batch, ML2LiveBatch):
        raise ML2LiveAdapterError("batch must be ML2LiveBatch")
    if not isinstance(selection, ML2CandidateSelection):
        raise ML2LiveAdapterError("selection must be ML2CandidateSelection")
    _validate_batch(batch)
    if selection.actor != batch.actor:
        raise ML2LiveAdapterError("selection actor mismatch")
    if selection.mirror is not batch.mirror:
        raise ML2LiveAdapterError("selection mirror mismatch")
    if selection.feature_sha256 != batch.feature_sha256:
        raise ML2LiveAdapterError("selection feature hash mismatch")
    if selection.order_sha256 != batch.support.order_sha256:
        raise ML2LiveAdapterError("selection candidate-order hash mismatch")
    if selection.state_context_sha256 != batch.support.state_context_sha256:
        raise ML2LiveAdapterError("selection state-context hash mismatch")
    if selection.catalog_sha256 != batch.support.catalog_sha256:
        raise ML2LiveAdapterError("selection catalog hash mismatch")
    if type(selection.index) is not int or not 0 <= selection.index < len(batch.support.candidates):
        raise ML2LiveAdapterError("selected candidate index is outside the compiled support")
    action = batch.support.actions[selection.index]
    if selection.action_hash != batch.support.hashes[selection.index]:
        raise ML2LiveAdapterError("selection action hash mismatch")
    result = selected_action_to_core(
        action,
        actor=batch.actor,
        mirror=batch.mirror,
        expected_action_hash=selection.action_hash,
    )
    _check_deadline(deadline)
    return result


def apply_ml2_selection(
    batch: ML2LiveBatch,
    selection: ML2CandidateSelection,
    mutate: Callable[[CandidateFullAction], _T],
    *,
    deadline: float | None = None,
) -> _T:
    """Resolve completely before invoking exactly one caller-owned mutation."""

    if not callable(mutate):
        raise ML2LiveAdapterError("mutate must be callable")
    action = resolve_ml2_selection(batch, selection, deadline=deadline)
    _check_deadline(deadline)
    return mutate(action)


# Compact aliases for callers that prefer the boundary concepts over ML2 names.
prepare_live_batch = prepare_ml2_live_batch
resolve_selection = resolve_ml2_selection
apply_selection = apply_ml2_selection


__all__ = [
    "ML2CandidateSelection",
    "ML2LiveAdapterError",
    "ML2LiveBatch",
    "ML2LiveDeadlineExceeded",
    "ML2_LIVE_BASE_WIDTH",
    "ML2_LIVE_CAP",
    "ML2_LIVE_SOURCE",
    "apply_ml2_selection",
    "apply_selection",
    "history_mapping",
    "load_frozen_catalog",
    "prepare_live_batch",
    "prepare_ml2_live_batch",
    "public_state_mapping",
    "resolve_ml2_selection",
    "resolve_selection",
    "selected_action_to_core",
]
