import gamelib
import json
import os
import sys
import time
import platform
import traceback

"""
Day-0 environment probe algo (upload minute-one when the event opens).

Resolves the [UNVERIFIED] runtime facts the infra plan flags (docs/infra_optimization_plan.md §1):
server Python version, CPU count, platform/arch, numpy availability, whether a bundled PyO3 .so
loads in-process, RAM hints, and — critically — DUMPS THE LIVE CONFIG so we can diff it against
configs/competition.json (docs/live_config.md). Everything goes to stderr via debug_write (captured
in the platform's algo logs / locally). It also plays a trivial safe move so the match runs a few turns.

Never crashes: every step is wrapped; submit_turn always runs.
"""


class AlgoStrategy(gamelib.AlgoCore):
    def on_game_start(self, config):
        self.config = config
        try:
            info = {
                "python_version": sys.version.replace("\n", " "),
                "python_version_info": list(sys.version_info[:3]),
                "platform": platform.platform(),
                "machine": platform.machine(),
                "cpu_count": os.cpu_count(),
                "cwd": os.getcwd(),
                "algo_dir": os.path.dirname(os.path.realpath(__file__)),
                "argv": sys.argv,
                "env_keys": sorted(k for k in os.environ if not k.startswith("_"))[:40],
            }
            # numpy?
            try:
                import numpy as _np
                info["numpy"] = _np.__version__
            except Exception as e:
                info["numpy"] = "ABSENT: {}".format(e)
            # can we import a bundled compiled .so in-process? (only if we ship one named _probe_ext)
            t0 = time.time()
            try:
                d = os.path.dirname(os.path.realpath(__file__))
                sys.path.insert(0, d)
                import importlib
                _ext = None
                for name in ("_probe_ext", "sim_rs"):
                    try:
                        _ext = importlib.import_module(name)
                        info["so_import"] = "OK:{} in {:.1f}ms".format(name, (time.time() - t0) * 1000)
                        break
                    except Exception:
                        continue
                if _ext is None:
                    info["so_import"] = "no bundled .so (expected unless we ship one)"
            except Exception as e:
                info["so_import"] = "ERR: {}".format(e)
            # RAM hint
            try:
                import resource
                info["maxrss_kb"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            except Exception:
                pass
            gamelib.debug_write("PROBE_ENV " + json.dumps(info))
        except Exception:
            gamelib.debug_write("PROBE_ENV_ERROR " + traceback.format_exc())

        # Compact summary of the KEY live-config values for a quick eyeball day-0 diff vs
        # configs/competition.json. (Full config comes from the replay header via tools/config_diff.py —
        # a huge single debug_write line breaks the engine's stderr forwarding, so keep this small.)
        try:
            r = self.config.get("resources", {})
            t = self.config.get("timingAndReplay", {})
            ef = self.config["unitInformation"][1]
            df = self.config["unitInformation"][2]
            summ = {
                "HP": r.get("startingHP"), "SP0": r.get("startingCores"), "SPr": r.get("coresPerRound"),
                "MP0": r.get("startingBits"), "MPr": r.get("bitsPerRound"), "decay": r.get("bitDecayPerRound"),
                "EF_shield": ef.get("shieldPerUnit"), "EF_genR1": ef.get("generatesResource1"),
                "DF_dmg": df.get("attackDamageWalker"), "softMs": t.get("waitTimeBotSoft"),
                "hardMs": t.get("waitTimeBotMax"),
            }
            gamelib.debug_write("PROBE_CFG " + json.dumps(summ))
        except Exception:
            gamelib.debug_write("PROBE_CFG_ERROR " + traceback.format_exc())

        self.turn0_logged = False

    def on_turn(self, turn_state):
        t0 = time.time()
        game_state = gamelib.GameState(self.config, turn_state)
        game_state.suppress_warnings(True)
        try:
            if not self.turn0_logged:
                self.turn0_logged = True
                gamelib.debug_write("PROBE_STATE turn0 my_hp={} my_sp={} my_mp={}".format(
                    game_state.my_health, game_state.get_resource(0), game_state.get_resource(1)))
            # trivial safe defense so the match proceeds a few turns
            try:
                TURRET = self.config["unitInformation"][2]["shorthand"]
                game_state.attempt_spawn(TURRET, [[3, 12], [24, 12], [13, 12], [14, 12]])
            except Exception:
                pass
        except Exception:
            gamelib.debug_write("PROBE_TURN_ERROR " + traceback.format_exc())
        finally:
            gamelib.debug_write("PROBE_TIMING turn={} took_ms={:.1f}".format(
                game_state.turn_number, (time.time() - t0) * 1000))
            game_state.submit_turn()


if __name__ == "__main__":
    AlgoStrategy().start()
