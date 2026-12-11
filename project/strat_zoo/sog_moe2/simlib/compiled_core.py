"""3-tier loader + Python adapter for the compiled action-phase core (`sim_rs`).

Tiers (first that works wins), mirroring the shipped top-5 design:
  1. `import sim_rs`            — a dev-installed / maturin-develop'd crate on sys.path.
  2. bundled `.so`             — a prebuilt per-platform abi3 extension in sim/sim_rs/,
                                 dlopen'd in-process by explicit path (the live-server path).
  3. pure-Python `simulator`   — the validated never-forfeit fallback (behaviour identical).

The validated pure-Python sim (sim/simulator.py, sim/pathfinder.py) is NOT modified; when the
core is absent every call transparently routes to it. `simulate_action_phase_rs(...)` mirrors
`simulator.simulate_action_phase(...)` exactly and is a drop-in for a search agent.
"""
from __future__ import annotations
import sys
import platform
import importlib
import importlib.util
import math
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from state import State, Player, Structure, Mobile  # noqa: E402
import simulator as _pysim  # noqa: E402
from pathfinder import in_bounds, target_edge_for_spawn  # noqa: E402

# search order for a bundled .so
_BUNDLE_DIRS = [_HERE / "sim_rs", _HERE]
_TAG = f"{platform.system()}-{platform.machine()}"  # e.g. Linux-x86_64, Darwin-arm64

_CORE = None
_BACKEND = "python"
_LOAD_ATTEMPTED = False


def _try_load():
    """Return (module_or_None, backend_str). Never raises."""
    # Tier 1: an importable sim_rs (installed / maturin develop).
    try:
        mod = importlib.import_module("sim_rs")
        if hasattr(mod, "simulate"):
            return mod, "rust-import"
    except Exception:
        pass
    # Tier 2: a bundled per-platform .so, loaded by explicit path.
    candidates = []
    for d in _BUNDLE_DIRS:
        candidates.append(d / f"sim_rs.{_TAG}.abi3.so")
        candidates.append(d / "sim_rs.abi3.so")
    for so in candidates:
        try:
            if not so.exists():
                continue
            spec = importlib.util.spec_from_file_location("sim_rs", str(so))
            if spec is None or spec.loader is None:
                continue
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            if hasattr(mod, "simulate"):
                return mod, "rust-bundled"
        except Exception:
            continue
    # Tier 3: pure-Python.
    return None, "python"


def load_core(force_reload: bool = False):
    global _CORE, _BACKEND, _LOAD_ATTEMPTED
    if force_reload or not _LOAD_ATTEMPTED:
        _CORE, _BACKEND = _try_load()
        _LOAD_ATTEMPTED = True
    return _CORE


def backend() -> str:
    load_core()
    return _BACKEND


def core_available() -> bool:
    return load_core() is not None


# --------------------------------------------------------------------------- config
# type_idx order: 0 FF, 1 EF, 2 DF, 3 PI, 4 EI, 5 SI. Row index = type_idx*2 + upgraded.
_CONFIG_ROWS_CACHE = {}


def config_rows(cfg):
    """Return immutable-for-a-game simulator rows, memoized by SimConfig identity."""
    cached = _CONFIG_ROWS_CACHE.get(id(cfg))
    if cached is not None:
        return cached
    rows = []
    for t in range(6):
        for up in (False, True):
            s = cfg.stat(t, up)
            rows.append([
                float(s.speed),
                float(s.dmg_mobile),
                float(s.dmg_struct),
                float(s.attack_range),
                float(s.shield_range),
                float(s.shield_per_unit),
                float(s.shield_bonus_per_y),
                float(s.self_destruct_mobile),
                float(s.self_destruct_struct),
                float(s.self_destruct_range),
                float(s.self_destruct_steps),
                float(s.breach_damage),
                float(s.metal_for_breach),
                float(s.refund_pct),
                float(s.turns_to_remove),
                float(s.cost_sp),
                float(cfg.full_hp(t, up)),
            ])
    _CONFIG_ROWS_CACHE[id(cfg)] = rows
    return rows


# --------------------------------------------------------------------------- marshaling
def marshal_state(state: State):
    structs = []
    for s in state.structures:
        rm = -1.0 if s.turn_start_removal is None else float(s.turn_start_removal)
        structs.append([
            float(s.xy[0]), float(s.xy[1]), float(s.type_idx), 1.0 if s.upgraded else 0.0,
            float(s.hp), float(s.iuid), float(s.player), rm,
        ])
    mobiles = []
    for m in state.mobiles:
        mobiles.append([
            float(m.xy[0]), float(m.xy[1]), float(m.type_idx), float(m.hp), float(m.shield),
            float(m.iuid), float(m.player), float(m.target_edge),
            float(m.steps_taken), float(m.move_buildup), float(m.last_move),
            1.0 if m.finished_navigating else 0.0, 1.0 if m.reached_target else 0.0,
            1.0 if m.breached else 0.0,
        ])
    players = [
        float(state.p1.hp), float(state.p1.sp), float(state.p1.mp),
        float(state.p2.hp), float(state.p2.sp), float(state.p2.mp),
    ]
    return structs, mobiles, players


