# WORK ORDER — FIX the data capture: DECOUPLE board from threat (inject waves onto cb's real boards)

The reviewer verifies + scales on cluster. Read tools/mlctrl/gen_dataset.py,
cluster_capture.py, tools/captured_breach_oracle.py, strat_zoo/results/datagen_report.md + sol_mlp_controller.md
FIRST. Edit under tools/mlctrl/. Working dir /Users/your-user/Dev/terminal.

## Why the first capture FAILED (measured)
The 216 synthetic flood FAMILIES all die at turn 9-12 vs cb (0/864 breached cb, cb ends 30 HP) — cb crushes
any weak-defense flood before mid-game, so ZERO pressured mid/late states were captured. We CANNOT build a
flood that pressures cb in a full game (4 prior boss attempts failed too). STOP relying on the flood to win.

## The fix — decouple BOARD (real) from THREAT (injected), per sol's "adversarial perturbations on captured boards"
1. BOARDS: capture cb's REAL mid/late board states (turn 15-40) from LONG games of `strat_zoo/cfr2_edge`
   (cb) vs the existing ~40-bot zoo (`algos/zoo/*`) — many of these run 30-58 turns (snorkeldink 57,
   dwei_zeta 58, sebdixon 22, etc.). Snapshot cb's public stationary units (+upgrade/HP) + resources at each
   turn 15..min(40,end), regardless of whether cb is under pressure. Both sides. Use several seeds. This
   yields diverse REAL cb fortress boards. family_id = (zoo-opponent, seed) so leave-family-out holds.
2. THREATS: for EACH captured board, INJECT parameterized flood waves via the oracle sim — do NOT require a
   full-game flood. Sweep the flood params (target scoring lane/corner/tip, wave size around a
   critical-margin sweep, burst, scout purity) and take the ADVERSARIAL best-response wave (the one that
   maximizes breaches vs cb's un-modified board), plus a few nearby sizes. This is the threat the controller
   must defend.
3. LABELS: for each (board, injected-wave), score EVERY candidate action { no-op } ∪ { pre-vetted path-safe
   1-3 base-turret suffix covering the threatened tile × spend level } with the oracle: breaches, own-HP lost,
   critical-wave margin (extra scouts to first-breach), SP cost. Emit one dataset row per (board,wave,candidate)
   with the sol feature set + family_id. Keep only boards where SOME wave produces a non-trivial breach on
   no-op (i.e. the board is actually threatenable) — that is the SIGNAL filter.

## Output: reuse tools/mlctrl/dataset.jsonl schema (mlctrl.dataset.v1) + family_id + a manifest reporting
## #independent families, #boards, #threatenable boards, label variation across candidates. Provide CLIs:
## `capture_boards.py --defender strat_zoo/cfr2_edge --zoo algos/zoo --turns 15-40 --out corpus` (cluster-run)
## and `gen_dataset.py --boards corpus --inject-waves --out dataset.jsonl`. stdlib-only, deterministic, self-test.

## Acceptance (the reviewer verifies): a local smoke on a few boards yields threatenable boards with breach-margin
## VARIATION across candidates (no-op worse than best suffix on threatened boards) — i.e. real learnable signal,
## not 0 like before. Report the recipe to scale board capture on the cluster to >=100 independent families.
## Report -> strat_zoo/results/datagen2_report.md.
