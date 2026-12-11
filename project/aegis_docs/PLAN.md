# Aegis — from-scratch Terminal algo (2026-07-15)

User directive: ignore ALL existing algos/strats in this repo. Build a new algo from scratch
to win the special competition described in ~/Downloads/Terminal.md. Use workers
by task difficulty. Cluster is down for maintenance → light compute on Mac, vast.ai (~$20,
spend a small fraction) for batch evaluation.

## Ruleset (special competition = starter-kit base config + 4 deltas)
- Wall: 40 HP base (upgrade unchanged: +2 SP → 200 HP)
- Support: shield 2 / range 2.5 (upgrade dict unchanged)
- Demolisher: 6 dmg / cost 2 (3 dmg per MP, range 4.5 outranges all turrets)
- Interceptor: 15 dmg (one-shots scouts)
- Notable base values: turret 2SP/6dmg/2.5rng → upgrade +4SP/20dmg/3.5rng/100HP;
  removes take 2-3 turns; refund 0.9/0.8; bot time 15s soft / 35s max; start 40 HP, 8 SP, 1 MP(?);
  economy formulas being verified from replay by understand-phase reader.

## Constraints
- Runtime container: 1 CPU / 3.5 GB / amd64, stdlib-only Python (no numpy). No .so unless glibc 2.17.
- Config-driven: read all stats from engine config at on_game_start; zero hardcoded stats.
- Crash = forfeit → top-level exception guard around turn logic with safe fallback move.

## Phases & acceptance
1. Understand (workflow wcdfixw10, readers) → aegis_docs/GAME_SPEC.md +
   competition-config.json. Accept: pathing/targeting/resource formulas documented w/ sources;
   economy verified against a real replay.
2. Design (design panel) → aegis_docs/DESIGN.md. Accept: judged winner + grafted ideas; addresses
   all meta archetypes implied by the ruleset; feasible within time budget.
3. Implement → aegis/ (fresh dir, standard kit layout). Accept: py_compile clean, stdlib-only,
   unit tests pass with mocked config.
4. Verify locally → ONE smoke match on Mac (hard timeout, kill orphans). Accept: game completes,
   no crashes, algo makes nonzero attacks and survives baseline pressure.
5. Evaluate on vast.ai → batches vs starter algo + scratch sparring partners under
   competition-config. Accept: ≥95% wins vs starter kit template, dominant vs rush/turtle
   sparring partners; iterate on any loss replays. Then package zip for upload.

Progress log: aegis_docs/PROGRESS.md