# --------------------------------------------------------------------------- driver
def simulate_action_phase_rs(state: State, cfg, max_frames: int = 200, trace: bool = False,
                             safe: bool = False):
    """Drop-in for simulator.simulate_action_phase using the compiled core.

    Returns (post_state, summary, meta). `meta` carries {"backend", "trace"}. When the compiled
    core is unavailable this delegates to the pure-Python sim and returns its (post, summary, sim).

    `safe=True` wraps the compiled call in try/except and falls back to the pure-Python sim for
    THAT call on any error (panic->PyErr or marshal bug) — graceful per-call degradation for
    production. Keep `safe=False` (default) in the parity gate so real core bugs surface.
    """
    if safe and not getattr(state, "_trusted_core_input", False):
        state = _sanitize_state_if_needed(state)
    core = load_core()
    if core is None:
        post, summary, sim = _pysim.simulate_action_phase(state, cfg, max_frames=max_frames, trace=trace)
        return post, summary, {"backend": "python", "trace": getattr(sim, "trace", None), "sim": sim}
    if safe:
        try:
            return _run_core(state, cfg, core, max_frames, trace)
        except Exception as exc:
            # A wall-clock deadline raised at the C boundary must escape immediately. Treating it
            # as a simulator failure and starting the slower Python fallback defeats the watchdog.
            if getattr(exc, "_terminal_deadline", False):
                raise
            _disable_broken_core()
            return _run_python_fallback(state, cfg, max_frames, trace)
        except BaseException as exc:
            # PyO3 deliberately derives PanicException directly from BaseException, so the normal
            # `except Exception` never caught Rust panics. Catch that class specifically without
            # swallowing KeyboardInterrupt/SystemExit or other process-control exceptions.
            if exc.__class__.__name__ != "PanicException":
                raise
            _disable_broken_core()
            return _run_python_fallback(state, cfg, max_frames, trace)
    return _run_core(state, cfg, core, max_frames, trace)


def _finite(value, default=0.0, limit=1.0e30):
    try:
        out = float(value)
    except (TypeError, ValueError, OverflowError):
        return float(default)
    if math.isnan(out):
        return float(default)
    if math.isinf(out):
        return limit if out > 0 else -limit
    return max(-limit, min(limit, out))


def _state_is_valid(state):
    try:
        vals = (state.p1.hp, state.p1.sp, state.p1.mp,
                state.p2.hp, state.p2.sp, state.p2.mp)
        if not all(math.isfinite(float(v)) for v in vals):
            return False
        seen_uids = set()
        for s in state.structures:
            if s.type_idx not in (0, 1, 2) or s.player not in (1, 2) \
                    or not in_bounds(int(s.xy[0]), int(s.xy[1])) \
                    or not math.isfinite(float(s.hp)):
                return False
            uid = int(s.uid)
            if uid in seen_uids:
                return False
            seen_uids.add(uid)
        for m in state.mobiles:
            if m.type_idx not in (3, 4, 5) or m.player not in (1, 2) \
                    or m.target_edge not in (0, 1, 2, 3) \
                    or not in_bounds(int(m.xy[0]), int(m.xy[1])) \
                    or not math.isfinite(float(m.hp)) or not math.isfinite(float(m.shield)):
                return False
            uid = int(m.uid)
            if uid in seen_uids:
                return False
            seen_uids.add(uid)
        return True
    except (TypeError, ValueError, OverflowError, AttributeError):
        return False


def _sanitize_state_if_needed(state):
    """Fast valid-state pass-through; malformed direct states are deterministically filtered."""
    if _state_is_valid(state):
        return state
    p1 = Player(hp=_finite(getattr(state.p1, "hp", 0.0)),
                sp=max(0.0, _finite(getattr(state.p1, "sp", 0.0))),
                mp=max(0.0, _finite(getattr(state.p1, "mp", 0.0))))
    p2 = Player(hp=_finite(getattr(state.p2, "hp", 0.0)),
                sp=max(0.0, _finite(getattr(state.p2, "sp", 0.0))),
                mp=max(0.0, _finite(getattr(state.p2, "mp", 0.0))))
    structs = []
    mobiles = []
    used = set()
    for s in getattr(state, "structures", []):
        try:
            x, y = int(s.xy[0]), int(s.xy[1]); uid = int(s.uid)
            if s.type_idx not in (0, 1, 2) or s.player not in (1, 2) \
                    or not in_bounds(x, y) or uid in used:
                continue
            used.add(uid)
            structs.append(Structure(
                xy=(x, y), type_idx=int(s.type_idx), upgraded=bool(s.upgraded),
                hp=max(0.0, _finite(s.hp)), uid=str(uid), player=int(s.player),
                turn_start_removal=s.turn_start_removal))
        except (TypeError, ValueError, OverflowError, AttributeError):
            continue
    for m in getattr(state, "mobiles", []):
        try:
            x, y = int(m.xy[0]), int(m.xy[1]); uid = int(m.uid)
            if m.type_idx not in (3, 4, 5) or m.player not in (1, 2) \
                    or not in_bounds(x, y) or uid in used:
                continue
            used.add(uid)
            edge = m.target_edge if m.target_edge in (0, 1, 2, 3) \
                else target_edge_for_spawn(x, y)
            mobiles.append(Mobile(
                xy=(x, y), type_idx=int(m.type_idx), hp=max(0.0, _finite(m.hp)),
                shield=max(0.0, _finite(m.shield)), uid=str(uid), player=int(m.player),
                spawn_xy=(x, y), target_edge=edge,
                steps_taken=max(0, int(getattr(m, "steps_taken", 0))),
                move_buildup=_finite(getattr(m, "move_buildup", 0.0)),
                last_move=int(getattr(m, "last_move", 0)),
                finished_navigating=bool(getattr(m, "finished_navigating", False)),
                reached_target=bool(getattr(m, "reached_target", False)),
                breached=bool(getattr(m, "breached", False))))
        except (TypeError, ValueError, OverflowError, AttributeError):
            continue
    return State(turn=max(0, int(_finite(getattr(state, "turn", 0), 0))),
                 p1=p1, p2=p2, structures=structs, mobiles=mobiles)


