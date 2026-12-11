#!/usr/bin/env python3
"""replay_stdin_harness.py -- replay a real server game into the local bot.

Reads a C1Games .replay file (the global spectator stream, which in this engine is
byte-identical to the per-player p1 stream: bots receive the same serialized state
with p1=self, p2=enemy) and feeds it, frame-by-frame, into a locally-spawned algo
over stdin/stdout/stderr exactly the way the game engine does:

  * game start: send the config line (the JSON with "replaySave" in it)
  * deploy frame (turnInfo[0]==0): send the frame, then read the bot's 2 reply lines
    (build_string, deploy_string) with a per-read timeout
  * action frame (turnInfo[0]==1): send the frame, read nothing
  * end frame (turnInfo[0]==2): send it; the bot's start() loop breaks

Protocol framing verified against aegis/gamelib/algocore.py (start loop),
util.py (get_command/send_command: newline-framed stdin/stdout), and
game_state.py (__parse_state / submit_turn: 2 json lines per deploy frame).

Outputs:
  (a) per-turn diff table: what the LOCAL bot would submit (its build+deploy reply)
      vs. what LIVE aegis actually did (derived from p1 spawn events in the first
      action frame of each turn, turnInfo[2]==0, player==1).
  (b) the full captured stderr -> stderr file (THE TRACEBACK IS THE PRIZE).

Usage:
  python3 replay_stdin_harness.py <replay_path> <1|2> <algo_dir> [--timeout SECS]
      [--stderr-file PATH] [--env KEY=VAL ...]

Player arg: which player the local bot represents. This engine sends p1=self always,
so if the replayed bot was player 2, we swap p1<->p2 in every frame before feeding it
(stats + units + spawn-event player tags), so the bot still sees itself as p1.
"""

import argparse
import json
import os
import signal
import subprocess
import sys
import threading
import time


# unitInformation index -> shorthand (from config; also hard-checked at runtime)
DEFAULT_TYPE_NAMES = ["FF", "EF", "DF", "PI", "EI", "SI", "RM", "UP"]


def read_replay_lines(path):
    with open(path, "r") as f:
        raw = f.read().splitlines()
    return [ln for ln in raw if ln.strip()]


def classify_line(line):
    """Return ('config'|'deploy'|'action'|'end'|'other', parsed_obj_or_None)."""
    if "replaySave" in line:
        return "config", None
    if "turnInfo" not in line:
        return "other", None
    obj = json.loads(line)
    st = int(obj["turnInfo"][0])
    if st == 0:
        return "deploy", obj
    if st == 1:
        return "action", obj
    if st == 2:
        return "end", obj
    return "other", obj


def swap_players(obj):
    """Swap p1<->p2 in a parsed frame so a player-2 bot sees itself as p1."""
    if obj is None:
        return obj
    if "p1Stats" in obj and "p2Stats" in obj:
        obj["p1Stats"], obj["p2Stats"] = obj["p2Stats"], obj["p1Stats"]
    if "p1Units" in obj and "p2Units" in obj:
        obj["p1Units"], obj["p2Units"] = obj["p2Units"], obj["p1Units"]
    events = obj.get("events")
    if events:
        for key, elist in events.items():
            for ev in elist:
                # player tag is the LAST element in every event tuple ("1"/"2" or 1/2)
                p = ev[-1]
                if str(p) == "1":
                    ev[-1] = "2" if isinstance(p, str) else 2
                elif str(p) == "2":
                    ev[-1] = "1" if isinstance(p, str) else 1
    return obj


def type_names_from_config(config_line):
    try:
        cfg = json.loads(config_line)
        names = [u.get("shorthand") for u in cfg.get("unitInformation", [])]
        if names and all(names):
            return names
    except Exception:
        pass
    return list(DEFAULT_TYPE_NAMES)


