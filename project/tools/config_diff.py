"""Day-0 config diff: enumerate combat-relevant changes between two game-configs.json.

When the event config drops, run this against configs/special.json (our prior) to instantly see
every changed cost/HP/damage/range/income/shield/timing value — the first task of the day-0 checklist.

  python tools/config_diff.py configs/starter.json configs/special.json
  python tools/config_diff.py <event_config.json>          # vs configs/special.json by default
"""
from __future__ import annotations
import sys
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UNIT_NAMES = {0: "Wall", 1: "Support", 2: "Turret", 3: "Scout", 4: "Demolisher", 5: "Interceptor"}
# fields that actually affect play
UNIT_FIELDS = ["cost1", "cost2", "startHealth", "attackDamageWalker", "attackDamageTower",
               "attackRange", "shieldRange", "shieldPerUnit", "shieldBonusPerY", "speed",
               "selfDestructDamageWalker", "selfDestructDamageTower", "selfDestructRange",
               "selfDestructStepsRequired", "playerBreachDamage", "metalForBreach",
               "refundPercentage", "turnsRequiredToRemove", "generatesResource1", "generatesResource2"]
RESOURCE_FIELDS = ["startingHP", "startingCores", "coresPerRound", "startingBits", "bitsPerRound",
                   "bitDecayPerRound", "bitGrowthRate", "turnIntervalForBitSchedule", "maxBits",
                   "turnIntervalForBitCapSchedule", "bitRampBitCapGrowthRate", "coresForPlayerDamage"]
TIMING_FIELDS = ["waitTimeBotSoft", "waitTimeBotMax", "playWaitTimeBotSoft"]


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return x


def _cmp(label, a, b, out):
    if _num(a) != _num(b):
        out.append(f"  {label:<34} {a!s:>12}  ->  {b!s:<12}")


def diff(cfg_a, cfg_b):
    A = json.loads(Path(cfg_a).read_text())
    B = json.loads(Path(cfg_b).read_text())
    out = []
    out.append(f"=== UNIT STATS  ({Path(cfg_a).name}  ->  {Path(cfg_b).name}) ===")
    for i, name in UNIT_NAMES.items():
        ua = A["unitInformation"][i]; ub = B["unitInformation"][i]
        seg = []
        for f in UNIT_FIELDS:
            if _num(ua.get(f, 0)) != _num(ub.get(f, 0)):
                seg.append(f"  {name}.{f:<24} {ua.get(f, 0)!s:>10}  ->  {ub.get(f, 0)!s:<10}")
        # upgrade block
        uga = ua.get("upgrade", {}); ugb = ub.get("upgrade", {})
        for f in UNIT_FIELDS:
            if _num(uga.get(f, ua.get(f, 0))) != _num(ugb.get(f, ub.get(f, 0))):
                seg.append(f"  {name}.upgrade.{f:<16} {uga.get(f, '-')!s:>10}  ->  {ugb.get(f, '-')!s:<10}")
        if seg:
            out.append("\n".join(seg))
    out.append("\n=== RESOURCES / ECONOMY ===")
    ra, rb = A.get("resources", {}), B.get("resources", {})
    for f in RESOURCE_FIELDS:
        _cmp(f, ra.get(f), rb.get(f), out)
    out.append("\n=== TIMING ===")
    ta, tb = A.get("timingAndReplay", {}), B.get("timingAndReplay", {})
    for f in TIMING_FIELDS:
        _cmp(f, ta.get(f), tb.get(f), out)
    return "\n".join(out)


def config_from_replay(replay_path):
    """Extract the authoritative live config embedded in a downloaded replay (line 1)."""
    text = Path(replay_path).read_text()
    try:
        first, _ = json.JSONDecoder().raw_decode(text.lstrip())
    except json.JSONDecodeError:
        first = None
    if isinstance(first, dict) and "unitInformation" in first:
        return first
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        d = json.loads(line)
        if "unitInformation" in d:
            return d
    return None


if __name__ == "__main__":
    args = sys.argv[1:]
    if not args:
        print(__doc__); sys.exit(0)
    a = args[0]
    b = args[1] if len(args) > 1 else str(ROOT / "configs" / "special.json")
    # allow a .replay as input A (extract embedded config)
    if a.endswith(".replay"):
        cfg = config_from_replay(a)
        tmp = ROOT / "results" / "_event_config_from_replay.json"
        tmp.parent.mkdir(exist_ok=True)
        tmp.write_text(json.dumps(cfg, indent=2))
        print(f"[extracted embedded config → {tmp}]\n")
        a = str(tmp)
    print(diff(a, b))
