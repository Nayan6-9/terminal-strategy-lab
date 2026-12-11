# Special-Competition Config Adaptation — Decision Doc

Target config: `configs/special.json` (vs `configs/competition.json`). Primary agent: `algos/search_v8_l00_hard5` (secondary: `strat_zoo/cfr2`, `strat_zoo/sog2`).
Parity: sim is **byte-exact vs engine.jar** under `special.json` (`sim/validate_sim.py --config configs/special.json`, max_hp_err=0.0 on all 6 scenarios; `demolisher_vs_wall` = 3 struct-deaths + 2 breaches vs 1+1 old). So the structural sim is auto-correct; **all risk is in CMA-ES-tuned scalars calibrated to the old balance.**

---

## 1. META SHIFT

The 6 rule changes nerf **all three defensive levers** (wall HP 60→40 = −33% `special.json:23`; support shield 3→2 = −33% `:50` and range 3.5→2.5 = −29% linear / −49% area `:49`; interceptor dmg 20→15 = −25% `:139`) while **net-buffing the one offensive lever** — demolisher: per-hit dmg 8→6 (−25% `:118`) but cost 3→2 (−33% `:121`), so dmg-per-MP rises 8/3=2.667 → 6/2=3.000 (**+12.5%**) AND you field **1.5×** as many per MP. Aggregate demolisher offense is up and it chews the now-40HP base wall **~70% faster** (0.53→0.90 walls broken/12-MP wave). The meta shifts hard toward **mobile demolisher-line siege vs upgraded funnel walls** (upgraded wall stays 200 HP `:32`, so the upgrade multiplier jumps 200/60=3.33× → 200/40=5.0× — upgrading key walls is now far more cost-effective than spamming base walls).

**hard5's fortress + banked-shielded-scout-cannon + interceptor-screen identity is on the LOSING side of 5 of 6 changes → NEEDS RETUNE, not obsolete.** The cannon still breaches under shield 2 / range 2.5 (verified in-sim: 4 scouts still breach a 4-support funnel, breach=4 same as competition), so the identity is *materially weakened, not broken*. Two knobs actively under-provision under the new numbers (interceptor screen, cannon corridor) and several value weights are mis-scaled; none of that is auto-corrected because it lives in absolute scalars, not the config-driven sim.

---

## 2. AT-RISK PARAMS TABLE

| file:line | current | why it breaks under special.json | rel/ABS | fix |
|---|---|---|---|---|
| `hard5/oracle/params.json:196` `intercept_base` | `6` | Screen count formula `target = base + per_mp*opp_mp` (`algo_strategy.py:414`) is **damage-blind** — no SI-dmg term. At 15 dmg (was 20) each interceptor kills ~25% fewer scouts; a 1-support-shielded scout goes from 1-shot to 2-shot. Screen under-kills the banked wave by ~25% → leaks breaches it used to stop. **This is why hard5 was 14/15.** | ABS | ×20/15=1.33 → `8`, or divide count by `cfg.stat(SI,False).dmg_mobile` |
| `hard5/oracle/params.json:197` `intercept_per_mp` | `0.5` | Same damage-blind slope; under-scales the escalating screen ~33% under SI nerf | ABS | → `0.67` |
| `hard5/oracle/params.json:198` `intercept_max` | `20` | Absolute cap tuned to 20-dmg kills; bites ~25% too soon vs large banked waves | ABS | → `27` |
| `cfr2/oracle/params.json:223-225` `intercept_base/per_mp/max` = `6/0.5/20` | same | Identical damage-blind screen (`cfr2/algo_strategy.py:424-427`); cfr2 shares byte-identical simlib+oracle value/enumerator/lanes with hard5 — **single shared defect** | ABS | same 1.33× / cfg-normalize |
| `hard5/oracle/params.json:159` `cannon_corridor` | `1` | 1 base support now shields a scout for **+2 HP (was +3)**; sim shows special.json needs **exactly one more support** than competition to breach the same gauntlet. Geometry is safe (all 8 corridor offsets, max dist²=4 ≤ new range²=6.25, stay in range) — only the SIZE is stale | ABS (count); rel (placement reads live `shield_range`) | → `2` (sog2 already defaults 2) |
| `hard5/oracle/params.json:17` `struct_coeff.wall[0]` | `3.3905` | `value.py:117-123` self-normalizes by `hp/full_hp(cfg)` so HP scales, but the COEFFICIENT was fit to a 60-HP wall. A 40-HP wall gives 33% less real durability yet scores identically → search **over-values holding/building base walls**. Base:upgrade HP ratio moved 1:3.33 → 1:5, so base is now over-valued vs upgraded (`[1]`=6.0) | ABS | → ~`1.8`, or scale by `full_hp(FF)/60` |
| `hard5/oracle/params.json:7` `breach_weight` | `43.4041` | Tuned when breaches were harder (tougher walls, stronger interceptors); breaches are now cheaper both ways → under-prices the enemy's easier breach of our weaker defense | ABS | up-sweep (~`55`) |
| `hard5/oracle/params.json:11` `race_weight` | `7.9043` | Rewards per-turn HP swing; demolisher aggregate offense buffed (+12.5% dmg/MP, 1.5× count) so HP swings faster than when tuned → under-credits the race | ABS | up-sweep (~`11`) |
| `hard5/oracle/params.json:141-142` `turret_weight`/`wall_weight` | `0.0`/`0.0` | **True reason `defense_bias()==0.0`**: both weights zeroed force `raw = 0*t_excess + 0*w_excess = 0` unconditionally (defaults are 0.75/0.25). The whole conservatism layer (`own_struct_survival_add`, `lambda_floor_add`, `v7_maximin`, `full_mp_lane_min_bias`) is **dead by design**, not by anchor drift — no auto-correction net for the wall/shield nerfs | ABS | leave inert unless a defense-heavy meta detector is wanted; special.json is mobile-favorable so 0 is arguably correct |
| `hard5/oracle/params.json:139-140` `neutral_turret_efficiency`/`neutral_wall_efficiency` | `2.5555556`/`36.1904762` | Anchors calibrated to old wall HP=60: live `wall_pressure` = 36.1905 (==neutral) old vs 30.4762 new (further below neutral). Moot while weights are 0, but latent: if weights re-enabled it mis-reads special.json as below-neutral | ABS | re-derive from `cfg.stat(FF).health` if branch is ever re-enabled |
| `hard5/oracle/params.json:211` `demo_min_surplus_mp` | `9.0` | Absolute-MP poke gate; 9 MP clears 3.0 demos (cost 3) → 4.5 demos (cost 2). **Latent** — `demo_enable=false` (`:200`, cfr2 `:227`) | ABS | re-derive from `cfg` cost if re-enabled |
| `sog2/oracle/params.py:21` `struct_coeff wall[2.0,5.0]` / `race 5.0` / `breach 30.0` | defaults (no value block in params.json) | Same wall-over-valuation direction, coarser hand-set values | ABS (mild) | fold into the shared value re-tune |

