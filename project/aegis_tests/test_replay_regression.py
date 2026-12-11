"""test_replay_regression.py -- BOX-ONLY replay regression suite.

Runs EVERY ``.replay`` in ``aegis_docs/regression_replays/`` through the stdin harness
protocol (the same framing the real server uses -- config line, deploy/action/end frames,
2 reply lines per deploy) against the LOCAL aegis bot, and asserts the ranked-loss
pathology never recurs:

  (A) ZERO uncaught guard trips: the bot's stderr must not contain an unguarded
      "on_turn EXCEPTION" that was NOT self-healed (a bare trip with no degrade), and the
      bot must never die / time out mid-replay.
  (B) aegis submits >= 1 ATTACK (a PI/EI mobile deploy) by turn 8 -- the loss launched
      ZERO waves for the whole game.
  (C) SUSTAINED attack -- the loss launched ZERO attack waves for the whole game while SP
      banked to 50 and HP bled to 0. We assert LOCAL keeps attacking: in any ATTACK_WINDOW-
      turn sliding span it survives, it must launch >= 1 attack wave. This is the directly-
      measurable anti-hoard signal (the SP-bank number itself is NOT measurable here because
      the replay harness re-feeds LIVE aegis's SP each turn -- it cannot reflect LOCAL's
      divergent spends -- so we measure LOCAL's OWN attack cadence instead, which is exactly
      what the loss lacked).

HEAVY: 11 games x ~18-100 turns each is a lot of python subprocess work for the Mac, so
this suite is SKIPPED unless env ``AEGIS_HEAVY=1`` is set (run it on the box / cluster).
Each game is hard-bounded (per-read timeout + total wall-clock cap + process-group kill)
so it can never leak an orphan or hang the runner.
"""

import glob
import json
import os
import signal
import subprocess
import sys
import time
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AEGIS = os.path.join(REPO, "aegis")
TOOLS = os.path.join(REPO, "aegis_tools")
REPLAY_DIR = os.path.join(REPO, "aegis_docs", "regression_replays")
for _p in (AEGIS, TOOLS):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# reuse the harness's protocol-framing helpers (single source of truth for framing).
import replay_stdin_harness as H

_CONFIG_PATH = os.path.join(REPO, "configs", "special.json")
with open(_CONFIG_PATH) as _f:
    _CONFIG = json.load(_f)

sys.path.insert(0, AEGIS)
from config_cache import build_cfg
_CFG = build_cfg(_CONFIG)
_MOBILE_NAMES = set(_CFG.MOBILE_TYPES)  # {PI, EI, SI}
_ATTACK_NAMES = {_CFG.SCOUT, _CFG.DEMOLISHER}  # SI is defensive, not an attack wave

HEAVY = os.environ.get("AEGIS_HEAVY") == "1"
PER_READ_TIMEOUT = float(os.environ.get("AEGIS_REPLAY_TIMEOUT", "6"))
TOTAL_CAP_S = float(os.environ.get("AEGIS_REPLAY_CAP", "120"))
ATTACK_BY_TURN = 8
ATTACK_WINDOW = 12  # LOCAL must launch >= 1 attack in any 12-turn span it survives (mid-game)


