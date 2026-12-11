# WORK ORDER — REWORK the SP densifier: CHEAP + deadline-safe + pathing-safe (fix the 63-timeout disaster)

## Roles
The reviewer is INDEPENDENT verifier (cluster only). Edit IN PLACE under
`strat_zoo/cfr2_edge/`. Read your `oracle/defense_spend.py`, `oracle/adapter.py` (L167-175 upgrade check),
`oracle/enumerator.py` (`_reactive`, `fortress_plan`), `algo_strategy.py` (where defense_spend is called),
`configs/special.json` FIRST. Working dir `/Users/your-user/Dev/terminal`.

## What FAILED (measured, full-42/43 cluster gate)
Your first surplus-SP densifier = **13/44 with 63 TIMEOUTS** (all-6-games error vs ~10 opponents, no
exception logs → TIMEOUTS not crashes) + 24 regressions, 0 gains. Root causes:
1. **TOO EXPENSIVE** — a per-turn placement/path search on top of cfr2's CFR search blows the turn deadline.
   The gate runs ~60 parallel games at ≈1 CPU each, which MIRRORS the real 1-CPU/3.5GB container. On 1 CPU
   the densifier exceeds the hard limit → the engine kills the bot → forfeit → loss.
2. **GEOMETRY perturbation** — new turrets/walls rerouted our own offense / opened enemy ingress (a clean
   sebdixon 6-0 WIN became 0-6 LOSS).
The clean v3 (no densifier) was 37/43, p99<4s, 0 crashes. KEEP the `adapter.py` upgrade-modeling fix (it
correctly makes the sim apply the damage-for-range turret upgrade — genuinely valuable; the sim
`gameconfig.upgraded()` already sets range 3.5).

## Turret fact (load-bearing for the design)
Turret upgrade TRADES RANGE FOR DAMAGE: base range 4.5 / dmg 5 → upgraded range **3.5** / dmg 16 (cfg-confirmed).
So: UPGRADING is PATHING-SAFE (same tile stays blocked → no reroute → no regression) but SHRINKS coverage
(4.5→3.5). Use this: upgrade for KILL POWER where the target (breach tile) is within 3.5; keep/add BASE
turrets (range 4.5) where wide edge/corner REACH matters. Upgraded turret one-shots a 15-HP scout; base
needs 3 shots — so upgrading is the efficient anti-flood SP sink where coverage holds.

## Rework — a MINIMAL, cheap, deadline-safe, pathing-safe densifier
Replace the expensive densifier. New design, all O(number-of-our-structures), NO find_path_to_edge / NO sim /
NO search inside it, and it MUST check the monotonic deadline and bail if near budget:
1. After the search commits the turn's plan, if `my_sp > sp_reserve`:
   a. **UPGRADE first (pathing-safe, cheap):** iterate OUR existing un-upgraded turrets; upgrade those whose
      range (3.5 after upgrade) still covers a recent enemy-breach tile OR that sit on the weakest lane —
      prioritized by proximity to recent breaches. Each upgrade is one `attempt_upgrade`. Stop at
      `sp_reserve`. (No geometry change → cannot regress a matchup.)
   b. **Then a TINY PRE-VETTED extra-turret list:** a small FIXED set (≤ ~6) of build positions computed ONCE
      (module constant or cached on first turn) that are known NOT to block our scout launch [13,0]/[14,0]
      or reroute our offense — e.g. an inner second-row behind the existing front wall covering the corners
      with BASE (range-4.5) turrets. Build+optionally-upgrade from this list until `sp_reserve`. Do NOT
      compute placements dynamically per turn.
   c. Optional cheap tail: upgrade/re-tank walls if SP still remains.
2. Hard requirement: the densifier's added wall-clock per turn must be trivial (microseconds); the whole
   agent must hold **p99 < 4s under 1-CPU-equivalent load** (verify with a local smoke that pins/limits CPU,
   e.g. `taskset -c 0` or a single-worker run, and report per-turn p99). Respect the existing watchdog: the
   densifier runs inside the deadline and skips itself if the search already consumed the budget.
3. Never-forfeit, stdlib-only, glibc-2.17 `.so` unchanged, deterministic. SP≠MP: spending SP never touches
   our MP offense, so spend freely down to reserve — the ONLY constraints are pathing-safety + cheapness.

## Acceptance (the reviewer verifies on the CLUSTER, configs/special.json)
- **Full-42/43 field ≥ 37, ZERO crashes/timeouts, p99 < 4s** (this is the hard gate — the last attempt's 63
  timeouts must be gone). NO regression vs v3 (recover sebdixon_gretchen etc.).
- **No SP-hoard**: in a breached game our end-of-turn SP stays near reserve (report an SP-over-turns trace).
- Report the exact densifier (upgrade order + the fixed extra-tile list) + the p99-under-1-CPU measurement.

## Report → `strat_zoo/results/cfr2_edge_densifier_v2_report.md`.
## Constraints: edit ONLY under `strat_zoo/cfr2_edge/`. Quick smokes only; The reviewer gates on the cluster.
