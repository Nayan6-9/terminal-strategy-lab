"""test_protocol.py -- subprocess protocol test for aegis/run.sh.

Feeds the algo:
  1. The competition config line (detected via "replaySave" substring)
  2. Several real deploy-phase (stateType=0) turn states extracted from a replay
  3. A stateType=2 end-game line

Asserts:
  - Exactly 2 JSON lines of valid commands per stateType=0 turn on stdout
  - Nothing else on stdout
  - All commands are [shorthand, x, y] with valid spawns for player 1
  - Clean exit on stateType=2
  - Each turn response < 5s
"""

import json
import os
import signal
import subprocess
import sys
import time
import unittest


def _kill_group(proc):
    """Kill the entire process group of ``proc`` (run.sh + its python child) so a
    hung subprocess never leaves an orphan on the test box. Falls back to a plain
    kill if the platform lacks process groups."""
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except (ProcessLookupError, OSError):
        try:
            proc.kill()
        except OSError:
            pass

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AEGIS = os.path.join(REPO, "aegis")
RUN_SH = os.path.join(AEGIS, "run.sh")
CONFIG_PATH = os.path.join(REPO, "configs", "special.json")
REPLAY_PATH = os.path.join(
    REPO, "C1GamesStarterKit", "replays",
    "p1-06-07-2026-12-12-15-1783354335205-656430811.replay"
)

HALF_ARENA = 14
ARENA_SIZE = 28

# Valid P1 mobile spawn locations: bottom-left + bottom-right edges
def _bl_br_edges():
    locs = set()
    for n in range(HALF_ARENA):
        locs.add((HALF_ARENA - 1 - n, n))  # BOTTOM_LEFT
        locs.add((HALF_ARENA + n, n))       # BOTTOM_RIGHT
    return locs

VALID_MOBILE_SPAWNS = _bl_br_edges()

# P1 side: y < 14 for structures
def _in_arena(x, y):
    row_size = y + 1
    startx = HALF_ARENA - row_size
    endx = startx + (2 * row_size) - 1
    if y < HALF_ARENA and startx <= x <= endx:
        return True
    row_size = (ARENA_SIZE - 1 - y) + 1
    startx = HALF_ARENA - row_size
    endx = startx + (2 * row_size) - 1
    return y >= HALF_ARENA and startx <= x <= endx


def _load_replay_data():
    """Return (config_line, [turn_state_lines], end_state_line) from the replay."""
    with open(REPLAY_PATH) as f:
        lines = f.readlines()
    config_line = None
    turn_states = []
    end_state = None
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except Exception:
            continue
        if "unitInformation" in obj:
            config_line = line
        elif "turnInfo" in obj:
            ti = obj["turnInfo"]
            st = int(ti[0])
            if st == 0 and len(turn_states) < 4:
                turn_states.append(line)
            elif st == 2 and end_state is None:
                end_state = line
    return config_line, turn_states, end_state


def _valid_shorthand(sh):
    """Valid command shorthands per spec."""
    return sh in ("FF", "EF", "DF", "PI", "EI", "SI", "RM", "UP")


def _is_p1_side(x, y, shorthand):
    """Check placement validity for P1."""
    if shorthand in ("PI", "EI", "SI"):
        # mobile: must be on P1 edges (y < HALF_ARENA edges)
        return (x, y) in VALID_MOBILE_SPAWNS
    elif shorthand in ("FF", "EF", "DF"):
        # structure: must be on P1 side (y < 14) and in bounds
        return y < HALF_ARENA and _in_arena(x, y)
    elif shorthand in ("RM", "UP"):
        # remove/upgrade: must be on P1 side
        return y < HALF_ARENA and _in_arena(x, y)
    return False


