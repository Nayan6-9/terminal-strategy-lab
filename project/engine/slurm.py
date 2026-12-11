"""Local orchestrator for offloading match batches to the campus cluster via Slurm.

Design follows ~/dev/compute.md hygiene: generate scripts locally, rsync them, submit via sbatch
(no inline heredocs/nested quotes over ssh). Consolidates work into ONE big multi-core scavenger
job (no -A account needed) rather than many tiny jobs.

Subcommands:
  sync                                  rsync the project to the cluster
  run  --jobspec F --cpus N --time T    stage jobspec+sbatch, sync, submit; prints job id + outdir
  status                                squeue for our user
  collect --name RUN                    rsync results/<RUN> back locally
  probe                                 show cluster java/python/idle nodes

Engine sims are CPU-bound & embarrassingly parallel; scavenger CPU nodes (up to 128 cores) dispatch
instantly. Java 17 + python3 are on PATH on the cluster (no pip/module needed for basic runs).
"""
from __future__ import annotations
import sys
import json
import argparse
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REMOTE = "your-user@your-cluster"
REMOTE_DIR = "/u/your-user/scratch/terminal"

RSYNC_EXCLUDES = [
    ".git", "__pycache__", "*.pyc", "replays", "results", "tools/_scratch",
    "reference/clones", ".DS_Store", "*.replay",
]


def _run(cmd, **kw):
    print("+ " + " ".join(cmd), flush=True)
    return subprocess.run(cmd, **kw)


def sync():
    excludes = []
    for e in RSYNC_EXCLUDES:
        excludes += ["--exclude", e]
    # trailing slash on src → copy contents into REMOTE_DIR
    # --delete (not --delete-excluded): remove source-deleted files on remote, but leave excluded
    # paths (e.g. remote results/) untouched so prior job outputs persist across syncs.
    cmd = ["rsync", "-az", "--delete", *excludes,
           f"{ROOT}/", f"{REMOTE}:{REMOTE_DIR}/"]
    r = _run(cmd)
    if r.returncode != 0:
        sys.exit(f"sync failed rc={r.returncode}")
    print(f"synced → {REMOTE}:{REMOTE_DIR}")


def sbatch_script(jobspec_rel, outdir_rel, cpus, time_str, name, timeout=240, workers=None):
    # workers < cpus avoids CPU oversubscription (heavy search agents starve under 1-worker-per-core
    # when each match spawns ~3 processes). timeout is the per-match wall cap.
    workers_expr = str(workers) if workers else "$SLURM_CPUS_PER_TASK"
    return f"""#!/bin/bash
#SBATCH --job-name={name}
#SBATCH --partition=scavenger
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task={cpus}
#SBATCH --time={time_str}
#SBATCH --output={REMOTE_DIR}/results/{name}-%j.out
set -e
cd {REMOTE_DIR}
echo "node: $(hostname)  cpus: $SLURM_CPUS_PER_TASK  workers: {workers_expr}  java: $(java -version 2>&1 | head -1)"
python3 engine/cluster_run.py {jobspec_rel} --workers {workers_expr} --timeout {timeout} --out {outdir_rel}
echo "DONE"
"""


def run(jobspec_path, cpus, time_str, name, timeout=240, workers=None):
    jobspec_path = Path(jobspec_path)
    spec = json.loads(jobspec_path.read_text())  # validate
    # stage jobspec + sbatch into the project tree so sync carries them
    stage = ROOT / "results" / f"_jobs"
    stage.mkdir(parents=True, exist_ok=True)
    jobspec_rel = f"results/_jobs/{name}.json"
    (ROOT / jobspec_rel).write_text(json.dumps(spec, indent=2))
    outdir_rel = f"results/{name}"
    sbatch_rel = f"results/_jobs/{name}.sbatch"
    (ROOT / sbatch_rel).write_text(sbatch_script(jobspec_rel, outdir_rel, cpus, time_str, name, timeout, workers))

    sync()  # note: results/ is excluded from --delete but we rsync jobs explicitly below
    # results/ is excluded by RSYNC_EXCLUDES, so push the job files explicitly
    _run(["ssh", REMOTE, f"mkdir -p {REMOTE_DIR}/results/_jobs {REMOTE_DIR}/{outdir_rel}"])
    _run(["rsync", "-az", str(ROOT / jobspec_rel), f"{REMOTE}:{REMOTE_DIR}/{jobspec_rel}"])
    _run(["rsync", "-az", str(ROOT / sbatch_rel), f"{REMOTE}:{REMOTE_DIR}/{sbatch_rel}"])
    r = subprocess.run(["ssh", REMOTE, f"cd {REMOTE_DIR} && sbatch {sbatch_rel}"],
                       capture_output=True, text=True)
    print(r.stdout.strip()); print(r.stderr.strip(), file=sys.stderr)
    if r.returncode != 0:
        sys.exit("sbatch failed")
    print(f"\nsubmitted '{name}'. Collect with: python3 engine/slurm.py collect --name {name}")


def status():
    _run(["ssh", REMOTE, "squeue -u your-user -o '%.10i %.14j %.9P %.2t %.10M %.6D %R'"])


def collect(name):
    local = ROOT / "results" / name
    local.mkdir(parents=True, exist_ok=True)
    _run(["rsync", "-az", f"{REMOTE}:{REMOTE_DIR}/results/{name}/", f"{local}/"])
    summ = local / "summary.json"
    if summ.exists():
        print(summ.read_text())
    else:
        print(f"no summary yet at {summ} (job may still be running; check status)")


def probe():
    script = (
        'echo java: $(java -version 2>&1 | head -1); '
        'echo python: $(python3 --version); '
        'echo "=== idle scavenger CPU nodes ==="; '
        "sinfo -p scavenger -t idle -o '%.14N %.5c %.8m %.10T' 2>/dev/null | head -20"
    )
    _run(["ssh", REMOTE, script])


def cli():
    ap = argparse.ArgumentParser(description="Slurm offload for Terminal match batches")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("sync"); sub.add_parser("status"); sub.add_parser("probe")
    rp = sub.add_parser("run")
    rp.add_argument("--jobspec", required=True)
    rp.add_argument("--cpus", type=int, default=64)
    rp.add_argument("--time", default="04:00:00")
    rp.add_argument("--name", default="arena")
    rp.add_argument("--timeout", type=int, default=240, help="per-match wall cap (raise for search agents)")
    rp.add_argument("--workers", type=int, default=None, help="pool workers (default=cpus; set < cpus to avoid oversubscription with heavy search agents)")
    cp = sub.add_parser("collect"); cp.add_argument("--name", required=True)
    args = ap.parse_args()
    if args.cmd == "sync": sync()
    elif args.cmd == "status": status()
    elif args.cmd == "probe": probe()
    elif args.cmd == "run": run(args.jobspec, args.cpus, args.time, args.name, args.timeout, args.workers)
    elif args.cmd == "collect": collect(args.name)


if __name__ == "__main__":
    cli()
