# Day-0 Runbook — the moment the event config drops

Goal: go from "unknown event ruleset" to "our tuned agent submitted" in **~1 hour**. Everything below is
built and tested; this is the ordered checklist. The submission candidate is **`algos/search_v8_l00_hard5`**
(CMA-ES-retuned over the un-overfit 15-bot WIDENED gate + a GATE REDESIGN latching the whole dense-upgraded jpaulson family via the
`up>=11` discriminator: **14-1** there vs `_hard`'s 10-5; keeps the `_hard` hardening — TLE-forfeit-proof, deterministic, compiled core).

## 0. Immediately (minute 1)
- [ ] **Pick the day-0 submission by config similarity** (all packaged upload-clean):
      **PRIMARY `algos/search_v8_l00_hard5`** (matrix-game + config-relative defense-bias + corner-seal + redesigned anti-jpaulson gate,
      CMA-ES-tuned for BREADTH = **14/15** on the widened field; hardened/deterministic; ship-ready
      `/tmp/search_v8_l00_hard5_submission.zip`) if the event config is competition-like. ⚠️ONE known hard-counter: **snorkeldink**
      (52-demolisher right-flank flood; documented as structurally unbeatable without a right-flank redesign that regresses other wins —
      STRATEGY_LOG #23f) — watch for demolisher-heavy right-flank grinders.
      **FALLBACK `algos/search_v8_l00_hard3`** (13/15) then `algos/search_v8_l00_hard` (10/15, forfeit-proof) then `search_v8_l00_def` then
      **CONFIG-ROBUST `algos/search_v7`** (better worst-case, esp. defense-favored metas) if the event config differs a lot.
      `config_diff` (§1) tells you which. ⚠️ **`_hard` closes AA-01: `_def`/`v7` can TLE-forfeit turn-1 under a HIGH-MP-INCOME
      config — so if the event economy is rich, `_hard` is not optional.** `algos/search_v6`/`algos/baseline` are the never-crash
      floors. Ship-ready zip: `/tmp/search_v8_l00_hard_submission.zip` (326KB, 0 pyc, Linux `.so`); or rebuild any algo with
      `./C1GamesStarterKit/scripts/zipalgo_mac algos/<algo> /tmp/<algo>.zip` (verified upload-clean: algo_strategy.py + Linux `.so`, no pyc, <50MB).
- [ ] **Re-check `_hard`'s 192-mobile compute cap** against the real config: it never binds on the competition config (max ~150
      scouts), but if the event has cheaper scouts / higher income so the reachable mobile count > 192, raise the cap in `oracle/safety.py`
      (`mobile_cap`) and re-validate — else the search silently truncates deep offense.
- [ ] **Upload the probe** (`algos/probe`) — it logs the server's Python version, cores, numpy, `.so`-loadability,
      a compact config summary, and per-turn timing. Read its output to confirm the runtime (esp. **numpy present** —
      `search_v*` vendor a numpy-based sim; if absent, ship the pure-Python fallback path or bundle numpy).

## 1. Get the real config + a replay (minutes 1-10)
- [ ] Download an actual event `.replay` (play one game or pull via the platform). Line-1 of the replay header
      is the **authoritative live config**.
- [ ] `python3 tools/config_diff.py <event.replay> configs/competition.json` → enumerate EVERY changed
      cost/HP/damage/range/income/shield/timing value. Save the event config to `configs/event.json`.

## 2. Re-validate the simulator (minutes 10-25) — DO THIS BEFORE TRUSTING ANYTHING
- [ ] Point the parity harness at the event config + real replays:
      `python3 sim/validate_sim.py --mode both` (edit it to load `configs/event.json` + event replays).
- [ ] If parity holds (max HP err 0) → the sim + compiled core adapt automatically (they're config-driven). Proceed.
- [ ] If parity DIVERGES → a **mechanic** changed (new unit / rule / pathing). The diff + `tools/scenario_lab.py`
      pinpoint it; patch `sim/simulator.py` (+ `sim/sim_rs/src/lib.rs` and rebuild the `.so` on the cluster) until parity returns.
- [ ] **Resolve the 3 known contradictions from the real config/replay:** (a) does Support SHIELD (`shieldPerUnit>0`)
      or generate resources? (b) Support upgrade cost (+2 vs +4 SP — measure the SP delta in a scripted match);
      (c) refresh the ranked-replay `comp_id`/cookie for replay pulls.

## 3. Re-tune for the event economy (minutes 25-90) — the core step
- [ ] Add `configs/event.json` to the tuning config set and run the CMA-ES under it:
      adapt `tools/experiments/searchv4/tune.py` (or the DR harness `tools/experiments/searchv6/tune_dr.py`) →
      `python3 engine/slurm.py run --jobspec <event_tune> --cpus 48 --workers 16 --timeout 500 --name event_tune`.
      ~40-90 min on scavenger. Gate on win% vs a re-run sparring subset UNDER the event config.
- [ ] Promote the best config into a fresh `algos/search_event/oracle/params.json`.
- [ ] **If jpaulson-style static bots appear in the event field:** make the anti-cannon *detector* config-relative
      first (the known v7 follow-up — v5's absolute thresholds false-positive off-config; scale the density/dump bars
      by the event economy, calibrated to reproduce the trip values). Else keep the gate off (it no-ops safely).

## 4. Re-rank + submit (minutes 90+)
- [ ] Re-run the zoo/elite ladder UNDER the event config (`engine/slurm.py`, `engine/nash_eval.py`) to confirm our
      standing and pick the best of {search_event, search_v6, baseline}.
- [ ] **Optimize for WIN-COUNT vs a DIVERSE field, NOT rating-climb** (intel: final standing = recursive round-robin on
      win-count; open-phase rating only SEEDS — see `docs/competition_format.md`). Pick the algo with the best **breadth**
      (highest mean/Nash win% across the whole diverse pool), not the one that maxes out vs a few — in a round-robin you play
      everyone, so 4-1-vs-all beats 5-0-vs-some/0-5-vs-others. Rating seeding is secondary; don't over-tune for it.
- [ ] Zip + upload the winner (replace the minute-1 baseline). Verify upload-clean (script in `tools/experiments/searchv7/`).

## 5. Read the event rules (in parallel, minute 1)
- [ ] Submission format/deadline, match scheduling, round-robin tiebreakers (**HP-margin + compute-time** matter),
      replay visibility, and the **AI-assistance policy** (compliance gate — confirm agent-written code is permitted).
- [ ] If replays of opponents are visible: harvest losses → mine breach patterns → gated bounded-downside patches
      (the execution loop; `docs/discovery_methods_plan.md` §autonomous-grind).

## Assets this relies on (all built)
`tools/config_diff.py` · `algos/probe` · `sim/validate_sim.py` + `sim/scenario_lab` · the CMA-ES harnesses ·
`engine/{harness,arena,slurm,cluster_run,nash_eval}.py` · the compiled core `sim/sim_rs` (rebuildable on cluster) ·
the 40-bot zoo + `algos/search_v4..v7`. The whole pipeline is cluster-backed and consolidated (one big job per step).