class TestProtocol(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.config_line, cls.turn_states, cls.end_state = _load_replay_data()
        cls.skip_reason = None
        if not os.path.exists(RUN_SH):
            cls.skip_reason = "run.sh not found at {}".format(RUN_SH)
        if not cls.config_line:
            cls.skip_reason = "Could not extract config from replay"
        if not cls.turn_states:
            cls.skip_reason = "No stateType=0 turn states found in replay"
        if not cls.end_state:
            cls.skip_reason = "No stateType=2 end state found in replay"

    def _require_replay(self):
        if self.skip_reason:
            self.skipTest(self.skip_reason)

    def _build_input(self, n_turns=3):
        """Build the stdin bytes to feed to the algo process."""
        lines = [self.config_line]
        for ts in self.turn_states[:n_turns]:
            lines.append(ts)
        lines.append(self.end_state)
        return ("\n".join(lines) + "\n").encode("utf-8")

    def _run_algo(self, input_bytes, timeout=30):
        """Launch run.sh as a subprocess, feed input, return stdout lines."""
        env = dict(os.environ)
        # Run from the aegis directory so imports work
        proc = subprocess.Popen(
            ["bash", RUN_SH],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=AEGIS,
            env=env,
            start_new_session=True,  # own process group -> kill children too
        )
        try:
            stdout, stderr = proc.communicate(input=input_bytes, timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_group(proc)
            proc.communicate()
            self.fail("Algo process timed out after {}s".format(timeout))
        return stdout.decode("utf-8"), stderr.decode("utf-8"), proc.returncode

    # ------------------------------------------------------------------ tests

    def test_config_line_has_replaySave(self):
        """Config line must contain 'replaySave' for algocore to detect it."""
        self._require_replay()
        self.assertIn("replaySave", self.config_line,
            "Config line must contain 'replaySave' for algocore detection")

    def test_turn_states_are_stateType_0(self):
        """All loaded turn states must be stateType=0."""
        self._require_replay()
        for i, ts in enumerate(self.turn_states):
            obj = json.loads(ts)
            self.assertEqual(int(obj["turnInfo"][0]), 0,
                "Turn state {} should be stateType=0".format(i))

    def test_end_state_is_stateType_2(self):
        """End state must be stateType=2."""
        self._require_replay()
        obj = json.loads(self.end_state)
        self.assertEqual(int(obj["turnInfo"][0]), 2)

    def test_two_json_lines_per_turn(self):
        """Algo must emit exactly 2 JSON lines per stateType=0 turn on stdout."""
        self._require_replay()
        n_turns = min(3, len(self.turn_states))
        input_bytes = self._build_input(n_turns)
        stdout, stderr, rc = self._run_algo(input_bytes)

        stdout_lines = [l for l in stdout.splitlines() if l.strip()]
        self.assertEqual(
            len(stdout_lines), n_turns * 2,
            "Expected {} stdout lines (2 per turn), got {}.\n"
            "stdout: {}\nstderr: {}".format(
                n_turns * 2, len(stdout_lines),
                stdout[:500], stderr[:500]))

    def test_stdout_lines_are_valid_json(self):
        """Every stdout line must parse as valid JSON."""
        self._require_replay()
        n_turns = min(3, len(self.turn_states))
        input_bytes = self._build_input(n_turns)
        stdout, stderr, _ = self._run_algo(input_bytes)

        stdout_lines = [l for l in stdout.splitlines() if l.strip()]
        for i, line in enumerate(stdout_lines):
            try:
                json.loads(line)
            except json.JSONDecodeError as e:
                self.fail("stdout line {} is not valid JSON: {} | error: {}".format(
                    i, line[:100], e))

    def test_stdout_lines_are_json_arrays(self):
        """Each stdout line must be a JSON array (list of commands)."""
        self._require_replay()
        n_turns = min(3, len(self.turn_states))
        input_bytes = self._build_input(n_turns)
        stdout, _, _ = self._run_algo(input_bytes)

        stdout_lines = [l for l in stdout.splitlines() if l.strip()]
        for i, line in enumerate(stdout_lines):
            obj = json.loads(line)
            self.assertIsInstance(obj, list,
                "stdout line {} must be a JSON array, got {}".format(i, type(obj)))

    def test_commands_are_triple_shorthand_x_y(self):
        """Each non-empty command in the arrays must be [shorthand, x, y]."""
        self._require_replay()
        n_turns = min(3, len(self.turn_states))
        input_bytes = self._build_input(n_turns)
        stdout, _, _ = self._run_algo(input_bytes)

        stdout_lines = [l for l in stdout.splitlines() if l.strip()]
        for line_idx, line in enumerate(stdout_lines):
            commands = json.loads(line)
            for ci, cmd in enumerate(commands):
                self.assertIsInstance(cmd, list,
                    "Command {} in line {} must be a list".format(ci, line_idx))
                self.assertEqual(len(cmd), 3,
                    "Command {} in line {} must have 3 elements [sh,x,y], got {}".format(
                        ci, line_idx, cmd))
                sh, x, y = cmd
                self.assertIsInstance(sh, str,
                    "Command shorthand must be a string, got {}".format(type(sh)))
                self.assertTrue(_valid_shorthand(sh),
                    "Invalid shorthand '{}' in command {}".format(sh, cmd))
                self.assertIsInstance(x, int,
                    "x must be int in command {}".format(cmd))
                self.assertIsInstance(y, int,
                    "y must be int in command {}".format(cmd))

    def test_mobile_spawns_on_valid_p1_edges(self):
        """Mobile unit commands must use valid P1 edge locations."""
        self._require_replay()
        n_turns = min(3, len(self.turn_states))
        input_bytes = self._build_input(n_turns)
        stdout, _, _ = self._run_algo(input_bytes)

        stdout_lines = [l for l in stdout.splitlines() if l.strip()]
        # second line per turn pair = deploy stack
        for ti in range(min(n_turns, len(stdout_lines) // 2)):
            deploy_line = stdout_lines[ti * 2 + 1]
            commands = json.loads(deploy_line)
            for cmd in commands:
                sh, x, y = cmd
                if sh in ("PI", "EI", "SI"):
                    self.assertIn((x, y), VALID_MOBILE_SPAWNS,
                        "Mobile spawn [{},{}] is not a valid P1 edge location".format(x, y))

    def test_structure_builds_on_p1_side(self):
        """Structure commands must be on P1's side (y < 14)."""
        self._require_replay()
        n_turns = min(3, len(self.turn_states))
        input_bytes = self._build_input(n_turns)
        stdout, _, _ = self._run_algo(input_bytes)

        stdout_lines = [l for l in stdout.splitlines() if l.strip()]
        for ti in range(min(n_turns, len(stdout_lines) // 2)):
            build_line = stdout_lines[ti * 2]
            commands = json.loads(build_line)
            for cmd in commands:
                sh, x, y = cmd
                if sh in ("FF", "EF", "DF"):
                    self.assertLess(y, HALF_ARENA,
                        "Structure {} built at y={} which is enemy side".format(sh, y))

    def test_turn_response_under_5s(self):
        """Each turn response must arrive within 5s of turn state delivery."""
        self._require_replay()
        n_turns = min(3, len(self.turn_states))
        input_bytes = self._build_input(n_turns)

        start = time.time()
        stdout, stderr, rc = self._run_algo(input_bytes, timeout=30)
        elapsed = time.time() - start

        stdout_lines = [l for l in stdout.splitlines() if l.strip()]
        expected_lines = n_turns * 2
        if len(stdout_lines) == expected_lines and expected_lines > 0:
            # rough bound: total elapsed / n_turns should be < 5s per turn
            per_turn = elapsed / n_turns
            self.assertLess(per_turn, 5.0,
                "Average per-turn time {}s exceeds 5s limit".format(per_turn))

    def test_clean_exit_on_stateType2(self):
        """Algo process must exit cleanly (return code 0) after stateType=2."""
        self._require_replay()
        input_bytes = self._build_input(1)
        _, _, rc = self._run_algo(input_bytes)
        # rc=0 is clean exit; rc may also be 1 in some environments but should not be
        # a non-zero crash. We allow 0.
        self.assertEqual(rc, 0,
            "Algo should exit cleanly (rc=0) after stateType=2, got rc={}".format(rc))

    def test_nothing_on_stdout_between_turns(self):
        """No extra stdout between turns; exactly 2 lines per turn and nothing more."""
        self._require_replay()
        n_turns = min(3, len(self.turn_states))
        input_bytes = self._build_input(n_turns)
        stdout, _, _ = self._run_algo(input_bytes)

        stdout_lines = [l for l in stdout.splitlines() if l.strip()]
        self.assertEqual(len(stdout_lines), n_turns * 2,
            "Unexpected stdout lines: expected {} got {}. stdout={}".format(
                n_turns * 2, len(stdout_lines), stdout[:500]))


class TestSparProtocol(unittest.TestCase):
    """Single-turn smoke test for each sparring partner in aegis_spar/."""

    SPAR_DIRS = [
        os.path.join(REPO, "aegis_spar", "scout_rush"),
        os.path.join(REPO, "aegis_spar", "turtle_demo"),
        os.path.join(REPO, "aegis_spar", "balanced"),
    ]

    @classmethod
    def setUpClass(cls):
        cls.config_line, cls.turn_states, cls.end_state = _load_replay_data()

    def _build_input_1turn(self):
        ts = self.turn_states[:1] if self.turn_states else []
        lines = ([self.config_line] + ts + [self.end_state])
        return ("\n".join(lines) + "\n").encode("utf-8")

    def _run_spar(self, spar_dir, timeout=20):
        run_sh = os.path.join(spar_dir, "run.sh")
        if not os.path.exists(run_sh):
            return None, None, None, "run.sh not found"
        env = dict(os.environ)
        proc = subprocess.Popen(
            ["bash", run_sh],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=spar_dir,
            env=env,
            start_new_session=True,  # own process group -> kill children too
        )
        try:
            stdout, stderr = proc.communicate(
                input=self._build_input_1turn(), timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_group(proc)
            proc.communicate()
            return None, None, None, "timeout"
        return stdout.decode("utf-8"), stderr.decode("utf-8"), proc.returncode, None

    def test_scout_rush_smoke(self):
        self._smoke_one(self.SPAR_DIRS[0], "scout_rush")

    def test_turtle_demo_smoke(self):
        self._smoke_one(self.SPAR_DIRS[1], "turtle_demo")

    def test_balanced_smoke(self):
        self._smoke_one(self.SPAR_DIRS[2], "balanced")

    def _smoke_one(self, spar_dir, name):
        if not self.config_line or not self.turn_states or not self.end_state:
            self.skipTest("No replay data available")
        if not os.path.exists(spar_dir):
            self.skipTest("Spar dir not found: {}".format(spar_dir))

        stdout, stderr, rc, err = self._run_spar(spar_dir)
        if err:
            self.fail("{}: {}".format(name, err))

        stdout_lines = [l for l in stdout.splitlines() if l.strip()]
        # 1 turn -> 2 lines
        self.assertEqual(len(stdout_lines), 2,
            "{}: expected 2 stdout lines, got {}. stdout={} stderr={}".format(
                name, len(stdout_lines), stdout[:300], stderr[:300]))
        for i, line in enumerate(stdout_lines):
            try:
                obj = json.loads(line)
                self.assertIsInstance(obj, list,
                    "{}: line {} must be a JSON array".format(name, i))
            except json.JSONDecodeError as e:
                self.fail("{}: stdout line {} not valid JSON: {}".format(name, i, e))


class TestSparCompile(unittest.TestCase):
    """py_compile every file in each sparring partner directory."""

    SPAR_DIRS = [
        os.path.join(REPO, "aegis_spar", "scout_rush"),
        os.path.join(REPO, "aegis_spar", "turtle_demo"),
        os.path.join(REPO, "aegis_spar", "balanced"),
    ]

    def _compile_dir(self, spar_dir, name):
        if not os.path.exists(spar_dir):
            self.skipTest("{} dir not found".format(name))
        import py_compile, glob
        py_files = (glob.glob(os.path.join(spar_dir, "*.py")) +
                    glob.glob(os.path.join(spar_dir, "gamelib", "*.py")))
        errors = []
        for pyf in py_files:
            try:
                py_compile.compile(pyf, doraise=True)
            except py_compile.PyCompileError as e:
                errors.append(str(e))
        self.assertEqual(errors, [],
            "{}: compile errors: {}".format(name, errors))

    def test_compile_scout_rush(self):
        self._compile_dir(self.SPAR_DIRS[0], "scout_rush")

    def test_compile_turtle_demo(self):
        self._compile_dir(self.SPAR_DIRS[1], "turtle_demo")

    def test_compile_balanced(self):
        self._compile_dir(self.SPAR_DIRS[2], "balanced")


if __name__ == "__main__":
    unittest.main()
