# Live configuration

`configs/special.json` is the sole live configuration. It is the exact header from the
latest retained downloaded replays in `/Users/your-user/Downloads/replays/raw_jpaulson/`:
14 replays from 2026-06-04, all with the same header. The file keeps `replaySave` and
`playReplaySave` enabled, which is permitted for local harnesses.

The live header is season-5 with 30 starting HP, 40 starting cores and 5 cores per
round, 5 starting bits and 5 bits per round with a 10-round ramp, and a 5-second
bot soft limit. Its important unit values include Encryptor shield 2/range 2.5,
Destructor damage 5/range 4.5 (upgrade damage 16/range 3.5), EMP cost 2/damage 6,
and Scrambler damage 15.

Run this before staging or evaluating live work:

```bash
python3 tools/check_live_config.py
```

The guard reads every latest replay header, rejects inconsistent headers, compares all
gameplay fields with `configs/special.json`, verifies the obsolete live copies are gone,
and rejects active source or jobspec references to the deleted config.

`configs/starter.json`, `configs/pc_*.json`, and `configs/adversarial_crash_*.json`
are deliberately retained non-live test fixtures only. They must be selected explicitly
by a transfer, compatibility, or adversarial test; none is an engine, pipeline, tool,
or jobspec default. Historical reports may name previous configurations and are not
retroactively rewritten as live evidence.
