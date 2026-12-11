# Current promoted checkpoint: cfr2_flood v92b (PROMOTED — SUBMITTED, doing better online)

Canonical source: `strat_zoo/cfr2_flood`

The bot is a deterministic Python CFR policy using the bundled Rust action-phase
simulator. Its decisions use live board state, resources, paths, damage, and observed
mobile behavior; they do not branch on opponent identity.

## Reproducible package

Run this from the repository root:

```bash
make package-cfr
```

It generates the ignored, directly uploadable folder
`submission/latest_best_v92b_upload/cfr2_flood`. Generated packages are not canonical
source and should not be committed.

## What v92b adds over v89 — FIRST-EVER dwei_mew1 WIN

v92b converts the mew-family corner crunch that blocked every prior checkpoint:
**dwei_mew1 0-2 -> 2-0** (12/-2 t65), seed-validated (TERMINAL_SEED 1337/7/42/99
all 2-0), and it does BETTER online (user-confirmed after submission). The whole
zoo roster also improved: mirror 27->30/-12, phi 14->25/-7, edge5 16->26/-6,
lostkids 2-0, practice 2-0. 76 unit tests pass.

Recipe (all castle-mode-gated except the interceptor drop):
- **Deep-row corner turrets** (`fortress_plan_castle` Tier 0.5, upgraded turrets on
  the breach row): blank mew's shielded corner crunch POINT-BLANK — the ~20hp early
  concession is gone (hp held to t24). Found with the engine-faithful geometry lab
  now at `tools/mew_geometry_lab/`.
- **Corner corridor** (`fortress_plan_castle` Tier 2.5, 2nd upgraded turret row
  behind the deep-row): killzone DEPTH so the late escalated waves are shot again ->
  we survive to t65 (vs t36) and out-penetrate. THE piece that beat mew.
- **Global interceptor suppression** (`algo_strategy.py`): interceptors never engage
  (speed << scout); stripping them banks MP for scouts and improved the whole roster.
- **Post-wave support window** + strike-window wave row + big-sink blob (reroute) guard.

Integrity (v92b): `algo_strategy.py` SHA-256
`c88faa78e33288d83fa5f99a57f8568405e876dfae239a9bd2c73407e57683b1`;
`oracle/enumerator.py` SHA-256
`c2042e305a23b651ef41413a643ca7d986950795a53ec7d0928b88900ab470a6`.

NOTE: broad zoo gate (snork/accel/tk421/demen/pangdx x3) + pinned single-core bench
were NOT re-run for v92b — it was promoted on the fast gate + seed validation + the
real online result. Re-run them if a formal record is needed.

---

# Previous checkpoint: cfr2_flood v89

Package: `submission/latest_best_v89_upload/cfr2_flood`,
`submission/cfr2_flood_v89_latest_best.tar.gz`; smoke
`results/v89-package-pinned-smoke/results.json`.

## What v89 adds over v88 (all in algo_strategy.py; other sources byte-identical)

- Alpha-strike tell: >=2 healthy enemy stationary self-removals resolving at turn
  start plus a launch-sized bank telegraph a wave THIS action phase. The wave is
  hypothesized (corridor-constrained single-stack and vanguard+body pair shapes,
  priced by the exact sim), then: futile interceptor screens are stripped, a
  sim-priced corner patch is offered as its own row, and the hypotheses join the
  CFR matrix as high-belief threat columns.
- BUG FIX: screen retirement (`_mobile_screen_demonstrably_ineffective`) now
  requires enemy crossers or breaches on the evidence turn. v88 deployed 4
  interceptors on turn 0 against nothing and permanently retired ALL screens in
  every mew-class game.
- n=2 all-in escalation: two consecutive zero-breach all-in scout waves raise the
  next wave floor to 1.25x the failed size (capped at a reachable 3.5x income).

v89 headline results (`submission/v89_validation.json`): mirror vs frozen v85
control **2-0 (30/-4 t44, v88-identical)**; all v88 verified wins retained
(phi 2-0, lostkids 2-0, edge5 2-0, snork 2-0, accel_def3 2-0, tk421 2-0,
demen_gg 2-0 on the v88-identical line); **pangdx_2l_adpt 6-0** (was noisy);
dwei_mew1 still 0-2 but wave-1 is now stopped cold by the tell patch and the
loss margin improved. Pinned single-core bench: worst turn 382 ms, zero cuts.

---

# Previous checkpoint: cfr2_flood v88

The v88 upload package remains intact in `submission/latest_best_v88_upload/`
(archive `submission/cfr2_flood_v88_latest_best.tar.gz`, records in
`submission/v88_validation.json`; smoke evidence
`results/v88-package-pinned-smoke/results.json`).

