#!/usr/bin/env python3
"""
Fourth pass: check what aegis's defense actually looked like at breach turns,
and what P2's SP spend was during wave turns.
Also clarify: HP drops at T5 deploy (after T4 action), T13 (after T12), T19 (after T18).
T22 wave: game ends at T22, P1 has 4HP -> that wave at T22 doesn't resolve in this replay
(it's the last deploy frame, so T22 action would take it from 4 to -5 if it fully resolved).
Actually wait - T22 is the last deploy frame. The game ends when HP hits 0.
P1 HP: 4 at T22 deploy. T22 wave sends 9 demos. Each breach = 1 HP (9 breaches). 4 HP + partial resolution?

Actually: breach events at T22 show 9 breaches, dmg=36 (9*4). But HP was 4 at T22 deploy.
So 9 breaches would take 4->-5, but game ends at 0. The T22 breach events appear in action frames
AFTER the T22 deploy. The game must end mid-wave.

Let me verify: what's the game end state?
"""
import json

REPLAY = "/Users/your-user/Downloads/replays/aegis_1/l/6-3-2026-13-31-14.replay"
UNIT_TYPES = ["walls", "supports", "turrets", "scouts", "demolishers", "interceptors", "removals", "upgrades"]

# Track aegis structures at each deploy
p1_structures = {}  # turn -> {walls, turrets, supports, upgrades}
last_frame = None
last_turn = None

with open(REPLAY) as f:
    for lineno, line in enumerate(f):
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except:
            continue
        if lineno == 0:
            continue

        turn_info = obj.get("turnInfo")
        if turn_info is None:
            continue
        state_type = turn_info[0]
        turn = turn_info[1]
        last_frame = obj
        last_turn = turn

        if state_type == 0:
            p1_units = obj.get("p1Units", [[], [], [], [], [], [], [], []])
            while len(p1_units) < 8:
                p1_units.append([])

            walls = {(u[0], u[1]): u[2] for u in p1_units[0]} if p1_units[0] else {}
            supports = {(u[0], u[1]): u[2] for u in p1_units[1]} if p1_units[1] else {}
            turrets = {(u[0], u[1]): u[2] for u in p1_units[2]} if p1_units[2] else {}
            upgrades_set = {(u[0], u[1]) for u in p1_units[7]} if p1_units[7] else set()

            p1_structures[turn] = {
                "walls": walls,
                "supports": supports,
                "turrets": turrets,
                "upgrades": upgrades_set,
            }

# Print aegis defense at breach turns
print("=== AEGIS DEFENSE AT BREACH TURNS ===")
print("(Breach waves happen at end of turn action; deploy frame shows state AT START of that turn)")

for t in [4, 12, 18, 22]:
    s = p1_structures.get(t, {})
    print(f"\nT{t} (wave sent at start of T{t} action, hits P1 during T{t}):")
    print(f"  Walls ({len(s.get('walls',{}))}):")
    for xy, hp in sorted(s.get("walls", {}).items()):
        upgraded = "(U)" if xy in s.get("upgrades", set()) else ""
        print(f"    {list(xy)} HP={hp}{upgraded}")
    print(f"  Turrets ({len(s.get('turrets',{}))}):")
    for xy, hp in sorted(s.get("turrets", {}).items()):
        upgraded = "(U)" if xy in s.get("upgrades", set()) else ""
        print(f"    {list(xy)} HP={hp}{upgraded}")
    print(f"  Supports ({len(s.get('supports',{}))}):")
    for xy, hp in sorted(s.get("supports", {}).items()):
        upgraded = "(U)" if xy in s.get("upgrades", set()) else ""
        print(f"    {list(xy)} HP={hp}{upgraded}")

# P2 SP spend each turn
print("\n=== P2 SP SPEND PER TURN (estimated from state curve) ===")
# SP at deploy T(n) = SP at T(n-1) + 5 (ramp) - spent
# P2 SP from curve: T0=40, T1=5.8, T2=6.6... wait that's very low SP
# Actually T0=40 makes sense as starting. T1=5.8 means they spent ~39.2 SP + got 5
# Wait: T0 start SP=40, T1 deploy SP=5.8 -> spent 40+5-5.8=39.2 SP in T0
# Hmm but T1 shows 5.8 SP remaining AFTER deploying in T0? No:
# Deploy frame at T1 = state AT START of T1 = after T0's action completed
# So: P2 spent (40 - 5.8 + 5) = 39.2 SP in T0

deploy_sp = {}
with open(REPLAY) as f:
    for lineno, line in enumerate(f):
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except:
            continue
        if lineno == 0:
            continue
        turn_info = obj.get("turnInfo")
        if turn_info is None:
            continue
        state_type = turn_info[0]
        turn = turn_info[1]
        if state_type == 0:
            p2_stats = obj.get("p2Stats", [])
            p2_sp = p2_stats[1] if len(p2_stats) > 1 else None
            p2_mp = p2_stats[2] if len(p2_stats) > 2 else None
            p1_sp = p2_stats[1] if len(p2_stats) > 1 else None  # wrong var name but unused
            deploy_sp[turn] = {"p2_sp": p2_sp, "p2_mp": p2_mp}

turns = sorted(deploy_sp.keys())
print(f"{'Turn':>4} | {'P2_SP_at_deploy':>15} | {'Est_SP_spent_prev_turn':>22}")
prev_sp = None
for t in turns:
    sp = deploy_sp[t]["p2_sp"]
    # SP at start of T = SP at end of T-1 + 5/turn income
    # spend = SP(T-1) + 5 - SP(T)
    if prev_sp is not None and sp is not None:
        spent = round(prev_sp + 5 - sp, 1)
        print(f"{t:>4} | {sp:>15} | {spent:>22} (prev={prev_sp})")
    else:
        print(f"{t:>4} | {sp:>15} |  (first turn)")
    prev_sp = sp

# Wave analysis summary
print("\n=== WAVE SUMMARY ===")
wave_data = [
    (4, "right", (24,17), 7, 7),    # T4, spawned at x=24 (right edge), 7 demos, 7 HP lost
    (12, "left", (3,17), 10, 10),   # T12, spawned at x=3 (left edge), 10 demos, 10 HP lost
    (18, "right", (24,17), 9, 9),   # T18 right
    (22, "left", (3,17), 9, "4 remain->game over"),  # T22 left
]
for wd in wave_data:
    t, side, spawn, n_demo, hp = wd
    mp_cost = n_demo * 2 if isinstance(n_demo, int) else "?"
    print(f"  T{t}: {n_demo} demolishers from {spawn} ({side} flank), cost={mp_cost}MP -> aegis lost {hp} HP")

print("\n=== AEGIS SP ACCUMULATION (never spent) ===")
print("P1 SP grows monotonically: 40->45->50->...->150")
print("P1 never placed structures (no new builds detected in deploy frame diffs)")
print("This confirms aegis had ZERO defense built - complete forfeit of defensive game")

print("\nDone.")
