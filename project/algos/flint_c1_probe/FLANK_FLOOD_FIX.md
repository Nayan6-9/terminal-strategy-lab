# flint_c1 v4.10 vs flank_flood: diagnosis + gated 2-line fix

For the c1 agent. `algos/flint_c1` is untouched; this dir is an isolated probe.
Gate rule respected: everything below was verified green on a vast box BEFORE handoff.

## What actually happens in the 0-13 "timeout" (kept replays, both seats, deterministic)

1. **T15: 13 breaches at (18,4)** — the slide-band tile. The flank plugs
   (20,6)/(19,6)/(21,6) deflect the corner-launched flood two tiles deeper down
   the diagonal; nothing in the corners-first turret order covers (18,4)/(19,5)
   until the very end of DEF_TURRETS (~never under siege SP starvation).
2. **From T8, Plan D fires EVERY turn**: two demo waves scored 0 by T6 ->
   dead_shelf stays true forever -> 6-10 scouts dumped per turn (T8,10,11,12,...)
   into flank_flood's 24-turret row. A path *existing* through the row gaps is not
   a path being *survivable*. Every MP bank bleeds out; Plan A demos stop entirely
   after T6 (demo waves: T3, T6, then none); flint scores 0 for 92 turns.
3. The game crawls to the T100 cap (engine wall-clock ~7 min) -> the gate's
   240s timeout records it as "times out 0-13". Compute: flint 9457ms total vs
   opp 851ms — it would also lose any HP-tie on the compute tiebreak.

## The fix (2 diffs, in this dir's algo_strategy.py)

1. **Gate Plan D on path damage < 25** (same trap cost algos/flint's v4.9 a 0-32;
   gate-proven twice now). If the lane is hot, fall through to Plan A demos.
2. **Hoist [20,7],[7,7] into the corners-first turret group** (2 turrets, 4 SP,
   touches nothing about shelf/supports/flank-wall order). Base-or-upgraded range
   covers the (19,5)/(6,7)/(18,4)-adjacent slide band the plugs deflect onto.

## Verification (vast box 45038050, 2026-07-15 night)

- Kept matches vs flank_flood, both seats: baseline v4.10 **LOSS T100** (13
  breaches T15, endless scout bleed); probe **WIN 34-5 T36** both seats, zero
  Plan D suicides (demos resume every 3 turns and grind out the win).
- **Full gate 18/18** (9 archetypes incl. flank_flood + prebuild_rush, both
  seats): turret_line 30-0 (v4.10 gate had 30-2), corner_farm 33-0,
  support_funnel 34-0, fortress 32-0, support_heavy 34-0 T7, idle_turtle 32-0,
  flank_flood 34-5, prebuild_rush 32-2, python-algo 2/2.
  Results: results/flint_gate/c1probe_full.jsonl
1c1
< """FLINT-C1 v4.10 — v4.8 shelf + minimal playbook (scout-lean, anti-scout ints).
---
> """FLINT-C1 v4.10-PROBE — isolated test of 2 flank_flood fixes (algos/flint_c1 untouched).
2a3,9
> Probe deltas vs v4.10: (1) Plan D gated on path damage < 25 (a path existing
> != survivable; ungated it bleeds every MP bank into the turret row and stops
> Plan A demos); (2) [20,7]/[7,7] hoisted into the corners-first turret group
> (covers the (6,7)/(19,5) slide band that flank plugs deflect floods onto).
> 
> Base: FLINT-C1 v4.10 — v4.8 shelf + minimal playbook (scout-lean, anti-scout ints).
> 
29a37
>         [20, 7], [7, 7],  # slide-band cover: floods deflected off the plugs land (19,5)/(6,7)
85c93
<         gamelib.debug_write("FLINT-C1 v4.10")
---
>         gamelib.debug_write("FLINT-C1 v4.10-probe")
286c294,296
<         # Plan D — dead demo waves: try a scout lane before pouring more demos
---
>         # Plan D — dead demo waves: try a scout lane before pouring more demos.
>         # Gated on path damage: a lane that exists but crosses live turrets is
>         # a suicide bleed that also starves Plan A's demo screens.
290,292c300,304
<                 gs.attempt_spawn(self.SCOUT, spawn, 1000)
<                 self.last_attack_turn = gs.turn_number
<                 return
---
>                 path = gs.find_path_to_edge(spawn)
>                 if path and self._path_damage(gs, path) < 25:
>                     gs.attempt_spawn(self.SCOUT, spawn, 1000)
>                     self.last_attack_turn = gs.turn_number
>                     return