def derive_live_submission(deploy_obj, next_action_obj, type_names):
    """Derive what LIVE p1 submitted this turn from the spawn events in the FIRST
    action frame (turnInfo[2]==0). Spawn event = [[x,y], type_idx, unit_id, player].
    Player 1 == self. RM/UP appear as their own type indices.
    Returns list of (name, x, y)."""
    if next_action_obj is None:
        return None
    events = next_action_obj.get("events", {})
    spawns = events.get("spawn", [])
    out = []
    for ev in spawns:
        try:
            (x, y), tidx, _uid, player = ev[0], ev[1], ev[2], ev[3]
        except Exception:
            continue
        if str(player) != "1":
            continue
        name = type_names[tidx] if 0 <= tidx < len(type_names) else "?%d" % tidx
        out.append((name, int(x), int(y)))
    return out


def summarize_cmds(cmds):
    """cmds: list of (name,x,y). Return compact 'FFx18 DFx7' style + count."""
    from collections import Counter
    c = Counter(name for name, _x, _y in cmds)
    parts = ["%sx%d" % (n, k) for n, k in sorted(c.items())]
    return " ".join(parts) if parts else "(none)", len(cmds)


class LineReader:
    """Background thread draining a pipe into a queue with timeout support."""

    def __init__(self, stream):
        self._stream = stream
        self._lines = []
        self._lock = threading.Lock()
        self._eof = False
        self._t = threading.Thread(target=self._run, daemon=True)
        self._t.start()

    def _run(self):
        try:
            for line in self._stream:
                with self._lock:
                    self._lines.append(line)
        except Exception:
            pass
        finally:
            with self._lock:
                self._eof = True

    def readline(self, timeout):
        deadline = time.time() + timeout
        while True:
            with self._lock:
                if self._lines:
                    return self._lines.pop(0)
                if self._eof:
                    return None
            if time.time() > deadline:
                return "__TIMEOUT__"
            time.sleep(0.002)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("replay_path")
    ap.add_argument("player", choices=["1", "2"])
    ap.add_argument("algo_dir")
    ap.add_argument("--timeout", type=float, default=8.0,
                    help="per-deploy-reply read timeout (s)")
    ap.add_argument("--stderr-file", default=None)
    ap.add_argument("--env", action="append", default=[],
                    help="extra env KEY=VAL passed to the bot (repeatable)")
    args = ap.parse_args()

    player = args.player
    algo_dir = os.path.abspath(args.algo_dir)
    stderr_path = args.stderr_file or os.path.join(
        os.path.dirname(os.path.abspath(args.replay_path)),
        "harness_stderr.log")

    lines = read_replay_lines(args.replay_path)
    if not lines:
        print("ERROR: empty replay", file=sys.stderr)
        return 2

    # Pre-classify. First line must be config.
    kind0, _ = classify_line(lines[0])
    if kind0 != "config":
        print("ERROR: first replay line is not the config line", file=sys.stderr)
        return 2
    config_line = lines[0]
    type_names = type_names_from_config(config_line)

    # Build env for the bot.
    env = dict(os.environ)
    for kv in args.env:
        if "=" in kv:
            k, v = kv.split("=", 1)
            env[k] = v

    run_sh = os.path.join(algo_dir, "run.sh")
    algo_py = os.path.join(algo_dir, "algo_strategy.py")
    if os.path.exists(run_sh):
        cmd = ["bash", run_sh]
    else:
        cmd = ["python3", "-u", algo_py]

    stderr_f = open(stderr_path, "w")
    proc = subprocess.Popen(
        cmd, cwd=algo_dir,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr_f,
        text=True, bufsize=1, env=env,
        preexec_fn=os.setsid,  # own process group so we can kill it all
    )
    out_reader = LineReader(proc.stdout)

    def send(obj_or_line):
        if isinstance(obj_or_line, str):
            proc.stdin.write(obj_or_line.strip() + "\n")
        else:
            proc.stdin.write(json.dumps(obj_or_line) + "\n")
        proc.stdin.flush()

    rows = []  # (turn_number, live_summary, local_summary, live_cmds, local_cmds)
    swap = (player == "2")

    try:
        # 1) send config
        send(config_line)

        # 2) walk frames. We need, for each deploy frame, the NEXT action frame to
        #    derive live submissions -> pre-index.
        parsed = []
        for ln in lines[1:]:
            kind, obj = classify_line(ln)
            parsed.append((kind, obj, ln))

        n = len(parsed)
        for idx in range(n):
            kind, obj, ln = parsed[idx]
            if kind == "deploy":
                turn_no = int(obj["turnInfo"][1])
                # find next action frame for live derivation (BEFORE swap so player tags raw)
                next_action_raw = None
                for j in range(idx + 1, n):
                    if parsed[j][0] == "action":
                        next_action_raw = parsed[j][1]
                        break
                    if parsed[j][0] == "deploy":
                        break
                live_cmds = derive_live_submission(obj, next_action_raw, type_names)

                out_obj = swap_players(json.loads(ln)) if swap else obj
                send(out_obj)

                # read 2 reply lines
                l1 = out_reader.readline(args.timeout)
                l2 = out_reader.readline(args.timeout)
                local_cmds = parse_bot_reply(l1, l2, type_names)
                rows.append((turn_no, live_cmds, local_cmds, l1, l2))
            elif kind == "action":
                out_obj = swap_players(json.loads(ln)) if swap else obj
                send(out_obj)
            elif kind == "end":
                out_obj = swap_players(json.loads(ln)) if swap else obj
                send(out_obj)
            else:
                send(ln)

        # give the bot a moment to flush stderr / exit
        try:
            proc.stdin.close()
        except Exception:
            pass
        t_end = time.time() + 3.0
        while proc.poll() is None and time.time() < t_end:
            time.sleep(0.05)
    finally:
        stderr_f.flush()
        stderr_f.close()
        # kill the whole process group, no orphans
        try:
            if proc.poll() is None:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except Exception:
            pass

    print_report(rows, stderr_path)
    return 0


