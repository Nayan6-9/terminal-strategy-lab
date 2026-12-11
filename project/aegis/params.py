"""Tunable behavioral knobs (DESIGN section 9).

Every entry here is a coordinate / count / weight / turn-threshold -- NEVER a unit
stat (costs, damage, HP, ranges, shields, refund, income) which always come from
config via config_cache.CFG. These are the ONLY behavioral literals in the algo.

All values are overridable by an optional ``params.json`` placed in the package
directory (stdlib json). Absent file => defaults. Unknown keys in params.json are
ignored; known keys override. REPAIR_RESERVE is special: it is derived from CFG at
runtime (cost(DF)+upg(DF)) and cannot be set here, per DESIGN.
"""

import json
import os

# --- DESIGN section 9 defaults -------------------------------------------------
PARAMS = {
    "BURST_FLOOR": 3,           # min mobile units to exceed a 2-turret lane's kill capacity
    "BANK_TURNS": 3,            # decay-optimal MP bank window (~77% retention)
    "SAFETY_BUFFER_FRAMES": 1,  # extra turret-fire frames modeled before an attack launches
    "HYSTERESIS_TURNS": 2,      # confirming turns before a mode / funnel flip
    "SEAM_THICKEN_HITS": 2,     # enemy breaches on a tile before we reinforce it
    "MAX_CANDIDATES": 4,        # attack-sim candidate cap (bounds per-turn compute)
    "INTERCEPTOR_MP_CAP": 2,    # max MP/turn on interceptors on a normal reactive screen
    "INTERCEPTOR_MP_CAP_MAX": 5,  # hard ceiling on a PREDICTED big-wave screen (never dump the bank)
    "MAX_REACTIVE_TURNS": 2,    # max CONSECUTIVE reactive_d turns before forcing snowball back on
    "SUPPORT_MIN_PHASE": 10,    # earliest turn to consider supports (defense-first; income is 5/turn early)
    "W_BREACH": 2.0,            # Oracle score weight on breaches
    "W_HP": 1.0,                # weight on enemy HP dealt
    "W_SP": 0.5,                # weight on our SP gained
    "W_MP": 0.7,                # penalty per MP spent (opportunity cost under decay)
    "WALLCLOCK_MS": 2000,       # Oracle abort budget -- lowered: compute time is the TIEBREAK (DESIGN 5)
    "CONVERT_HP_MARGIN": 1,     # HP lead at which Convert mode assembles escalating bursts
    "ATTACK_SIDE_DEFAULT": "left",  # default attack axis before opponent read
    # --- anti-turtle mandate (DESIGN 4.5) ---
    "ANTITURTLE_K": 3,          # consecutive dry (NULL-certified) windows before forcing an EV+ attack
    "ESCALATE_STEP": 0.5,       # +50% wave size per extra dry window past K, capped by banked MP
    "NO_DEMO_UPGRADE": True,    # never upgrade a turret on a demolisher lane (rng 4.5->3.5 loses parity)
    # --- sealed-turtle stalemate (DESIGN2 4.5 compute-lean discipline) ---
    # Once we have gone this many dry windows AND both launch corridors self-destruct (no
    # edge path exists), the enemy is a SEALED, SELF-HEALING turret wall we cannot crack
    # (turret_spam: 54 self-healing turrets, ZERO walls -> our scouts die to turret fire
    # before they even self-destruct, dealing 0 enemy HP for the whole game). Firing a doomed
    # wave EVERY turn then LOSES the equal-HP tiebreak on COMPUTE TIME (the Oracle sweep +
    # SD-wave burned 1848ms vs the turtle's 624ms) and incinerates MP for nothing. Past this
    # threshold we go compute-lean: skip the Oracle sweep and only RE-PROBE the seal every
    # STALEMATE_PROBE_PERIOD turns (in case the enemy opens a gap), banking compute to WIN the
    # tiebreak instead of losing it.
    "STALEMATE_DRY": 8,             # dry windows (>= K) before declaring a sealed-turtle stalemate
    "STALEMATE_PROBE_PERIOD": 12,   # turns between cheap re-probes once in the sealed stalemate
    # Deep-dry OPEN-corridor bank window (aegis-mirror stall fix). When we are deep-dry (a
    # strong defense is absorbing every wave) but the corridors are OPEN, firing every turn
    # only dribbles sub-critical waves that never breach -- a self-sustaining stall. Bank this
    # many turns between launches so MP accumulates into a DECISIVE wave (breach critical mass)
    # instead of a trickle. Turn-threshold only -- no unit stat.
    "STALEMATE_BANK_TURNS": 5,
}


def load_params(package_dir=None):
    """Return PARAMS overlaid with any ``params.json`` in the package dir.

    Never raises: a missing / malformed params.json falls back to defaults so a bad
    tuning file can never forfeit a game.
    """
    merged = dict(PARAMS)
    if package_dir is None:
        package_dir = os.path.dirname(os.path.abspath(__file__))
    path = os.path.join(package_dir, "params.json")
    try:
        with open(path, "r") as fh:
            overrides = json.load(fh)
        if isinstance(overrides, dict):
            for k, v in overrides.items():
                if k in merged:
                    merged[k] = v
    except (IOError, OSError, ValueError):
        pass
    return merged
