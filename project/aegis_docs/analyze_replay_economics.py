#!/usr/bin/env python3
"""
Replay economics extractor — stdlib only, no numpy.
Reads first replay in C1GamesStarterKit/replays/, extracts turns 0-25
p1Stats/p2Stats arrays: [health, cores, bits, time]
Then derives and prints the income formula.
"""
import json
import os
import sys
import math

REPLAY_DIR = "/Users/your-user/Dev/terminal/C1GamesStarterKit/replays"
MAX_TURN = 26  # turns 0..25

def get_first_replay():
    files = sorted(os.listdir(REPLAY_DIR))
    for f in files:
        if f.endswith(".replay"):
            return os.path.join(REPLAY_DIR, f)
    raise FileNotFoundError("No .replay files found")

def parse_replay(path):
    config_line = None
    frames = []
    with open(path, "r") as fh:
        for i, line in enumerate(fh):
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if i == 0:
                config_line = obj
            else:
                frames.append(obj)
    return config_line, frames

def main():
    replay_path = get_first_replay()
    print(f"Replay: {os.path.basename(replay_path)}\n")
    config, frames = parse_replay(replay_path)

    # Extract config resources
    if config and "resources" in config:
        res = config["resources"]
        print("=== CONFIG RESOURCES (from replay header) ===")
        for k, v in res.items():
            print(f"  {k}: {v}")
        print()
    else:
        print("WARNING: no resources block in config header")
        res = {}

    # Extract per-turn stats
    # Frame format: look for 'p1Stats' and 'p2Stats' keys
    # Also look for 'turnInfo' which often has [phase, turn_number, action_phase_frame]
    print(f"{'Turn':>4} | {'P1_HP':>6} {'P1_cores':>9} {'P1_bits':>8} | {'P2_HP':>6} {'P2_cores':>9} {'P2_bits':>8}")
    print("-" * 65)

    turn_data = []  # list of (turn, p1_hp, p1_cores, p1_bits, p2_hp, p2_cores, p2_bits)

    # We need start-of-turn frames. turnInfo[0]==0 means action phase start (beginning of turn).
    seen_turns = set()
    for frame in frames:
        turn_info = frame.get("turnInfo", None)
        if turn_info is None:
            continue
        # turnInfo: [phase, turn_number, frame_within_phase]
        # phase 0 = action phase (first frame of turn = start)
        # We want the very first frame of each turn (frame_within_phase == 0, phase == 0)
        if len(turn_info) < 3:
            continue
        phase = turn_info[0]
        turn_num = turn_info[1]
        frame_idx = turn_info[2]
        if phase != 0 or frame_idx != 0:
            continue
        if turn_num in seen_turns:
            continue
        if turn_num >= MAX_TURN:
            continue
        seen_turns.add(turn_num)

        p1 = frame.get("p1Stats", [None, None, None, None])
        p2 = frame.get("p2Stats", [None, None, None, None])

        p1_hp = p1[0] if len(p1) > 0 else None
        p1_cores = p1[1] if len(p1) > 1 else None
        p1_bits = p1[2] if len(p1) > 2 else None
        p2_hp = p2[0] if len(p2) > 0 else None
        p2_cores = p2[1] if len(p2) > 1 else None
        p2_bits = p2[2] if len(p2) > 2 else None

        print(f"{turn_num:>4} | {p1_hp!s:>6} {p1_cores!s:>9} {p1_bits!s:>8} | {p2_hp!s:>6} {p2_cores!s:>9} {p2_bits!s:>8}")
        turn_data.append((turn_num, p1_hp, p1_cores, p1_bits, p2_hp, p2_cores, p2_bits))

    print()

    # Sort by turn
    turn_data.sort(key=lambda x: x[0])

    # Derive bit income formula
    # Config params
    bitsPerRound = res.get("bitsPerRound", 1)
    bitGrowthRate = res.get("bitGrowthRate", 1)
    turnIntervalForBitSchedule = res.get("turnIntervalForBitSchedule", 5)
    roundStartBitRamp = res.get("roundStartBitRamp", 5)
    bitDecayPerRound = res.get("bitDecayPerRound", 0.25)
    startingBits = res.get("startingBits", 1)
    maxBits = res.get("maxBits", 150)
    coresPerRound = res.get("coresPerRound", 4)
    coresForPlayerDamage = res.get("coresForPlayerDamage", 1)

    print("=== BIT INCOME FORMULA (derived from config) ===")
    print(f"  Base income per turn: bitsPerRound={bitsPerRound}")
    print(f"  Growth: every {turnIntervalForBitSchedule} turns, income increases by bitGrowthRate={bitGrowthRate}")
    print(f"  Ramp start: first ramp at turn {roundStartBitRamp}")
    print(f"  Effective income at turn T:")
    print(f"    ramp_count = max(0, floor((T - {roundStartBitRamp}) / {turnIntervalForBitSchedule}) + 1)  [if T >= {roundStartBitRamp}]")
    print(f"    income(T) = {bitsPerRound} + ramp_count * {bitGrowthRate}")
    print(f"  Decay: at end of turn, bits *= (1 - {bitDecayPerRound}) = {1-bitDecayPerRound}")
    print(f"    Applied to CARRIED-OVER bits (bits not spent), BEFORE adding new income? Need empirical check.")
    print(f"  Starting bits: {startingBits}")
    print(f"  Max bits: {maxBits}")
    print()
    print("=== EMPIRICAL BIT VERIFICATION ===")
    print("  Turn | Observed_P1_bits | Formula_bits (assuming no spending, decay then income)")

    # Simulate bits assuming no spending (to detect formula order)
    # Model A: income first, then decay
    # Model B: decay first, then income (what actually happens per C1 rules)
    # We'll test both and see which fits

    simA = float(startingBits)  # income first then decay
    simB = float(startingBits)  # decay first then income

    prev_turn = None
    for (turn_num, p1_hp, p1_cores, p1_bits, p2_hp, p2_cores, p2_bits) in turn_data[:26]:
        if p1_bits is None:
            continue

        # Compute income at this turn
        if turn_num >= roundStartBitRamp:
            ramp_count = (turn_num - roundStartBitRamp) // turnIntervalForBitSchedule + 1
        else:
            ramp_count = 0
        income = bitsPerRound + ramp_count * bitGrowthRate

        obs = p1_bits

        print(f"  {turn_num:>4} | obs={obs!s:<8} | income_this_turn={income}  simA(no-spend,income->decay)={simA:.2f}  simB(no-spend,decay->income)={simB:.2f}")

        # Advance sim for next turn
        # Model A: add income, then decay
        simA = min(maxBits, (simA + income) * (1 - bitDecayPerRound))
        # Model B: decay, then add income
        simB = min(maxBits, simB * (1 - bitDecayPerRound) + income)

    print()
    print("=== CORES FORMULA ===")
    print(f"  coresPerRound={coresPerRound} (flat, no ramp)")
    print(f"  coresForPlayerDamage={coresForPlayerDamage} per 1 HP damage dealt to enemy base")
    print(f"  startingCores={res.get('startingCores', 8)}")
    print(f"  No decay on cores.")
    print()
    print("=== EMPIRICAL CORE DELTAS ===")
    print("  Turn | P1_cores | delta_from_prev | expected_base_income")
    prev_cores = None
    for (turn_num, p1_hp, p1_cores, p1_bits, p2_hp, p2_cores, p2_bits) in turn_data[:26]:
        if p1_cores is None:
            continue
        delta = (p1_cores - prev_cores) if prev_cores is not None else None
        print(f"  {turn_num:>4} | {p1_cores!s:<10} | {str(delta):<18} | {coresPerRound}")
        prev_cores = p1_cores

if __name__ == "__main__":
    main()
