# Upload decision

Upload exactly:

`results/submissions/4k.zip`

- SHA-256: `d157b42777eb5ff84f2765b93ff4fcebbf4d6d38af6d1cca2c5001d4e1c14e4e`
- Size: 347,671 bytes
- Exact extracted-package Linux smoke: Slurm `9506236`, 4-0, zero errors
- Official special-config widened field: Slurm `9505599`, 59-1, 15/15 opponents, zero errors
- Versus current live `cb`: Slurm `9505911`, 40-0, zero errors
- Higher-n sole-blemish stress: Slurm `9507616`, 28-12 vs `ericxin_horizon3`; same-job `cb` control 40-0, zero errors/timeouts

Do not upload:

- `cfr2_15_floodguard`: rejected 18-22 against its unchanged parent (`9507050`).
- `hybrid_clean`: functioning matrix archive, but rejected 0-8 against `cb` (`9507410`).
- `terminal_dqn`: its corrected, proven-loaded Double-DQN checkpoint lost both
  seats to `cfr2_15`, 0-43 points, selected hold almost every turn, and spent
  zero MP. The earlier -3/30 smoke was an invalid fallback run and is no longer
  used as strength evidence.
- `terminal_sog_moe`: its field smoke never completed a root row/matrix/CFR
  sweep before the node budget and therefore measured only the safe fallback.
- `terminal_sm_mcts_rl` and `terminal_pure_heuristic`: genuine both-seat losses
  to `cfr2_15`; neither justifies a wider gate.
- `terminal_pure_nn`, `terminal_tool_controller`, and `terminal_deep_cfr`: no
  trained deployed action artifact; research-only.
- `hybrid_clean` spatial value seed: real outcome/value signal (best validation
  NLL 0.3228) and a parity-tested Rust export, but policy/Q/CFR heads are
  untrained. It is a future leaf/value prior, not an action policy.

The new Rust scorer is deployment-feasible but not cheap: on Linux x86_64 a
root forward averages 155 ms and a full 32x32 plus eight-leaf pass averages
2.071 s. Reuse the root and bound leaf batches; do not loop full passes.

Rollback: `submission/cb`.

## Parallel replay-harvesting slot (2026-07-15)

After the primary is safely live, upload this to a **separate experimental slot**:

`results/cfr2_15_adaptive_rp2_package/cfr2_15_adaptive_rp2_submission.zip`

- SHA-256: `360c54687ea8d2ebaf7e559f07ca8289a326f262f78cab130a16ede091e54fc8`
- Size: 359,300 bytes
- Valid x86 special-config smoke: 6-2 across frozen `cfr2_15`, Ericxin,
  Jpaulson, and Demen; zero crashes/timeouts/time damage; still 0-2 vs Demen.
- Exact extracted-archive Linux smoke: beat valid frozen `cfr2_15` 30:-4 at
  turn 39, zero errors/time damage.
- Replay-causal fixes: turn-5 16-Scout zero-control bleed is vetoed; the
  right corner turret reduced five fixed-opponent phases from 55 to 37
  breaches (32.7%).
- Full evidence and limitations: `results/cfr2_15_adaptive_rp2_report.md`.

This does **not** replace `4k.zip`: it lost 30-30 turn-cap mirrors to its 4c
parent on the compute-time tiebreak and retains the Demen hard counter. Its job
is to obtain differentiated live replays quickly.