def parse_bot_reply(l1, l2, type_names):
    """The bot replies 2 JSON lines: build_stack then deploy_stack, each a list of
    [type, x, y] triples. Returns (build_cmds, deploy_cmds, error_or_None)."""
    if l1 == "__TIMEOUT__" or l2 == "__TIMEOUT__":
        return None, None, "TIMEOUT"
    if l1 is None or l2 is None:
        return None, None, "EOF/DIED"
    try:
        build = json.loads(l1.strip())
        deploy = json.loads(l2.strip())
    except Exception as e:
        return None, None, "PARSE_ERR:%r (l1=%r l2=%r)" % (e, l1[:40], l2[:40])

    def norm(stack):
        out = []
        for c in stack:
            try:
                name, x, y = c[0], int(c[1]), int(c[2])
            except Exception:
                continue
            out.append((str(name), x, y))
        return out
    return norm(build), norm(deploy), None


def print_report(rows, stderr_path):
    print("=" * 78)
    print("PER-TURN DIFF: LIVE (replay p1) vs LOCAL (this bot, re-fed the same state)")
    print("=" * 78)
    hdr = "%-4s | %-30s | %-30s" % ("T", "LIVE submitted", "LOCAL would submit")
    print(hdr)
    print("-" * 78)
    for turn_no, live_cmds, local_reply, l1, l2 in rows:
        # live
        if live_cmds is None:
            live_s = "(no next action frame)"
        else:
            s, n = summarize_cmds(live_cmds)
            live_s = "%s [%d]" % (s, n)
        # local
        build, deploy, err = local_reply if isinstance(local_reply, tuple) and len(local_reply) == 3 else (None, None, "??")
        if err:
            local_s = "ERR:%s" % err
        else:
            allc = (build or []) + (deploy or [])
            s, n = summarize_cmds(allc)
            bn = len(build or [])
            dn = len(deploy or [])
            local_s = "%s [b%d d%d]" % (s, bn, dn)
        print("%-4d | %-30s | %-30s" % (turn_no, live_s, local_s))
    print("-" * 78)
    print("Full stderr captured to: %s" % stderr_path)
    # tail the stderr inline for convenience
    try:
        with open(stderr_path) as f:
            data = f.read()
        print("=" * 78)
        print("STDERR (%d bytes):" % len(data))
        print("=" * 78)
        print(data)
    except Exception as e:
        print("could not read stderr file: %r" % e)


if __name__ == "__main__":
    sys.exit(main())
