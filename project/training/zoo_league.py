"""Generate an actual-config imitation/league corpus against strong zoo bots.

The learner plays both seats against a curated, diverse set of competent
third-party strategies.  Every replay is linked into one flat corpus directory
that ``train_supervised.py --winner-only`` can consume: on a loss the zoo
winner teaches the model; on a win the learner's own successful play is kept.

Example:
    TURN_BUDGET_MS=300 python training/zoo_league.py --games-per-side 2
    python training/train_supervised.py training/data/zoo_league/latest \
        --winner-only --resume training/checkpoints/breach25_control_zero.pt
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine.harness import run_series  # noqa: E402


# Chosen for tactical diversity, not merely many near-duplicates: strong wall
# formations, adaptive funnels, demolisher pressure, and attack-timing bots.
DEFAULT_OPPONENTS = [
    "zoo/lostkids_2l",
    "zoo/cit_v13_secondring",
    "zoo/demen_india2026winner",
    "zoo/snorkeldink_v3_3",
    "zoo/simon_5_5",
    "agents/search_v8_l00_hard5",
]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--bot", default="rust-algo")
    ap.add_argument("--opponents", nargs="+", default=DEFAULT_OPPONENTS)
    ap.add_argument("--games-per-side", type=int, default=2)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--timeout", type=int, default=240)
    ap.add_argument("--config", default="game-configs.json")
    ap.add_argument("--name", default=None)
    ap.add_argument("--corpus", default=None)
    args = ap.parse_args()

    stamp = time.strftime("%Y%m%d-%H%M%S")
    name = args.name or f"zoo-league-{stamp}-{os.getpid()}"
    bot = (ROOT / args.bot).resolve()
    opponents = [(ROOT / p).resolve() for p in args.opponents]
    missing = [str(p) for p in [bot, *opponents] if not (p / "run.sh").exists()]
    if missing:
        raise SystemExit(f"missing bot run.sh: {missing}")

    pairs = []
    for opponent in opponents:
        for _ in range(args.games_per_side):
            pairs.extend([(bot, opponent), (opponent, bot)])

    results = run_series(
        pairs,
        run_name=name,
        workers=args.workers,
        config_path=(ROOT / args.config).resolve(),
        timeout=args.timeout,
    )

    corpus = Path(args.corpus) if args.corpus else ROOT / "training/data/zoo_league" / name
    corpus = corpus.resolve()
    corpus.mkdir(parents=True, exist_ok=True)
    linked = 0
    for i, result in enumerate(results):
        replay = result.get("replay")
        if not result.get("ok") or not replay:
            continue
        source = Path(replay).resolve()
        target = corpus / f"{i:04d}-{source.name}"
        if not target.exists():
            target.symlink_to(source)
            linked += 1

    bot_name = bot.name
    wins = losses = errors = 0
    by_opponent: dict[str, dict[str, int]] = {}
    for result in results:
        opponent = result.get("algo2") if result.get("algo1") == bot_name else result.get("algo1")
        stats = by_opponent.setdefault(str(opponent), {"wins": 0, "losses": 0, "errors": 0})
        if not result.get("ok") or result.get("winner") not in (1, 2):
            errors += 1
            stats["errors"] += 1
            continue
        winner = result.get("algo1") if result["winner"] == 1 else result.get("algo2")
        if winner == bot_name:
            wins += 1
            stats["wins"] += 1
        else:
            losses += 1
            stats["losses"] += 1

    manifest = {
        "name": name,
        "config": str((ROOT / args.config).resolve()),
        "bot": str(bot),
        "opponents": [str(p) for p in opponents],
        "games_per_side": args.games_per_side,
        "wins": wins,
        "losses": losses,
        "errors": errors,
        "by_opponent": by_opponent,
        "linked_replays": linked,
        "corpus": str(corpus),
    }
    (corpus / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
