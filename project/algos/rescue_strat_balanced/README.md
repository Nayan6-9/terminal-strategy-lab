# Rescue Balanced

`rescue_strat_balanced` is a deterministic procedural Terminal bot for the
supplied 30 HP / 40 SP / 5 MP Season 3 configuration.  Unit names, costs,
ranges, damage, hit radius, and resource income are read from the live config,
so it degrades safely on compatible configurations.  Its `gamelib/` is an
unchanged copy of the official non-Flint Python starter kit found at
`Downloads/C1GamesStarterKit-master/python-algo/gamelib`.

There is no CFR, matrix policy, simulator, search, random choice, or learned
model.  The actual turn decision tree is:

1. Rebuild a priority opening: paired upgraded corner anchors, long-range depth
   turrets, shoulder/interior turrets, covering filters, and one rear encryptor.
2. Read public action-frame breach events.  A breached side gets one extra
   covered turret immediately; a large or repeated breach unlocks up to three
   layers.  Interior growth is limited to one ordered pair per turn.
3. Probe a small fixed set of legal launches with the official pathfinder.
   Sum live enemy-turret damage over every actual path step and count enemy
   structures within EMP range.  Exact center cells are never scout launches.
4. Bank roughly 2.4 turns of configured MP income (more after turns 10/20), then
   commit all affordable units to the best measured lane.  Dense/front-heavy
   structures select EMPs; sparse defenses select pings.  Zero-result lanes and
   repeated unit-type failures are penalized, while ping breaches and enemy
   structure kills reward demonstrated efficacy and can switch the unit type.
5. If no wave launches, deploy at most one or two scramblers only after a large
   observed enemy wave or breach.  At least 75% of the next ping-wave bank is
   preserved, so mobile defense cannot starve offense.

The engine presents both seats in canonical own-side coordinates; no raw-seat
branch or asymmetric random seed is used.  Each turn has a single `finally`
submission path, and action-frame parsing is bounded and exception-safe.