## What v88 adds over v85

- Repair-aware siege pricing: enemy structure damage the opponent can rebuild from
  banked SP plus one round of income scores ~zero unless the wave breaches — ends
  the repeated futile demolisher waves (phi once absorbed 183 demos with zero
  breaches).
- Massed scout seal-crack (>=12 scouts) against a fully sealed enemy edge, with n=2
  per-lane failure suppression; friendly pockets remain illegal for every mobile.
- Same-turn demolisher+scout waves removed (scouts outrun demolishers).
- SP hoard sink: genuine late surpluses (turn >= 20, SP >= 45) extend a 13-support
  upgraded shield farm — a real game had hoarded 366 SP while sending unshielded
  waves.
- Echelon scout wave: a vanguard third on a shorter path self-destructs on the
  blocker inside the action phase; the main body runs through before repair.

v88 headline results (`submission/v88_validation.json`): beats the frozen v85
control **2–0 (30/−4 t44)**; **converts dwei_phi_2 (2–0, 18/−10)** and
**demen_gg (2–0, 11/−7)**; lostkids_2l 2–0 (4/−1 t21); jpaulson_edge5 2–0.
Remaining blocker: dwei_mew1 (0–2, now surviving to t70 vs t36 under v85).

## What v85 adds over v70

- Hard path invariant: scout rows require a real target-edge path (no more mobile
  self-destruct waste — the failure mode in all 18 uploaded online loss replays);
  demolishers may deliberately siege an enemy-sealed target edge.
- Staged corridor protection/release: reroute onto open edges, cut an owned wall only
  when every route is sealed, persist the opening across demolisher sieges, rebuild
  after scouts use it.
- Failed-scout telemetry with an opportunistic doubled recommit.
- Post-wave strike window: with a full cannon bank, offensive rows stay available in
  the first half of a learned enemy wave cycle (fixes passive death against
  recurring scout cadences, e.g. the lostkids_2l seat v83 lost while holding 27 MP).
- Search scaling within the production budget: 24 candidates, full untrimmed 24x8
  payoff matrix (512 rollout cap), 4200 CFR+ iterations.
- Production safety: `turn_budget_s` 4.0 (production allows ~5 s on ~1 CPU thread).
  Pinned single-core bench: worst turn 799 ms, zero cut turns, identical play to
  multi-core (`results/v85-pinned-bench`).

## Verified exact-config results

All results below use root `game-configs.json`. Machine-readable record:
`submission/v88_validation.json`.

- Frozen v70 control: **2–0**, 19 to −4 at turn 43 in both seats.
- Widened 15-opponent gate: **15/15**, 30–0 across both seats, zero errors
  (`results/v85-widened-gate.json`).
- `accel_def3`: **2–0**, 28 to 0 at turn 22 both seats (unresolved under v70).
- `lostkids_2l`: **2–0** (4/−5 t26, 5/−2 t25). `snorkeldink_v3_3`: **2–0** (24/−4 t44).
- `jpaulson_edge5`: **2–0**, 30 to −8 at turn 40 both seats.
- `mymg70_tk421`: **2–0**, 30 to −1 at turn 65 both seats (needs >900 s wall clock;
  sweep "timeouts" were wall-time artifacts).
- All-40 zoo sweep (seat-balanced): 37/40 opponents beaten **2–0**;
  `pangdx_2l_adpt` **1–1** (v70 baseline: **0–2**, so improved); only the three
  blockers below still lose. `results/v84-zoo-sweep.json`, `results/v85-zoo-sweep.json`.

Confirmed remaining blockers (identical W/L under v70):

- `dwei_mew1` 0–2, `dwei_phi_2` 0–2, `demen_gg` 0–2. Shared failure signature:
  repeated 5–12-demolisher waves are fully repaired between waves (zero breaches);
  MP decay (25 %/turn) makes larger banks impossible, so conversion requires new
  candidate shapes (combined arms, multi-lane SP drain), not bigger banks.

## Integrity at promotion

- `algo_strategy.py` SHA-256:
  `93a09ab6421d44eb3d462a909e60503228f811c6938d1260fa5dd4048065f61f`
- `oracle/params.json` SHA-256:
  `d25f63e4d2864f4a97838f55050f50ca08f9f5397b3fe2e0505b16c82e09e3b0`
- v85 archive SHA-256:
  `ecf2fe8cf60af9d55a7eef4310877ee91480c6ffe028c8520097b661b9c73fdb`

Historical record for the previous checkpoint remains in
`submission/v70_validation.json`.
