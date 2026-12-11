# Aegis build progress

## 2026-07-15 (night) — SECOND RANKED FAILURE + REPLAY-HARNESS FIX
- Ranked loss vs weak turret-spam bot in 17 turns with 130 SP / 22 MP banked, zero attacks.
  Timing signature (39ms T0, then 5-20ms) suggested guard-swallowed exceptions; TRUE root cause
  (found via new stdin replay harness): aegis's turn-0 walls SEALED BOTH launch corners →
  every attack candidate returned a self-destruct path → permanent veto; the corridor opener
  removed the WRONG-side plug so it never unsealed. Pure geometry bug, deterministic vs real
  layouts, invisible vs all local partners.
- NEW INFRA (the structural fix for "passes local, dies live"):
  * aegis_tools/replay_stdin_harness.py — feeds exact server frame streams into the local bot,
    captures stderr; protocol verified against algocore.
  * aegis_tests/test_replay_regression.py (AEGIS_HEAVY=1, box-only) — all 11 ranked replays:
    no guard trips, attack by T8, max attack gap 12 turns. 11/11 pass.
  * Crash-guard hardened: logs tracebacks, self-heals to a degraded fight-back mode after 2
    trips; fallback attack gate no longer requires HP lead.
  * test_attack_corridor.py pins the sealed-corner bug (incl. the exact 54-turret board).
  * New partner aegis_spar/turret_spam cloned from the ranked opponent.
- Verification (box 45014251, 2 fix rounds): ladder 38/38 incl. turret_spam 6/6, 0 crashes,
  0 passive; unit suite 97 OK; PACKAGED-ARTIFACT GATE: unzipped zip replayed the lost ranked
  game — attacks from T5, zero guard trips; smoke 51-0 vs turret_spam, 11ms worst turn.
- aegis_submission.zip REBUILT (59.7KB, 20 files; removed stray gamelib self-symlink).
  READY FOR RE-UPLOAD. Box destroyed. Credit left $19.63 (day total ≈ $0.68).

## 2026-07-15 (evening) — RANKED FAILURE + RECOVERY
- Ranked result: 1-9. Autopsies (10/10 replays): aegis was a NO-OP BOT in every game — zero
  structures, zero units, 5-6ms turns, empty orders. Cause: LIVE config ≠ assumed config
  (36 diffs: 40SP/5MP start, turret rng 4.5 base->3.5 UPGRADED (shrinks!), 1-turn removes,
  wall upg 120HP/+1SP, support upg 4+0.3y) → config_cache raised at on_game_start → crash-guard
  submitted empty turns forever. The lone "win" was a 2ms compute-time tiebreak at turn 99.
- live-config.json extracted from replay header = new canonical (competition-config.json);
  old assumption archived as config-ASSUMED-WRONG.archive.json. Memory rule saved: always
  validate config from a live replay before designing. Tiebreak VERIFIED: lower total compute.
- Recovery workflow w6654axuv (20 agents, ~1.24M tokens): LIVE_META.md (opponent archetypes:
  27-turret wall-line rusher; fortress+demolisher-flanker; escalating 8-15 scout waves T6-22),
  DESIGN2.md (380 lines: 40-SP turn-0 fortress, flank-walled central funnel w/ 3-turret throat,
  NO_DEMO_UPGRADE rule, wall-cycling corridors, anti-turtle forced conversion, compute-lean),
  reimplementation + meta_rush/meta_fortress mimic partners.
- Ladder rounds on box 45005175: 5 losses/12 passive → 2/0 → 0 losses/0 passive/0 crashes.
  FINAL: aegis 36-0 vs 6 partners (incl. both mimics), avg margin 27 HP, avg 21.8 turns.
  Tests 74/74. Timing: 94ms max/turn. Packaged zip won both smoke matches from unzipped state.
- aegis_submission.zip REBUILT (20 files, stray md docs removed) — READY FOR RE-UPLOAD.
  Box destroyed. Total vast spend today ≈ $0.45.

## 2026-07-15
- Understand phase DONE (workflow wcdfixw10, 5 workers, ~205k subagent tokens):
  GAME_SPEC.md (448 lines) + competition-config.json written. Economy verified empirically
  from replay (SP +4/turn +1/breach; MP = round(0.75*leftover + income,1), income 1@T0→+1
  per 5 turns). Pathing/targeting extracted exactly from navigation.py/game_state.py.
  9 open questions logged (frame order, turn limit, soft-time penalty are HIGH).
- Cluster DOWN (maintenance) → user authorized Mac light compute + vast.ai (~$20; key verified,
  $20.31 credit, user neurips_67420). Java 21 present on Mac for smoke matches.
- Design phase DONE (workflow wuii0nqlh, 8 workers, ~415k tokens): economy/snowball design
  won judge tally 95/120; DESIGN.md (440 lines) build-ready with module architecture.
- Implement phase DONE-ish (workflow wsg39lwzm, killed mid-test by the memory incident):
  aegis/ (8 modules), aegis_spar/ (3 partners), aegis_tools/ (run_match/run_batch/vast_setup),
  aegis_tests/ (5 suites) all on disk. Local partial run: economy 20/20 OK, defense 14/14 OK,
  oracle 2 FAILURES (scouts not taking turret damage in sim).
- MEMORY INCIDENT: 23 stale claude sessions from Sat + orphans filled 36GB swap; killed.
  New rule: ALL aegis test/eval execution on remote compute, Mac = edit/orchestrate only.
- Vast box RENTED: instance 44993888, 28 cores/63GB, $0.078/hr, ssh6.vast.ai:33888,
  key vast_redclaw. Code synced to /root/terminal.
- Tests GREEN on box: 72/72 in 4s, 19MB peak. Parity hang root-caused: pathing.py
  _validate missing gamelib's blocked-node guard → pathlength leaked from blocked edge tiles →
  infinite greedy-walk loop (the 21GB blowup). Now bit-identical to gamelib on 6300 boards.
- Smoke: aegis beat starter template 34-0 in 25 turns (9.25s).
- Batch1 attribution was RACED (shared replays dir, 12 parallel) → per-match isolated workdirs.
- Batch2 truth: 0/10 vs balanced. Root cause: one-way reactive_d mode lock from T12 (never
  attacked again, dumped 139 MP into interceptors). Fixed (mode exit + interceptor cap).
- Batch3: aegis 42/42, 0 crashes, avg margin 30.6 HP. PYTHONDONTWRITEBYTECODE fixed pycache races.
- Harden+package workflow wo9g9zrsp DONE: built maze_demo (path-lengthening siege) +
  shield_rush (support-boosted scout cannon). 62-match ladder: aegis won ALL 60 real matches
  (0 losses, 0 fix rounds needed); 4 turn-0 transients under 12-way JVM load re-verified
  serially → 12/12 deterministic aegis wins (maze_demo 37/-11 T42; shield_rush 3/-1 T28).
- Timing audit: aegis max 119ms/turn, p95 103ms (soft limit 15000ms).
- PACKAGED: aegis_submission.zip (20 files, stdlib-only, no abs paths, pycache excluded);
  packaged artifact itself won its smoke match (35 turns, 27/-8). READY FOR UPLOAD.
- Ladder results archived: aegis_docs/ladder_results.jsonl. Vast instance 44993888 DESTROYED;
  total vast spend $0.19 (credit $20.12 left). NOTE: unknown instance 44994422 (exited) on the
  account — not mine, left untouched.
