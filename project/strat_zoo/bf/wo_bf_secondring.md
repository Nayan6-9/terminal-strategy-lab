# WORK ORDER — bf_secondring: brute-force point-utilization variant (fork cfr2_flood -> strat_zoo/bf_secondring)

## Roles
The reviewer is INDEPENDENT verifier (cluster only, never the Mac). Read
strat_zoo/cfr2_flood/oracle/enumerator.py, algo_strategy.py, oracle/adapter.py, configs/special.json FIRST.
Working dir /Users/your-user/Dev/terminal.

## HARD CONSTRAINTS (a prior attempt scored 13/44 with 63 TIMEOUTS — do not repeat)
- CHEAP + DEADLINE-SAFE: the gate runs ~60 parallel games at ~1 CPU each = the real 1-CPU container. Code
  MUST be O(number-of-our-structures), NO find_path_to_edge / NO sim / NO search in the hot path, and MUST
  respect the monotonic watchdog (skip if near budget). p99 < 4s on 1 CPU. A per-turn placement/path search
  = timeout = forfeit = loss.
- PATHING-SAFE (no regression): UPGRADING an existing turret/wall is safe (same tile stays blocked, no
  reroute). NEW structures change geometry (can reroute our offense / open enemy ingress) -> add them ONLY
  from a SMALL FIXED list vetted ONCE at import (module constant), NEVER computed per turn.
- TURRET TRADEOFF: upgrade = range 4.5->3.5 / dmg 5->16 (cfg). Upgrade for KILL POWER where target within
  3.5; keep/add BASE (range-4.5) turrets where edge/corner REACH matters.
- SP != MP: spending surplus SP on defense never touches MP offense; spend SP down to reserve.
- Never-forfeit, monotonic deadline off waitTimeBotSoft (0.75), stdlib-only, glibc-2.17 .so unchanged,
  deterministic. Fork strat_zoo/cfr2_flood (keep its 36/42) and add ONLY your idea.
- NO local harness games (compile/unit smokes only). The reviewer gates on the cluster.

## IDEA: extend fortress with a FIXED second ring of turrets
Add a FIXED second inner row of turret build ops (module constant vetted once to not block launch/offense)
so defense keeps growing with SP income instead of plateauing. Build in priority order as SP allows; upgrade
those covering close breach tiles. Cheap fixed list.

## Acceptance (the reviewer gates on cluster): >= cfr2_flood 36/42 field, 0 crashes/TIMEOUTS, p99<4s on
1 CPU, no SP-hoard. Report the exact logic + why it is cheap + pathing-safe.
## Report -> strat_zoo/results/bf_secondring_report.md. Write ONLY under strat_zoo/bf_secondring/, strat_zoo/results/.
