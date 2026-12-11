#!/bin/bash
# Entry point invoked by the Terminal platform / local test scripts.
# Builds the bot on first run, then execs it. All build output must go to
# stderr -- stdout is reserved for the game protocol.
cd "$(dirname "$0")"
BIN="target/release/algo"
if [ ! -f "$BIN" ]; then
    cargo build --release --offline 1>&2 || cargo build --release 1>&2
fi
exec "$BIN"
