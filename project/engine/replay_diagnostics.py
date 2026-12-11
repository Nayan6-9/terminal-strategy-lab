"""Turn-level tactical diagnostics for Java Terminal replays.

This reconstructs each player's submitted turn from the first action frame:
resource spend, structure composition, mobile wave type/size, support timing,
rebuild churn, shields, damage, and breaches.  It is intentionally independent
of any one bot and is suitable for comparing a learner with zoo opponents.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

UNIT_NAMES = ("wall", "support", "turret", "scout", "demolisher", "interceptor")


def _records(path: Path):
    with path.open(errors="replace") as handle:
        for line in handle:
            if not line.strip():
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                continue


def _owner(event, default=None):
    try:
        value = int(event[-1])
        return value if value in (1, 2) else default
    except (TypeError, ValueError, IndexError):
        return default


def analyze(path: Path) -> dict:
    frames = list(_records(path))
    end = next((f["endStats"] for f in reversed(frames) if "endStats" in f), {})
    names = {
        1: end.get("player1", {}).get("name", "P1"),
        2: end.get("player2", {}).get("name", "P2"),
    }
    starts = {}
    first_action = {}
    events = {1: {}, 2: {}}
    for frame in frames:
        ti = frame.get("turnInfo")
        if not ti or len(ti) < 2:
            continue
        phase, turn = int(ti[0]), int(ti[1])
        if phase == 0:
            starts[turn] = frame
        elif phase == 1:
            first_action.setdefault(turn, frame)
            ev = frame.get("events", {})
            for seat in (1, 2):
                row = events[seat].setdefault(turn, Counter())
                for breach in ev.get("breach", []):
                    if _owner(breach) == seat:
                        row["breaches_scored"] += 1
                    else:
                        row["breaches_taken"] += 1
                for attack in ev.get("attack", []):
                    if _owner(attack) == seat:
                        try:
                            row["attack_damage"] += float(attack[2])
                        except (TypeError, ValueError, IndexError):
                            pass
                for shield in ev.get("shield", []):
                    if _owner(shield) == seat:
                        row["shields"] += 1

    players = {}
    for seat in (1, 2):
        previous_structs = set()
        ever_structs = set()
        attack_turns = []
        small_scout_turns = []
        support_without_wave = []
        repeat_rebuilds = []
        rows = []
        for turn in sorted(starts):
            start = starts[turn]
            action = first_action.get(turn)
            stats_key = f"p{seat}Stats"
            units_key = f"p{seat}Units"
            before = start.get(stats_key, [None, None, None])
            units = action.get(units_key, [[] for _ in range(8)]) if action else [[] for _ in range(8)]
            after = action.get(stats_key, before) if action else before
            counts = [len(units[i]) if i < len(units) else 0 for i in range(6)]
            mobiles = counts[3:6]
            mobile_total = sum(mobiles)
            if mobile_total:
                attack_turns.append(turn)
            if 0 < mobiles[0] < 8 and sum(mobiles[1:]) == 0:
                small_scout_turns.append(turn)

            structs = {
                (kind, int(unit[0]), int(unit[1]))
                for kind in range(3)
                for unit in (units[kind] if kind < len(units) else [])
                if len(unit) >= 2
            }
            added = structs - previous_structs
            added_supports = sum(1 for kind, _, _ in added if kind == 1)
            if added_supports and not mobile_total:
                support_without_wave.append(turn)
            rebuilt = added & ever_structs
            if rebuilt:
                repeat_rebuilds.append({"turn": turn, "count": len(rebuilt)})
            ever_structs |= structs
            previous_structs = structs

            ev = events[seat].get(turn, Counter())
            rows.append({
                "turn": turn,
                "hp": before[0] if len(before) > 0 else None,
                "sp_before": before[1] if len(before) > 1 else None,
                "mp_before": before[2] if len(before) > 2 else None,
                "sp_after_submit": after[1] if len(after) > 1 else None,
                "mp_after_submit": after[2] if len(after) > 2 else None,
                "structures": dict(zip(UNIT_NAMES[:3], counts[:3])),
                "mobiles": dict(zip(UNIT_NAMES[3:], mobiles)),
                "added_supports": added_supports,
                "breaches_scored": ev["breaches_scored"],
                "breaches_taken": ev["breaches_taken"],
                "attack_damage": round(ev["attack_damage"], 1),
                "shields": ev["shields"],
            })

        gaps = [b - a for a, b in zip(attack_turns, attack_turns[1:])]
        players[str(seat)] = {
            "name": names[seat],
            "first_mobile_turn": attack_turns[0] if attack_turns else None,
            "mobile_turns": attack_turns,
            "max_mobile_gap": max(gaps, default=None),
            "small_scout_turns": small_scout_turns,
            "support_without_wave_turns": support_without_wave,
            "repeat_rebuilds": repeat_rebuilds,
            "total_breaches_scored": sum(r["breaches_scored"] for r in rows),
            "total_breaches_taken": sum(r["breaches_taken"] for r in rows),
            "max_sp_bank": max((r["sp_before"] or 0 for r in rows), default=0),
            "turns_sp_over_10": [r["turn"] for r in rows if (r["sp_before"] or 0) > 10],
            "turns_sp_over_15": [r["turn"] for r in rows if (r["sp_before"] or 0) > 15],
            "turns": rows,
        }
    return {
        "path": str(path),
        "winner": end.get("winner"),
        "turn_count": end.get("turns"),
        "players": players,
    }


def compact(result: dict, bot_name: str) -> dict:
    seat, player = next(
        ((seat, p) for seat, p in result["players"].items() if p["name"] == bot_name),
        (None, None),
    )
    if player is None:
        return {"path": result["path"], "error": f"{bot_name!r} not found"}
    opponent = result["players"]["2" if seat == "1" else "1"]
    return {
        "path": result["path"],
        "opponent": opponent["name"],
        "bot_seat": int(seat),
        "won": result["winner"] == int(seat),
        "turn_count": result["turn_count"],
        "first_mobile_turn": player["first_mobile_turn"],
        "mobile_turns": player["mobile_turns"],
        "max_mobile_gap": player["max_mobile_gap"],
        "small_scout_turns": player["small_scout_turns"],
        "support_without_wave_turns": player["support_without_wave_turns"],
        "repeat_rebuilds": player["repeat_rebuilds"],
        "breaches_scored": player["total_breaches_scored"],
        "breaches_taken": player["total_breaches_taken"],
        "max_sp_bank": player["max_sp_bank"],
        "turns_sp_over_10": player["turns_sp_over_10"],
        "opponent_mobile_turns": opponent["mobile_turns"],
        "opponent_breaches": opponent["total_breaches_scored"],
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("replays", nargs="+", type=Path)
    ap.add_argument("--bot-name", default="rust-algo")
    ap.add_argument("--full", action="store_true")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--quiet", action="store_true", help="write --out without printing JSON")
    args = ap.parse_args()
    report = [analyze(path) for path in args.replays]
    if not args.full:
        report = [compact(item, args.bot_name) for item in report]
    text = json.dumps(report, indent=2) + "\n"
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text)
    if not args.quiet:
        print(text, end="")


if __name__ == "__main__":
    main()