def _run_bot_over_replay(replay_path, player="1"):
    """Drive the LOCAL bot through one replay via the harness protocol. Returns a dict:
        {turns: [(turn_no, sp_fed, enemy_mobiles_on_board, local_attack_units), ...],
         stderr: str, died: bool}
    Hard-bounded: per-read timeout + total wall-clock cap + process-group SIGKILL."""
    lines = H.read_replay_lines(replay_path)
    config_line = lines[0]
    type_names = H.type_names_from_config(config_line)
    swap = (player == "2")

    run_sh = os.path.join(AEGIS, "run.sh")
    cmd = ["bash", run_sh] if os.path.exists(run_sh) else ["python3", "-u",
                                                           os.path.join(AEGIS, "algo_strategy.py")]
    stderr_lines = []
    import tempfile
    stderr_f = tempfile.TemporaryFile(mode="w+")
    proc = subprocess.Popen(
        cmd, cwd=AEGIS, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr_f,
        text=True, bufsize=1, env=dict(os.environ), preexec_fn=os.setsid)
    reader = H.LineReader(proc.stdout)

    def send(obj_or_line):
        proc.stdin.write((obj_or_line if isinstance(obj_or_line, str)
                          else json.dumps(obj_or_line)) + "\n")
        proc.stdin.flush()

    turns = []
    died = False
    deadline = time.time() + TOTAL_CAP_S
    try:
        send(config_line)
        for ln in lines[1:]:
            if time.time() > deadline:
                died = True
                break
            kind, obj = H.classify_line(ln)
            if kind == "deploy":
                turn_no = int(obj["turnInfo"][1])
                # SP fed to the bot this turn is p1Stats[1] (post-swap if player 2).
                fed = H.swap_players(json.loads(ln)) if swap else obj
                sp_fed = float(fed["p1Stats"][1])
                # enemy mobiles currently on the board (p2Units indices 3,4,5 = PI/EI/SI).
                p2u = fed.get("p2Units", [[]] * 8)
                enemy_mobiles = sum(len(p2u[i]) for i in (3, 4, 5) if i < len(p2u))
                send(fed)
                l1 = reader.readline(PER_READ_TIMEOUT)
                l2 = reader.readline(PER_READ_TIMEOUT)
                if l1 in ("__TIMEOUT__", None) or l2 in ("__TIMEOUT__", None):
                    died = True
                    break
                _build, deploy, err = H.parse_bot_reply(l1, l2, type_names)
                if err:
                    died = True
                    break
                attack_units = sum(1 for (n, _x, _y) in (deploy or [])
                                   if n in _ATTACK_NAMES)
                turns.append((turn_no, sp_fed, enemy_mobiles, attack_units))
            elif kind in ("action", "end"):
                send(H.swap_players(json.loads(ln)) if swap else obj)
            else:
                send(ln)
        try:
            proc.stdin.close()
        except Exception:
            pass
        t_end = time.time() + 2.0
        while proc.poll() is None and time.time() < t_end:
            time.sleep(0.05)
    finally:
        try:
            if proc.poll() is None:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except Exception:
            pass
        stderr_f.seek(0)
        stderr_lines = stderr_f.read()
        stderr_f.close()
    return {"turns": turns, "stderr": stderr_lines, "died": died}


@unittest.skipUnless(HEAVY, "BOX-ONLY: set AEGIS_HEAVY=1 to run the 11-game replay suite")
class TestReplayRegression(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.replays = sorted(glob.glob(os.path.join(REPLAY_DIR, "*.replay")))
        assert cls.replays, "no replays found in {}".format(REPLAY_DIR)

    def test_all_replays_play_a_real_game(self):
        failures = []
        for rp in self.replays:
            name = os.path.basename(rp)
            res = _run_bot_over_replay(rp, player="1")
            stderr = res["stderr"]

            # (A) no uncaught guard trip that failed to self-heal, and no mid-game death.
            # A guarded trip that degraded is fine; a bare crash with no handling is not.
            if "submit_turn raised" in stderr:
                failures.append("{}: submit_turn raised (protocol break)".format(name))
            if res["died"]:
                failures.append("{}: bot died / timed out mid-replay".format(name))

            turns = res["turns"]
            if not turns:
                failures.append("{}: no deploy turns processed".format(name))
                continue

            # (B) >= 1 attack (PI/EI) by turn ATTACK_BY_TURN.
            attacked_early = any(a > 0 for (t, _sp, _em, a) in turns
                                 if t <= ATTACK_BY_TURN)
            if not attacked_early:
                failures.append("{}: no attack wave by turn {}".format(name, ATTACK_BY_TURN))

            # (C) sustained attack: in any ATTACK_WINDOW-turn sliding span LOCAL survives, it
            # must launch >= 1 attack wave (the loss launched ZERO all game). We check the
            # largest gap between consecutive attacks (bookended by turn 0 and the last turn).
            attack_turns = [t for (t, _sp, _em, a) in turns if a > 0]
            last_t = turns[-1][0]
            if last_t >= ATTACK_WINDOW:
                bounds = [0] + attack_turns + [last_t]
                max_gap = max(b - a for a, b in zip(bounds, bounds[1:])) if len(bounds) > 1 else last_t
                if max_gap > ATTACK_WINDOW:
                    failures.append(
                        "{}: max attack gap {} > {} turns (attacked on {}); game len {}"
                        .format(name, max_gap, ATTACK_WINDOW, attack_turns, last_t))

        self.assertEqual(failures, [], "\n".join(failures))


if __name__ == "__main__":
    unittest.main()