def _disable_broken_core():
    """Circuit-break a core after one failed safe call; do not re-panic on every rollout."""
    global _CORE, _BACKEND, _LOAD_ATTEMPTED
    _CORE = None
    _BACKEND = "python-after-core-error"
    _LOAD_ATTEMPTED = True


def _run_python_fallback(state, cfg, max_frames, trace):
    post, summary, sim = _pysim.simulate_action_phase(
        state, cfg, max_frames=max_frames, trace=trace)
    return post, summary, {
        "backend": "python-fallback", "trace": getattr(sim, "trace", None), "sim": sim,
    }


def _run_core(state, cfg, core, max_frames, trace):
    p1_hp0, p2_hp0 = state.p1.hp, state.p2.hp
    p1_sp0, p2_sp0 = state.p1.sp, state.p2.sp
    structs, mobiles, players = marshal_state(state)
    cfgrows = config_rows(cfg)
    frames, pl, mob_out, str_out, breaches, rtrace = core.simulate(
        structs, mobiles, players, cfgrows, int(state.turn), int(max_frames), bool(trace))

    post = _rebuild_state(state, pl, mob_out, str_out)
    summary = {
        "frames": frames,
        "p1_hp_delta": round(p1_hp0 - post.p1.hp, 4),
        "p2_hp_delta": round(p2_hp0 - post.p2.hp, 4),
        "p1_breaches": breaches[0],
        "p2_breaches": breaches[1],
        "p1_sp_gained": round(post.p1.sp - p1_sp0, 4),
        "p2_sp_gained": round(post.p2.sp - p2_sp0, 4),
        "p1_survivors": [m.uid for m in post.mobiles if m.player == 1],
        "p2_survivors": [m.uid for m in post.mobiles if m.player == 2],
        "p1_hp_end": post.p1.hp, "p2_hp_end": post.p2.hp,
        "p1_sp_end": post.p1.sp, "p2_sp_end": post.p2.sp,
        "p1_mp_end": post.p1.mp, "p2_mp_end": post.p2.mp,
    }
    meta = {"backend": _BACKEND, "trace": rtrace}
    return post, summary, meta


def _rebuild_state(source_state, pl, mob_out, str_out) -> State:
    p1 = Player(hp=pl[0], sp=pl[1], mp=pl[2])
    p2 = Player(hp=pl[3], sp=pl[4], mp=pl[5])
    mobiles = []
    for r in mob_out:
        iuid, x, y, hp, shield, player, ttype = r[0], r[1], r[2], r[3], r[4], r[5], r[6]
        xy = (int(x), int(y))
        mobiles.append(Mobile(
            xy=xy, type_idx=int(ttype), hp=hp, shield=shield, uid=str(int(iuid)),
            player=int(player), spawn_xy=xy, target_edge=0,
            finished_navigating=True))
    structures = []
    # The Rust ABI does not return the pending-removal marker.  Preserve it only for the rare
    # surviving structure that actually has one.  Building a full UID dictionary on every rollout
    # added measurable overhead to ordinary competition states (where every marker is None).
    removal_by_uid = None
    for source in source_state.structures:
        if source.turn_start_removal is not None:
            if removal_by_uid is None:
                removal_by_uid = {}
            removal_by_uid[source.iuid] = source.turn_start_removal
    for r in str_out:
        iuid, x, y, hp, player, ttype, up = r[0], r[1], r[2], r[3], r[4], r[5], r[6]
        structures.append(Structure(
            xy=(int(x), int(y)), type_idx=int(ttype), upgraded=bool(int(up)), hp=hp,
            uid=str(int(iuid)), player=int(player),
            turn_start_removal=(removal_by_uid.get(int(iuid)) if removal_by_uid else None)))
    return State(turn=source_state.turn, p1=p1, p2=p2, structures=structures, mobiles=mobiles)


if __name__ == "__main__":
    print(f"compiled-core backend: {backend()}  platform tag: {_TAG}")
