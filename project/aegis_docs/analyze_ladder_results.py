#!/usr/bin/env python3
"""Analyze ladder results and produce report."""
import json
import sys
from collections import defaultdict

RESULTS_PATH = "/root/ladder_results.jsonl"

with open(RESULTS_PATH) as f:
    results = [json.loads(l) for l in f if l.strip()]

AEGIS = "aegis"

# ── helpers ──────────────────────────────────────────────────────────────────
def aegis_side(r):
    """Return which side aegis was on (1 or 2), or 0 if neither."""
    if r["p1_algo"] == AEGIS:
        return 1
    if r["p2_algo"] == AEGIS:
        return 2
    return 0

def aegis_won(r):
    side = aegis_side(r)
    return side != 0 and r["winner"] == side

def aegis_lost(r):
    side = aegis_side(r)
    return side != 0 and r["winner"] != 0 and r["winner"] != side

def opponent_of(r):
    if r["p1_algo"] == AEGIS:
        return r["p2_algo"]
    return r["p1_algo"]

def aegis_hp(r):
    if r["p1_algo"] == AEGIS:
        return r["p1_health"]
    return r["p2_health"]

def aegis_sp_income(r):
    """SP income is not in the result; return None."""
    return None

# ── Losses where aegis lost ───────────────────────────────────────────────────
aegis_games = [r for r in results if aegis_side(r) != 0]
losses = [r for r in aegis_games if aegis_lost(r)]

print(f"Total games: {len(results)}")
print(f"Aegis games: {len(aegis_games)}")
print(f"Aegis losses: {len(losses)}")
print()

print("=== AEGIS LOSSES ===")
for r in losses:
    opp = opponent_of(r)
    side = aegis_side(r)
    print(f"  vs {opp} (aegis=p{side}): winner={r['winner']} turns={r['turns']} "
          f"aegis_hp={aegis_hp(r):.0f} crashed={r['crashed']}")

print()

# ── Passivity audit ──────────────────────────────────────────────────────────
# passive if: turns>=95 OR aegis_hp damage <5 (aegis dealt <5 damage to opponent)
# OR aegis SP banked >3x income for 5+ turns (not available from results only)
print("=== PASSIVITY AUDIT ===")
print("Criteria: turns>=95 OR aegis dealt <5 HP damage to opponent")
passive = []
for r in aegis_games:
    opp = opponent_of(r)
    side = aegis_side(r)
    if side == 1:
        opp_hp = r["p2_health"]
    else:
        opp_hp = r["p1_health"]
    # Damage dealt to opponent = 30 - opp_hp (start HP assumed 30)
    damage_dealt = 30.0 - opp_hp
    turns_passive = r["turns"] >= 95
    damage_passive = damage_dealt < 5.0
    # SP banked: cannot determine from result only
    if turns_passive or damage_passive:
        reason = []
        if turns_passive:
            reason.append(f"turns={r['turns']}>=95")
        if damage_passive:
            reason.append(f"dmg_to_opp={damage_dealt:.0f}<5")
        passive.append((r, reason))
        print(f"  PASSIVE: vs {opp} (aegis=p{side}) | {', '.join(reason)} | winner={r['winner']}")

if not passive:
    print("  None.")

print()

# ── Crash audit ──────────────────────────────────────────────────────────────
crashes = [r for r in results if r.get("crashed")]
print(f"=== CRASHES: {len(crashes)} ===")
for r in crashes:
    print(f"  {r['p1_algo']} vs {r['p2_algo']}: {r}")

print()

# ── Win/loss table ───────────────────────────────────────────────────────────
# rows: aegis result vs each opp
by_opp = defaultdict(lambda: {"w":0,"l":0,"d":0,"turns":[]})
for r in aegis_games:
    opp = opponent_of(r)
    side = aegis_side(r)
    entry = by_opp[opp]
    entry["turns"].append(r["turns"])
    if r["winner"] == side:
        entry["w"] += 1
    elif r["winner"] == 0:
        entry["d"] += 1
    else:
        entry["l"] += 1

print("=== WIN/LOSS TABLE ===")
print(f"{'Opponent':<20} {'W':>4} {'L':>4} {'D':>4} {'AvgTurns':>10}")
print("-" * 44)
total_w = total_l = total_d = 0
for opp in sorted(by_opp):
    e = by_opp[opp]
    avg_t = sum(e["turns"]) / len(e["turns"]) if e["turns"] else 0
    print(f"{opp:<20} {e['w']:>4} {e['l']:>4} {e['d']:>4} {avg_t:>10.1f}")
    total_w += e["w"]
    total_l += e["l"]
    total_d += e["d"]
print("-" * 44)
print(f"{'TOTAL':<20} {total_w:>4} {total_l:>4} {total_d:>4}")

print()
print("=== MIRROR GAMES ===")
mirrors = [r for r in results if r["p1_algo"] == AEGIS and r["p2_algo"] == AEGIS]
for r in mirrors:
    print(f"  turns={r['turns']} winner=p{r['winner']} p1_hp={r['p1_health']:.0f} p2_hp={r['p2_health']:.0f}")
