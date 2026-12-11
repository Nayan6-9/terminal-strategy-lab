"""Full training curriculum, one command:

    python pipeline.py                 # all stages
    python pipeline.py --stage scripted  # just one stage

Stages (each resumes from the previous stage's checkpoint):

  1. bc        -- supervised behavior-cloning of top-ladder replays
                  (train_supervised.py, winner-only). Skipped when
                  checkpoints/supervised.pt already exists; --force-bc
                  retrains.
  2. scripted  -- expert iteration vs scripted opponents (starter / rush /
                  heuristic MCTS rotation) with replay-sample mixing so the
                  BC prior isn't forgotten. This is what teaches the net
                  that an undefended board gets punished from turn 0 --
                  pure mirror self-play from a stall-heavy BC prior takes
                  far longer to discover that. Stops early once the win
                  rate vs the starter holds at --gate.
  3. selfplay  -- classic mirror self-play from the curriculum checkpoint,
                  with a light replay mix.

The final stage exports weights into rust-algo/crates/nn/weights.bin;
rebuild rust-algo afterwards to embed them.
"""

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PY = sys.executable


def run(script: str, *args: str):
    cmd = [PY, str(ROOT / script), *args]
    print(f"\n=== {' '.join(cmd)}\n", flush=True)
    subprocess.run(cmd, cwd=ROOT, check=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", default="all", choices=["all", "bc", "scripted", "selfplay"])
    ap.add_argument("--replays", default=str(ROOT / "data/replays"))
    ap.add_argument("--bc-epochs", type=int, default=20)
    ap.add_argument("--force-bc", action="store_true")
    ap.add_argument("--scripted-iters", type=int, default=12)
    ap.add_argument("--selfplay-iters", type=int, default=30)
    ap.add_argument("--games-per-iter", type=int, default=200)
    ap.add_argument("--budget-ms", type=int, default=2000,
                    help="ms/move. Candidate search evaluates one full turn "
                         "sim per simulation, so mid-game needs ~1s+ to try "
                         "each candidate several times (250ms gives ~3 sims). "
                         "Trade against generation throughput.")
    ap.add_argument("--eval-games", type=int, default=16)
    ap.add_argument("--gate", type=float, default=0.75,
                    help="win rate vs starter that ends the scripted stage early")
    ap.add_argument("--workers", type=int, default=8,
                    help="parallel replay-parse / DataLoader workers for BC")
    ap.add_argument("--max-depth", type=int, default=1,
                    help="candidate-search lookahead depth (A/B knob; 1 = flat)")
    ap.add_argument("--no-q", action="store_true",
                    help="run the no-Q-head arm (scripted + selfplay stages)")
    ap.add_argument("--bank-wave-turns", type=int, default=2,
                    help="banking rollout length (A/B knob; 2 = bank one turn "
                         "then wave)")
    ap.add_argument("--net-imagines", default="mixed",
                    choices=["mixed", "meta", "starter", "rush", "netsample", "match"],
                    help="opponent the net's search imagines (must match the "
                         "deployed bot; 'mixed' = robust distribution of foes)")
    args = ap.parse_args()

    depth_args = ["--max-depth", str(args.max_depth),
                  "--bank-wave-turns", str(args.bank_wave_turns),
                  "--net-imagines", args.net_imagines]
    q_args = ["--no-q"] if args.no_q else []

    supervised = ROOT / "checkpoints/supervised.pt"
    curriculum = ROOT / "checkpoints/curriculum.pt"
    final = ROOT / "checkpoints/final.pt"

    if args.stage in ("all", "bc") and (args.force_bc or not supervised.exists()):
        # --stream: DataLoader workers parse replay shards in parallel WHILE
        # the GPU trains (the BC analog of the streaming self-play trainer),
        # so parsing and training overlap instead of running back to back.
        run("train_supervised.py", args.replays,
            "--epochs", str(args.bc_epochs),
            "--winner-only",
            "--stream",
            "--workers", str(args.workers),
            "--out", str(supervised))
    elif args.stage in ("all", "bc"):
        print(f"bc: {supervised} exists, skipping (use --force-bc to retrain)")

    if args.stage in ("all", "scripted"):
        run("selfplay.py",
            "--opponent", "mixed",
            "--iters", str(args.scripted_iters),
            "--games-per-iter", str(args.games_per_iter),
            "--budget-ms", str(args.budget_ms),
            "--replay-mix", "0.5",
            "--replay-dir", args.replays,
            "--eval-games", str(args.eval_games),
            "--stop-at-winrate", str(args.gate),
            "--checkpoint", str(supervised),
            "--out-checkpoint", str(curriculum),
            "--tag", "scripted",
            *depth_args, *q_args)

    if args.stage in ("all", "selfplay"):
        start = curriculum if curriculum.exists() else supervised
        run("selfplay.py",
            "--opponent", "self",
            "--iters", str(args.selfplay_iters),
            "--games-per-iter", str(args.games_per_iter),
            "--budget-ms", str(args.budget_ms),
            "--replay-mix", "0.2",
            "--replay-dir", args.replays,
            "--eval-games", str(args.eval_games),
            "--checkpoint", str(start),
            "--out-checkpoint", str(final),
            "--tag", "selfplay",
            "--export-bot",
            *depth_args, *q_args)

    print("\npipeline complete -- rebuild rust-algo (cargo build --release) "
          "to embed the exported weights")


if __name__ == "__main__":
    main()