**Confirmed config-relative — DO NOT touch (auto-adapt correctly):** cannon bank gate `_cannon_threshold` = `mult * cfg.mp_income(turn)` in turns-of-income (`algo_strategy.py:446-468`; economy constants bitDecay 0.25 / maxBits 150 / scout cost 1 all unchanged); opponent-model shield sample `2.0*cfg.stat(EF,False).shield_per_unit` (`opponent_model.py:151-154`); interceptor affordability `cfg.stat(SI).cost_mp` (cost2=1 unchanged `:100`); corridor tile placement reads live `shield_range` (`lanes.py:105`, `enumerator.py:221-222`); `value.py` HP-fraction normalization (`:117-123`). **Dead/dormant:** `detect_dump_drop=5.0` (no reads in logic), demo poke (`demo_enable=false`).

---

## 3. FAST-PATH FIXES vs FULL RETUNE

### Fast-path hand edits (recover most strength NOW; all config-relative-safe)
Apply to `hard5/oracle/params.json` (and mirror in `cfr2/oracle/params.json`), then gate:

1. **[A] Interceptor screen ×1.33** (highest leverage): `intercept_base 6→8` (`:196`), `intercept_per_mp 0.5→0.67` (`:197`), `intercept_max 20→27` (`:198`). Restores old scout-kill capacity vs 15-dmg interceptors. cfr2 `:223-225` same.
2. **[B] Cannon corridor 1→2** (`:159`): restores shield total (2 supports @2 ≈ old 1 @3) so marginal waves still breach. Geometry proven safe.
3. **[C] Down-weight fragile base walls** `struct_coeff.wall[0] 3.3905→1.8` (`:17`): stop sinking SP into 40-HP walls that die in ~half the hits; biases toward upgraded funnel walls (now 5× base).
4. **[D] Lean into the HP race** `race_weight 7.9→11` (`:11`), `breach_weight 43.4→55` (`:7`): reward the now-favored offense / mutual-breach exchange.
5. **[E] Optional** `bank_suppress_pokes true→false` so cheaper-demolisher pokes aren't over-suppressed while banking.

**Verify each edit** with `python3 tools/run_gate.py algos/search_v8_l00_hard5 --config configs/special.json --games 2`. **Baseline the OLD params.json under special.json FIRST** to measure the damage before editing.

