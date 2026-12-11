"""Downloads replays of top-ladder Terminal matches for supervised training.

    python download_replays.py --out data/replays --pages 3 --min-rating 2800

Pipeline: leaderboard -> top algos -> their recent matches -> replay files.
Endpoints (verified live July 2026):
    /api/game/leaderboard?page=N
    /api/game/algo/{algo_id}/matches
    /api/game/replayexpanded/{match_id}

Replays are only retained by the platform for a limited window, so not every
match downloads; failures are skipped. Re-running is incremental.
"""

import argparse
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

BASE = "https://terminal.c1games.com/api/game"
HEADERS = {"User-Agent": "terminal-mcts-research/0.1 (replay downloader)"}


def get_json(session, url):
    r = session.get(url, headers=HEADERS, timeout=30)
    r.raise_for_status()
    return r.json()


def leaderboard_algos(session, pages, min_rating):
    algos = []
    for page in range(1, pages + 1):
        try:
            data = get_json(session, f"{BASE}/leaderboard?page={page}")
        except Exception as e:
            print(f"leaderboard page {page}: {e}")
            break
        for algo in data.get("data", {}).get("algos", []):
            if algo.get("rating", 0) >= min_rating:
                algos.append((algo["id"], algo.get("name", "?"), algo.get("rating", 0)))
        time.sleep(0.3)
    return algos


def matches_for_algo(session, algo_id):
    try:
        data = get_json(session, f"{BASE}/algo/{algo_id}/matches")
    except Exception as e:
        print(f"matches for {algo_id}: {e}")
        return []
    return data.get("data", {}).get("matches", [])


def download_replay(session, match_id, out_dir: Path) -> bool:
    out = out_dir / f"{match_id}.replay"
    if out.exists():
        return False
    try:
        r = session.get(
            f"{BASE}/replayexpanded/{match_id}", headers=HEADERS, timeout=60
        )
        r.raise_for_status()
    except Exception:
        return False
    text = r.text
    # Sanity check: must look like replay frames.
    if "turnInfo" not in text or "unitInformation" not in text:
        return False
    out.write_text(text, encoding="utf-8")
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path("data/replays"))
    ap.add_argument("--pages", type=int, default=3, help="leaderboard pages to scan")
    ap.add_argument("--min-rating", type=int, default=2800)
    ap.add_argument("--max-replays", type=int, default=500)
    ap.add_argument("--sleep", type=float, default=0.5, help="seconds between downloads")
    ap.add_argument("--since", default="2026-01-01",
                    help="only attempt matches on/after this ISO date (replays expire)")
    args = ap.parse_args()

    args.out.mkdir(parents=True, exist_ok=True)
    session = requests.Session()

    algos = leaderboard_algos(session, args.pages, args.min_rating)
    print(f"{len(algos)} algos with rating >= {args.min_rating}")

    # Collect candidate match ids first. The API's `replay` field is always
    # True (useless); what actually gates availability is AGE -- replays
    # expire server-side after a few months. Only attempt recent matches.
    seen_matches = set()
    candidates = []
    for algo_id, name, rating in algos:
        matches = matches_for_algo(session, algo_id)
        fresh = 0
        for m in matches:
            mid = m.get("id")
            if mid is None or mid in seen_matches:
                continue
            seen_matches.add(mid)
            if (m.get("date") or "") < args.since:
                continue
            if (args.out / f"{mid}.replay").exists():
                continue
            candidates.append(mid)
            fresh += 1
        if fresh:
            print(f"[{len(candidates):4d} queued] {name} ({rating}): +{fresh} recent", flush=True)
        time.sleep(args.sleep)

    # Download in parallel (each worker its own politeness sleep).
    downloaded = 0

    def fetch(mid):
        ok = download_replay(session, mid, args.out)
        time.sleep(args.sleep)
        return ok

    with ThreadPoolExecutor(max_workers=6) as pool:
        for ok in pool.map(fetch, candidates[: args.max_replays * 2]):
            if ok:
                downloaded += 1
                if downloaded % 20 == 0:
                    print(f"downloaded {downloaded}", flush=True)
            if downloaded >= args.max_replays:
                break

    print(f"done: {downloaded} new replays in {args.out}")
    manifest = args.out / "manifest.json"
    manifest.write_text(
        json.dumps(sorted(int(p.stem) for p in args.out.glob("*.replay"))),
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
