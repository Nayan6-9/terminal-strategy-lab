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
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from state import State, Player, Structure, Mobile  # noqa: E402
import simulator as _pysim  # noqa: E402

# search order for a bundled .so
_BUNDLE_DIRS = [_HERE / "sim_rs", _HERE]
_TAG = f"{platform.system()}-{platform.machine()}"  # e.g. Linux-x86_64, Darwin-arm64

_CORE = None
_BACKEND = "python"

SUMMARY_FIELDS = (
    "frames",
    "p1_hp_delta",
    "p2_hp_delta",
    "p1_breaches",
    "p2_breaches",
    "p1_sp_gained",
    "p2_sp_gained",
    "p1_survivor_count",
    "p2_survivor_count",
    "p1_hp_end",
    "p2_hp_end",
    "p1_sp_end",
    "p2_sp_end",
    "p1_mp_end",
    "p2_mp_end",
)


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
    global _CORE, _BACKEND
    if _CORE is None or force_reload:
        _CORE, _BACKEND = _try_load()
    return _CORE


def backend() -> str:
    load_core()
    return _BACKEND


def core_available() -> bool:
    return load_core() is not None


# --------------------------------------------------------------------------- config
# type_idx order: 0 FF, 1 EF, 2 DF, 3 PI, 4 EI, 5 SI. Row index = type_idx*2 + upgraded.
def config_rows(cfg):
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
    core = load_core()
    if core is None:
        post, summary, sim = _pysim.simulate_action_phase(state, cfg, max_frames=max_frames, trace=trace)
        return post, summary, {"backend": "python", "trace": getattr(sim, "trace", None), "sim": sim}
    if safe:
        try:
            return _run_core(state, cfg, core, max_frames, trace)
        except Exception:
            post, summary, sim = _pysim.simulate_action_phase(state, cfg, max_frames=max_frames, trace=trace)
            return post, summary, {"backend": "python-fallback", "trace": getattr(sim, "trace", None), "sim": sim}
    return _run_core(state, cfg, core, max_frames, trace)


def simulate_action_phase_batch_rs(states, cfg, max_frames: int = 200, trace: bool = False,
                                   safe: bool = False):
    """Batch variant of `simulate_action_phase_rs`.

    Returns a list of `(post_state, summary, meta)` in the same order as `states`. If the compiled
    core or its batch entry is unavailable, this preserves the 3-tier fallback by looping through
    the single-state adapter. With `safe=True`, any batch-level core error falls back to the
    single-state safe path for every state.
    """
    states = list(states)
    core = load_core()
    if core is None or not hasattr(core, "simulate_batch"):
        return [simulate_action_phase_rs(st, cfg, max_frames=max_frames, trace=trace, safe=safe)
                for st in states]
    if safe:
        try:
            return _run_core_batch(states, cfg, core, max_frames, trace)
        except Exception:
            return [simulate_action_phase_rs(st, cfg, max_frames=max_frames, trace=trace, safe=True)
                    for st in states]
    return _run_core_batch(states, cfg, core, max_frames, trace)


def simulate_action_phase_batch_summary_rs(states, cfg, max_frames: int = 200, safe: bool = False):
    """Return compact numeric summary tuples for a batch of states.

    The tuple order is `SUMMARY_FIELDS`. If the Rust summary entry is unavailable, this loops through
    the single-state adapter and derives the same tuple from the Python-compatible summary.
    """
    states = list(states)
    core = load_core()
    if core is None or not hasattr(core, "simulate_batch_summary"):
        return [_summary_tuple(*simulate_action_phase_rs(st, cfg, max_frames=max_frames, safe=safe)[:2])
                for st in states]
    if safe:
        try:
            return _run_core_batch_summary(states, cfg, core, max_frames)
        except Exception:
            return [_summary_tuple(*simulate_action_phase_rs(st, cfg, max_frames=max_frames, safe=True)[:2])
                    for st in states]
    return _run_core_batch_summary(states, cfg, core, max_frames)


def _run_core(state, cfg, core, max_frames, trace):
    structs, mobiles, players = marshal_state(state)
    cfgrows = config_rows(cfg)
    frames, pl, mob_out, str_out, breaches, rtrace = core.simulate(
        structs, mobiles, players, cfgrows, int(state.turn), int(max_frames), bool(trace))

    post = _rebuild_state(state.turn, pl, mob_out, str_out)
    summary = _summary_from_core(state, post, frames, breaches)
    meta = {"backend": _BACKEND, "trace": rtrace}
    return post, summary, meta


def _run_core_batch(states, cfg, core, max_frames, trace):
    cfgrows = config_rows(cfg)
    payload = []
    for st in states:
        structs, mobiles, players = marshal_state(st)
        payload.append((structs, mobiles, players, int(st.turn)))
    raw = core.simulate_batch(payload, cfgrows, int(max_frames), bool(trace))
    out = []
    for st, (frames, pl, mob_out, str_out, breaches, rtrace) in zip(states, raw):
        post = _rebuild_state(st.turn, pl, mob_out, str_out)
        summary = _summary_from_core(st, post, frames, breaches)
        out.append((post, summary, {"backend": _BACKEND, "trace": rtrace}))
    return out


def _run_core_batch_summary(states, cfg, core, max_frames):
    cfgrows = config_rows(cfg)
    payload = []
    for st in states:
        structs, mobiles, players = marshal_state(st)
        payload.append((structs, mobiles, players, int(st.turn)))
    return core.simulate_batch_summary(payload, cfgrows, int(max_frames))


def _summary_tuple(post, summary):
    return [
        float(summary["frames"]),
        float(summary["p1_hp_delta"]),
        float(summary["p2_hp_delta"]),
        float(summary["p1_breaches"]),
        float(summary["p2_breaches"]),
        float(summary["p1_sp_gained"]),
        float(summary["p2_sp_gained"]),
        float(len(summary["p1_survivors"])),
        float(len(summary["p2_survivors"])),
        float(summary["p1_hp_end"]),
        float(summary["p2_hp_end"]),
        float(summary["p1_sp_end"]),
        float(summary["p2_sp_end"]),
        float(summary["p1_mp_end"]),
        float(summary["p2_mp_end"]),
    ]


def _summary_from_core(state, post, frames, breaches):
    p1_hp0, p2_hp0 = state.p1.hp, state.p2.hp
    p1_sp0, p2_sp0 = state.p1.sp, state.p2.sp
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
    return summary


def _rebuild_state(turn, pl, mob_out, str_out) -> State:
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
    for r in str_out:
        iuid, x, y, hp, player, ttype, up = r[0], r[1], r[2], r[3], r[4], r[5], r[6]
        structures.append(Structure(
            xy=(int(x), int(y)), type_idx=int(ttype), upgraded=bool(int(up)), hp=hp,
            uid=str(int(iuid)), player=int(player)))
    return State(turn=turn, p1=p1, p2=p2, structures=structures, mobiles=mobiles)


if __name__ == "__main__":
    print(f"compiled-core backend: {backend()}  platform tag: {_TAG}")
