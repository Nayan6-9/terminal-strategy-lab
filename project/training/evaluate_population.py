"""Seat-balanced robustness gate for a candidate checkpoint.

Compares candidate and frozen control under identical search code.  The
candidate must beat the control directly *and* avoid losing ground against
unrelated scripted opponents; direct strength alone is not a promotion gate.
"""

import argparse
import json
import multiprocessing as mp
from pathlib import Path


ROOT = Path(__file__).resolve().parent
CONFIG_JSON = (ROOT.parent / "game-configs.json").read_text(encoding="utf-8")


def _duel(job):
    import terminal_rs

    (candidate, control, candidate_budget_ms, control_budget_ms, seed,
     candidate_seat, max_turns) = job
    if candidate_seat == 0:
        result = terminal_rs.duel_game(
            CONFIG_JSON, candidate, control, seed=seed,
            max_turns=max_turns, net_imagines="mixed",
            budget_ms0=candidate_budget_ms, budget_ms1=control_budget_ms,
        )
        return (result + 1.0) / 2.0
    result = terminal_rs.duel_game(
        CONFIG_JSON, control, candidate, seed=seed,
        max_turns=max_turns, net_imagines="mixed",
        budget_ms0=control_budget_ms, budget_ms1=candidate_budget_ms,
    )
    return (-result + 1.0) / 2.0


def _scripted(job):
    import terminal_rs

    weights, budget_ms, seed, opponent, seat, max_turns = job
    result = terminal_rs.selfplay_game(
        CONFIG_JSON,
        weights,
        budget_ms=budget_ms,
        seed=seed,
        max_turns=max_turns,
        root_noise=0.0,
        opponent=opponent,
        net_player=seat,
        net_imagines="mixed",
    )
    return (float(result["net_result"]) + 1.0) / 2.0


def _scripted_tagged(job):
    """Pool helper that preserves the report arm for one scripted game."""
    opponent, label, inner = job
    return opponent, label, _scripted(inner)


def _scores_pool(fn, jobs, procs):
    with mp.Pool(procs) as pool:
        scores = list(pool.imap_unordered(fn, jobs))
    return scores


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--candidate", type=Path, required=True)
    ap.add_argument("--control", type=Path, required=True)
    ap.add_argument("--games", type=int, default=8,
                    help="games per arm; seats alternate")
    ap.add_argument("--budget-ms", type=int, default=700)
    ap.add_argument("--candidate-budget-ms", type=int,
                    help="optional asymmetric direct-gate budget")
    ap.add_argument("--control-budget-ms", type=int,
                    help="optional asymmetric direct-gate budget")
    ap.add_argument("--max-turns", type=int, default=100,
                    help="30 is useful for screening; promotion uses 100")
    ap.add_argument("--procs", type=int, default=8)
    ap.add_argument("--seed", type=int, default=2_000_000)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--direct-only", action="store_true",
                    help="run only the candidate-vs-control arm (fast screen)")
    args = ap.parse_args()

    candidate = args.candidate.read_bytes()
    control = args.control.read_bytes()
    candidate_budget = args.candidate_budget_ms or args.budget_ms
    control_budget = args.control_budget_ms or args.budget_ms
    opponents = ("starter", "rush", "heuristic")

    duel_jobs = [
        (candidate, control, candidate_budget, control_budget,
         args.seed + i, i % 2, args.max_turns)
        for i in range(args.games)
    ]
    duel_scores = _scores_pool(_duel, duel_jobs, args.procs)
    report = {
        "candidate": str(args.candidate),
        "control": str(args.control),
        "games_per_arm": args.games,
        "budget_ms": args.budget_ms,
        "candidate_budget_ms": candidate_budget,
        "control_budget_ms": control_budget,
        "max_turns": args.max_turns,
        "candidate_vs_control": sum(duel_scores) / len(duel_scores),
        "candidate_vs_control_scores": duel_scores,
        "scripted": {},
    }
    # Persist the expensive direct arm immediately.  Long simulator gates may
    # outlive an interactive shell, and a completed result should never be
    # lost merely because a later scripted arm was interrupted.
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n",
                            encoding="utf-8")
    if args.direct_only:
        print(json.dumps(report, indent=2, sort_keys=True))
        return
    # All scripted arms are independent. Run them in one pool so a six-arm
    # robustness gate costs roughly one game latency rather than six.
    tagged_jobs = []
    for oi, opponent in enumerate(opponents):
        for label, weights in (("candidate", candidate), ("control", control)):
            for i in range(args.games):
                inner = (
                    weights, args.budget_ms,
                    args.seed + 10_000 * (oi + 1) + i,
                    opponent, i % 2, args.max_turns,
                )
                tagged_jobs.append((opponent, label, inner))
    scores = {
        (opponent, label): []
        for opponent in opponents
        for label in ("candidate", "control")
    }
    with mp.Pool(args.procs) as pool:
        for opponent, label, score in pool.imap_unordered(
            _scripted_tagged, tagged_jobs
        ):
            scores[(opponent, label)].append(score)
    for opponent in opponents:
        report["scripted"][opponent] = {}
        for label in ("candidate", "control"):
            arm = scores[(opponent, label)]
            report["scripted"][opponent][label] = sum(arm) / len(arm)
        if args.out:
            args.out.write_text(
                json.dumps(report, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )

    print(json.dumps(report, indent=2, sort_keys=True))
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n",
                            encoding="utf-8")


if __name__ == "__main__":
    main()