### Full CMA-ES retune (systematic; heavy compute → offload to cluster per compute.md)
- **Knobs + ranges** (extend `tune_widened.py` SPEC): screen `intercept_base 2..24`, `intercept_per_mp 0.1..1.4`, `intercept_max 8..48`; offense `cannon_corridor 0..6`, `cannon_commit_frac 0.3..1.0`, `cannon_base_income_mult 1.5..5.0`, `mixed_demo_count 1..4`; value `struct_coeff.wall[0] 0.5..4.0`, `breach_weight 10..70`, `race_weight 0..18`; opponent model `pred_def_max_turrets 6..22`, `pred_density_frac 0.3..1.0`. **KEEP FIXED:** `hp_weight=100` (turn-100 tiebreak anchor `:4`), all geometry tiles, `defense_bias` constants (verified inert).
- **Opponent pool:** keep the full 15-bot widened gate (`tools/run_gate.py:19-24`) as the objective, but **run `pipelines/selfplay/selfplay.py` under special.json over the 43-bot zoo first** to surface which existing bots newly dominate (demolisher-siege / thin-wall-rush climbers), then promote the top 2-3 into the tuning field. `snorkeldink_v3_3` (52-demolisher flooder) is the known demolisher-siege embodiment. Tuning maximin against the OLD 15 alone under-defends the exact archetype that now wins.
- **Objective:** MAXIMIN over (15 + 2-3 new-meta) under special.json, tie-broken by mean (`tune_widened.py _fitness`, `w_min=0.65`). Value.py is byte-identical across all 3 agents → **one retuned value block propagates to hard5/cfr2/sog2.**
- **Cluster job** (scavenger, one consolidated allocation per compute.md #6): `sbatch --partition=scavenger --cpus-per-task=64 --mem=64G --time=02:00:00`, then `TUNE_ALGO=search_v8_l00_hard5 python3 tools/experiments/gate/tune_widened.py --generations 8 --lam 12 --mu 4 --workers 64 --n 2 --budget 1.0 --configs configs/special.json --out results/special_tune`. Each worker copies `special.json`→`game-configs.json` (`tune_widened.py:139` already does `shutil.copy`). ~40-90 min. Promote best into a fresh `algos/search_special/oracle/params.json`.

---

## 4. OPEN QUESTIONS (confirm with user)

1. **Wall UPGRADE HP (200, `:32`) and support UPGRADE stats (shieldRange 7 / shieldPerUnit 1, `:61-62`) were NOT in the official change table and remain at old values.** Was this intentional, or omitted? This is the reason `wall_pressure` only fell 36.19→30.48 (base+upgrade average; a pure 40/60 scale would give ~24). If the real event also nerfs upgrades, the "5.0× upgrade multiplier / upgrade-walls-first" conclusion and the `struct_coeff` base:upgrade re-tune target both shift.
2. **Is `defense_bias()==0.0` the intended behavior?** special.json IS mobile-favorable so "stay aggressive" is arguably correct — but the code has only a "be more defensive" branch, no "be more aggressive / demolisher-forward" branch, so it can't *exploit* the shift even if it detected it. Want a new mobile-favorable branch, or leave inert?
3. **Was zeroing `turret_weight`/`wall_weight` (0.0 vs 0.75/0.25 defaults) a deliberate CMA-ES outcome or accidental de-activation?** Determines whether re-enabling the layer for special.json is a fix or a regression.
4. **Re-enable the demolisher counterpoke?** demo offense is now aggregate-buffed; if `demo_enable` flips true, `demo_count`/`demo_min_surplus_mp` need re-scaling to cost=2/dmg=6.

---

## 5. PRIORITY ACTIONS

**P0 — do before trusting any ranking:**
- Baseline OLD params.json under `configs/special.json` (`tools/run_gate.py --config configs/special.json`) to measure the actual win-rate damage. Do NOT assume hard5 is still 14/15.
- Apply fast-path **[A] interceptor screen ×1.33** and **[B] corridor 1→2** in both hard5 and cfr2 params.json; gate each to confirm no regression. These are the two knobs sim-proven to under-provision.

**P1 — recover strategic fit:**
- Apply fast-path **[C][D]** value edits; gate. Better: make the interceptor count **config-relative** (`/cfg.stat(SI,False).dmg_mobile`) at `hard5/algo_strategy.py:414` and `cfr2/algo_strategy.py:424-427` so it survives future rebalances (matches the codebase's "never hardcode stats" SPEC).
- Run `pipelines/selfplay` over the 43-bot zoo under special.json to identify the new-meta apex; promote 2-3 demolisher-siege/rush climbers into the tuning field.
- Add a special.json behavior test (mirror the passing `demolisher_vs_wall` byte-exact check): assert the screen clears a reference banked shielded-scout wave and the cannon breaches a reference fortress.

**P2 — systematic + strategic expansion (cluster):**
- Full CMA-ES sweep on cluster with the target config + new-meta field; propagate the single retuned value block to cfr2/sog2 (one workstream at a time; hard5 is primary).
- Consider adding a demolisher-line offense candidate to the enumerator and an upgraded-wall-first defense bias (upgrade key funnel walls earlier — 200 HP is now 5× base). The search will value it correctly once offered.
- Confirm `safety.mobile_cap=192` doesn't truncate deep offense (cheaper demolishers: 150 MP = 75 demos, under cap — verify).
