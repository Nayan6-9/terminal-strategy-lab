PYTHON ?= python3

.PHONY: test-cfr smoke-cfr gate-cfr package-cfr

test-cfr:
	$(PYTHON) -m pytest -q strat_zoo/cfr2_flood/tests

smoke-cfr:
	$(PYTHON) -c 'from pathlib import Path; from engine.harness import run_series; run_series([("strat_zoo/cfr2_flood", "zoo/3n3g_pyalgo")], run_name="collaborator-smoke", workers=1, config_path=Path("game-configs.json"), timeout=300)'

gate-cfr:
	$(PYTHON) tools/run_gate.py strat_zoo/cfr2_flood --games 1 --workers 4 --config game-configs.json --timeout 900 --out results/collaborator-cfr-gate.json

package-cfr:
	$(PYTHON) tools/package_cfr2_flood.py
